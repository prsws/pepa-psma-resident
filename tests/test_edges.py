"""Each edge by itself, against stand-ins. No Docker needed; test_postgres.py has the rest.

Class names carry the section they prove, as in test_decide.py.
"""
import contextlib
import errno
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import mock

from psma_resident import handsoff, probes, records, state
from psma_resident.config import (Secrets, Settings, SettingsError, open_settings, read_secrets,
                                  read_settings)
from psma_resident.decide import start
from psma_resident.heartbeat import Heartbeat
from psma_resident.loop import Loop
from psma_resident.mail import Mailer
from psma_resident.model import (COMPONENTS, Attempt, Handling, HandsOff, HandsOffEntered, Mail,
                                 MailKind, MailNotSent, Problem, Status, StatusChange)
from psma_resident.state import Entry, Saved, Store, Unreadable, Unsent
from tests.stand_ins import (LOGIN, PAGES, ROOT, Machine, MailCatcher, Talker, Web,
                             postgres_that_says, secs, until)
from tests.world import HOME, World, mins

T0 = datetime(2026, 12, 28, 10, 0, tzinfo=HOME)
NOWHERE = "host=127.0.0.1 port=1 dbname=none user=none"
EXAMPLES = ROOT / "examples"


def quiet(*_):
    pass


def change(n=0) -> Entry:
    return Entry(str(uuid.uuid4()), StatusChange(T0 + mins(n), "nut", Status.ANSWERING,
                                                 Status.SILENT, f"fact {n}, año"))


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)


class WithMachine(unittest.TestCase):
    mail = False

    def setUp(self):
        self.m = Machine(mail=self.mail)
        self.addCleanup(self.m.close)

    def loop(self, **settings) -> Loop:
        with mock.patch("psma_resident.loop.log", quiet):
            return Loop(replace(self.m.settings, **settings), self.m.secrets)


# ---------------------------------------------------------------- settings and secrets

class SettingsFile(Folder):
    def test_the_example_opens_and_is_the_design_values(self):
        self.assertEqual(open_settings(EXAMPLES / "resident.toml.example"), Settings())

    def test_a_missing_or_wrong_file_is_named(self):
        bad = self.folder / "resident.toml"
        bad.write_text("[timing]\nsilent = 3")
        for path in (self.folder / "none.toml", bad):
            with self.subTest(path=path.name), self.assertRaises(SettingsError) as caught:
                open_settings(path)
            self.assertIn(path.name, str(caught.exception))

    def test_email_is_off_until_there_is_an_address(self):
        self.assertFalse(Settings().mail_on)
        s = read_settings('[mail]\nhost = "mail.example.org"\nfrom = "psma@example.org"\n'
                          'to = "you@example.org"')
        self.assertTrue(s.mail_on)
        self.assertEqual((s.mail_port, s.mail_security), (587, "starttls"))

    def test_one_address_leaves_the_others(self):
        s = read_settings('[ask]\nha03 = "http://192.0.2.1:8123/manifest.json"')
        self.assertEqual(s.ask, Settings().ask | {"ha03": "http://192.0.2.1:8123/manifest.json"})

    def test_mistakes_are_refused_by_name(self):
        for text, named in {
                '[mail]\nto = "you@example.org"': "mail.host",
                '[mail]\nsecurity = "none"': "mail.security",
                '[mail]\nto = "a@b.org, c@d.org"\nhost = "h"\nfrom = "a@b.org"': "mail.to",
                '[mail]\npassword = "x"': "mail.password",
                '[ask]\nha3 = "http://x/"': "ask.ha3",
                '[ask]\npostgres = "http://x/"': "ask.postgres",
                '[ask]\nha03 = "192.0.2.1:8123"': "ask.ha03",
                '[ask]\nnut = "http://127.0.0.1:3493"': "ask.nut",
                '[ask]\nups-logger = "heartbeat"': "ask.ups-logger",
                '[places]\nstate_dir = "here"': "places.state_dir"}.items():
            with self.subTest(text=text), self.assertRaises(SettingsError) as caught:
                read_settings(text)
            self.assertIn(named, str(caught.exception))

    def test_secrets_never_show(self):
        s = read_secrets({"PG_DSN": "password=hush", "SMTP_USER": "u", "SMTP_PASSWORD": "hush",
                          "HEARTBEAT_URL": "https://x/hush"})
        self.assertNotIn("hush", repr(s))
        for env in ({}, {"PG_DSN": "x", "SMTP_USER": "u"},
                    {"PG_DSN": "x", "HEARTBEAT_URL": "hush"}):
            with self.subTest(env=env), self.assertRaises(SettingsError) as caught:
                read_secrets(env)
            self.assertNotIn("hush", str(caught.exception))


