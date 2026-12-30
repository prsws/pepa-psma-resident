"""Settings, written by a person in TOML, and the secrets, which come from the environment.

A missing key takes the value from docs/DESIGN.md section 3. An unknown key is an error, so a
typing mistake cannot go unnoticed. No message from this module repeats a secret.
"""
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from .model import COMPONENTS

DEFAULT_PATH = Path("/etc/psma-resident/resident.toml")


class SettingsError(ValueError):
    pass


def _s(n: int) -> timedelta:
    return timedelta(seconds=n)


def _m(n: int) -> timedelta:
    return timedelta(minutes=n)


# Where each part is asked. Postgres is not here: its address and password are PG_DSN.
_ASK = {
    "ha03": "http://127.0.0.1:8123/manifest.json",
    "ha03-matter": "http://127.0.0.1:5580/health",
    "llmfm": "http://127.0.0.1:8766/status.json",
    "uptime-kuma": "http://127.0.0.1:3001/api/entry-page",
    "nut": "127.0.0.1:3493",
    "peanut": "http://127.0.0.1:8080/api/ping",
    "ups-logger": "/run/psma-ups-logger/heartbeat",
}


@dataclass(frozen=True)
class Settings:
    # [timing]
    pass_every: timedelta = _s(30)
    probe_deadline: timedelta = _s(8)
    silent_after: timedelta = _m(3)
    grace_after_boot: timedelta = _m(10)
    grace_after_restart: timedelta = _m(3)
    healthy_time: timedelta = _m(10)
    heartbeat_every: timedelta = _s(60)
    # [repair]
    switched_off: tuple[str, ...] = ()  # components whose repairs are off (§10.43)
    attempts: int = 5
    wait_for_others: timedelta = _s(90)
    first_wait: timedelta = _s(10)
    longest_wait: timedelta = _m(5)
    postgres_startup: timedelta = _m(10)
    command_deadline: timedelta = _m(5)
    # [repair.settle]
    settle_default: timedelta = _s(60)
    settle: dict[str, timedelta] = field(
        default_factory=lambda: {"ha03": _s(120), "postgres": _s(120)})
    # [alerts]
    repairs_in_a_day: int = 5
    reminder_every: timedelta = timedelta(hours=24)
    silent_again_within: timedelta = _m(10)
    # [ask]
    ask: dict[str, str] = field(default_factory=lambda: dict(_ASK))
    # [mail]. With no address to send to, email is off and the log shows what would have gone.
    mail_host: str = ""
    mail_port: int = 587
    mail_security: str = "starttls"
    mail_from: str = ""
    mail_to: str = ""
    # [places]
    state_dir: str = "/var/lib/psma-resident"
    hands_off_dir: str = "/var/lib/psma-hands-off"
    repair_socket: str = "/run/psma-repair.sock"
    repair_marks: str = "/run/psma-repair"

    @property
    def mail_on(self) -> bool:
        return bool(self.mail_to)

    def settle_for(self, component: str) -> timedelta:
        return self.settle.get(component, self.settle_default)

    def wait_after(self, attempt: int) -> timedelta:
        """Wait after attempt 1, 2, 3 ...: doubles each time, up to the ceiling."""
        return min(self.first_wait * 2 ** (attempt - 1), self.longest_wait)


def _same(*names: str) -> dict[str, str]:
    return {n: n for n in names}


# Section -> key in the file -> field of Settings.
_SECTIONS: dict[str, dict[str, str]] = {
    "timing": _same("pass_every", "probe_deadline", "silent_after", "grace_after_boot",
                    "grace_after_restart", "healthy_time", "heartbeat_every"),
    "repair": _same("attempts", "wait_for_others", "first_wait", "longest_wait",
                    "postgres_startup", "command_deadline"),
    "alerts": _same("repairs_in_a_day", "reminder_every", "silent_again_within"),
    "ask": {},  # its keys are the parts, read by _read_ask
    "mail": {k: f"mail_{k}" for k in ("host", "port", "security", "from", "to")},
    "places": _same("state_dir", "hands_off_dir", "repair_socket", "repair_marks"),
}
_DURATION = re.compile(r"(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?")


def parse_duration(text: str) -> timedelta:
    """'90s', '3m', '24h', '1h 30m'."""
    found = _DURATION.fullmatch(text.strip()) if isinstance(text, str) else None
    if not found or not any(found.groups()):
        raise ValueError(f"not a duration: {text!r}. Write it like \"90s\", \"3m\" or \"24h\"")
    h, m, s = (int(g or 0) for g in found.groups())
    return timedelta(hours=h, minutes=m, seconds=s)


def open_settings(path: Path | str = DEFAULT_PATH) -> Settings:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise SettingsError(f"cannot read {path}: {e}") from e
    try:
        return read_settings(text)
    except SettingsError as e:
        raise SettingsError(f"{path}: {e}") from e


