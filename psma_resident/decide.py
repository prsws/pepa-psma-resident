"""Every rule of the resident half, as one pure function.

    decide(state, seen, now, settings) -> (new state, actions)

No I/O, no real clock, nothing random, and the state passed in is never changed. Section
numbers refer to the design description (final draft) unless they start with "§10." (the
exploration page) or "D" (docs/DESIGN.md).

Actions come out in the order to carry them out: records first, then the repair, then emails.
"""
import copy
from collections.abc import Mapping
from datetime import datetime, timedelta

from . import wording
from .config import Settings
from .model import (ALL, COMPONENTS, Action, Alert, Answer, Attempt, ComponentState, Handling,
                    HandlingChange, HandsOffEntered, Mail, MailKind, MailQueued, Problem, Repair,
                    RepairDone, RepairFinished, RepairStarted, RunStarted, Seen, State, Status,
                    StatusChange)

DAY = timedelta(hours=24)  # reasons 3 and 4 are written as "in a day" and "every 24 hours"


def start(saved: State | None, now: datetime, after_boot: bool,
          cfg: Settings, commands: Mapping[str, RepairDone | None] | None = None,
          ) -> tuple[State, list[Action]]:
    """PSMA has just started. What it was doing comes back; every status is Waiting (D4).

    `commands` is what the repair helper knows about restarts that had no result when PSMA
    stopped: how one ended, or None if it never ran. One it cannot tell about is left out.
    """
    commands = commands or {}
    state = copy.deepcopy(saved) or State(now, now, {n: ComponentState() for n in COMPONENTS})
    state.started = now
    state.grace_until = now + (cfg.grace_after_boot if after_boot else cfg.grace_after_restart)
    actions: list[Action] = [RunStarted(now, after_boot)]
    for name, c in state.components.items():
        if c.status is not Status.WAITING:
            actions.append(StatusChange(now, name, c.status, Status.WAITING, "PSMA started"))
        c.status = Status.WAITING
        c.healthy_since = c.waiting_for_others = None
        if c.attempts and c.attempts[-1].finished is None:
            number = len(c.attempts)
            if name in commands and commands[name] is None:
                # PSMA stopped before asking for it. The attempt is given back, and the rules
                # decide again: a hands-off or a recovery since then must be able to stop it.
                c.attempts.pop()
                c.outage_repairs = max(0, c.outage_repairs - 1)
                actions.append(RepairFinished(now, name, number, None,
                                              "never ran: PSMA stopped first"))
                continue
            # Otherwise it counts. With no known end, settling starts now.
            done = commands.get(name) or RepairDone(name, now, None, "PSMA restarted")
            c.attempts[-1].finished, c.attempts[-1].exit_code = done.at, done.exit_code
            actions.append(RepairFinished(now, name, number, done.exit_code, done.output,
                                          done.seconds))
    return state, actions


def decide(state: State, seen: Seen, now: datetime,
           cfg: Settings) -> tuple[State, list[Action]]:
    p = _Pass(copy.deepcopy(state), seen, now, cfg)
    p.take_in_hands_offs()
    p.take_in_repair_results()
    p.set_status()
    p.apply_hands_offs()
    p.handle_recoveries()
    p.handle_silence()
    p.report_cannot_save()
    p.remind()
    return p.state, p.finish()