# ---------------------------------------------------------------- §2: the questions

class SevenQuestions(WithMachine):
    def ask(self, dsn=NOWHERE, **where):
        cfg = replace(self.m.settings, probe_deadline=secs(0.4),
                      ask=self.m.settings.ask | where)
        return probes.Prober(cfg, dsn).ask_all()

    def test_every_part_of_every_component_has_a_question(self):
        self.assertEqual(set(probes.QUESTIONS), {p for c in COMPONENTS.values() for p in c.parts})

    def test_each_answers_by_itself(self):
        """With any one of them frozen, all the others still answer."""
        others = set(probes.QUESTIONS) - {"postgres"}  # test_postgres.py asks the real one
        for part in sorted(others - {"ups-logger"}):
            with self.subTest(frozen=part):
                self.m.freeze(part)
                got = self.ask()
                self.m.revive(part)
                self.assertIsNone(got[part].at)
                self.assertEqual(got[part].detail, "no answer within 0.4 s")
                self.assertEqual({p for p in others if got[p].at}, others - {part})

    def test_what_does_not_count_as_an_answer(self):
        ok = 200
        for part, page, fact in (
                ("ha03", (503, "busy"), "HTTP 503"),
                ("ha03", (302, "", ("Location", "/")), "HTTP 302"),
                ("ha03-matter", (ok, "{}"), "no version"),
                ("ha03-matter", (ok, "<html>"), "not JSON"),
                ("llmfm", (ok, "{}"), "no time in probed_at"),
                ("llmfm", (ok, '{"probed_at": "2026-12-28T10:00:00"}'), "no zone"),
                ("uptime-kuma", (ok, "<html>"), "not JSON"),
                ("peanut", (ok, '"ping"'), "pong")):
            with self.subTest(part=part, page=page):
                with mock.patch.dict(self.m.web.pages, {PAGES[part]: page}):
                    got = self.ask()[part]
                self.assertIsNone(got.at)
                self.assertIn(fact, got.detail)

    def test_nothing_listening(self):
        got = self.ask(ha03="http://127.0.0.1:1/", nut="127.0.0.1:1")
        self.assertEqual({got["ha03"].detail, got["nut"].detail}, {"Connection refused"})

    def test_llmfm_and_the_logger_report_their_own_time(self):
        at = datetime.now(timezone.utc) - mins(4)
        self.m.probed_at = at
        self.m.logger_runs = False
        time.sleep(0.05)
        self.m.logger_file.write_text(at.isoformat())
        got = self.ask()
        self.assertEqual((got["llmfm"].at, got["ups-logger"].at), (at, at))

    def test_a_heartbeat_file_that_is_only_touched_counts_by_its_own_time(self):
        self.m.logger_runs = False
        time.sleep(0.05)
        self.m.logger_file.write_text("")
        os.utime(self.m.logger_file, (1_000_000, 1_000_000))
        self.assertEqual(self.ask()["ups-logger"].at.timestamp(), 1_000_000)

    def test_no_heartbeat_file(self):
        self.assertEqual(self.ask(**{"ups-logger": "/none"})["ups-logger"].detail,
                         "no heartbeat file")

    def test_a_frozen_part_is_not_asked_twice_and_the_pass_is_never_longer(self):
        prober = probes.Prober(self.m.settings, NOWHERE)
        with mock.patch.dict(probes.QUESTIONS, nut=lambda *a: time.sleep(0.6)):
            t = time.monotonic()
            self.assertIn("within", prober.ask_all()["nut"].detail)
            self.assertIn("earlier question", prober.ask_all()["nut"].detail)
            self.assertLess(time.monotonic() - t, 0.5)
        time.sleep(0.6)
        self.assertTrue(prober.ask_all()["nut"].at)

    def test_a_reply_that_trickles_is_cut_at_the_deadline(self):
        def trickle(sock):
            with contextlib.suppress(OSError):
                sock.sendall(b"HTTP/1.1 200 OK\r\n")
                while True:
                    sock.sendall(b"X: y\r\n")
                    time.sleep(0.02)
        slow = Talker(trickle)
        self.addCleanup(slow.close)
        ask = self.m.settings.ask | {"ha03": f"http://{slow.address}/"}
        cfg = replace(self.m.settings, ask=ask)
        prober = probes.Prober(cfg, NOWHERE)
        self.assertIn("within", prober.ask_all()["ha03"].detail)
        until(lambda: not prober._open["ha03"].is_alive(), 1, "the question to end")


