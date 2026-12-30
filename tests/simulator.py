"""Plays a script against the rules and prints what PSMA would do. Run from the repo root:

    python3 -m tests.simulator tests/scenarios/01-one-repair-works.txt
    python3 -m tests.simulator --all          every scenario, emails in full
    python3 -m tests.simulator --all --short  subjects only
    python3 -m tests.simulator --write        rewrite tests/scenarios/TIMELINES.md

A script is plain text, one line per event, in time order. See tests/scenarios/README.md.
"""
import pathlib
import re
import sys
import textwrap
from datetime import datetime

from psma_resident.config import parse_duration
from psma_resident.model import (ALL, COMPONENTS, HandlingChange, HandsOffEntered, Mail, Problem,
                                 RepairFinished, RepairStarted, RunStarted, StatusChange)
from tests.world import HOME, PARTS, World

SCENARIOS = pathlib.Path(__file__).resolve().parent / "scenarios"
TIMELINES = SCENARIOS / "TIMELINES.md"
YEAR = 2026
WHEN = re.compile(r"(?:(\d{1,2} [A-Z][a-z]{2}) )?(\d{1,2}:\d{2}(?::\d{2})?) (.+)")
PROBLEMS = {"disk is full": Problem.DISK_FULL, "disk is read-only": Problem.DISK_READ_ONLY,
            "postgres rejects the login": Problem.LOGIN_REJECTED}


class ScriptError(ValueError):
    pass


class Script:
    def __init__(self, text: str):
        self.day, self.world, self.told = "28 Dec", None, []
        lines = [ln.strip() for ln in text.splitlines()]
        self.title = next(ln[1:].strip() for ln in lines if ln.startswith("#"))
        for n, line in enumerate(lines, 1):
            if line and not line.startswith("#"):
                try:
                    self.play(line)
                except (ScriptError, ValueError) as e:
                    raise ScriptError(f"line {n}, {line!r}: {e}") from e

    def play(self, line: str):
        found = WHEN.fullmatch(line)
        if not found:
            raise ScriptError("a line starts with a time, like 10:42 or 29 Dec 10:42")
        day, clock, event = found.groups()
        self.day = day or self.day
        fmt = "%d %b %Y %H:%M:%S" if clock.count(":") == 2 else "%d %b %Y %H:%M"
        at = datetime.strptime(f"{self.day} {YEAR} {clock}", fmt).replace(tzinfo=HOME)
        if self.world is None:
            boot = {"mm2010 boots": True, "PSMA starts": False}.get(event)
            if boot is None:
                raise ScriptError("a script begins with 'mm2010 boots' or 'PSMA starts'")
            self.world = World(at, after_boot=boot)
            return
        if at < self.world.now:
            raise ScriptError("earlier than the line before it")
        if at > self.world.now:  # events at the first instant come before the first question
            self.world.run_until(at)
        if event != "end":
            self.told.append((len(self.world.log), at, event))
            self.happen(event)

    def happen(self, event: str):
        w = self.world
        if m := re.fullmatch(r"(.+) (?:stops|stop) answering(?: \((.+)\))?", event):
            w.stop(*self.parts(m[1]), **({"detail": m[2]} if m[2] else {}))
        elif m := re.fullmatch(r"(.+) (?:answers|answer) again", event):
            w.revive(*self.parts(m[1]))
        elif m := re.fullmatch(r"(\S+) keeps replying but its time stops", event):
            w.freeze_report(m[1])
        elif m := re.fullmatch(r"from now on a restart of (\S+) works in (.+)", event):
            w.works[self.component(m[1])] = parse_duration(m[2])
        elif m := re.fullmatch(r"from now on a restart of (\S+) does not help", event):
            w.works[self.component(m[1])] = None
        elif m := re.fullmatch(r"restart commands take (.+)", event):
            w.command_takes = parse_duration(m[1])
        elif m := re.fullmatch(r"hands-off on (\S+) for (.+?): (.+)", event):
            w.hands_off(m[1], lasts=parse_duration(m[2]), reason=m[3])
        elif m := re.fullmatch(r"hands-off on (\S+) ended early: (.+)", event):
            w.end_hands_off(m[1], m[2])
        elif m := re.fullmatch(r"repairs are switched off for (.+), and PSMA restarts", event):
            w.switch_repairs(tuple(COMPONENTS) if m[1] == "everything" else
                             tuple(self.component(n) for n in m[1].split(" and ")))
        elif event == "repairs are switched on for everything, and PSMA restarts":
            w.switch_repairs(())
        elif event in ("the repair helper is stopped", "the repair helper is started"):
            w.helper_up = event.endswith("started")
        elif event in PROBLEMS:
            w.problems.add(PROBLEMS[event])
        elif event in ("disk is fine", "postgres accepts the login"):
            w.problems -= ({Problem.LOGIN_REJECTED} if "login" in event
                           else {Problem.DISK_FULL, Problem.DISK_READ_ONLY})
        elif event == "PSMA restarts":
            w.start_psma()
        elif event == "mm2010 boots":
            w.start_psma(after_boot=True)
        else:
            raise ScriptError("not an event I know")

    @staticmethod
    def component(name):
        if name not in COMPONENTS:
            raise ScriptError(f"unknown component: {name}")
        return name

    @staticmethod
    def parts(names):
        """'nut, peanut' -> parts. 'ha03' alone means only ha03; 'everything' means all."""
        if names == "everything":
            return PARTS
        out = [n.strip() for n in names.replace(" and ", ", ").split(",")]
        if unknown := set(out) - set(PARTS):
            raise ScriptError(f"unknown part: {', '.join(sorted(unknown))}")
        return out


