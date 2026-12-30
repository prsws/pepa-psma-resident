"""Stand-ins for everything PSMA talks to. All of them live on this computer.

`Machine` is a make-believe mm2010: seven components that answer over real sockets, the real
repair helper with a fake docker and a fake systemctl, a push monitor and a mail server. Postgres
is a throwaway container (`postgres()`), started once per test run and removed at the end.
"""
import atexit
import base64
import contextlib
import http.server
import io
import json
import os
import pathlib
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from unittest import mock

from psma_resident import cli
from psma_resident.config import Secrets, Settings

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOGIN = ("psma", "test-only")


def secs(n: float) -> timedelta:
    return timedelta(seconds=n)


def until(true, seconds: float = 10, what: str = "it"):
    """Wait for something to become true, and fail by name if it does not."""
    ends = time.monotonic() + seconds
    while not (value := true()):
        if time.monotonic() > ends:
            raise AssertionError(f"waited {seconds:g} s for {what}")
        time.sleep(0.01)
    return value


class _Threads(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = daemon_threads = True
    request_queue_size = 50

    def handle_error(self, request, client_address):
        pass  # a probe that gave up


class Web:
    """HTTP stand-in. `pages` maps a path to what is sent: (status, body) or a function."""

    def __init__(self, pages: dict):
        self.pages, self.asked = pages, []
        self.frozen: set[str] = set()  # accepts the question and never replies
        web = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                web.asked.append((self.path, dict(self.headers)))
                path = self.path.partition("?")[0]
                while path in web.frozen:
                    time.sleep(0.02)
                page = web.pages.get(path, (404, "not found"))
                status, body, *headers = page() if callable(page) else page
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else body.encode())

            def log_message(self, *_):
                pass

        self.server = _Threads(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.frozen.clear()
        self.server.shutdown()
        self.server.server_close()


class Talker:
    """A TCP stand-in: `talk(socket)` is the whole conversation."""

    def __init__(self, talk):
        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                talk(self.request)

        self.server = _Threads(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.address = f"127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Nut:
    """upsd with one UPS whose driver is not connected, as the CyberPower entry is on purpose."""

    def __init__(self):
        self.asked = []
        self.reply = "Network UPS Tools upsd 2.8.1 - https://www.networkupstools.org/"
        self.frozen = False
        self._server = Talker(self._talk)
        self.address, self.close = self._server.address, self._server.close

    def _talk(self, sock):
        for line in sock.makefile("rb"):
            words = line.decode().strip()
            self.asked.append(words)
            while self.frozen:
                time.sleep(0.02)
            if words == "VER":
                sock.sendall(self.reply.encode() + b"\n")
            elif words == "LOGOUT":
                sock.sendall(b"OK Goodbye\n")
                return
            else:
                sock.sendall(b"ERR DRIVER-NOT-CONNECTED\n")


def postgres_that_says(sqlstate: str, text: str) -> Talker:
    """Postgres's own way of refusing a connection, for the refusals that are hard to provoke."""
    def talk(sock):
        while True:
            size = int.from_bytes(sock.recv(4), "big")
            code = sock.recv(size - 4)[:4]
            if code in (b"\x04\xd2\x16\x2f", b"\x04\xd2\x16\x30"):  # asks for TLS or GSS
                sock.sendall(b"N")
                continue
            body = b"".join(k + v.encode() + b"\0" for k, v in
                            ((b"S", "FATAL"), (b"V", "FATAL"), (b"C", sqlstate), (b"M", text)))
            sock.sendall(b"E" + (len(body) + 5).to_bytes(4, "big") + body + b"\0")
            return
    return Talker(talk)


# ---------------------------------------------------------------- mail

_certificate = None


def certificate() -> tuple[str, str]:
    """A certificate for 127.0.0.1 that this process, and the ones it starts, trust."""
    global _certificate
    if _certificate is None:
        folder = tempfile.mkdtemp(prefix="psma-tls-")
        atexit.register(shutil.rmtree, folder, True)
        cert, key = f"{folder}/cert.pem", f"{folder}/key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                        "-subj", "/CN=stand-in", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
                        "-keyout", key, "-out", cert], check=True, capture_output=True)
        os.environ["SSL_CERT_FILE"] = cert
        _certificate = cert, key
    return _certificate