def read_settings(text: str) -> Settings:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(f"not valid TOML: {e}") from e

    kinds = {f.name: f.type for f in fields(Settings)}
    values: dict = {}
    for section, body in data.items():
        if section not in _SECTIONS or not isinstance(body, dict):
            raise SettingsError(f"unknown setting: {section}")
        for key, raw in body.items():
            where = f"{section}.{key}"
            if where == "repair.settle":
                values.update(_read_settle(raw))
                continue
            if where == "repair.switched_off":
                values[key] = _read_switched_off(raw)
                continue
            if section == "ask":
                values.setdefault("ask", dict(_ASK))[key] = _address(where, key, raw)
                continue
            if key not in _SECTIONS[section]:
                raise SettingsError(f"unknown setting: {where}")
            name = _SECTIONS[section][key]
            read = {int: _count, str: _text}.get(kinds[name], _duration)
            values[name] = read(where, raw)

    settings = Settings(**values)
    if settings.probe_deadline >= settings.pass_every:
        raise SettingsError("timing.probe_deadline must be shorter than timing.pass_every")
    if settings.silent_after <= settings.pass_every:
        raise SettingsError("timing.silent_after must be longer than timing.pass_every")
    _check_mail(settings)
    for key in _SECTIONS["places"]:
        if not getattr(settings, key).startswith("/"):
            raise SettingsError(f"places.{key} must be a full path")
    return settings


def _check_mail(s: Settings):
    if s.mail_security not in ("starttls", "tls"):
        raise SettingsError('mail.security must be "starttls" or "tls"; there is no mail '
                            "without TLS")
    for key in ("to", "from"):
        value = getattr(s, f"mail_{key}")
        if value and not re.fullmatch(r"[^@\s,<>]+@[^@\s,<>]+", value):
            raise SettingsError(f"mail.{key} must be one plain address, like psma@example.org")
    if s.mail_on and not (s.mail_host and s.mail_from):
        raise SettingsError("mail.to is set, so mail.host and mail.from are needed too")


def _address(where: str, part: str, raw) -> str:
    if part not in _ASK:
        raise SettingsError(f"unknown setting: {where}")
    raw = _text(where, raw)
    if part == "ups-logger":
        good, like = raw.startswith("/"), "a full path"
    elif part == "nut":
        good, like = re.fullmatch(r"[^\s:/]+:\d{1,5}", raw), "host:port"
    else:
        url = urlsplit(raw)
        good, like = url.scheme in ("http", "https") and url.hostname, "http://host:port/path"
    if not good:
        raise SettingsError(f"{where} must look like {like}, not {raw!r}")
    return raw


def _read_settle(raw) -> dict:
    if not isinstance(raw, dict):
        raise SettingsError("repair.settle must be a table")
    out: dict = {}
    # Starting from the defaults, so naming one component does not shorten the others.
    per = Settings().settle
    for name, value in raw.items():
        where = f"repair.settle.{name}"
        if name == "default":
            out["settle_default"] = _duration(where, value)
        elif name in COMPONENTS:
            per[name] = _duration(where, value)
        else:
            raise SettingsError(f"unknown setting: {where}")
    out["settle"] = per
    return out


def _read_switched_off(raw) -> tuple[str, ...]:
    """"all", or a list of components. A misspelled name must not leave repairs on."""
    if raw == "all":
        return tuple(COMPONENTS)
    if not isinstance(raw, list):
        raise SettingsError('repair.switched_off must be "all" or a list of components')
    for name in raw:
        if name not in COMPONENTS:
            raise SettingsError(f"unknown component in repair.switched_off: {name!r}")
    return tuple(n for n in COMPONENTS if n in raw)


def _text(where: str, raw) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise SettingsError(f"{where} must be text, not {raw!r}")
    return raw.strip()


def _count(where: str, raw) -> int:
    if type(raw) is not int or raw < 1:
        raise SettingsError(f"{where} must be a whole number of 1 or more, not {raw!r}")
    return raw


def _duration(where: str, raw) -> timedelta:
    try:
        value = parse_duration(raw)
    except ValueError as e:
        raise SettingsError(f"{where}: {e}") from e
    if not value:
        raise SettingsError(f"{where} must be longer than zero")
    return value


@dataclass(frozen=True)
class Secrets:
    """From the environment (systemd reads resident.env), never from the settings file."""
    pg_dsn: str = field(repr=False)
    smtp_user: str = field(default="", repr=False)
    smtp_password: str = field(default="", repr=False)
    heartbeat_url: str = field(default="", repr=False)  # it carries the push token


def read_secrets(env: Mapping[str, str]) -> Secrets:
    secrets = Secrets(*(env.get(k, "").strip() for k in
                        ("PG_DSN", "SMTP_USER", "SMTP_PASSWORD", "HEARTBEAT_URL")))
    if not secrets.pg_dsn:
        raise SettingsError("PG_DSN is missing: how to reach Postgres")
    if bool(secrets.smtp_user) != bool(secrets.smtp_password):
        raise SettingsError("SMTP_USER and SMTP_PASSWORD go together: one of them is missing")
    if secrets.heartbeat_url and urlsplit(secrets.heartbeat_url).scheme not in ("http", "https"):
        raise SettingsError("HEARTBEAT_URL must begin with https:// or http://")
    return secrets
