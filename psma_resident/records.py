"""Records: into Postgres, or into records.jsonl while Postgres fails.

The loop hands records over and never waits. One thread does the writing, and it is the only one
that touches Postgres for records or the two .jsonl files. A record stays in state.json until
this module says it is settled: committed in Postgres, or safe in a file.
"""
import json
import os
import select
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path

from .model import (HandlingChange, HandsOffEntered, MailNotSent, MailQueued, MailSent, Problem,
                    RepairFinished, RepairStarted, RunGap, RunStarted, RunStopped, StatusChange)
from .state import Entry, from_json, problem_of, sync_folder, to_json

WRITE_DEADLINE = 10.0  # seconds; a write that takes longer has failed (docs/DESIGN.md section 6)
BATCH = 500            # records in one transaction

# What Postgres says when the record is at fault and not Postgres: the first two characters of
# SQLSTATE. Bad value, broken rule, unsupported, unknown schema, missing table or right.
_REFUSED = ("22", "23", "0A", "3F", "42")


# ---------------------------------------------------------------- Postgres with a hard deadline

_deadline = threading.local()
TOO_LATE = "no answer in time"


def _wait(conn):
    """psycopg2 calls this instead of blocking, so a frozen Postgres cannot hold a thread."""
    from psycopg2 import OperationalError
    from psycopg2.extensions import POLL_OK, POLL_READ, POLL_WRITE
    while True:
        want = conn.poll()
        if want == POLL_OK:
            return
        left = getattr(_deadline, "at", 0) - time.monotonic()
        fd = [conn.fileno()]
        if left <= 0 or not any(select.select(fd if want == POLL_READ else [],
                                              fd if want == POLL_WRITE else [], [], left)):
            raise OperationalError(TOO_LATE)


def connect(dsn: str, seconds: float):
    """A connection whose every step, on this thread, ends within `seconds` from now."""
    import psycopg2
    from psycopg2 import extensions
    extensions.set_wait_callback(_wait)
    _deadline.at = time.monotonic() + seconds
    return psycopg2.connect(dsn, application_name="psma-resident")


# ---------------------------------------------------------------- one record, one row

def row(entry: Entry) -> tuple[str, dict]:
    """Table and columns. Repairs and hands-offs never share a table (§5)."""
    r = entry.record
    base = {"rec_id": entry.rec_id, "ts": r.at}
    match r:
        case RunStarted():
            return "run", base | {"event": "start", "after_boot": r.after_boot}
        case RunStopped():
            return "run", base | {"event": "stop"}
        case RunGap():
            return "run", base | {"event": "gap", "gap_since": r.since,
                                  "after_clean_stop": r.clean_stop, "rebooted": r.rebooted}
        case StatusChange():
            return "status_change", base | {"component": r.component, "old_status": str(r.old),
                                            "new_status": str(r.new), "fact": r.fact}
        case HandlingChange():
            return "handling_change", base | {
                "component": r.component, "old_handling": str(r.old),
                "new_handling": str(r.new), "reason": r.reason}
        case RepairStarted():
            return "repair", base | {"component": r.component, "attempt": r.number,
                                     "event": "started"}
        case RepairFinished():
            return "repair", base | {"component": r.component, "attempt": r.number,
                                     "event": "finished", "exit_code": r.exit_code,
                                     "seconds": r.seconds, "output": r.output}
        case HandsOffEntered():
            e = r.entry
            return "hands_off", base | {"scope": e.scope, "reason": e.reason, "who": e.who,
                                        "starts": e.start, "ends": e.end, "replaces": r.replaces}
        case MailQueued() | MailSent() | MailNotSent():
            event = {MailQueued: "queued", MailSent: "sent", MailNotSent: "email is off"}[type(r)]
            mail_id = r.mail_id if isinstance(r, MailSent) else entry.rec_id
            return "alert", base | {"event": event, "mail_id": mail_id, "kind": str(r.kind),
                                    "components": list(r.components), "subject": r.subject}
    raise TypeError(f"no table for {type(r).__name__}")


def _insert(cur, entry: Entry):
    table, columns = row(entry)
    cur.execute(f"INSERT INTO resident.{table} ({', '.join(columns)}) "
                f"VALUES ({', '.join(['%s'] * len(columns))}) ON CONFLICT (rec_id) DO NOTHING",
                list(columns.values()))


def _is_refusal(e: Exception) -> bool:
    """True if this one record is the problem, so the ones after it can still go in."""
    import psycopg2
    if isinstance(e, psycopg2.Error):
        return (e.pgcode or "")[:2] in _REFUSED
    return isinstance(e, (ValueError, TypeError))  # psycopg2 could not even send the value


# ---------------------------------------------------------------- the two files

def append_line(path: Path, data: dict):
    """One JSON line, on disk when this returns. Never glued onto a line that was cut short."""
    is_new = not path.exists()
    with open(path, "ab+", buffering=0) as f:
        end = f.seek(0, os.SEEK_END)
        cut_short = False
        if end:
            f.seek(end - 1)
            cut_short = f.read(1) != b"\n"
        left = ((b"\n" if cut_short else b"")
                + json.dumps(data, ensure_ascii=False).encode("utf-8", "backslashreplace") + b"\n")
        try:
            while left:
                left = left[f.write(left):]
            os.fsync(f.fileno())
        except OSError:
            _cut_back(f, end)
            raise
    if is_new:
        sync_folder(path.parent)


