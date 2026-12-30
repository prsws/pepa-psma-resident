"""The `psma` command: say what the loop is doing, and put a hands-off on something.

It talks to the loop only through files, so it works with Postgres, ha03 or the loop itself down.
"""
import argparse
import os
import pwd
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import handsoff
from .config import DEFAULT_PATH, Settings, SettingsError, open_settings, parse_duration
from .loop import local_now
from .model import ALL, COMPONENTS, Handling, HandsOff
from .records import read_lines, set_aside_count
from .state import Saved, Store, Unreadable


class Refused(Exception):
    pass


def when(at: datetime | None) -> str:
    return f"{at.astimezone():%Y-%m-%d %H:%M}" if at else "never"


def is_running(saved: Saved | None, cfg: Settings, now: datetime) -> bool:
    """The loop saves on every pass. Three missed ones mean it is not running."""
    return bool(saved and saved.last_pass and not saved.clean_stop
                and now - saved.last_pass <= 3 * cfg.pass_every)


# ---------------------------------------------------------------- psma hands-off

def hands_off(args, cfg: Settings) -> int:
    entries, trouble = _read_entries(cfg)
    now = local_now()
    active = handsoff.in_force(entries, now)
    if args.list:
        if args.scope or args.span or args.until or args.reason or args.end_now:
            raise Refused("--list goes alone")
        for e in active.values():
            print(f"{_name(e.scope)}: until {when(e.end)}, by {e.who}: {e.reason}")
        if not active:
            print("No hands-off in force.")
        return 1 if trouble else 0

    if not args.scope:
        raise Refused(f"on what? One of: {', '.join([*COMPONENTS, ALL])}")
    if not (args.reason or "").strip():
        raise Refused("a hands-off needs --reason")
    about = {"id": str(uuid.uuid4()), "scope": args.scope, "reason": args.reason.strip(),
             "who": _who(), "now": now}
    if args.end_now:
        if args.scope not in active:
            raise Refused(f"there is no hands-off on {_name(args.scope)} to end")
        entry = HandsOff.end_now(**about)
    else:
        if not (args.span or args.until):
            raise Refused("a hands-off needs an end: --for 2h, or --until \"2026-12-30 18:00\"")
        try:
            end = now + parse_duration(args.span) if args.span else _moment(args.until)
            entry = HandsOff.begin(**about, end=end)
        except (ValueError, OverflowError) as e:
            raise Refused(str(e)) from e
    try:
        handsoff.write(cfg.hands_off_dir, entry)
    except OSError as e:
        raise Refused(f"cannot write in {cfg.hands_off_dir}: {e.strerror}. "
                      "Only root and the operators group may put a hands-off") from e

    if args.end_now:
        print(f"Ended the hands-off on {_name(args.scope)}.")
        if args.scope != ALL and ALL in active:
            print(f"The one on {_name(ALL)} is still in force until {when(active[ALL].end)}.")
    else:
        print(f"Hands-off on {_name(args.scope)} until {when(entry.end)}.")
    return _wait_for_the_loop(cfg, entry)


def _wait_for_the_loop(cfg: Settings, entry: HandsOff) -> int:
    give_up = time.monotonic() + (2 * cfg.pass_every + cfg.probe_deadline).total_seconds()
    store, told = Store(cfg.state_dir), False
    while True:
        try:
            saved = store.load()
        except (Unreadable, OSError) as e:
            print(f"Written, but whether PSMA has seen it is unknown: {e}")
            return 1
        known = saved.state.hands_offs.get(entry.scope) if saved else None
        if known and known.id == entry.id:
            print("PSMA has seen it.")
            return 0
        if not is_running(saved, cfg, local_now()):
            print("PSMA is not running now. This applies as soon as it starts.")
            return 0
        if time.monotonic() > give_up:
            print("Written, but PSMA has not picked it up. Look at: psma status")
            return 1
        if not told:
            print(f"Waiting for PSMA to see it (up to {give_up - time.monotonic():.0f} s) ...",
                  flush=True)
            told = True
        time.sleep(min(0.5, cfg.pass_every.total_seconds() / 4))


