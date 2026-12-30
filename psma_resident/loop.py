"""The always-on loop: ask, decide, save, act. Run it with python3 -m psma_resident.loop

Each pass saves state.json before it acts on what the file says. Nothing slow runs in the loop
itself: probes, repairs, email and records each have their own thread and a time limit, and what
they report is taken in by the loop, the only place where state changes.
"""
import argparse
import json
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from . import handsoff
from .config import (DEFAULT_PATH, Secrets, Settings, SettingsError, open_settings,
                     read_secrets)
from .decide import decide, start
from .heartbeat import Heartbeat
from .mail import Mailer
from .model import (Action, HandlingChange, HandsOffEntered, Mail, MailNotSent, MailQueued,
                    MailSent, Problem, Repair, RepairDone, RepairFinished, RepairStarted, RunGap,
                    RunStarted, RunStopped, Seen, State, StatusChange)
from .probes import Prober
from .records import Recorder, first_line
from .state import Entry, Saved, Store, Unreadable, Unsent, problem_of


def log(text: str):
    print(text, flush=True)  # systemd's journal adds the time


def local_now() -> datetime:
    return datetime.now().astimezone()


def uptime() -> timedelta:
    """How long the machine has been up."""
    clock = getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)
    return timedelta(seconds=time.clock_gettime(clock))


def tell_systemd(words: str):
    """READY=1, WATCHDOG=1, STOPPING=1. Does nothing when systemd did not start this."""
    where = os.environ.get("NOTIFY_SOCKET", "")
    if not where:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.setblocking(False)
            s.sendto(words.encode(), "\0" + where[1:] if where.startswith("@") else where)
    except OSError as e:
        log(f"systemd: cannot tell it {words}: {e}")


# ---------------------------------------------------------------- asking the repair helper

