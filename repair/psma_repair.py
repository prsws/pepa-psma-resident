#!/usr/bin/env python3
"""PSMA's repair helper: restarts one of PSMA's own components, and nothing else.

systemd starts it as root, once per request, with the request on standard input
(systemd/psma-repair.socket). It stands alone: it imports nothing from the loop, and it must be
owned by root, because COMMANDS below is the whole list of what PSMA may do to this machine.

A request is one name from that list and nothing else. The reply is one JSON object:

    {"exit_code": 0, "seconds": 21.3, "output": "last lines"}    the commands ran
    {"refused": "why"}                                           nothing ran
"""
import fcntl
import json
import os
import select
import subprocess
import sys
import time
from datetime import datetime, timezone

DOCKER = "/usr/bin/docker"
SYSTEMCTL = "/usr/bin/systemctl"
MARKS = "/run/psma-repair"   # one small file per component: when its last command started, ended

LONGEST_REQUEST = 32         # bytes; every name is shorter
MOST_READ = 65536            # bytes; what is too long is read up to here, and dropped
REQUEST_WITHIN = 5.0         # seconds
ALL_WITHIN = 270.0           # seconds; the loop stops waiting after 5 minutes
LAST_LINES, LAST_CHARS = 10, 2000
# Nothing of root's own settings. Docker would complain about a home folder it cannot read.
ENVIRONMENT = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "DOCKER_CONFIG": MARKS}


def _unit(name):
    # A unit that failed too often stays down until its failed state is cleared.
    return ((SYSTEMCTL, "reset-failed", name), (SYSTEMCTL, "restart", name))


# ha03 always takes ha03-matter with it, ha03 first: they share a network.
# NUT is nut-server only, never nut.target or a driver: the CyberPower entry is left alone.
COMMANDS = {
    "ha03": ((DOCKER, "restart", "-t", "60", "ha03"),
             (DOCKER, "restart", "-t", "30", "ha03-matter")),
    "postgres": ((DOCKER, "restart", "-t", "60", "psma-pg"),),
    "uptime-kuma": ((DOCKER, "restart", "-t", "30", "uptime-kuma"),),
    "peanut": ((DOCKER, "restart", "-t", "30", "peanut"),),
    "nut": _unit("nut-server.service"),
    "llmfm": _unit("llmfm.service"),
    "ups-logger": _unit("psma-ups-logger.service"),
}


class Refused(Exception):
    pass


def read_request(fd):
    """Exactly one listed name, with or without a newline. Anything else is refused.

    The rest of a request that is too long is read too: Linux resets a socket that is closed with
    something unread in it, and the caller would get an error instead of the refusal.
    """
    ends, got, size = time.monotonic() + REQUEST_WITHIN, b"", 0
    while size < MOST_READ:
        if not select.select([fd], [], [], max(0.0, ends - time.monotonic()))[0]:
            raise Refused("the request did not end in time")
        more = os.read(fd, 4096)
        if not more:
            break
        size += len(more)
        got = (got + more)[:LONGEST_REQUEST + 1]  # one byte too many is enough to refuse it
    for name in COMMANDS:
        if got in (name.encode(), name.encode() + b"\n"):
            return name
    raise Refused("not a component on the list")


def run(name):
    """Run every command of this component. The exit code is the first one that is not 0."""
    begun, code, said = time.monotonic(), 0, []
    for command in COMMANDS[name]:
        left = ALL_WITHIN - (time.monotonic() - begun)
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=max(1.0, left),
                                  env=ENVIRONMENT, cwd="/")
            result, output = done.returncode, done.stdout
        except subprocess.TimeoutExpired as e:
            result, output = 124, (e.stdout or b"") + b"\nstopped: it took too long"
        except OSError as e:
            result, output = 127, str(e).encode()
        text = output.decode("utf-8", "replace").replace("\0", "")
        if "reset-failed" in command:
            continue  # it complains when there is nothing to clear
        said += text.strip().splitlines()
        code = code or result
    return {"exit_code": code, "seconds": round(time.monotonic() - begun, 1),
            "output": "\n".join(said[-LAST_LINES:])[-LAST_CHARS:]}


def mark(name, **facts):
    """So that a loop that crashed can tell whether its command ran. Readable by everyone."""
    path = os.path.join(MARKS, f"{name}.json")
    try:
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(facts, f)
        os.replace(path + ".new", path)
    except OSError as e:
        print(f"cannot leave a mark: {e}", file=sys.stderr)  # the restart matters more


def now():
    return datetime.now(timezone.utc).isoformat()


def answer(fd):
    name = read_request(fd)
    os.makedirs(MARKS, exist_ok=True)
    with open(os.path.join(MARKS, f"{name}.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused(f"a restart of {name} is already running") from None
        started = now()
        mark(name, started=started, finished=None)
        result = run(name)
        mark(name, started=started, finished=now(), **result)
    return result


def main():
    try:
        reply = answer(sys.stdin.fileno())
    except Refused as e:
        reply = {"refused": str(e)}
    print(f"{reply}", file=sys.stderr)
    try:
        os.write(sys.stdout.fileno(), json.dumps(reply).encode() + b"\n")
    except OSError:
        pass  # the loop is gone; the mark has the result
    return 0


if __name__ == "__main__":
    sys.exit(main())
