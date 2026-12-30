"""Hands-off entries: one small file each, written by a person's command and read by the loop.

The folder is writable by root and the operators group only. The loop just reads it. An entry is
never edited; a newer one for the same scope replaces it.
"""
import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .model import HandsOff
from .state import from_json, replace_file, to_json


def write(folder: Path | str, entry: HandsOff) -> Path:
    path = Path(folder) / f"{entry.start:%Y%m%dT%H%M%S}-{entry.scope}-{entry.id}.json"
    old = os.umask(0o022)  # the loop is another user and must be able to read it
    try:
        replace_file(path, json.dumps(to_json(entry), ensure_ascii=False, indent=1) + "\n")
    finally:
        os.umask(old)
    return path


def read(folder: Path | str, log: Callable[[str], None] = print) -> tuple[HandsOff, ...]:
    """Every entry ever written, oldest first. One that cannot be read is named, not hidden."""
    try:
        paths = sorted(Path(folder, name) for name in os.listdir(folder)  # glob hides errors
                       if name.endswith(".json") and not name.startswith("."))
    except OSError as e:
        log(f"hands-off: cannot read {folder}: {e}")
        return ()
    newest: dict[tuple[str, datetime], HandsOff] = {}
    for path in paths:
        try:
            entry = from_json(HandsOff, json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log(f"hands-off: {path.name} cannot be read, so it is NOT in force: {e}")
            continue
        newest[entry.scope, entry.start] = entry  # two at the same instant: one must win
    return tuple(sorted(newest.values(), key=lambda e: e.start))


def in_force(entries: tuple[HandsOff, ...], now: datetime) -> dict[str, HandsOff]:
    """The newest entry of each scope, if it has not ended."""
    latest = {e.scope: e for e in entries}
    return {scope: e for scope, e in latest.items() if e.active(now)}
