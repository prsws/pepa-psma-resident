"""The real loop in a process of its own, which can kill itself at a chosen point.

SIGKILL, so nothing is cleaned up: to the files it looks the same as a crash or a power cut.
Started by tests/stand_ins.py; the settings come in as JSON because they are shorter than a second.
"""
import json
import os
import signal
from datetime import timedelta

from psma_resident import state as state_module
from psma_resident.config import Settings, read_secrets
from psma_resident.loop import Loop
from psma_resident.model import MailQueued, RepairStarted

POINT = os.environ["KILL_AT"]


def die():
    os.kill(os.getpid(), signal.SIGKILL)


def before(owner, name, when=lambda *args: True):
    """Die instead of making this call, the first time `when` is true."""
    real = getattr(owner, name)

    def wrapped(*args, **kw):
        if when(*args):
            die()
        return real(*args, **kw)
    setattr(owner, name, wrapped)


def wants_repair(loop):
    return any(isinstance(e.record, RepairStarted) for e in loop.saved.records)


def arrange(loop: Loop):
    repairs, mailer, recorder = loop.repairs, loop.mailer, loop.recorder

    def helper_has(finished):
        def look(*_):
            for path in repairs.marks.glob("*.json"):
                if bool(json.loads(path.read_text())["finished"]) == finished:
                    return True
            return False
        return look

    if POINT == "repair decided, not saved":
        before(loop.store, "save", lambda *_: wants_repair(loop))
    elif POINT == "repair saved, not asked for":
        before(repairs, "send")
    elif POINT == "repair running":
        before(loop.prober, "ask_all", helper_has(finished=False))
    elif POINT == "repair finished, result not saved":
        before(repairs, "take_done", helper_has(finished=True))
    elif POINT == "email saved, not sent":
        before(mailer, "send", lambda outbox: bool(outbox))
    elif POINT == "email taken by the server, not saved":
        before(mailer, "take_sent", lambda: bool(mailer._sent))
    elif POINT == "records saved, not handed over":
        before(recorder, "submit", lambda entries=(): any(
            isinstance(e.record, MailQueued) for e in entries))
    elif POINT == "records committed, not settled":
        before(recorder, "_settle", lambda batch: any(
            isinstance(e.record, MailQueued) for e in batch))
    elif POINT == "half of state.json written":
        def half(path, text):
            if wants_repair(loop):
                with open(path.with_name(f".{path.name}.new"), "w", encoding="utf-8") as f:
                    f.write(text[:len(text) // 2])
                    f.flush()
                    die()
            real(path, text)
        real, state_module.replace_file = state_module.replace_file, half
    elif POINT:
        raise SystemExit(f"no such point: {POINT}")


def main():
    given = json.loads(os.environ["SETTINGS"])
    kinds = Settings.__annotations__
    cfg = Settings(**{k: timedelta(seconds=v) if kinds[k] is timedelta else v
                      for k, v in given.items()})
    loop = Loop(cfg, read_secrets(os.environ))
    signal.signal(signal.SIGTERM, loop.stop)
    arrange(loop)
    loop.run()


if __name__ == "__main__":
    main()