class Repairs:
    """Sends a component's name to the root helper, and nothing else (repair/psma_repair.py)."""

    def __init__(self, cfg: Settings):
        self.socket, self.marks = cfg.repair_socket, Path(cfg.repair_marks)
        self.seconds = cfg.command_deadline.total_seconds()
        self._lock = threading.Lock()
        self._done: list[tuple[datetime, RepairDone]] = []

    def send(self, component: str, attempt: datetime):
        threading.Thread(target=self._ask, args=(component, attempt),
                         name=f"repair {component}", daemon=True).start()

    def take_done(self, state: State) -> tuple[RepairDone, ...]:
        """Results of the attempts still open. One that comes too late belongs to none."""
        with self._lock:
            done, self._done = self._done, []
        return tuple(d for attempt, d in done
                     if (tries := state.components[d.component].attempts)
                     and tries[-1].started == attempt)

    def _ask(self, component: str, attempt: datetime):
        code, output, seconds, ran = None, "", None, True
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.seconds)
                ran = False  # until the helper is reached, nothing can have run
                s.connect(self.socket)
                ran = True
                s.sendall(component.encode() + b"\n")
                s.shutdown(socket.SHUT_WR)
                reply = json.loads(b"".join(iter(lambda: s.recv(65536), b"")))
            if "refused" in reply:
                output = f"the repair helper refused: {reply['refused']}"
            else:
                code, output, seconds = reply["exit_code"], reply["output"], reply["seconds"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            output = (f"{'no result from' if ran else 'could not reach'} the repair helper: "
                      f"{first_line(e)}")
        with self._lock:
            self._done.append((attempt, RepairDone(component, local_now(), code, output,
                                                   seconds, ran)))

    def after_a_crash(self, state: State, boot: datetime) -> dict[str, RepairDone | None]:
        """What became of the commands PSMA was waiting for when it stopped.

        The helper leaves a mark when it starts a command and when it ends. No mark: the name
        never reached it. The marks do not survive a boot, so nothing is said about older ones.
        """
        known: dict[str, RepairDone | None] = {}
        for name, c in state.components.items():
            if not c.attempts or c.attempts[-1].finished or c.attempts[-1].started < boot:
                continue
            asked = c.attempts[-1].started - timedelta(seconds=2)  # a clock may be nudged back
            try:
                mark = json.loads((self.marks / f"{name}.json").read_text(encoding="utf-8"))
                if datetime.fromisoformat(mark["started"]) < asked:
                    known[name] = None
                elif mark["finished"]:
                    known[name] = RepairDone(name, datetime.fromisoformat(mark["finished"]),
                                             mark["exit_code"], mark["output"], mark["seconds"])
            except FileNotFoundError:
                known[name] = None
            except (OSError, ValueError, KeyError, TypeError) as e:
                log(f"repair: cannot read the mark of {name}: {e}")
        return known


# ---------------------------------------------------------------- the loop

class Loop:
    def __init__(self, cfg: Settings, secrets: Secrets):
        self.cfg = cfg
        self.wake = threading.Event()  # something has a result, or it is time to stop
        self.stopping = False
        self.store = Store(cfg.state_dir)
        self.prober = Prober(cfg, secrets.pg_dsn)
        self.recorder = Recorder(secrets.pg_dsn, cfg.state_dir, self.wake.set, log)
        self.mailer = Mailer(cfg, secrets, self.wake.set, log)
        self.repairs = Repairs(cfg)
        self.heartbeat = Heartbeat(secrets.heartbeat_url, cfg, log)
        self.saved: Saved
        self._save_problem: Problem | None = None
        self._hands_off_trouble: list[str] = []

    def run(self):
        self.begin()
        tell_systemd("READY=1")
        every, due = self.cfg.pass_every.total_seconds(), time.monotonic()
        while not self.stopping:
            self.one_pass()
            due = max(due + every, time.monotonic())  # late once is not late for ever
            while not self.stopping and (left := due - time.monotonic()) > 0:
                if self.wake.wait(left):
                    self.wake.clear()
                    self.take_in_results()
        self.end()

    def stop(self, *_):
        self.stopping = True
        self.wake.set()

    # ---- start and stop

    def begin(self):
        now = local_now()
        old = self._load(now)
        up = uptime()
        state, actions = start(old.state if old else None, now, up < self.cfg.grace_after_boot,
                               self.cfg,
                               self.repairs.after_a_crash(old.state, now - up) if old else {})
        self.saved = old or Saved(state)
        if self.saved.records:
            self.recorder.submit(self.saved.records)
        if gap := self._gap(now, now - up):
            actions.insert(0, gap)
        self.saved.clean_stop = False
        if not self.cfg.mail_on:
            log("email is off: there is no mail.to in the settings")
        if self.cfg.switched_off:
            log(f"repairs are switched off for {', '.join(self.cfg.switched_off)}")
        if not self.heartbeat.url:
            log("the heartbeat is off: there is no HEARTBEAT_URL")
        self.carry_out(state, actions, now)

    def _load(self, now: datetime) -> Saved | None:
        try:
            return self.store.load()
        except (Unreadable, OSError) as e:
            log(f"state: starting without it: {e}")
        try:
            log(f"state: kept as {self.store.set_aside(now)}")
        except OSError as e:
            log(f"state: cannot set it aside: {e}")
        return None

    def _gap(self, now: datetime, boot: datetime) -> RunGap | None:
        last = self.saved.last_pass
        if last is None or now - last <= 3 * self.cfg.pass_every:
            return None
        return RunGap(now, last, self.saved.clean_stop, boot > last)

    def end(self):
        """A clean stop. A repair under way goes on without PSMA, and leaves its mark."""
        tell_systemd("STOPPING=1")
        self.mailer.finish(10)
        self.take_in_results()
        self.saved.clean_stop = True
        self._add([RunStopped(local_now())])
        self.recorder.flush(12)
        self.take_in_results()

    # ---- one pass

    def one_pass(self):
        answers = self.prober.ask_all()
        now = local_now()
        self.take_in_results()
        seen = Seen(answers, self._hands_offs(), self.repairs.take_done(self.saved.state),
                    self._problems(answers["postgres"].login_rejected))
        state, actions = decide(self.saved.state, seen, now, self.cfg)
        if gap := self._gap(now, now - uptime()):
            actions.insert(0, gap)
        self.carry_out(state, actions, now)
        self.heartbeat.beat()
        tell_systemd("WATCHDOG=1")

    def carry_out(self, state: State, actions: list[Action], now: datetime):
        """Save first, then act. Whatever a crash interrupts is still in the file."""
        mails = iter([a for a in actions if isinstance(a, Mail)])
        repairs = [a.component for a in actions if isinstance(a, Repair)]
        records = []
        for a in actions:
            if isinstance(a, MailQueued):
                a = self._to_outbox(a, next(mails))
            elif isinstance(a, (Mail, Repair)):
                continue
            records.append(a)
        self.saved.state, self.saved.last_pass = state, now
        self._add(records)
        for name in repairs:
            self.repairs.send(name, state.components[name].attempts[-1].started)
        self.recorder.submit()  # with nothing new, this tries records.jsonl again
        self.mailer.send(self.saved.outbox)

    def _to_outbox(self, queued: MailQueued, mail: Mail) -> Entry | MailNotSent:
        """One decided rule, one email. The record and the email share an id."""
        if not self.cfg.mail_on:
            log(f"email is off; this would have gone out:\n{mail.subject}\n{mail.body}")
            return MailNotSent(mail.at, mail.kind, mail.components, mail.subject)
        entry = Entry(str(uuid.uuid4()), queued)
        self.saved.outbox.append(Unsent(entry.rec_id, mail))
        return entry

    def take_in_results(self):
        """What the mail and records threads have finished since the last look."""
        settled, sent = self.recorder.take_settled(), dict(self.mailer.take_sent())
        if not settled and not sent:
            return
        self.saved.records = [e for e in self.saved.records if e.rec_id not in settled]
        gone = [u for u in self.saved.outbox if u.id in sent]
        self.saved.outbox = [u for u in self.saved.outbox if u.id not in sent]
        self._add([MailSent(sent[u.id], u.id, u.mail.kind, u.mail.components, u.mail.subject)
                   for u in gone])

    # ---- small pieces

    def _add(self, records: list):
        """Keep new records in state.json until they are settled, and hand them over."""
        entries = [r if isinstance(r, Entry) else Entry(_id_of(r), r) for r in records]
        self.saved.records += entries
        self._save()
        self.recorder.submit(entries)
        for e in entries:
            log(_words(e.record))

    def _save(self):
        try:
            self.store.save(self.saved)
            if self._save_problem:
                log("state: saved again")
            self._save_problem = None
        except OSError as e:  # carry on in memory (docs/DESIGN.md section 6)
            if self._save_problem is None:
                log(f"state: cannot save, carrying on in memory: {e}")
            self._save_problem = problem_of(e)

    def _problems(self, login_rejected: bool) -> frozenset[Problem]:
        found = {self._save_problem, self.recorder.problem,
                 Problem.LOGIN_REJECTED if login_rejected else None}
        return frozenset(found - {None})

    def _hands_offs(self):
        trouble: list[str] = []
        entries = handsoff.read(self.cfg.hands_off_dir, trouble.append)
        if trouble != self._hands_off_trouble:  # once, not on every pass
            for line in trouble or ["hands-off: every entry can be read again"]:
                log(line)
        self._hands_off_trouble = trouble
        return entries


def _id_of(record) -> str:
    """Random, except that a hands-off already has an id from the command that made it."""
    return record.entry.id if isinstance(record, HandsOffEntered) else str(uuid.uuid4())


def _words(r) -> str:
    match r:
        case RunStarted():
            return f"started, {'after a boot' if r.after_boot else 'the machine was already up'}"
        case RunStopped():
            return "stopped cleanly"
        case RunGap():
            how = "the machine restarted" if r.rebooted else "the machine stayed up"
            return (f"was not running from {r.since:%Y-%m-%d %H:%M:%S}: "
                    f"{'a clean stop' if r.clean_stop else 'no clean stop'}, {how}")
        case StatusChange():
            return f"{r.component}: {r.old} -> {r.new} ({r.fact})"
        case HandlingChange():
            return f"{r.component}: {r.old} -> {r.new} ({r.reason})"
        case RepairStarted():
            return f"{r.component}: repair attempt {r.number} starts"
        case RepairFinished():
            result = "no result" if r.exit_code is None else f"exit {r.exit_code}"
            return f"{r.component}: repair attempt {r.number} finished, {result}: {r.output}"
        case HandsOffEntered():
            e = r.entry
            return f"hands-off on {e.scope} until {e.end:%Y-%m-%d %H:%M} by {e.who}: {e.reason}"
        case MailQueued():
            return f"email waiting to go: {r.subject}"
        case MailSent():
            return f"email sent: {r.subject}"
    return f"email not sent, it is off: {r.subject}"


def main(args: list[str] | None = None,
         loop_class: Callable[[Settings, Secrets], Loop] = Loop) -> int:
    parser = argparse.ArgumentParser(prog="psma_resident.loop", description=__doc__)
    parser.add_argument("--settings", type=Path, default=DEFAULT_PATH)
    options = parser.parse_args(args)
    try:
        import psycopg2.extensions
        cfg, secrets = open_settings(options.settings), read_secrets(os.environ)
        try:
            psycopg2.extensions.parse_dsn(secrets.pg_dsn)
        except psycopg2.Error:
            raise SettingsError("PG_DSN is not a Postgres connection string") from None
    except (SettingsError, ImportError) as e:
        print(f"psma-resident cannot start: {e}", file=sys.stderr)
        return 2
    loop = loop_class(cfg, secrets)
    signal.signal(signal.SIGTERM, loop.stop)
    signal.signal(signal.SIGINT, loop.stop)
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
