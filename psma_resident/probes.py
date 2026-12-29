"""The question put to each part, and what counts as an answer (docs/DESIGN.md section 2).

Every part is asked at the same time, on its own thread. At the deadline the loop goes on: a part
that has not replied did not answer, and it is not asked again while the old question is still
open. No probe holds a token or a password, except the database login that Postgres is asked with.
"""
import http.client
import json
import os
import re
import socket
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import records
from .config import Settings
from .model import Answer

BIGGEST = 1_000_000  # bytes of a reply that are read

# While Postgres replays its log it refuses connections with one of these.
_STARTING_UP = ("the database system is starting up", "the database system is in recovery mode",
                "the database system is not yet accepting connections")
# Replies that say no to this login. Restarting Postgres would not change them.
_LOGIN_REJECTED = re.compile(
    r"authentication failed|no password supplied|pg_hba\.conf|is not permitted to log in"
    r'|(?:role|database) ".*" does not exist|permission denied for database')


class NoAnswer(Exception):
    """It replied, or failed, in a way that does not count. The text is the fact recorded."""


class Line:
    """One open connection, which the loop can cut from outside when time is up."""

    def __init__(self, seconds: float):
        self.ends = time.monotonic() + seconds
        self._sock: socket.socket | None = None
        self._cut = False
        self._lock = threading.Lock()

    @property
    def left(self) -> float:
        left = self.ends - time.monotonic()
        if left <= 0:
            raise TimeoutError("timed out")
        return left

    def open(self, host: str, port: int) -> socket.socket:
        sock = socket.create_connection((host, port), timeout=self.left)
        with self._lock:
            self._sock = sock
            if self._cut:
                self._shut()
        return sock

    def cut(self):
        with self._lock:
            self._cut = True
            self._shut()

    def _shut(self):
        try:
            if self._sock:
                self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


# ---------------------------------------------------------------- the questions

def http_get(url: str, line: Line) -> tuple[int, bytes]:
    """No redirects and no proxy: the reply is from the component itself."""
    at = urlsplit(url)
    secure = at.scheme == "https"
    conn = (http.client.HTTPSConnection if secure else http.client.HTTPConnection)(
        at.hostname, at.port, timeout=line.left)
    conn._create_connection = lambda address, *_, **__: line.open(*address)
    try:
        conn.request("GET", (at.path or "/") + (f"?{at.query}" if at.query else ""),
                     headers={"User-Agent": "psma-resident", "Connection": "close"})
        reply = conn.getresponse()
        return reply.status, reply.read(BIGGEST)
    finally:
        conn.close()


def _page(url: str, line: Line) -> bytes:
    status, body = http_get(url, line)
    if status != 200:
        raise NoAnswer(f"HTTP {status}")
    return body


def _json(url: str, line: Line):
    body = _page(url, line)
    try:
        return json.loads(body)
    except ValueError:
        raise NoAnswer("the reply is not JSON") from None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ask_ha03(url, line):
    _page(url, line)
    return Answer(_now())


def ask_matter(url, line):
    reply = _json(url, line)
    if not isinstance(reply, dict) or not reply.get("version"):
        raise NoAnswer("the reply has no version")
    return Answer(_now())


def ask_llmfm(url, line):
    """It answers from a cache, so the time it reports is what counts."""
    reply = _json(url, line)
    return Answer(_time(reply.get("probed_at") if isinstance(reply, dict) else None, "probed_at"))


def ask_uptime_kuma(url, line):
    _json(url, line)
    return Answer(_now())


def ask_peanut(url, line):
    if _json(url, line) != "pong":
        raise NoAnswer("the reply is not \"pong\"")
    return Answer(_now())


