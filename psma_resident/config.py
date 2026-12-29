"""Settings, written by a person in TOML.

This module turns text into Settings and opens no files. A missing key takes the value from
docs/DESIGN.md section 3. An unknown key is an error, so a typing mistake cannot go unnoticed.
"""
import re
import tomllib
from dataclasses import dataclass, field, fields
from datetime import timedelta

from .model import COMPONENTS


class SettingsError(ValueError):
    pass


def _s(n: int) -> timedelta:
    return timedelta(seconds=n)


def _m(n: int) -> timedelta:
    return timedelta(minutes=n)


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

    def settle_for(self, component: str) -> timedelta:
        return self.settle.get(component, self.settle_default)

    def wait_after(self, attempt: int) -> timedelta:
        """Wait after attempt 1, 2, 3 ...: doubles each time, up to the ceiling."""
        return min(self.first_wait * 2 ** (attempt - 1), self.longest_wait)


_SECTIONS = {
    "timing": ("pass_every", "probe_deadline", "silent_after", "grace_after_boot",
               "grace_after_restart", "healthy_time", "heartbeat_every"),
    "repair": ("attempts", "wait_for_others", "first_wait", "longest_wait",
               "postgres_startup", "command_deadline"),
    "alerts": ("repairs_in_a_day", "reminder_every", "silent_again_within"),
}
_DURATION = re.compile(r"(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?")


def parse_duration(text: str) -> timedelta:
    """'90s', '3m', '24h', '1h 30m'."""
    found = _DURATION.fullmatch(text.strip()) if isinstance(text, str) else None
    if not found or not any(found.groups()):
        raise ValueError(f"not a duration: {text!r}. Write it like \"90s\", \"3m\" or \"24h\"")
    h, m, s = (int(g or 0) for g in found.groups())
    return timedelta(hours=h, minutes=m, seconds=s)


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
            elif key not in _SECTIONS[section]:
                raise SettingsError(f"unknown setting: {where}")
            elif kinds[key] is int:
                values[key] = _count(where, raw)
            else:
                values[key] = _duration(where, raw)

    settings = Settings(**values)
    if settings.probe_deadline >= settings.pass_every:
        raise SettingsError("timing.probe_deadline must be shorter than timing.pass_every")
    if settings.silent_after <= settings.pass_every:
        raise SettingsError("timing.silent_after must be longer than timing.pass_every")
    return settings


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