class MailCatcher:
    """A submission server that keeps what it is given. No mail goes anywhere."""

    def __init__(self, tls_first=False, offers_tls=True):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(*certificate())
        self.tls_first, self.offers_tls = tls_first, offers_tls
        self.caught, self.logins, self.refusing = [], [], False
        self._secured = {}  # what STARTTLS opened, to be closed with the conversation
        self._server = Talker(self._talk)
        self.port, self.close = self._server.port, self._server.close

    def _talk(self, sock):
        if self.tls_first:
            sock = self.context.wrap_socket(sock, server_side=True)
        with contextlib.closing(sock):
            self._converse(sock)

    def _converse(self, sock):
        try:
            self._answer(sock)
        finally:
            for s in self._secured.pop(threading.get_ident(), ()):
                s.close()

    def _answer(self, sock):
        secure, known = self.tls_first, False
        lines = sock.makefile("rb")

        def say(text):
            sock.sendall(text.encode() + b"\r\n")

        if self.refusing:
            return say("421 closed for now")
        say("220 stand-in")
        while line := lines.readline():
            verb, _, rest = line.decode().strip().partition(" ")
            verb = verb.upper()
            if verb == "EHLO":
                say("250-stand-in")
                if self.offers_tls and not secure:
                    say("250-STARTTLS")
                say("250 AUTH PLAIN" if secure else "250 8BITMIME")
            elif verb == "STARTTLS":
                say("220 go")
                sock = self.context.wrap_socket(sock, server_side=True)
                self._secured[threading.get_ident()] = (lines, sock)
                lines, secure = sock.makefile("rb"), True
            elif verb == "AUTH":
                user, password = base64.b64decode(rest.split()[1]).decode().split("\0")[1:]
                known = (user, password) == LOGIN
                self.logins.append((user, known))
                say("235 ok" if known else "535 wrong user or password")
            elif verb in ("MAIL", "RCPT"):
                say("250 ok" if known else "530 log in first")
            elif verb == "DATA":
                say("354 go on")
                body = []
                while (part := lines.readline()) not in (b".\r\n", b""):
                    body.append(part[1:] if part.startswith(b"..") else part)
                self.caught.append(message_from_bytes(b"".join(body), policy=policy.default))
                say("250 taken")
            elif verb == "QUIT":
                return say("221 bye")
            else:
                say("250 ok")

    @property
    def subjects(self):
        return [m["Subject"] for m in self.caught]


# ---------------------------------------------------------------- the repair helper

_HELPER = """
import sys
sys.path.insert(0, {folder!r})
import psma_repair as helper
helper.MARKS = {marks!r}
helper.REQUEST_WITHIN = 0.5
helper.COMMANDS = {{name: tuple(({fake!r}, *command) for command in commands)
                   for name, commands in helper.COMMANDS.items()}}
sys.exit(helper.main())
"""
_FAKE = """#!/bin/sh
# Stands in for docker and systemctl: writes down what it was asked to run.
echo "$@" >> {log}
[ -f {folder}/slow ] && sleep "$(cat {folder}/slow)"
echo "done as asked"
[ -f {folder}/fail ] && exit 1
exit 0
"""


class RepairHelper:
    """What systemd does with psma-repair.socket: one new helper process for each request.

    The helper is the real file. Only the programs it runs are replaced.
    """

    def __init__(self, folder: pathlib.Path, on_done=lambda name: None):
        self.folder, self.socket = folder, str(folder / "repair.sock")
        self.marks, self.log = folder / "marks", folder / "commands.log"
        fake = folder / "fake"
        fake.write_text(_FAKE.format(log=self.log, folder=folder))
        fake.chmod(0o755)
        self.script = folder / "helper.py"
        self.script.write_text(_HELPER.format(folder=str(ROOT / "repair"), marks=str(self.marks),
                                              fake=str(fake)))
        helper = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                subprocess.run([sys.executable, str(helper.script)], stdin=self.request,
                               stdout=self.request, stderr=subprocess.DEVNULL)
                on_done(helper)

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        self.server = Server(self.socket, Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    @property
    def commands(self) -> list[str]:
        """Every command run so far, without the folder of the program."""
        if not self.log.exists():
            return []
        return [line.removeprefix("/usr/bin/") for line in self.log.read_text().splitlines()]

    def ask(self, request: bytes, finish=True) -> dict:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10)
            s.connect(self.socket)
            with contextlib.suppress(OSError):  # it may hang up on a request that is too long
                s.sendall(request)
                if finish:
                    s.shutdown(socket.SHUT_WR)
            return json.loads(b"".join(iter(lambda: s.recv(4096), b"")))

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# ---------------------------------------------------------------- the whole machine

