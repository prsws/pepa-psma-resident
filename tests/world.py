"""A make-believe mm2010 with a fake clock, shared by the rule tests and the simulator.

It answers PSMA's questions, carries out its repairs, and keeps everything `decide` asked for
in `log` as (time, action). Nothing here waits, connects or reads the real clock.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from psma_resident.config import Settings
from psma_resident.decide import decide, start
from psma_resident.model import (ALL, COMPONENTS, Answer, HandsOff, Problem, Repair, RepairDone,
                                 Seen)

HOME = timezone(timedelta(hours=-4), "AST")
PARTS = [p for c in COMPONENTS.values() for p in c.parts]


def secs(n):
    return timedelta(seconds=n)


def mins(n):
    return timedelta(minutes=n)


class World:
    """An event at 10:42 is first noticed by the pass after 10:42, as on a real machine."""

    def __init__(self, begin: datetime, *, after_boot=False, settings=None, settled=False):
        self.settings = settings or Settings()
        self.log = []
        self.down: dict[str, str] = {}               # part -> what the probe sees
        self.reports: dict[str, datetime] = {}       # part -> frozen reported time
        self.problems: set[Problem] = set()
        self.works: dict[str, timedelta | None] = {} # restart: time to answer; None: no help
        self.command_takes = secs(20)
        self.helper_up = True
        self._not_run: list[tuple[datetime, str]] = []
        self._hands_offs: list[HandsOff] = []
        self._busy: list[tuple[datetime, str]] = []  # restart commands running
        self._up_at: dict[str, datetime] = {}        # component -> when it will answer
        self._ids = 0
        self.now = begin
        self.next_pass = begin
        self.state = None
        self.start_psma(after_boot)
        if settled:  # every component has answered, and long enough to be healthy
            self.run(mins(11))

    # ---- what happens to the machine

    def stop(self, *parts, detail="no answer within 8 s"):
        for p in parts:
            self.down[p] = detail

    def revive(self, *parts):
        for p in parts:
            self.down.pop(p, None)
            self.reports.pop(p, None)

    def freeze_report(self, part):
        """It still replies, but the time it reports no longer moves."""
        self.reports[part] = self.now

    def start_psma(self, after_boot=False):
        self._busy, self._not_run = [], []  # their results have nobody to go to
        self.state, actions = start(self.state, self.now, after_boot, self.settings)
        self.log += [(self.now, a) for a in actions]
        self.next_pass = self.now

    def hands_off(self, scope, *, lasts=None, reason="planned work", until=None):
        self._ids += 1
        entry = HandsOff.begin(id=f"h{self._ids}", scope=scope, reason=reason, who="jose",
                               now=self.now, end=until or self.now + lasts)
        self._hands_offs.append(entry)
        return entry

    def end_hands_off(self, scope, reason="finished early"):
        self._ids += 1
        self._hands_offs.append(HandsOff.end_now(id=f"h{self._ids}", scope=scope, reason=reason,
                                                 who="jose", now=self.now))

    def switch_repairs(self, off: tuple[str, ...]):
        """A person changed the settings and restarted PSMA, as it reads them only at the start."""
        self.settings = replace(self.settings, switched_off=off)
        self.start_psma()

    # ---- time

    def run(self, span: timedelta):
        self.run_until(self.now + span)

    def run_until(self, end: datetime):
        while self.next_pass <= end:
            self.now = self.next_pass
            self._pass()
            self.next_pass += self.settings.pass_every
        self.now = end

    def _pass(self):
        now = self.now
        for name, at in list(self._up_at.items()):
            if at <= now:
                self.revive(*COMPONENTS[name].parts)
                del self._up_at[name]
        done = tuple(RepairDone(name, at, 0) for at, name in self._busy if at <= now)
        done += tuple(RepairDone(name, at, None, "could not reach the repair helper", ran=False)
                      for at, name in self._not_run)
        self._not_run = []
        self._busy = [(at, name) for at, name in self._busy if at > now]

        seen = Seen(answers={p: self._ask(p) for p in PARTS},
                    # Every entry ever written is offered again each pass, as files in a folder are.
                    hands_offs=tuple(self._hands_offs),
                    repairs_done=done, problems=frozenset(self.problems))
        self.state, actions = decide(self.state, seen, now, self.settings)
        for a in actions:
            self.log.append((now, a))
            if isinstance(a, Repair):
                self._restart(a.component)

    def _ask(self, part):
        if part in self.down:
            detail = self.down[part]
            return Answer(None, detail, starting_up=detail == "starting up")
        return Answer(self.reports.get(part, self.now))

    def _restart(self, name):
        if not self.helper_up:
            self._not_run.append((self.now, name))
            return
        finished = self.now + self.command_takes
        self._busy.append((finished, name))
        comes_up = self.works.get(name)
        if comes_up is not None:
            self._up_at[name] = finished + comes_up

    # ---- reading the log

    def seen(self, kind, component=None):
        return [(at, a) for at, a in self.log if isinstance(a, kind)
                and component in (None, getattr(a, "component", None))]

    def status(self, name):
        return self.state.components[name].status

    def handling(self, name):
        return self.state.components[name].handling


__all__ = ["ALL", "HOME", "PARTS", "World", "mins", "secs"]
