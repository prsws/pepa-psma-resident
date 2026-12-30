"""The words of PSMA's emails. Facts only: what is silent, since when, and what was tried."""
from datetime import datetime, timedelta

from .config import Settings
from .model import COMPONENTS, ComponentState, Problem, State


# Why a component is not repaired, when that is not the repair limit (§10.43).
SWITCHED_OFF = "repairs are switched off for it"
HELPER_OUT_OF_REACH = "the repair helper could not be reached"


def clock(t: datetime, now: datetime) -> str:
    """10:42 today, 28 Dec 10:42 on any other day."""
    t = t.astimezone(now.tzinfo)
    return f"{t:%H:%M}" if t.date() == now.date() else day_clock(t, now)


def day_clock(t: datetime, now: datetime) -> str:
    t = t.astimezone(now.tzinfo)
    return f"{t.day} {t:%b} {t:%H:%M}"


def span(d: timedelta) -> str:
    minutes = int(d.total_seconds()) // 60
    return f"{minutes // 60} h" if minutes >= 60 and minutes % 60 == 0 else f"{minutes} min"


def _last_answers(state: State, name: str, now: datetime, cfg: Settings) -> str:
    c = state.components[name]
    parts = COMPONENTS[name].parts
    heard = {p: c.part_answered[p] for p in parts if p in c.part_answered}
    said = []
    for p in sorted(parts, key=lambda p: heard.get(p, state.started)):
        if p not in heard:
            said.append(f"{p} has not answered since PSMA started at "
                        f"{day_clock(state.started, now)}.")
        elif now - heard[p] < cfg.pass_every:
            said.append(f"{p} still answers.")
        elif not said:
            said.append(f"{p} last answered {day_clock(heard[p], now)}.")
        else:
            said.append(f"{p} answered until {clock(heard[p], now)}.")
    return " ".join(said)


def _repairs(c: ComponentState, now: datetime) -> str:
    one = len(c.attempts) == 1
    label = "Repair" if one else "Repairs"
    first, last = (a.started.astimezone(now.tzinfo) for a in (c.attempts[0], c.attempts[-1]))
    if first.date() == last.date() != now.date():  # name the day once, not with every time
        label += f" on {first.day} {first:%b}"
        now = first
    times = ", ".join(clock(a.started, now) for a in c.attempts)
    if c.attempts[-1].finished is None:
        return f"{label}: {times}, still running."
    if c.outage_repairs == len(c.attempts):
        return f"{label}: {times}. {'It did not bring' if one else 'None brought'} it back."
    return (f"{label}: {times}. It came back after at least one of them, "
            "and went silent again before its attempts were restored.")


def _lines(state: State, names: list[str], now: datetime, cfg: Settings) -> list[str]:
    out = []
    for n in names:
        out.append(_last_answers(state, n, now, cfg))
        if state.components[n].attempts:
            out.append(_repairs(state.components[n], now))
        if why := state.components[n].not_repaired:
            none = "no more were" if state.components[n].attempts else "none was"
            # Past tense: a reminder may go out after repairs were switched on again.
            why = why.replace(" are ", " were ")
            out.append(f"{why[0].upper()}{why[1:]}, so {none} tried.")
    return out


def _tried(c: ComponentState) -> str:
    n = len(c.attempts)
    if not n:
        return "not repaired"
    return f"{n} repair{'' if n == 1 else 's'} tried"


def repair_limit(state, name, now, cfg):
    c = state.components[name]
    return (f"[PSMA] {name} silent since {clock(c.silent_since, now)}, {_tried(c)}",
            "\n".join(_lines(state, [name], now, cfg)
                      + ["PSMA has stopped repairing it and keeps checking." if c.attempts
                         else "PSMA keeps checking it."]))


def several(state, names, now, cfg):
    return (f"[PSMA] {len(names)} components silent at once: {', '.join(names)}",
            "\n".join(_lines(state, names, now, cfg)
                      + ["PSMA does not repair several at once. It keeps checking them."]))


def silent_again(state, names, now, cfg):
    since = clock(min(state.components[n].silent_since for n in names), now)
    return (f"[PSMA] {', '.join(names)} silent again since {since}",
            "\n".join(_lines(state, names, now, cfg)
                      + ["PSMA is not repairing and keeps checking.",
                         "The next \"it's back\" email waits for "
                         f"{span(cfg.healthy_time)} of answers without a break."]))


def reminder(state, names, now, cfg):
    return (f"[PSMA] Still silent: {', '.join(names)}",
            "\n".join(_lines(state, names, now, cfg)
                      + ["PSMA is not repairing and keeps checking. "
                         f"Next reminder in {span(cfg.reminder_every)}."]))


def back(state, names, still_silent, now):
    lines = []
    for n in names:
        c = state.components[n]
        lines.append(f"{n} has answered since {day_clock(c.healthy_since, now)}. "
                     f"It had been silent since {day_clock(c.silent_since, now)}.")
    if still_silent:
        lines.append(f"Still silent: {', '.join(still_silent)}.")
    return f"[PSMA] {', '.join(names)} {'is' if len(names) == 1 else 'are'} back", "\n".join(lines)


def too_many_repairs(name, fixed, now):
    times = ", ".join(clock(t, now) for t in fixed)
    return (f"[PSMA] {name} repaired {len(fixed)} times in 24 h",
            f"{name} went silent and was brought back {len(fixed)} times in the last 24 h.\n"
            f"Back at: {times}.\nEach repair worked, so PSMA keeps repairing it.")


def cannot_save(problem: Problem, now):
    return (f"[PSMA] PSMA cannot save properly: {problem.value}",
            f"Seen at {day_clock(now, now)}: {problem.value}.\n"
            "PSMA keeps checking, but its records or state may not be saved.")
