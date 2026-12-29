"""Email: SMTP submission with TLS, from the outbox, in order (docs/DESIGN.md section 7).

The loop hands over what waits in state.json and goes on. One sending runs at a time, on its own
thread. An email leaves the outbox only after the server has taken it, so a crash cannot lose one.
"""
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Callable
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime

from .config import Secrets, Settings
from .records import first_line
from .state import Unsent

TIMEOUT = 20.0             # seconds, for each step of the conversation with the mail server
FIRST_WAIT, LONGEST_WAIT = 60.0, 300.0  # seconds before trying again; it doubles in between


def message(unsent: Unsent, cfg: Settings) -> EmailMessage:
    mail = unsent.mail
    m = EmailMessage()
    m["Subject"] = re.sub(r"\s+", " ", mail.subject)
    m["From"], m["To"] = cfg.mail_from, cfg.mail_to
    m["Date"] = format_datetime(mail.at)  # when it was written, however late it leaves
    # Always the same for the same email, so a mail program can tell a repeat from a new one.
    m["Message-ID"] = f"<{unsent.id}@{cfg.mail_from.rpartition('@')[2]}>"
    m["Auto-Submitted"] = "auto-generated"
    m.set_content(mail.body)
    return m


class Mailer:
    def __init__(self, cfg: Settings, secrets: Secrets, wake: Callable[[], None] = lambda: None,
                 log: Callable[[str], None] = print, timeout: float = TIMEOUT,
                 first_wait: float = FIRST_WAIT):
        self.cfg, self.secrets, self.wake, self.log = cfg, secrets, wake, log
        self.timeout, self.first_wait = timeout, first_wait
        self._lock = threading.Lock()
        self._sent: list[tuple[str, datetime]] = []
        self._thread: threading.Thread | None = None
        self._failures = 0
        self._not_before = 0.0

    # ---- called by the loop; none of these waits, except finish

    def send(self, outbox: list[Unsent]):
        """Start sending what waits, unless a sending is under way or the last one just failed."""
        busy = self._thread and self._thread.is_alive()
        if (not outbox or not self.cfg.mail_on or busy or time.monotonic() < self._not_before):
            return
        self._thread = threading.Thread(target=self._send_all, args=(list(outbox),),
                                        name="mail", daemon=True)
        self._thread.start()

    def take_sent(self) -> list[tuple[str, datetime]]:
        with self._lock:
            sent, self._sent = self._sent, []
            return sent

    def finish(self, seconds: float):
        """At a clean stop: let a sending under way end, so that it is not repeated later."""
        if self._thread:
            self._thread.join(seconds)

    # ---- the thread

    def _send_all(self, outbox: list[Unsent]):
        try:
            with self._connect() as server:
                for unsent in outbox:
                    server.send_message(message(unsent, self.cfg))
                    with self._lock:
                        self._sent.append((unsent.id, datetime.now().astimezone()))
                    self.wake()  # the loop saves this at once
            if self._failures:
                self.log("mail: it goes out again")
            self._failures = 0
        except Exception as e:  # noqa: BLE001 - whatever failed, the email stays in the outbox
            wait = min(self.first_wait * 2 ** self._failures, LONGEST_WAIT)
            if isinstance(e, smtplib.SMTPAuthenticationError):
                wait = LONGEST_WAIT  # do not get this machine banned by its own mail server
            self._failures += 1
            self._not_before = time.monotonic() + wait
            self.log(f"mail: not sent, next try in {wait:g} s: {type(e).__name__}: "
                     f"{first_line(e)}")

    def _connect(self) -> smtplib.SMTP:
        cfg, tls = self.cfg, ssl.create_default_context()
        if cfg.mail_security == "tls":
            server = smtplib.SMTP_SSL(cfg.mail_host, cfg.mail_port, timeout=self.timeout,
                                      context=tls)
        else:
            server = smtplib.SMTP(cfg.mail_host, cfg.mail_port, timeout=self.timeout)
        try:
            if cfg.mail_security != "tls":
                server.starttls(context=tls)  # raises if the server does not offer it
            if self.secrets.smtp_user:
                server.login(self.secrets.smtp_user, self.secrets.smtp_password)
        except BaseException:
            server.close()
            raise
        return server