def timeline(text: str, short=False) -> str:
    script = Script(text)
    # An event goes just before whatever PSMA logged next, so the order is the true one.
    rows, told = [], list(script.told)
    for at, action in _together(script.world.log):
        while told and told[0][0] <= action[0]:
            _, when, event = told.pop(0)
            rows.append((when, "event", event))
        if row := _row(action[1], action[2], short):
            rows.append((at, *row))
    rows += [(when, "event", event) for _, when, event in told]

    out, day = [script.title, ""], None
    for at, what, words in rows:
        if at.date() != day:
            day = at.date()
            out.append(f"-- {at.day} {at:%b} --")
        head, *rest = words.splitlines()
        mark = ">" if what == "event" else " "
        out.append(f"{mark} {at:%H:%M:%S}  {what:<8} {head}")
        out += [textwrap.indent(line, " " * 24) for line in rest]
    out.append(f"  {script.world.now:%H:%M:%S}  end      " + _ending(script.world))
    return "\n".join(out)


def _together(log):
    """The same change to several components at one instant reads as one line."""
    grouped = []
    for i, (at, a) in enumerate(log):
        same = None
        if isinstance(a, StatusChange):
            same = (at, a.old, a.new, a.fact)
        elif isinstance(a, HandlingChange):
            same = (at, a.old, a.new, a.reason)
        if same and grouped and grouped[-1][2] == same:
            grouped[-1][1][2].append(a.component)
        else:
            grouped.append((at, (i, a, [getattr(a, "component", "")]), same))
    return [(at, action) for at, action, _ in grouped]


def _row(a, names, short):
    who = "all seven" if len(names) == len(COMPONENTS) else ", ".join(names)
    if isinstance(a, RunStarted):
        return "psma", f"starts, {'after a boot' if a.after_boot else 'mm2010 was already up'}"
    if isinstance(a, StatusChange):
        return "status", f"{who}: {a.old} -> {a.new} ({a.fact})"
    if isinstance(a, HandlingChange):
        return "handling", f"{who}: {a.old} -> {a.new} ({a.reason})"
    if isinstance(a, RepairStarted):
        return "repair", f"{a.component}: attempt {a.number} starts"
    if isinstance(a, RepairFinished):
        result = a.output if a.exit_code is None else f"exit {a.exit_code}"
        return "repair", f"{a.component}: attempt {a.number} finished, {result}"
    if isinstance(a, HandsOffEntered):
        e = a.entry
        scope = "all of PSMA" if e.scope == ALL else e.scope
        return "record", f"hands-off on {scope} until {e.end.day} {e.end:%b %H:%M}: {e.reason}"
    if isinstance(a, Mail):
        body = "" if short else "\n" + "\n".join(f"| {ln}" for ln in a.body.splitlines())
        return "EMAIL", f"{a.subject}  <{a.kind}>{body}"
    return None  # the queued-mail record and the repair itself say nothing more


def _ending(world):
    odd = [f"{n} {c.status}/{c.handling}" for n, c in world.state.components.items()
           if (c.status, c.handling) != ("Answering", "Normal")]
    counts = [(len(world.seen(kind)), word) for kind, word in ((Mail, "email"),
                                                               (RepairStarted, "repair"))]
    return (", ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in counts) + "; "
            + ("; ".join(odd) if odd else "everything Answering/Normal"))


def all_timelines() -> str:
    out = ["# Simulator timelines", "",
           "Written by `python3 -m tests.simulator --write`. Do not edit: a test compares this file",
           "with what the rules do now. Lines with `>` are what the script made happen; the rest is",
           "PSMA. PSMA looks every 30 s, so it notices an event on the next pass.", ""]
    for path in sorted(SCENARIOS.glob("[0-9]*.txt")):
        title, _, body = timeline(path.read_text()).partition("\n\n")
        out += [f"## {path.stem[:2]}. {title}", "", f"Script: [{path.name}]({path.name})", "",
                "```txt", body, "```", ""]
    return "\n".join(out)


def main(args):
    short = "--short" in args
    if "--write" in args:
        TIMELINES.write_text(all_timelines())
        return
    paths = (sorted(SCENARIOS.glob("[0-9]*.txt")) if "--all" in args
             else [pathlib.Path(a) for a in args if not a.startswith("--")])
    if not paths:
        sys.exit(__doc__)
    try:
        print("\n\n\n".join(timeline(p.read_text(), short) for p in paths))
    except ScriptError as e:
        sys.exit(f"The script has a mistake: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
