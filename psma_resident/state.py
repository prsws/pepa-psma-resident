"""The local copy: everything PSMA must remember, in one file that is replaced whole.

`state.json` is written before anything is done about what it says. It holds the state the rules
work on, emails not yet sent, and records not yet known to be in Postgres or in the JSONL file.
"""
import errno
import json
import os
import types
import typing
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from .model import Mail, Problem, Record, State

VERSION = 1


# ---------------------------------------------------------------- JSON and back

def to_json(value):
    """Dataclasses, times and enums as plain JSON values. A record also says what it is."""
    if is_dataclass(value):
        body = {f.name: to_json(getattr(value, f.name)) for f in fields(value)}
        return {"is": type(value).__name__, **body} if isinstance(value, Record) else body
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    return value


def from_json(kind, value):
    """The reverse of to_json, guided by the type. Raises ValueError, KeyError or TypeError."""
    if kind == Record:
        named = {t.__name__: t for t in typing.get_args(Record)}
        return from_json(named[value["is"]], value)
    origin, args = typing.get_origin(kind), typing.get_args(kind)
    if origin is types.UnionType:  # only "X | None" is used
        return None if value is None else from_json(args[0], value)
    if origin is list:
        return [from_json(args[0], v) for v in value]
    if origin is tuple:
        return tuple(from_json(args[0], v) for v in value)
    if origin is dict:
        return {from_json(args[0], k): from_json(args[1], v) for k, v in value.items()}
    if is_dataclass(kind):
        hints = typing.get_type_hints(kind)
        return kind(**{f.name: from_json(hints[f.name], value[f.name])
                       for f in fields(kind) if f.name in value})
    if kind is datetime:
        at = datetime.fromisoformat(value)
        if at.tzinfo is None:
            raise ValueError(f"a time without its zone: {value}")
        return at
    if kind is float and type(value) is int:
        return float(value)
    if issubclass(kind, Enum):
        return kind(value)
    if type(value) is not kind:
        raise TypeError(f"expected {kind.__name__}, found {value!r}")
    return value


# ---------------------------------------------------------------- files that survive a power cut

def replace_file(path: Path, text: str):
    """The file is the old one or the new one, never half of either."""
    path = Path(path)
    unfinished = path.with_name(f".{path.name}.new")
    with open(unfinished, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(unfinished, path)
    sync_folder(path.parent)


def sync_folder(folder: Path):
    """So that the new name itself survives a power cut."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def problem_of(e: OSError) -> Problem:
    """Which of the reason 4 problems a failed write is. Anything but "full" means no writing."""
    full = e.errno in (errno.ENOSPC, errno.EDQUOT)
    return Problem.DISK_FULL if full else Problem.DISK_READ_ONLY


# ---------------------------------------------------------------- state.json

@dataclass(frozen=True)
class Entry:
    """A record and the random id that keeps it from being stored twice."""
    rec_id: str
    record: Record


@dataclass(frozen=True)
class Unsent:
    """An email waiting to go. The id is that of its "queued" record."""
    id: str
    mail: Mail


@dataclass
class Saved:
    state: State
    outbox: list[Unsent] = field(default_factory=list)
    records: list[Entry] = field(default_factory=list)  # not yet in Postgres or records.jsonl
    last_pass: datetime | None = None  # the latest pass that got as far as saving
    clean_stop: bool = False


class Unreadable(ValueError):
    pass


class Store:
    def __init__(self, folder: Path | str):
        self.path = Path(folder) / "state.json"

    def load(self) -> Saved | None:
        """None on a first start. Raises Unreadable, or OSError if it cannot be opened."""
        try:
            text = self.path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            return None
        except UnicodeDecodeError as e:
            raise Unreadable(f"{self.path}: {e}") from e
        try:
            data = json.loads(text)
            if data["version"] != VERSION:
                raise ValueError(f"version {data['version']}, not {VERSION}")
            return from_json(Saved, data)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise Unreadable(f"{self.path}: {type(e).__name__}: {e}") from e

    def save(self, saved: Saved):
        replace_file(self.path, json.dumps({"version": VERSION, **to_json(saved)},
                                           ensure_ascii=False, indent=1) + "\n")

    def set_aside(self, now: datetime) -> Path:
        """An unreadable file is kept for a person to look at, and no longer in the way."""
        kept = self.path.with_name(f"state-unreadable-{now:%Y%m%d-%H%M%S}.json")
        os.replace(self.path, kept)
        return kept