class _Pass:
    def __init__(self, state: State, seen: Seen, now: datetime, cfg: Settings):
        self.state, self.seen, self.now, self.cfg = state, seen, now, cfg
        self.records: list[Action] = []
        self.started: list[Action] = []
        self.repairs: list[Action] = []
        self.mails: list[Mail] = []
        self.before = {n: c.handling for n, c in state.components.items()}
        self.why: dict[str, str] = {}

    # ------------------------------------------------------------ taking in

    def take_in_hands_offs(self):
        """The newest entry per scope is the one in force; older ones are already recorded."""
        for entry in sorted(self.seen.hands_offs, key=lambda e: e.start):
            old = self.state.hands_offs.get(entry.scope)
            if old and (entry.id == old.id or entry.start < old.start):
                continue
            self.state.hands_offs[entry.scope] = entry
            self.records.append(HandsOffEntered(self.now, entry, old.id if old else None))

    def take_in_repair_results(self):
        done = {d.component: d for d in self.seen.repairs_done}
        for name, c in self.state.components.items():
            last = c.attempts[-1] if c.attempts else None
            if last is None or last.finished:
                continue
            if name in done and not done[name].ran:
                self._give_back(name, c, done[name].output)
                continue
            if name in done:
                last.finished, last.exit_code, output, seconds = (
                    done[name].at, done[name].exit_code, done[name].output, done[name].seconds)
            elif self.now - last.started >= self.cfg.command_deadline:
                last.finished, output, seconds = self.now, "no result", None
            else:
                continue
            self.records.append(RepairFinished(self.now, name, len(c.attempts), last.exit_code,
                                               output, seconds))

    def _give_back(self, name: str, c: ComponentState, output: str):
        """The helper was never reached. An attempt that could not happen is not counted (§10.43)."""
        self.records.append(RepairFinished(self.now, name, len(c.attempts), None, output))
        c.attempts.pop()
        c.outage_repairs = max(0, c.outage_repairs - 1)
        if c.handling is Handling.REPAIRING:
            c.not_repaired = wording.HELPER_OUT_OF_REACH

    # ------------------------------------------------------------ status: facts only (§4)

    def set_status(self):
        now, cfg = self.now, self.cfg
        for name, c in self.state.components.items():
            answered = self._listen(name, c)
            if c.status is Status.WAITING:
                if answered:
                    self._status(name, Status.ANSWERING)
                elif now >= self.state.grace_until:
                    self._status(name, Status.SILENT)
            elif c.status is Status.ANSWERING:
                if now - c.answered >= cfg.silent_after:
                    self._status(name, Status.SILENT)
            elif answered:
                self._status(name, Status.ANSWERING)

    def _listen(self, name: str, c: ComponentState) -> bool:
        """Take in this pass's answers. True if the component as a whole answered."""
        now, parts = self.now, COMPONENTS[name].parts
        times, trouble, starting_up = [], [], False
        for part in parts:
            answer = self.seen.answers.get(part, Answer(None, "no answer"))
            starting_up |= answer.starting_up
            if answer.at is None:
                trouble.append(f"{part}: {answer.detail}")
                continue
            at = min(answer.at, now)  # a clock that runs ahead must not hide a silence
            times.append(at)
            c.part_answered[part] = max(at, c.part_answered.get(part, at))
            if now - at >= self.cfg.pass_every:
                trouble.append(f"{part}: the time it reports is {wording.day_clock(at, now)}")

        # One question to all parts: they must all answer the same one.
        whole = min(times) if len(times) == len(parts) else None
        if whole and (c.answered is None or whole > c.answered):
            c.answered = whole
        c.missed = bool(trouble)
        c.fact = "; ".join(trouble) or "answered"
        c.starting_up = starting_up
        if starting_up:
            c.starting_up_since = c.starting_up_since or now
        elif whole:
            c.starting_up_since = None  # once per outage, so repeated restarts cannot extend it
        return whole is not None and now - whole < self.cfg.silent_after

    def _status(self, name: str, new: Status):
        c = self.state.components[name]
        fact = c.fact
        if new is Status.SILENT:
            c.silent_since = c.answered or self.state.started
            c.healthy_since = None
            fact = (f"last answered {wording.day_clock(c.answered, self.now)}; {fact}"
                    if c.answered else f"no answer since PSMA started; {fact}")
        else:
            c.healthy_since = self.now
        self.records.append(StatusChange(self.now, name, c.status, new, fact))
        c.status = new

    # ------------------------------------------------------------ hands-off (§7, §10.35)

    def _covered_by(self, scope: str):
        entry = self.state.hands_offs.get(scope)
        return entry if entry and entry.active(self.now) else None

    def apply_hands_offs(self):
        for name, c in self.state.components.items():
            entry = self._covered_by(name) or self._covered_by(ALL)
            if entry and c.handling is not Handling.HANDS_OFF:
                self._handling(name, Handling.HANDS_OFF, f"hands-off by {entry.who}: "
                                                         f"{entry.reason}")
                self._forget_outage(c)
                c.quiet, c.back_mail = False, None  # the normal rules start afresh afterwards
            elif not entry and c.handling is Handling.HANDS_OFF:
                self._handling(name, Handling.NORMAL, "the hands-off ended")
                self._restore_attempts(c)
                c.starting_up_since = self.now if c.starting_up else None

    # ------------------------------------------------------------ answering again

    def handle_recoveries(self):
        back = []
        for name, c in self.state.components.items():
            if c.status is not Status.ANSWERING:
                continue
            healthy = c.answered - c.healthy_since >= self.cfg.healthy_time
            if c.handling is Handling.REPAIRING:
                self._handling(name, Handling.NORMAL, "it answers")
                if c.outage_repairs:
                    self._count_fixed(name, c)
            elif c.handling is Handling.ALERTED:
                self._handling(name, Handling.NORMAL, "it answers")
                if not c.quiet:
                    back.append(name)
            if c.quiet and healthy and c.handling is Handling.NORMAL:
                c.quiet = False
                back.append(name)
            self._forget_outage(c)
            if healthy:
                self._restore_attempts(c)
        if back:
            for name in back:
                self.state.components[name].back_mail = self.now
            self._mail(MailKind.BACK, back,
                       wording.back(self.state, back, self._silent_and_alerted(), self.now))

    def _count_fixed(self, name: str, c: ComponentState):
        """Reason 3: outages PSMA fixed, each counted once (§10.37, D4)."""
        c.fixed = [t for t in c.fixed if self.now - t < DAY] + [self.now]
        if len(c.fixed) >= self.cfg.repairs_in_a_day and self._a_day_since(c.unstable_mail):
            c.unstable_mail = self.now
            self._mail(MailKind.TOO_MANY_REPAIRS, [name],
                       wording.too_many_repairs(name, c.fixed, self.now))

    # ------------------------------------------------------------ silent: repair or alert (§5, §6)

    def handle_silence(self):
        silent = []
        for name, c in self.state.components.items():
            if c.status is Status.SILENT:
                if c.handling is Handling.NORMAL:
                    self._handling(name, Handling.REPAIRING, "it is silent")
                if c.handling is Handling.REPAIRING:
                    silent.append(name)
        # Alerted, Hands-off and Waiting components are not in `silent`: they do not count.
        if len(silent) > 1:
            self._several(silent)
            return
        self.state.several_since = None
        if silent:
            self._repair(silent[0])

    def _several(self, silent: list[str]):
        """One email and no repairs. It is held a little, so that late ones join it (D4)."""
        self.state.several_since = self.state.several_since or self.now
        if (self._another_may_be_failing()
                and self.now - self.state.several_since < self.cfg.wait_for_others):
            return
        self.state.several_since = None
        self._alert(MailKind.SEVERAL, silent, "several components are silent at once")

    def _repair(self, name: str):
        c, cfg, now = self.state.components[name], self.cfg, self.now
        used = len(c.attempts)
        if used:
            last = c.attempts[-1]
            if last.finished is None:
                return
            settled = last.finished + cfg.settle_for(name)
            if used >= cfg.attempts:
                if now >= settled:
                    self._alert(MailKind.REPAIR_LIMIT, [name], "the repair limit is reached")
                return
            if now < settled + cfg.wait_after(used):
                return
        if c.starting_up and now - c.starting_up_since < cfg.postgres_startup:
            return
        if c.outage_repairs == 0 and self._another_may_be_failing():
            c.waiting_for_others = c.waiting_for_others or now
            if now - c.waiting_for_others < cfg.wait_for_others:
                return
        if name in cfg.switched_off:
            c.not_repaired = wording.SWITCHED_OFF
        if c.not_repaired:  # a repair would start now, and cannot (§10.43)
            self._alert(MailKind.REPAIR_LIMIT, [name], c.not_repaired)
            return
        c.attempts.append(Attempt(now))
        c.outage_repairs += 1
        self.started.append(RepairStarted(now, name, used + 1))
        self.repairs.append(Repair(name))

    def _another_may_be_failing(self) -> bool:
        """A component that would count, and is not silent yet, missed its latest question."""
        return any(c.missed and c.status is not Status.SILENT
                   and c.handling in (Handling.NORMAL, Handling.REPAIRING)
                   for c in self.state.components.values())

    def _alert(self, kind: MailKind, names: list[str], why: str):
        """Reasons 1 and 2, and the quieter rules for a component that keeps going silent."""
        state, now, cfg = self.state, self.now, self.cfg
        fresh, again = [], []
        for name in names:
            c = state.components[name]
            self._handling(name, Handling.ALERTED, why)
            if c.quiet:
                continue
            if c.back_mail and now - c.back_mail <= cfg.silent_again_within:
                again.append(name)
                c.quiet = True
            else:
                fresh.append(name)
        if fresh:
            words = (wording.several(state, names, now, cfg) if kind is MailKind.SEVERAL
                     else wording.repair_limit(state, names[0], now, cfg))
            self._mail(kind, names, words)
        elif again:
            self._mail(MailKind.SILENT_AGAIN, names, wording.silent_again(state, names, now, cfg))
        if fresh or again:
            for name in names:
                state.components[name].alert_mail = now
        # With no email, the daily reminder still counts from the last one sent.
        state.alerts.append(Alert(list(names),
                                  max(state.components[n].alert_mail for n in names)))

    # ------------------------------------------------------------ the other emails (§6)

    def report_cannot_save(self):
        """Reason 4 (§10.40)."""
        for problem in Problem:
            if problem not in self.seen.problems or self._covered_by(ALL):
                continue
            if problem is Problem.LOGIN_REJECTED and self._covered_by("postgres"):
                continue
            if self._a_day_since(self.state.problem_mail.get(problem)):
                self.state.problem_mail[problem] = self.now
                self._mail(MailKind.CANNOT_SAVE, [], wording.cannot_save(problem, self.now))

    def remind(self):
        """One reminder a day per alert, listing what is still silent (§6, D4)."""
        comps = self.state.components
        for alert in self.state.alerts:
            alert.components = [n for n in alert.components
                                if comps[n].handling is Handling.ALERTED]
            silent = [n for n in alert.components if comps[n].status is Status.SILENT]
            if silent and self.now - alert.last_mail >= self.cfg.reminder_every:
                alert.last_mail = self.now
                for n in silent:
                    comps[n].alert_mail = self.now
                self._mail(MailKind.REMINDER, silent,
                           wording.reminder(self.state, silent, self.now, self.cfg))
        self.state.alerts = [a for a in self.state.alerts if a.components]

    # ------------------------------------------------------------ small pieces

    def _handling(self, name: str, new: Handling, why: str):
        self.state.components[name].handling = new
        self.why[name] = why

    def _silent_and_alerted(self) -> list[str]:
        return [n for n, c in self.state.components.items()
                if c.status is Status.SILENT and c.handling is Handling.ALERTED]

    def _a_day_since(self, last: datetime | None) -> bool:
        return last is None or self.now - last >= DAY

    @staticmethod
    def _forget_outage(c: ComponentState):
        c.outage_repairs = 0
        c.waiting_for_others = None
        c.not_repaired = ""

    @staticmethod
    def _restore_attempts(c: ComponentState):
        # A command still running stays on the list, so that no second one starts beside it.
        c.attempts = [a for a in c.attempts if a.finished is None]

    def _mail(self, kind: MailKind, names: list[str], words: tuple[str, str]):
        self.mails.append(Mail(self.now, kind, tuple(names), *words))

    def finish(self) -> list[Action]:
        """One handling record per component that ends the pass in a different handling."""
        for name, c in self.state.components.items():
            if c.handling is not self.before[name]:
                self.records.append(HandlingChange(self.now, name, self.before[name], c.handling,
                                                   self.why[name]))
        queued = [MailQueued(m.at, m.kind, m.components, m.subject) for m in self.mails]
        return self.records + self.started + queued + self.repairs + self.mails