def ask_nut(address, line):
    """VER only. It names no UPS, so an entry that fails on purpose is never touched (§10.28)."""
    host, _, port = address.rpartition(":")
    with line.open(host, int(port)) as sock, sock.makefile("rb") as replies:
        sock.sendall(b"VER\n")
        reply = replies.readline(1000).decode("utf-8", "replace").strip()
        try:
            sock.sendall(b"LOGOUT\n")
        except OSError:
            pass  # it has already answered
    if not re.search(r"\bupsd \d", reply):
        raise NoAnswer(f"not a version: {reply[:80]}" if reply else "closed without a reply")
    return Answer(_now())


def ask_ups_logger(path, _line):
    """The time in the file, or of the file when the logger only touches it."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(100).strip()
            touched = datetime.fromtimestamp(os.fstat(f.fileno()).st_mtime, timezone.utc)
    except FileNotFoundError:
        raise NoAnswer("no heartbeat file") from None
    return Answer(_time(text, "its heartbeat file") if text else touched)


def ask_postgres(dsn, line):
    try:
        conn = records.connect(dsn, line.left)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                if cur.fetchone() != (1,):
                    raise NoAnswer("SELECT 1 did not return 1")
        finally:
            conn.close()
    except NoAnswer:
        raise
    except Exception as e:  # noqa: BLE001 - every psycopg2 failure is a fact about Postgres
        said = str(e)
        if said == records.TOO_LATE:
            raise TimeoutError from None
        if any(words in said for words in _STARTING_UP):
            return Answer(None, "starting up", starting_up=True)
        if _LOGIN_REJECTED.search(said):
            return Answer(_now(), "it rejects PSMA's login", login_rejected=True)
        # The address and the user stay out of the records.
        raise NoAnswer(records.first_line(e).rpartition(" failed: ")[2]) from None
    return Answer(_now())


def _time(text, where: str) -> datetime:
    try:
        at = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        raise NoAnswer(f"no time in {where}") from None
    if at.tzinfo is None:
        raise NoAnswer(f"the time in {where} has no zone")
    return at


QUESTIONS: dict[str, Callable[[str, Line], Answer]] = {
    "ha03": ask_ha03, "ha03-matter": ask_matter, "llmfm": ask_llmfm, "postgres": ask_postgres,
    "uptime-kuma": ask_uptime_kuma, "nut": ask_nut, "peanut": ask_peanut,
    "ups-logger": ask_ups_logger,
}


# ---------------------------------------------------------------- asking all of them at once

class Prober:
    def __init__(self, cfg: Settings, dsn: str):
        self._where = {**cfg.ask, "postgres": dsn}
        self._seconds = cfg.probe_deadline.total_seconds()
        self._open: dict[str, threading.Thread] = {}

    def ask_all(self) -> dict[str, Answer]:
        """One question to every part. Returns when all have replied, or at the deadline."""
        ends = time.monotonic() + self._seconds
        answers: dict[str, Answer] = {}
        asked: dict[str, tuple[Line, dict]] = {}
        for part in QUESTIONS:
            if part in self._open and self._open[part].is_alive():
                answers[part] = Answer(None, "still no answer to an earlier question")
                continue
            asked[part] = line, replies = Line(self._seconds), {}
            self._open[part] = threading.Thread(target=self._ask, args=(part, line, replies),
                                                name=f"ask {part}", daemon=True)
            self._open[part].start()
        for part, (line, replies) in asked.items():
            self._open[part].join(max(0.0, ends - time.monotonic()))
            answers[part] = replies.get(part) or Answer(
                None, f"no answer within {self._seconds:g} s")
            line.cut()
        return answers

    def _ask(self, part: str, line: Line, replies: dict[str, Answer]):
        try:
            replies[part] = QUESTIONS[part](self._where[part], line)
        except NoAnswer as e:
            replies[part] = Answer(None, str(e))
        except TimeoutError:
            pass  # the loop words it, the same for every part
        except (OSError, http.client.HTTPException) as e:
            replies[part] = Answer(None, getattr(e, "strerror", None) or str(e)
                                   or type(e).__name__)
        except Exception as e:  # noqa: BLE001 - a surprise is a missed answer, not a crash
            replies[part] = Answer(None, f"{type(e).__name__}: {e}")
