"""PSMA's own heartbeat, to a push monitor outside the machine (docs/DESIGN.md section 9).

The loop calls `beat` at the end of a finished pass, and nothing else does: no timer and no
thread of its own. A stuck loop therefore stops sending. The address holds the push token, so it
is never logged.
"""
import http.client
import threading
import time
from collections.abc import Callable

from .config import Settings
from .probes import Line, http_get

DEADLINE = 5.0  # seconds; a heartbeat that takes longer has failed, and the loop goes on


class Heartbeat:
    def __init__(self, url: str, cfg: Settings, log: Callable[[str], None] = print,
                 deadline: float = DEADLINE):
        self.url, self.log, self.deadline = url, log, deadline
        # Passes come every 30 s and beats every 60 s: half a pass early is on time.
        self._every = (cfg.heartbeat_every - cfg.pass_every / 2).total_seconds()
        self._sent: float | None = None
        self._failing = False
        self._last: threading.Thread | None = None

    def beat(self):
        """Send one if it is due. A failed one is tried again after the next pass."""
        now = time.monotonic()
        if not self.url or (self._sent is not None and now - self._sent < self._every):
            return
        problem = self._send()
        if problem is None:
            self._sent = now
        if bool(problem) != self._failing:
            self.log(f"heartbeat: {problem}" if problem else "heartbeat: it goes out again")
        self._failing = bool(problem)

    def _send(self) -> str | None:
        """What went wrong, or None. Looking up a name has no time limit of its own, so the
        request runs beside the loop, and the loop waits for it until the deadline."""
        if self._last and self._last.is_alive():
            return "the one before is still on its way"
        result = [f"no reply within {self.deadline:g} s"]
        line = Line(self.deadline)

        def request():
            try:
                status, _ = http_get(self.url, line)
                result[0] = None if status == 200 else f"HTTP {status}"
            except TimeoutError:
                pass  # already worded
            except (OSError, http.client.HTTPException, ValueError) as e:
                result[0] = getattr(e, "strerror", None) or type(e).__name__

        self._last = threading.Thread(target=request, name="heartbeat", daemon=True)
        self._last.start()
        self._last.join(self.deadline)
        line.cut()
        return result[0]