def _read_entries(cfg: Settings) -> tuple[tuple[HandsOff, ...], list[str]]:
    trouble: list[str] = []
    entries = handsoff.read(cfg.hands_off_dir, trouble.append)
    for line in trouble:
        print(line, file=sys.stderr)
    return entries, trouble


def _moment(text: str) -> datetime:
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        raise ValueError(f"not a time: {text!r}. Write it like \"2026-12-30 18:00\"") from None


def _who() -> str:
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        return os.environ["SUDO_USER"]
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return f"user {os.getuid()}"


def _name(scope: str) -> str:
    return "all of PSMA" if scope == ALL else scope


# ---------------------------------------------------------------- psma status

def status(_args, cfg: Settings) -> int:
    now = local_now()
    try:
        saved = Store(cfg.state_dir).load()
    except (Unreadable, OSError) as e:
        print(f"Cannot read what PSMA saved: {e}")
        return 1
    if saved is None:
        print("PSMA has never run here.")
        return 1
    running = is_running(saved, cfg, now)
    if running:
        print(f"PSMA is running. Last pass {when(saved.last_pass)}.")
    else:
        how = "stopped cleanly" if saved.clean_stop else "did not stop cleanly"
        print(f"PSMA is NOT running. It {how}; last pass {when(saved.last_pass)}. "
              "What follows is from then.")
    print()
    for name, c in saved.state.components.items():
        print(f"{name:<12} {c.status:<10} {c.handling:<10} last answer {when(c.answered)}"
              + (f"  ({c.fact})" if c.missed else "")
              + (f"  [{len(c.attempts)} of {cfg.attempts} repair attempts used]"
                 if c.attempts and c.handling is not Handling.HANDS_OFF else ""))
    print()
    entries, _ = _read_entries(cfg)
    for e in handsoff.in_force(entries, now).values():
        print(f"Hands-off on {_name(e.scope)} until {when(e.end)}, by {e.who}: {e.reason}")
    if cfg.switched_off:
        print(f"Repairs are switched off for {', '.join(cfg.switched_off)}.")
    if not cfg.mail_on:
        print("Email is off: there is no mail.to in the settings.")
    if saved.outbox:
        print(f"Emails not sent yet: {len(saved.outbox)}, the oldest from "
              f"{when(saved.outbox[0].mail.at)}.")
    try:
        waiting = len(read_lines(Path(cfg.state_dir) / "records.jsonl")[0])
        aside = set_aside_count(cfg.state_dir)
    except OSError as e:
        print(f"Cannot count the records: {e}")
        return 1
    if waiting:
        print(f"Records waiting for Postgres: {waiting}.")
    if aside:
        print(f"Records set aside because Postgres refused them: {aside}. "
              f"See {cfg.state_dir}/records-rejected.jsonl")
    return 0 if running else 1


# ---------------------------------------------------------------- the command line

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="psma", description="PSMA's resident half.")
    parser.add_argument("--settings", type=Path, help=argparse.SUPPRESS,
                        default=Path(os.environ.get("PSMA_SETTINGS", DEFAULT_PATH)))
    commands = parser.add_subparsers(dest="command", required=True)
    h = commands.add_parser("hands-off", help="no repairs and no emails while you work on it")
    h.add_argument("scope", nargs="?", choices=[*COMPONENTS, ALL])
    ends = h.add_mutually_exclusive_group()
    ends.add_argument("--for", dest="span", metavar="2h", help='like "2h", "45m" or "1h 30m"')
    ends.add_argument("--until", metavar="WHEN", help='like "2026-12-30 18:00", local time')
    ends.add_argument("--end-now", action="store_true", help="end the one in force")
    h.add_argument("--reason")
    h.add_argument("--list", action="store_true", help="what is in force now")
    h.set_defaults(do=hands_off)
    s = commands.add_parser("status", help="what PSMA sees and what it is doing")
    s.set_defaults(do=status)
    args = parser.parse_args(argv)
    try:
        return args.do(args, open_settings(args.settings))
    except (Refused, SettingsError) as e:
        print(f"psma: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