def _cut_back(f, end: int):
    """A disk that filled up mid-line must not keep the half."""
    try:
        os.ftruncate(f.fileno(), end)
    except OSError:
        pass  # the reader copes with a half line


def read_lines(path: Path) -> tuple[list[Entry], list[str]]:
    """The records in the file, and the lines that are not records (a power cut mid-write)."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return [], []
    good, bad = [], []
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            good.append(from_json(Entry, json.loads(line)))
        except (ValueError, KeyError, TypeError, AttributeError):
            bad.append(line.decode("utf-8", "replace"))
    return good, bad


def set_aside_count(folder: Path | str) -> int:
    """How many different records Postgres refused, plus unreadable lines."""
    try:
        lines = (Path(folder) / "records-rejected.jsonl").read_bytes().split(b"\n")
    except FileNotFoundError:
        return 0
    seen = set()
    for line in filter(None, lines):
        try:
            data = json.loads(line)
            seen.add(data.get("rec_id") or data["line"])
        except (ValueError, KeyError, AttributeError):
            seen.add(line)
    return len(seen)


# ---------------------------------------------------------------- the writer

class Recorder:
    def __init__(self, dsn: str, folder: Path | str, wake: Callable[[], None] = lambda: None,
                 log: Callable[[str], None] = print, deadline: float = WRITE_DEADLINE):
        self.dsn, self.wake, self.log, self.deadline = dsn, wake, log, deadline
        self.file = Path(folder) / "records.jsonl"
        self.rejected = Path(folder) / "records-rejected.jsonl"
        self.problem: Problem | None = None  # the last write to a file failed for this reason
        self._queue: deque[Entry] = deque()
        self._settled: set[str] = set()
        self._lock = threading.Lock()
        self._work = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._down = False  # only so that the log says it once
        threading.Thread(target=self._run, name="records", daemon=True).start()

    # ---- called by the loop; none of these waits, except flush

    def submit(self, entries: Iterable[Entry] = ()):
        """Hand over records. With none, it is a nudge to try the file again."""
        with self._lock:
            self._queue.extend(entries)
            self._idle.clear()
            self._work.set()

    def take_settled(self) -> set[str]:
        with self._lock:
            settled, self._settled = self._settled, set()
            return settled

    def flush(self, seconds: float) -> bool:
        """At a clean stop only: give the writer a moment."""
        return self._idle.wait(seconds)

    # ---- the thread

    def _run(self):
        while True:
            self._work.wait()
            with self._lock:
                self._work.clear()
                batch = list(self._queue)
            try:
                self._write(batch)
            except Exception as e:  # noqa: BLE001 - the thread must outlive any one failure
                self.log(f"records: {type(e).__name__}: {e}")
            with self._lock:
                if not self._work.is_set():
                    self._idle.set()

    def _write(self, batch: list[Entry]):
        try:
            waiting, broken = read_lines(self.file)
        except OSError as e:
            self.log(f"records: cannot read {self.file.name}: {e}")
            waiting, broken = [], []
        if not batch and not waiting and not broken:
            return
        try:
            for line in broken:
                self._reject({"error": "unreadable line in records.jsonl", "line": line})
            everything = waiting + batch
            for i in range(0, len(everything), BATCH):
                self._to_postgres(everything[i:i + BATCH])
        except OSError as e:  # a file, not Postgres: psycopg2's errors are not OSErrors
            self._cannot_write(e)
            self._to_file(batch)
            return
        except Exception as e:  # noqa: BLE001 - whatever failed, the records stay here
            if not self._down:
                self.log(f"Postgres does not take records: {first_line(e)}; "
                         f"keeping them in {self.file.name}")
            self._down = True
            self._to_file(batch)
            return
        # Committed. A crash from here on only means sending again, and rec_id sorts that out.
        self._settle(batch)
        if self._down:
            self.log(f"Postgres takes records again; copied {len(waiting)} from {self.file.name}")
        self._down, self.problem = False, None
        if waiting or broken:
            try:
                with open(self.file, "r+b") as f:
                    f.truncate(0)
                    os.fsync(f.fileno())
            except OSError as e:
                self._cannot_write(e)

    def _to_postgres(self, entries: list[Entry]):
        conn = connect(self.dsn, self.deadline)
        try:
            with conn.cursor() as cur:
                for entry in entries:
                    cur.execute("SAVEPOINT one")
                    try:
                        _insert(cur, entry)
                    except Exception as e:  # noqa: BLE001 - sorted out by _is_refusal
                        if not _is_refusal(e):
                            raise
                        cur.execute("ROLLBACK TO SAVEPOINT one")
                        self.log(f"Postgres refuses a record, set aside: {first_line(e)}")
                        self._reject({"error": first_line(e), **to_json(entry)})
            conn.commit()
        finally:
            conn.close()

    def _to_file(self, batch: list[Entry]):
        for n, entry in enumerate(batch):
            try:
                append_line(self.file, to_json(entry))
            except OSError as e:
                self._cannot_write(e)
                self._settle(batch[:n])
                return  # the rest stay in the queue, and in state.json if that can be written
        if batch:
            self.problem = None
        self._settle(batch)

    def _reject(self, data: dict):
        append_line(self.rejected, data)

    def _cannot_write(self, e: OSError):
        self.problem = problem_of(e)
        self.log(f"records: cannot write: {e}")

    def _settle(self, batch: list[Entry]):
        if not batch:
            return
        with self._lock:
            for _ in batch:
                self._queue.popleft()
            self._settled.update(e.rec_id for e in batch)
        self.wake()


def first_line(e: Exception) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0]
