"""The data the rules work on. No I/O and no clock: every time is passed in.

All times are timezone-aware. The caller's `now` decides the time zone shown in emails.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


# ---------------------------------------------------------------- components

@dataclass(frozen=True)
class Component:
    """One of PSMA's own components.

    `parts` are the things asked, in the order they are restarted. A component answers only
    when all its parts answer, and a repair always covers all of them.
    """
    name: str
    parts: tuple[str, ...]


COMPONENTS: dict[str, Component] = {
    c.name: c for c in (
        Component("ha03", ("ha03", "ha03-matter")),
        Component("llmfm", ("llmfm",)),
        Component("postgres", ("postgres",)),
        Component("uptime-kuma", ("uptime-kuma",)),
        Component("nut", ("nut",)),
        Component("peanut", ("peanut",)),
        Component("ups-logger", ("ups-logger",)),
    )
}

ALL = "all"  # hands-off scope: all of PSMA


# ---------------------------------------------------------------- vocabulary

class Status(StrEnum):
    """A fact about the component."""
    WAITING = "Waiting"
    ANSWERING = "Answering"
    SILENT = "Silent"


class Handling(StrEnum):
    """What PSMA is doing about it."""
    NORMAL = "Normal"
    REPAIRING = "Repairing"
    ALERTED = "Alerted"
    HANDS_OFF = "Hands-off"


class MailKind(StrEnum):
    # The four reasons for an alert (§10.40)
    REPAIR_LIMIT = "reason 1: repair limit"
    SEVERAL = "reason 2: several at once"
    TOO_MANY_REPAIRS = "reason 3: too many repairs in a day"
    CANNOT_SAVE = "reason 4: PSMA cannot save"
    # Follow-ups to reasons 1 and 2
    REMINDER = "daily reminder"
    BACK = "it's back"
    SILENT_AGAIN = "silent again"


class Problem(StrEnum):
    """Why PSMA cannot save its own records or state properly."""
    DISK_FULL = "its disk is full"
    DISK_READ_ONLY = "its disk is read-only"
    LOGIN_REJECTED = "Postgres rejects its login"


# ---------------------------------------------------------------- hands-off

@dataclass(frozen=True)
class HandsOff:
    """One entry written by a person. Never edited: a newer entry for the same scope replaces it."""
    id: str
    scope: str  # a component name, or ALL
    reason: str
    who: str
    start: datetime
    end: datetime

    def __post_init__(self):
        if self.scope != ALL and self.scope not in COMPONENTS:
            raise ValueError(f"unknown component: {self.scope!r}")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("a hands-off needs a reason")
        if self.end is None:
            raise ValueError("a hands-off needs an end time")
        if self.end < self.start:
            raise ValueError("a hands-off cannot end in the past")

    @classmethod
    def begin(cls, *, id: str, scope: str, reason: str, who: str,
              now: datetime, end: datetime | None) -> "HandsOff":
        if end is not None and end <= now:
            raise ValueError("a hands-off cannot end in the past")
        return cls(id, scope, reason, who, now, end)

    @classmethod
    def end_now(cls, *, id: str, scope: str, reason: str, who: str, now: datetime) -> "HandsOff":
        """An entry that replaces the one in force and is already over."""
        return cls(id, scope, reason, who, now, now)

    def active(self, now: datetime) -> bool:
        return self.start <= now < self.end


# ---------------------------------------------------------------- what comes in

@dataclass(frozen=True)
class Answer:
    """What came back from asking one part.

    `at` is the time of the answer: when it arrived, or the time the component itself reports
    (llmfm, UPS logger). None means it did not answer, and `detail` says what happened.
    """
    at: datetime | None
    detail: str = ""
    starting_up: bool = False  # Postgres refused because it is replaying its log
    login_rejected: bool = False  # Postgres replied, and the reply was no


@dataclass(frozen=True)
class RepairDone:
    """A restart command has finished."""
    component: str
    at: datetime
    exit_code: int | None
    output: str = ""
    seconds: float | None = None  # how long it took, as the repair helper measured it
    ran: bool = True          # False: the helper was never reached, so nothing was restarted


@dataclass(frozen=True)
class Seen:
    """Everything one pass learned. A part missing from `answers` did not answer."""
    answers: dict[str, Answer] = field(default_factory=dict)
    hands_offs: tuple[HandsOff, ...] = ()
    repairs_done: tuple[RepairDone, ...] = ()
    problems: frozenset[Problem] = frozenset()


# ---------------------------------------------------------------- what PSMA remembers

@dataclass
class Attempt:
    started: datetime
    finished: datetime | None = None
    exit_code: int | None = None


@dataclass
class ComponentState:
    status: Status = Status.WAITING
    handling: Handling = Handling.NORMAL
    part_answered: dict[str, datetime] = field(default_factory=dict)  # last answer of each part
    answered: datetime | None = None         # last time all parts answered
    silent_since: datetime | None = None     # last answer before the present or latest outage
    healthy_since: datetime | None = None    # start of the present run of answers
    missed: bool = False                     # the latest question got no answer
    fact: str = ""                           # what the latest question showed

    attempts: list[Attempt] = field(default_factory=list)  # used up; emptied when restored
    outage_repairs: int = 0                  # attempts made in the present outage
    not_repaired: str = ""                   # why no repair starts, when that is not the limit
    waiting_for_others: datetime | None = None
    starting_up_since: datetime | None = None
    starting_up: bool = False

    fixed: list[datetime] = field(default_factory=list)    # outages PSMA fixed, last 24 h
    unstable_mail: datetime | None = None    # last reason 3 email
    alert_mail: datetime | None = None       # last alert or reminder that listed it
    back_mail: datetime | None = None        # last "it's back" that listed it
    quiet: bool = False                      # "silent again" was sent; the next "it's back" waits


@dataclass
class Alert:
    """An alert for reasons 1 or 2 that still has silent components."""
    components: list[str]
    last_mail: datetime


@dataclass
class State:
    started: datetime
    grace_until: datetime
    components: dict[str, ComponentState]
    hands_offs: dict[str, HandsOff] = field(default_factory=dict)  # newest entry per scope
    several_since: datetime | None = None    # several are silent and their email is being held
    alerts: list[Alert] = field(default_factory=list)
    problem_mail: dict[Problem, datetime] = field(default_factory=dict)


# ---------------------------------------------------------------- what goes out: records

@dataclass(frozen=True)
class RunStarted:
    at: datetime
    after_boot: bool


@dataclass(frozen=True)
class RunStopped:
    """A clean stop. A crash leaves none; the next start records the gap."""
    at: datetime


@dataclass(frozen=True)
class RunGap:
    """PSMA was not running, or not finishing its passes, since its last finished pass."""
    at: datetime
    since: datetime
    clean_stop: bool
    rebooted: bool


@dataclass(frozen=True)
class StatusChange:
    at: datetime
    component: str
    old: Status
    new: Status
    fact: str


@dataclass(frozen=True)
class HandlingChange:
    at: datetime
    component: str
    old: Handling
    new: Handling
    reason: str


@dataclass(frozen=True)
class RepairStarted:
    at: datetime
    component: str
    number: int


@dataclass(frozen=True)
class RepairFinished:
    at: datetime
    component: str
    number: int
    exit_code: int | None  # None: no result was seen
    output: str
    seconds: float | None = None


@dataclass(frozen=True)
class HandsOffEntered:
    at: datetime
    entry: HandsOff
    replaces: str | None


@dataclass(frozen=True)
class MailQueued:
    at: datetime
    kind: MailKind
    components: tuple[str, ...]
    subject: str


@dataclass(frozen=True)
class MailSent:
    at: datetime
    mail_id: str  # the record of its MailQueued
    kind: MailKind
    components: tuple[str, ...]
    subject: str


@dataclass(frozen=True)
class MailNotSent:
    """Email is off, so what would have gone out was only logged."""
    at: datetime
    kind: MailKind
    components: tuple[str, ...]
    subject: str


Record = (RunStarted | RunStopped | RunGap | StatusChange | HandlingChange | RepairStarted
          | RepairFinished | HandsOffEntered | MailQueued | MailSent | MailNotSent)


# ---------------------------------------------------------------- what goes out: things to do

@dataclass(frozen=True)
class Repair:
    """Restart this component. The name is all the repair helper is ever told."""
    component: str


@dataclass(frozen=True)
class Mail:
    at: datetime
    kind: MailKind
    components: tuple[str, ...]
    subject: str
    body: str


Action = Record | Repair | Mail