class PostgresRefusals(unittest.TestCase):  # D2, D4 [R]
    def ask(self, sqlstate, text):
        server = postgres_that_says(sqlstate, text)
        self.addCleanup(server.close)
        dsn = f"host=127.0.0.1 port={server.port} dbname=d user=u password=hush gssencmode=disable"
        try:
            return probes.ask_postgres(dsn, probes.Line(3))
        except probes.NoAnswer as e:
            return str(e)

    def test_starting_up_is_silence_with_a_reason(self):
        for text in ("the database system is starting up",
                     "the database system is in recovery mode",
                     "the database system is not yet accepting connections"):
            with self.subTest(text=text):
                got = self.ask("57P03", text)
                self.assertEqual((got.at, got.starting_up, got.login_rejected),
                                 (None, True, False))

    def test_a_rejected_login_is_an_answer(self):
        for state_, text in (("28P01", 'password authentication failed for user "u"'),
                             ("28000", 'no pg_hba.conf entry for host "192.0.2.1", user "u"'),
                             ("28000", 'role "u" does not exist'),
                             ("28000", 'role "u" is not permitted to log in'),
                             ("3D000", 'database "d" does not exist')):
            with self.subTest(text=text):
                got = self.ask(state_, text)
                self.assertTrue(got.at and got.login_rejected and not got.starting_up)

    def test_any_other_refusal_is_silence(self):
        for text in ("sorry, too many clients already", "the database system is shutting down"):
            with self.subTest(text=text):
                self.assertIn(text, self.ask("53300", text))


# ---------------------------------------------------------------- §5, §10.28: what it cannot do

class OutOfReach(WithMachine):
    def test_nut_is_asked_ver_and_nothing_about_a_ups(self):
        cfg = replace(self.m.settings, probe_deadline=secs(0.5))
        for _ in range(3):
            self.assertTrue(probes.Prober(cfg, NOWHERE).ask_all()["nut"].at)
        self.assertEqual(set(self.m.nut.asked), {"VER", "LOGOUT"})

    def test_no_question_carries_a_token(self):
        probes.Prober(self.m.settings, NOWHERE).ask_all()
        for path, headers in self.m.web.asked:
            self.assertEqual({k.lower() for k in headers},
                             {"host", "accept-encoding", "user-agent", "connection"})

    def test_there_is_nowhere_to_put_a_home_assistant_token(self):
        self.assertEqual(set(Secrets.__dataclass_fields__),
                         {"pg_dsn", "smtp_user", "smtp_password", "heartbeat_url"})
        with self.assertRaises(SettingsError):
            read_settings('[ask]\nha03_token = "x"')