PAGES = {"ha03": "/manifest.json", "ha03-matter": "/health", "llmfm": "/status.json",
         "uptime-kuma": "/api/entry-page", "peanut": "/api/ping"}

# The design's proportions, in fractions of a second. Everything still runs in real time.
QUICK = Settings(
    pass_every=secs(0.2), probe_deadline=secs(0.15), silent_after=secs(0.5),
    grace_after_boot=secs(0.5), grace_after_restart=secs(0.5), healthy_time=secs(60),
    heartbeat_every=secs(0.4), attempts=2, wait_for_others=secs(0.3), first_wait=secs(0.1),
    longest_wait=secs(0.2), command_deadline=secs(20), settle_default=secs(0.3), settle={})


class Machine:
    def __init__(self, dsn="host=127.0.0.1 port=1 dbname=none user=none", mail=True):
        self.folder = pathlib.Path(tempfile.mkdtemp(prefix="psma-"))
        for name in ("state", "hands-off"):
            (self.folder / name).mkdir()
        self.nut = Nut()
        self.probed_at = None  # llmfm's own clock; None means now
        self.web = Web({
            PAGES["ha03"]: (200, '{"name": "Home Assistant"}'),
            PAGES["ha03-matter"]: (200, '{"version": "1.6.0", "node_count": 1}'),
            PAGES["llmfm"]: lambda: (200, json.dumps({"probed_at": (
                self.probed_at or datetime.now(timezone.utc)).isoformat()})),
            PAGES["uptime-kuma"]: (200, '{"type": "entryPage"}'),
            PAGES["peanut"]: (200, '"pong"')})
        self.monitor = Web({"/api/push/token": (200, '{"ok": true}')})
        self.mail = MailCatcher() if mail else None
        self.works: set[str] = set()  # components that a restart brings back
        self.helper = RepairHelper(self.folder, self._restarted)
        self.logger_file = self.folder / "heartbeat"
        self.logger_runs, self._open = True, True
        threading.Thread(target=self._ups_logger, daemon=True).start()
        until(self.logger_file.exists)
        self.dsn = dsn
        self.secrets = Secrets(dsn, *LOGIN, f"{self.monitor.url}/api/push/token?status=up")
        self.settings = replace(
            QUICK, ask={**{p: self.web.url + path for p, path in PAGES.items()},
                        "nut": self.nut.address, "ups-logger": str(self.logger_file)},
            **(dict(mail_host="127.0.0.1", mail_port=self.mail.port, mail_from="psma@example.org",
                    mail_to="person@example.org") if mail else {}),
            state_dir=str(self.folder / "state"), hands_off_dir=str(self.folder / "hands-off"),
            repair_socket=self.helper.socket, repair_marks=str(self.helper.marks))

    def _ups_logger(self):
        while self._open:
            if self.logger_runs:
                new = self.logger_file.with_suffix(".new")
                new.write_text(datetime.now(timezone.utc).isoformat())
                new.replace(self.logger_file)
            time.sleep(0.02)

    def _restarted(self, helper):
        for name in self.works & {c.split()[-1].removesuffix(".service")
                                  for c in helper.commands[-2:]}:
            self.revive(name)

    def freeze(self, *parts):
        """It is up and does not answer: the case §10.33 is about."""
        for part in parts:
            if part == "nut":
                self.nut.frozen = True
            elif part == "ups-logger":
                self.logger_runs = False
            else:
                self.web.frozen.add(PAGES[part])

    def revive(self, *parts):
        for part in parts:
            if part == "nut":
                self.nut.frozen = False
            elif part == "ups-logger":
                self.logger_runs = True
            else:
                self.web.frozen.discard(PAGES[part])

    def psma(self, *args) -> tuple[int, str]:
        """Run the psma command against this machine: exit code, and all it printed."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(cli, "open_settings", lambda _: self.settings):
            try:
                code = cli.main(list(args))
            except SystemExit as e:  # argparse
                code = e.code
        return code, out.getvalue()

    @property
    def heartbeats(self) -> int:
        return len(self.monitor.asked)

    # ---- the loop as its own process, so that it can be killed

    def start(self, kill_at: str = "") -> subprocess.Popen:
        plain = {f: v.total_seconds() if isinstance(v, timedelta) else v
                 for f, v in vars(self.settings).items()}
        env = {**os.environ, "KILL_AT": kill_at, "SETTINGS": json.dumps(plain),
               "PG_DSN": self.dsn, "SMTP_USER": LOGIN[0], "SMTP_PASSWORD": LOGIN[1],
               "HEARTBEAT_URL": self.secrets.heartbeat_url, "PYTHONPATH": str(ROOT)}
        with open(self.folder / "loop.log", "ab") as log:
            process = subprocess.Popen([sys.executable, "-m", "tests.killable_loop"], cwd=ROOT,
                                       env=env, stdout=log, stderr=log)
        self._processes = getattr(self, "_processes", []) + [process]
        return process

    @property
    def log(self) -> str:
        return (self.folder / "loop.log").read_text()

    def close(self):
        self._open = False
        for process in getattr(self, "_processes", []):
            if process.poll() is None:
                process.kill()
            process.wait()
        self.revive("nut")
        for server in (self.nut, self.web, self.monitor, self.mail, self.helper):
            if server:
                server.close()
        shutil.rmtree(self.folder, ignore_errors=True)


# ---------------------------------------------------------------- Postgres in a container

IMAGE = "postgres:18-alpine"
_postgres = None


def _docker(*args, **kw) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True,
                          **kw).stdout.strip()


class Postgres:
    """A real Postgres 18 with sql/schema.sql. The name is random, so only this one is removed."""

    def __init__(self):
        self.name = f"psma-test-{uuid.uuid4().hex[:8]}"
        with socket.socket() as s:  # a fixed port, so that it survives stop and start
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        _docker("run", "-d", "--name", self.name, "-e", "POSTGRES_PASSWORD=test-only",
                "-p", f"127.0.0.1:{self.port}:5432", IMAGE, "-c", "fsync=off")
        atexit.register(subprocess.run, ["docker", "rm", "-f", "-v", self.name],
                        capture_output=True)
        self.admin = f"host=127.0.0.1 port={self.port} user=postgres password=test-only"
        self.wait_until_ready("postgres")
        self.sql("CREATE DATABASE psma", dbname="postgres")
        _docker("exec", "-i", self.name, "psql", "-q", "-U", "postgres", "-d", "psma",
                "-v", "pw=test-only", "-v", "ON_ERROR_STOP=1", "-f", "-",
                input=(ROOT / "sql" / "schema.sql").read_text())
        self.dsn = (f"host=127.0.0.1 port={self.port} dbname=psma user=psma_resident "
                    "password=test-only")

    def wait_until_ready(self, dbname="psma"):
        def answers():
            try:
                return self.sql("SELECT 1", dbname=dbname)
            except Exception:  # noqa: BLE001 - not yet
                return False
        until(answers, 60, "Postgres to start")

    def sql(self, text, values=(), dbname="psma", dsn=None):
        from psma_resident.records import connect
        conn = connect(dsn or f"{self.admin} dbname={dbname}", 10)
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(text, values)
                return cur.fetchall() if cur.description else None
        finally:
            conn.close()

    def empty(self):
        self.sql("TRUNCATE " + ", ".join(f"resident.{t}" for t in TABLES))

    def stop(self):
        _docker("stop", "-t", "2", self.name)

    def start(self):
        _docker("start", self.name)
        self.wait_until_ready()

    def freeze(self):
        _docker("pause", self.name)

    def unfreeze(self):
        _docker("unpause", self.name)
        self.wait_until_ready()

    def refuse(self):
        self.sql("ALTER ROLE psma_resident NOLOGIN")

    def accept(self):
        self.sql("ALTER ROLE psma_resident LOGIN")


TABLES = ("run", "status_change", "handling_change", "repair", "hands_off", "alert")


def postgres() -> Postgres:
    """The one container of this test run. Missing pieces are an error, not a silent skip."""
    global _postgres
    if os.environ.get("PSMA_SKIP_DOCKER"):
        raise unittest.SkipTest("PSMA_SKIP_DOCKER is set")
    if _postgres is None:
        try:
            import psycopg2  # noqa: F401
        except ImportError:
            raise RuntimeError("these tests need psycopg2; PSMA_SKIP_DOCKER=1 leaves them "
                               "out") from None
        try:
            _docker("info")
        except (OSError, subprocess.CalledProcessError):
            raise RuntimeError("these tests need Docker running; PSMA_SKIP_DOCKER=1 leaves "
                               "them out") from None
        _postgres = Postgres()
    return _postgres