class RepairList(unittest.TestCase):  # D5
    def setUp(self):
        with mock.patch.object(sys, "path", [str(ROOT / "repair"), *sys.path]):
            import psma_repair
        self.helper = psma_repair

    def test_the_whole_list(self):
        """Written out, so that a change to what PSMA may do as root shows up here too."""
        d, s = "/usr/bin/docker restart -t", "/usr/bin/systemctl"
        self.assertEqual({n: [" ".join(c) for c in cs] for n, cs in self.helper.COMMANDS.items()}, {
            "ha03": [f"{d} 60 ha03", f"{d} 30 ha03-matter"],
            "postgres": [f"{d} 60 psma-pg"],
            "uptime-kuma": [f"{d} 30 uptime-kuma"],
            "peanut": [f"{d} 30 peanut"],
            "nut": [f"{s} reset-failed nut-server.service", f"{s} restart nut-server.service"],
            "llmfm": [f"{s} reset-failed llmfm.service", f"{s} restart llmfm.service"],
            "ups-logger": [f"{s} reset-failed psma-ups-logger.service",
                           f"{s} restart psma-ups-logger.service"]})

    def test_it_is_the_same_seven_components(self):
        self.assertEqual(set(self.helper.COMMANDS), set(COMPONENTS))

    def test_it_stands_alone(self):
        self.assertNotIn("psma_resident", (ROOT / "repair/psma_repair.py").read_text())

    def test_it_ends_before_the_loop_stops_waiting(self):
        self.assertLess(self.helper.ALL_WITHIN, Settings().command_deadline.total_seconds())

    def read_from(self, size):
        """How far the helper reads a request of this size. Linux resets a socket closed with
        something unread in it, and the refusal is lost with it. macOS does not."""
        with tempfile.TemporaryFile() as f:
            f.write(b"ha03" * (size // 4))
            f.seek(0)
            with self.assertRaises(self.helper.Refused):
                self.helper.read_request(f.fileno())
            return os.lseek(f.fileno(), 0, os.SEEK_CUR)

    def test_a_long_request_is_read_to_its_end(self):
        self.assertEqual(self.read_from(20000), 20000)

    def test_but_not_for_ever(self):
        self.assertEqual(self.read_from(4 * self.helper.MOST_READ), self.helper.MOST_READ)


class RepairReplies(WithMachine):
    def test_a_listed_name_runs_its_commands_in_order(self):
        for request in (b"ha03\n", b"ha03"):
            with self.subTest(request=request):
                reply = self.m.helper.ask(request)
                self.assertEqual((reply["exit_code"], reply["output"]),
                                 (0, "done as asked\ndone as asked"))
        self.assertEqual(self.m.helper.commands,
                         ["docker restart -t 60 ha03", "docker restart -t 30 ha03-matter"] * 2)

    def test_a_failed_command_is_reported(self):
        (self.m.folder / "fail").touch()
        self.assertEqual(self.m.helper.ask(b"peanut\n")["exit_code"], 1)

    def test_two_at_once_for_the_same_component_run_once(self):
        (self.m.folder / "slow").write_text("0.5")
        self.loop().repairs.send("peanut", T0)
        until(lambda: self.m.helper.commands, what="the first command")
        self.assertIn("already running", self.m.helper.ask(b"peanut\n")["refused"])
        self.assertEqual(len(self.m.helper.commands), 1)

    def test_a_helper_out_of_reach_has_run_nothing(self):  # §10.43
        self.m.helper.close()
        repairs = self.loop().repairs
        repairs.socket = "/none"
        state_, _ = start(None, T0, False, self.m.settings)
        state_.components["nut"].attempts.append(Attempt(T0))
        repairs.send("nut", T0)
        until(lambda: repairs._done, what="the result")
        done, = repairs.take_done(state_)
        self.assertIsNone(done.exit_code)
        self.assertFalse(done.ran)
        self.assertIn("could not reach the repair helper", done.output)

    def test_a_helper_that_hangs_up_may_have_run_something(self):
        path = str(self.m.folder / "rude.sock")
        with socket.socket(socket.AF_UNIX) as rude:
            rude.bind(path)
            rude.listen()
            repairs = self.loop().repairs
            repairs.socket = path
            repairs.send("nut", T0)
            rude.accept()[0].close()
            until(lambda: repairs._done, what="the result")
        (_, done), = repairs._done
        self.assertTrue(done.ran)
        self.assertIn("no result from the repair helper", done.output)

    def test_the_loop_with_its_socket_stopped_and_with_repairs_off(self):  # §10.43
        for case in ("socket stopped", "switched off"):
            with self.subTest(case=case):
                m = Machine()
                self.addCleanup(m.close)
                m.settings = replace(m.settings, **(
                    {"switched_off": ("peanut",)} if case == "switched off"
                    else {"repair_socket": str(m.folder / "none.sock")}))
                m.psma("hands-off", "postgres", "--for", "1h", "--reason", "there is none here")
                m.start()
                until(lambda: m.log.count("Waiting -> Answering") >= 6, what="the answers")
                m.freeze("peanut")
                until(lambda: m.mail.caught, what="the email")
                self.assertIn("not repaired", m.mail.caught[0]["Subject"])
                self.assertIn("none was tried", m.mail.caught[0].get_content())
                self.assertEqual(m.helper.commands, [])

    def test_a_late_result_does_not_end_the_next_attempt(self):
        repairs = self.loop().repairs
        state_, _ = start(None, T0, False, self.m.settings)
        state_.components["nut"].attempts.append(Attempt(T0 + mins(6)))
        repairs.send("nut", T0)  # the attempt before
        until(lambda: repairs._done, what="the result")
        self.assertEqual(repairs.take_done(state_), ())


# ---------------------------------------------------------------- D6: the local copy

class LocalCopy(Folder):
    def busy(self) -> Saved:
        """A state in which every kind of field is used."""
        w = World(T0, settled=True)
        w.hands_off("llmfm", lasts=mins(500))
        w.problems.add(Problem.DISK_FULL)
        w.stop("nut", "peanut")
        w.run(mins(8))
        w.stop("ha03")
        w.run(mins(5))
        mail = Mail(T0, MailKind.SEVERAL, ("nut", "peanut"), "a subject", "a body\nwith año")
        return Saved(w.state, [Unsent(str(uuid.uuid4()), mail)],
                     [Entry(str(uuid.uuid4()), a) for _, a in w.log
                      if isinstance(a, state.Record)], T0, True)

    def test_everything_comes_back(self):
        store, saved = Store(self.folder), self.busy()
        self.assertGreater(len({type(e.record) for e in saved.records}), 5)
        store.save(saved)
        self.assertEqual(store.load(), saved)

    def test_a_first_start_finds_nothing(self):
        self.assertIsNone(Store(self.folder).load())

    def test_a_damaged_file_is_named_and_set_aside(self):
        store = Store(self.folder)
        for text in (b"", b"{", b"[]", b"\xff", b'{"version": 2}', b'{"version": 1}'):
            with self.subTest(text=text):
                store.path.write_bytes(text)
                with self.assertRaises(Unreadable):
                    store.load()
        self.assertTrue(store.set_aside(T0).exists())
        self.assertIsNone(store.load())

    def test_the_file_holds_no_secret_and_everyone_may_read_it(self):
        store = Store(self.folder)
        store.save(self.busy())
        self.assertEqual(store.path.stat().st_mode & 0o777, 0o644)


class CutInHalf(Folder):  # the failure test of docs/PLAN.md, at every byte
    def test_records_file(self):
        path, entries = self.folder / "records.jsonl", [change(n) for n in range(3)]
        for e in entries:
            records.append_line(path, state.to_json(e))
        whole = path.read_bytes()
        line_ends = [i + 1 for i, b in enumerate(whole) if b == 10]
        for cut in range(len(whole)):
            path.write_bytes(whole[:cut])
            good, bad = records.read_lines(path)
            complete = sum(cut >= end - 1 for end in line_ends)  # the newline itself may be lost
            self.assertEqual(good, entries[:complete], cut)
            self.assertLessEqual(len(bad), 1)
            # The next record goes on its own line, whatever was there before.
            late = change(9)
            records.append_line(path, state.to_json(late))
            self.assertEqual(records.read_lines(path)[0], entries[:complete] + [late], cut)

    def test_state_file(self):
        store, old = Store(self.folder), LocalCopy.busy(self)
        store.save(old)
        whole, unfinished = store.path.read_bytes(), self.folder / ".state.json.new"
        for cut in [*range(0, len(whole), 97), len(whole)]:
            unfinished.write_bytes(whole[:cut])
            self.assertEqual(store.load(), old)
        store.save(old)
        self.assertFalse(unfinished.exists())


class DiskTrouble(WithMachine):  # §10.40 reason 4
    mail = True

    def test_a_full_line_is_taken_back(self):
        path = self.m.folder / "x.jsonl"
        records.append_line(path, {"n": 1})
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                records.append_line(path, {"n": 2})
        self.assertEqual(path.read_text(), '{"n": 1}\n')

    def test_which_problem_it_is(self):
        self.assertEqual([state.problem_of(OSError(n, "")) for n in
                          (errno.ENOSPC, errno.EDQUOT, errno.EROFS, errno.EACCES)],
                         [Problem.DISK_FULL] * 2 + [Problem.DISK_READ_ONLY] * 2)

    def test_a_full_disk_does_not_stop_the_loop_and_sends_one_email(self):
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("psma_resident.loop.log", quiet):
            loop = self.loop()
            loop.begin()
            with mock.patch.object(state, "replace_file", side_effect=full), \
                    mock.patch.object(records, "append_line", side_effect=full):
                for _ in range(5):
                    loop.one_pass()
                until(lambda: self.m.mail.caught, what="the email")
                loop.take_in_results()
                self.assertGreater(len(loop.saved.records), 0)  # kept in memory
            loop.one_pass()  # there is room again
            until(lambda: loop.recorder.flush(1) and loop.recorder.problem is None)
            loop.take_in_results()
            self.assertEqual(loop.saved.records, [])
        self.assertEqual(self.m.mail.subjects,
                         ["[PSMA] PSMA cannot save properly: its disk is full"])
        self.assertGreater(len(records.read_lines(loop.recorder.file)[0]), 0)


# ---------------------------------------------------------------- D7: email

class Email(unittest.TestCase):
    def setUp(self):
        self.said = []

    def mailer(self, catcher, password=LOGIN[1], **settings):
        self.addCleanup(catcher.close)
        cfg = Settings(**{"mail_host": "127.0.0.1", "mail_port": catcher.port,
                          "mail_from": "psma@example.org", "mail_to": "you@example.org",
                          **settings})
        return Mailer(cfg, Secrets("x", LOGIN[0], password), log=self.said.append, timeout=2,
                      first_wait=0.1)

    def outbox(self, n=1):
        return [Unsent(f"id-{i}", Mail(T0 + mins(i), MailKind.BACK, ("nut",), f"[PSMA] {i}",
                                       f"año {i}\n.dot")) for i in range(n)]

    def test_in_order_with_the_original_time(self):
        for tls_first in (False, True):
            with self.subTest(tls_first=tls_first):
                catcher = MailCatcher(tls_first=tls_first)
                mailer = self.mailer(catcher, mail_security="tls" if tls_first else "starttls")
                mailer.send(self.outbox(3))
                until(lambda: len(catcher.caught) == 3, what="three emails")
                first = catcher.caught[0]
                self.assertEqual(catcher.subjects, ["[PSMA] 0", "[PSMA] 1", "[PSMA] 2"])
                self.assertEqual((first["To"], first["From"], first["Message-ID"]),
                                 ("you@example.org", "psma@example.org", "<id-0@example.org>"))
                self.assertEqual(first["Date"].datetime, T0)
                self.assertEqual(first.get_content().replace("\r", ""), "año 0\n.dot\n")
                mailer.finish(2)
                self.assertEqual([i for i, _ in mailer.take_sent()], ["id-0", "id-1", "id-2"])

    def test_never_without_tls(self):
        catcher = MailCatcher(offers_tls=False)
        mailer = self.mailer(catcher)
        mailer.send(self.outbox())
        mailer.finish(3)
        self.assertEqual((catcher.caught, catcher.logins, mailer.take_sent()), ([], [], []))

    def test_a_certificate_it_does_not_trust(self):
        catcher = MailCatcher()
        mailer = self.mailer(catcher, mail_host="localhost")  # the certificate is for 127.0.0.1
        mailer.send(self.outbox())
        mailer.finish(3)
        self.assertEqual((catcher.caught, catcher.logins), ([], []))

    def test_a_server_that_is_down_then_up(self):
        catcher = MailCatcher()
        mailer, box = self.mailer(catcher), self.outbox(2)
        catcher.refusing = True
        mailer.send(box)
        mailer.finish(3)
        self.assertEqual(mailer.take_sent(), [])
        catcher.refusing = False
        mailer.send(box)  # too soon: nothing happens
        self.assertFalse(mailer._thread.is_alive())
        time.sleep(0.12)
        mailer.send(box)
        until(lambda: len(catcher.caught) == 2, what="both emails")
        self.assertIn("goes out again", until(lambda: self.said[1:] and self.said[-1]))

    def test_a_wrong_password_is_not_tried_again_at_once_and_not_logged(self):
        catcher = MailCatcher()
        mailer = self.mailer(catcher, password="hush")
        mailer.send(self.outbox())
        mailer.finish(3)
        self.assertGreater(mailer._not_before - time.monotonic(), 250)
        self.assertNotIn("hush", " ".join(self.said))

    def test_without_an_address_it_is_logged_and_recorded_as_not_sent(self):
        m = Machine(mail=False)
        self.addCleanup(m.close)
        with mock.patch("psma_resident.loop.log", self.said.append):
            loop = Loop(m.settings, m.secrets)
            loop.begin()
            m.freeze("nut", "peanut")
            seen = []
            until(lambda: loop.one_pass() or time.sleep(0.05) or seen.extend(
                e.record for e in records.read_lines(loop.recorder.file)[0]
                if isinstance(e.record, MailNotSent)) or seen, what="the record")
        self.assertEqual(loop.saved.outbox, [])
        self.assertIn("this would have gone out:\n[PSMA] ", "\n".join(self.said))


# ---------------------------------------------------------------- D9: the heartbeat

class HeartbeatRules(unittest.TestCase):
    def beat(self, page=(200, "{}"), **kw):
        web = Web({"/push": page})
        self.addCleanup(web.close)
        self.said = []
        cfg = Settings(pass_every=secs(0.1), heartbeat_every=secs(0.2))
        return web, Heartbeat(f"{web.url}/push?token=hush", cfg, self.said.append, **kw)

    def test_every_second_pass(self):
        web, h = self.beat()
        for _ in range(6):
            h.beat()
            time.sleep(0.1)
        self.assertEqual(len(web.asked), 3)
        self.assertEqual(web.asked[0][0], "/push?token=hush")

    def test_a_failed_one_is_tried_on_the_next_pass_and_the_token_is_not_logged(self):
        web, h = self.beat(page=(500, ""))
        h.beat()
        h.beat()
        self.assertEqual(len(web.asked), 2)
        self.assertEqual(self.said, ["heartbeat: HTTP 500"])

    def test_a_watcher_that_hangs_holds_the_loop_for_its_deadline_only(self):
        web, h = self.beat(deadline=0.2)
        web.frozen.add("/push")
        t = time.monotonic()
        h.beat()
        self.assertLess(time.monotonic() - t, 0.4)
        self.assertEqual(self.said, ["heartbeat: no reply within 0.2 s"])


class HeartbeatInTheLoop(WithMachine):
    def test_only_a_finished_pass_sends_one(self):
        with mock.patch("psma_resident.loop.log", quiet):
            loop = self.loop()
            loop.begin()
            time.sleep(0.6)  # the loop is stuck: time passes and no pass ends
            self.assertEqual(self.m.heartbeats, 0)
            with mock.patch("psma_resident.loop.decide", side_effect=ZeroDivisionError):
                with self.assertRaises(ZeroDivisionError):
                    loop.one_pass()
            self.assertEqual(self.m.heartbeats, 0)
            loop.one_pass()
            self.assertEqual(self.m.heartbeats, 1)


# ---------------------------------------------------------------- D8: the command

class Command(WithMachine):
    def psma(self, *args, running=True) -> tuple[int, str]:
        now = datetime.now().astimezone()
        store = Store(self.m.settings.state_dir)
        if running is not None and not store.path.exists():
            s, _ = start(None, now, False, Settings())
            store.save(Saved(s, last_pass=now, clean_stop=not running))
        return self.m.psma(*args)

    def entries(self):
        return handsoff.read(self.m.settings.hands_off_dir)

    def test_refuses_what_is_missing_or_past(self):
        for args, words in (
                (("ha03", "--for", "2h"), "--reason"),
                (("ha03", "--for", "2h", "--reason", " "), "--reason"),
                (("ha03", "--reason", "x"), "needs an end"),
                (("ha03", "--for", "soon", "--reason", "x"), "not a duration"),
                (("ha03", "--for", "0s", "--reason", "x"), "past"),
                (("ha03", "--until", "2020-01-01 10:00", "--reason", "x"), "past"),
                (("ha03", "--until", "tomorrow", "--reason", "x"), "not a time"),
                (("--for", "2h", "--reason", "x"), "on what"),
                (("ha3", "--for", "2h", "--reason", "x"), "invalid choice"),
                (("ha03", "--for", "2h", "--end-now", "--reason", "x"), "not allowed"),
                (("ha03", "--end-now", "--reason", "x"), "no hands-off on ha03"),
                (("ha03", "--list"), "goes alone")):
            with self.subTest(args=args):
                code, said = self.psma("hands-off", *args)
                self.assertEqual(code, 2)
                self.assertIn(words, said)
        self.assertEqual(self.entries(), ())

    def test_works_while_the_loop_is_down_and_says_so(self):
        code, said = self.psma("hands-off", "ha03", "--for", "2h", "--reason", "matter update",
                               running=False)
        self.assertEqual(code, 0)
        self.assertIn("PSMA is not running now. This applies as soon as it starts.", said)
        entry, = self.entries()
        self.assertEqual((entry.scope, entry.reason, entry.end - entry.start),
                         ("ha03", "matter update", timedelta(hours=2)))

    def test_list_and_end_now(self):
        self.psma("hands-off", "all", "--until", "2099-12-30 18:00", "--reason", "rack",
                  running=False)
        self.psma("hands-off", "nut", "--for", "1h", "--reason", "cable")
        _, said = self.psma("hands-off", "--list")
        self.assertIn("all of PSMA: until 2099-12-30 18:00", said)
        self.assertIn("cable", said)
        code, said = self.psma("hands-off", "nut", "--end-now", "--reason", "done")
        self.assertEqual(code, 0)
        self.assertIn("The one on all of PSMA is still in force", said)
        self.assertNotIn("cable", self.psma("hands-off", "--list")[1])
        self.assertEqual(len(self.entries()), 3)  # nothing was edited

    def test_the_loop_picks_it_up_and_the_command_says_so(self):
        process = self.m.start()
        until(lambda: "Answering" in self.m.log, what="the loop")
        code, said = self.psma("hands-off", "nut", "--for", "1h", "--reason", "cable", running=None)
        self.assertEqual((code, said.splitlines()[-1]), (0, "PSMA has seen it."))
        self.assertIn("Hands-off", self.psma("status", running=None)[1])
        process.terminate()
        self.assertEqual(process.wait(15), 0)
        code, said = self.psma("status", running=None)
        self.assertEqual(code, 1)
        self.assertIn("NOT running. It stopped cleanly", said)

    def test_a_folder_it_may_not_write_in(self):
        os.chmod(self.m.settings.hands_off_dir, 0o500)
        code, said = self.psma("hands-off", "nut", "--for", "1h", "--reason", "x")
        os.chmod(self.m.settings.hands_off_dir, 0o700)
        self.assertEqual(code, 2)
        self.assertIn("operators group", said)

    def test_an_entry_that_cannot_be_read_is_named(self):
        bad = pathlib.Path(self.m.settings.hands_off_dir, "bad.json")
        for text in ("{", '{"id": "x", "scope": "ha03", "reason": "", "who": "j", '
                          '"start": "2026-12-28T10:00:00-04:00", '
                          '"end": "2026-12-28T11:00:00-04:00"}'):
            bad.write_text(text)
            said = []
            self.assertEqual(handsoff.read(bad.parent, said.append), ())
            self.assertIn("bad.json cannot be read, so it is NOT in force", said[0])
        self.assertEqual(self.psma("hands-off", "--list")[0], 1)

    def test_a_folder_that_is_missing_is_named(self):
        said = []
        handsoff.read("/none", said.append)
        self.assertEqual(len(said), 1)

    def test_status_shows_what_waits(self):
        folder = pathlib.Path(self.m.settings.state_dir)
        records.append_line(folder / "records.jsonl", state.to_json(change()))
        for _ in range(2):  # the same record twice is one
            records.append_line(folder / "records-rejected.jsonl", {"rec_id": "a", "error": "x"})
        code, said = self.psma("status")
        self.assertEqual(code, 0)
        for words in ("PSMA is running", "Records waiting for Postgres: 1.", "refused them: 1.",
                      "Email is off"):
            self.assertIn(words, said)

    def test_the_real_command_line(self):
        done = subprocess.run([sys.executable, "-m", "psma_resident.cli", "--settings", "/none",
                               "status"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("cannot read /none", done.stderr)

    def test_the_installed_command_loads_only_the_installed_program(self):
        """It runs under sudo, so what lies in the folder it is run in must not be loaded."""
        planted = self.m.folder / "planted" / "psma_resident"
        planted.mkdir(parents=True)
        for name in ("__init__.py", "cli.py"):
            (planted / name).write_text("raise SystemExit('planted')")
        script = (ROOT / "bin/psma").read_text()
        for installed, here in (("/opt/psma-resident", ROOT), ("/usr/bin/python3", sys.executable)):
            self.assertEqual(script.count(installed), 1)
            script = script.replace(installed, f'"{here}"')
        for args in (["status"], ["hands-off", "nut", "--for", "2h", "--reason", "a new cable"]):
            done = subprocess.run(["sh", "-c", script, "psma", "--settings", "/none", *args],
                                  cwd=planted.parent, capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr.count("cannot read /none")), (2, 1),
                             done.stderr)


# ---------------------------------------------------------------- the loop around it all

class LoopEdges(WithMachine):
    def test_a_hands_off_keeps_its_own_id_in_the_records(self):
        """So that reading the same file again, even with a new state, is not a second record."""
        entry = HandsOff.begin(id=str(uuid.uuid4()), scope="nut", reason="x", who="j",
                               now=datetime.now().astimezone(),
                               end=datetime.now().astimezone() + mins(60))
        handsoff.write(self.m.settings.hands_off_dir, entry)
        with mock.patch("psma_resident.loop.log", quiet):
            loop = self.loop()
            loop.begin()
            loop.one_pass()
            loop.recorder.flush(2)
        kept = records.read_lines(loop.recorder.file)[0]
        self.assertEqual([e.rec_id for e in kept if isinstance(e.record, HandsOffEntered)],
                         [entry.id])
        self.assertIs(loop.saved.state.components["nut"].handling, Handling.HANDS_OFF)

    def test_a_damaged_state_file_does_not_stop_it(self):
        path = pathlib.Path(self.m.settings.state_dir, "state.json")
        path.write_text("{")
        said = []
        with mock.patch("psma_resident.loop.log", said.append):
            Loop(self.m.settings, self.m.secrets).begin()
        self.assertTrue(list(path.parent.glob("state-unreadable-*.json")))
        self.assertIsNotNone(Store(path.parent).load())
        self.assertTrue(any("starting without it" in s for s in said))

    def test_systemd_hears_from_it_after_every_pass(self):
        where = str(self.m.folder / "notify")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s, \
                mock.patch.dict(os.environ, NOTIFY_SOCKET=where), \
                mock.patch("psma_resident.loop.log", quiet):
            s.bind(where)
            s.settimeout(2)
            loop = self.loop()
            loop.begin()
            loop.one_pass()
            self.assertEqual(s.recv(100), b"WATCHDOG=1")

    def test_a_wrong_setting_stops_it_with_a_reason_and_no_secret(self):
        env = {**os.environ, "PG_DSN": "hush hush"}
        done = subprocess.run([sys.executable, "-m", "psma_resident.loop", "--settings",
                               str(EXAMPLES / "resident.toml.example")], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 2)
        self.assertIn("PG_DSN is not", done.stderr)
        self.assertNotIn("hush", done.stderr + done.stdout)


class Units(unittest.TestCase):
    def test_nothing_starts_the_repair_socket_but_a_person_or_a_boot(self):
        unit = (ROOT / "systemd/psma-resident.service").read_text()
        pulls = [line for line in unit.splitlines()
                 if line.startswith(("Wants", "Requires", "BindsTo", "Upholds", "Sockets"))]
        self.assertEqual(pulls, ["Wants=network-online.target"])

    def test_examples_hold_no_real_address(self):
        text = "".join(p.read_text() for p in EXAMPLES.iterdir())
        self.assertNotRegex(text, r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
