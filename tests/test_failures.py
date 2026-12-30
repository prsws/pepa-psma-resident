"""The four failure tests of docs/PLAN.md, phase 2, with the real loop and a real SIGKILL.

    1. Kill the process between saving state and acting: no repair or email is lost or doubled.
    2. Stop, freeze and refuse Postgres in turn: the loop's pass time does not change.
    3. Cut a write in half: the next start still reads the file.
    4. Send the repair helper anything other than a listed name: it refuses.

1 to 3 need Docker for Postgres.
"""
import pathlib
import signal
import statistics
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

from psma_resident import records
from psma_resident.loop import Loop
from psma_resident.model import Handling, Status
from psma_resident.state import Store
from tests.stand_ins import Machine, postgres, secs, until

PEANUT = "docker restart -t 30 peanut"


class WithEverything(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pg = postgres()

    def setUp(self):
        self.pg.empty()
        self.m = Machine(self.pg.dsn)
        self.addCleanup(self.m.close)
        self.addCleanup(lambda: self.result_log())

    def result_log(self):
        path = self.m.folder / "loop.log"
        problems = self._outcome.result.failures + self._outcome.result.errors
        if path.exists() and any(t is self for t, _ in problems):
            print(f"\n--- {self.id()}\n{path.read_text()}")

    def saved(self):
        return Store(self.m.settings.state_dir).load()

    def component(self, name="peanut"):
        return self.saved().state.components[name]

    def settled(self):
        """The component answers, and nothing waits to be sent or stored."""
        def look():
            s = self.saved()
            c = s.state.components["peanut"]
            return (c.status is Status.ANSWERING and c.handling is Handling.NORMAL
                    and not s.outbox and not s.records)
        return look

    def restart_and_settle(self, commands):
        """Until this start has seen peanut back, and then long enough for one command more."""
        began = self.m.log.count("PSMA started")
        self.m.start()
        until(lambda: self.m.log.count("PSMA started") > began, what="the second start")
        until(lambda: len(self.m.helper.commands) >= commands, what="the repair")
        until(self.settled(), 15, "peanut to be back")
        time.sleep(1)

    def killed(self, point, *freeze):
        """Start, freeze something once all is well, and wait for the loop to kill itself."""
        process = self.m.start(kill_at=point)
        until(lambda: self.m.log.count("Waiting -> Answering") == 7, what="seven answers")
        self.m.freeze(*freeze)
        self.assertEqual(process.wait(15), -signal.SIGKILL)

    def rows(self, text):
        return self.pg.sql(text)


# ---------------------------------------------------------------- 1

class KilledBetweenSavingAndActing(WithEverything):
    def repair_after(self, point, commands_before, commands_after, slow=None):
        self.m.works.add("peanut")
        if slow:
            (self.m.folder / "slow").write_text(slow)
        self.killed(point, "peanut")
        # The helper outlives the loop, so a command it was starting still runs.
        until(lambda: len(self.m.helper.commands) >= commands_before, what="the command")
        self.assertEqual(self.m.helper.commands, [PEANUT] * commands_before)
        self.restart_and_settle(commands_after)
        self.assertEqual(self.m.helper.commands, [PEANUT] * commands_after)
        self.assertEqual(self.m.mail.caught, [])
        # Every attempt that was started has one end, and the record says what became of it.
        until(lambda: self.rows("SELECT count(*) FROM resident.repair WHERE event = 'started'")
              == self.rows("SELECT count(*) FROM resident.repair WHERE event = 'finished'"))
        return [o for o, in self.rows("SELECT coalesce(output, '') FROM resident.repair "
                                      "WHERE event = 'finished' ORDER BY id")]

    def test_repair_decided_but_not_saved(self):
        self.repair_after("repair decided, not saved", 0, 1)

    def test_repair_saved_but_not_asked_for(self):
        """The point the plan names. The command never ran, so the attempt is given back."""
        self.assertEqual(self.repair_after("repair saved, not asked for", 0, 1),
                         ["never ran: PSMA stopped first", "done as asked"])
        self.assertEqual(self.rows("SELECT attempt FROM resident.repair WHERE event = 'started'"),
                         [(1,), (1,)])

    def test_repair_still_running(self):
        """As on the real machine, the command (90 s at most) ends within the grace (3 min).
        If one ever did not, the helper refuses a second: test_edges.RepairReplies."""
        self.m.settings = replace(self.m.settings, grace_after_restart=secs(1.5))
        self.assertEqual(self.repair_after("repair running", 1, 1, slow="0.6"),
                         ["PSMA restarted"])

    def test_repair_finished_but_its_result_not_saved(self):
        self.assertEqual(self.repair_after("repair finished, result not saved", 1, 1),
                         ["done as asked"])

    def test_a_hands_off_made_meanwhile_stops_the_repair_that_never_ran(self):
        self.killed("repair saved, not asked for", "peanut")
        self.m.psma("hands-off", "peanut", "--for", "1h", "--reason", "x")
        self.m.start()
        until(lambda: self.component().handling is Handling.HANDS_OFF, what="the hands-off")
        time.sleep(1)
        self.assertEqual(self.m.helper.commands, [])

    def email_after(self, point, emails_before):
        self.killed(point, "peanut", "nut")
        self.assertEqual(len(self.m.mail.caught), emails_before)
        self.m.start()
        until(lambda: self.m.mail.caught and not self.saved().outbox, 15, "the email")
        time.sleep(1)  # long enough for a second one
        self.assertEqual(self.m.helper.commands, [])
        return [m["Message-ID"] for m in self.m.mail.caught]

    def test_email_saved_but_not_sent(self):
        """The point the plan names."""
        self.assertEqual(len(self.email_after("email saved, not sent", 0)), 1)
        until(lambda: self.rows("SELECT event FROM resident.alert ORDER BY id")
              == [("queued",), ("sent",)], what="both records")
        self.assertEqual(self.rows("SELECT count(DISTINCT mail_id) FROM resident.alert"), [(1,)])

    def test_email_taken_by_the_server_but_not_saved(self):
        """The one case SMTP leaves open. It comes twice, with the same Message-ID."""
        ids = self.email_after("email taken by the server, not saved", 1)
        self.assertEqual((len(ids), len(set(ids))), (2, 1))

    def records_after(self, point):
        self.killed(point, "peanut", "nut")
        self.m.start()
        until(lambda: self.rows("SELECT 1 FROM resident.alert WHERE event = 'sent'")
              and not self.saved().records, 15, "the records")
        self.assertEqual(self.rows(
            "SELECT component, new_handling, count(*) FROM resident.handling_change "
            "WHERE new_handling = 'Alerted' GROUP BY 1, 2 ORDER BY 1"),
            [("nut", "Alerted", 1), ("peanut", "Alerted", 1)])
        self.assertEqual(self.rows("SELECT event, count(*) FROM resident.alert GROUP BY 1 "
                                   "ORDER BY 1"), [("queued", 1), ("sent", 1)])
        self.assertEqual(len(self.m.mail.caught), 1)

    def test_records_saved_but_not_handed_over(self):
        self.records_after("records saved, not handed over")

    def test_records_committed_but_not_settled(self):
        self.records_after("records committed, not settled")


# ---------------------------------------------------------------- 2

class PostgresInTrouble(WithEverything):
    """Pass time: from one pass to the next, and what a pass does after the questions."""

    def setUp(self):
        super().setUp()
        self.passes, self.work = [], []
        real_pass = Loop.one_pass

        def one_pass(loop):
            began = time.monotonic()
            answered = []
            real_ask = loop.prober.ask_all
            with mock.patch.object(loop.prober, "ask_all", lambda: (
                    real_ask(), answered.append(time.monotonic()))[0]):
                real_pass(loop)
            self.passes.append(began)
            self.work.append(time.monotonic() - answered[0])
        for patch in (mock.patch.object(Loop, "one_pass", one_pass),
                      mock.patch("psma_resident.loop.log", lambda _: None)):
            patch.start()
            self.addCleanup(patch.stop)

    def watch(self, loop):
        """An outage with something to record, repair and email. Returns what was measured."""
        self.passes.clear()
        self.work.clear()
        restarts, mails, beats = (len(self.m.helper.commands), len(self.m.mail.caught),
                                  self.m.heartbeats)
        self.m.freeze("peanut")
        time.sleep(2.5)
        got = {"repairs": len(self.m.helper.commands) - restarts,
               "emails": len(self.m.mail.caught) - mails, "heartbeats": self.m.heartbeats - beats}
        self.m.revive("peanut")
        until(lambda: loop.saved.state.components["peanut"].handling is Handling.NORMAL)
        until(lambda: not loop.saved.outbox, what="the \"it's back\" email to leave")
        until(lambda: not loop.saved.state.components["peanut"].attempts, what="its attempts")
        gaps = [b - a for a, b in zip(self.passes, self.passes[1:])]
        return got, gaps, list(self.work)

    def test_stop_freeze_and_refuse_in_turn(self):
        # Each outage is a new one: attempts come back at once, and nothing is "silent again".
        loop = Loop(replace(self.m.settings, healthy_time=secs(0.3),
                            silent_again_within=secs(0.01)), self.m.secrets)
        thread = threading.Thread(target=loop.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (loop.stop(), thread.join(30)))
        until(lambda: self.passes, what="the first pass")
        every = self.m.settings.pass_every.total_seconds()
        # Postgres itself is one of the seven. Under a hands-off its own silence sends nothing,
        # so what is counted below is only what is done about peanut.
        self.m.psma("hands-off", "postgres", "--for", "1h", "--reason", "test")
        nothing = lambda: None  # noqa: E731
        measured = {}
        for name, fail, restore in (("up", nothing, nothing),
                                    ("stopped", self.pg.stop, self.pg.start),
                                    ("frozen", self.pg.freeze, self.pg.unfreeze),
                                    ("refused", self.pg.refuse, self.pg.accept)):
            fail()
            try:
                measured[name] = self.watch(loop)
            finally:
                restore()
        for name, (got, gaps, work) in measured.items():
            print(f"\n  Postgres {name:<8} pass every {statistics.median(gaps):.3f} s "
                  f"(longest {max(gaps):.3f}), work after the questions "
                  f"{1000 * statistics.median(work):.1f} ms (longest {1000 * max(work):.1f}), "
                  f"{got}", end="")
            with self.subTest(postgres=name):
                self.assertAlmostEqual(statistics.median(gaps), every, delta=every * 0.05)
                self.assertLess(max(gaps), every * 1.5)
                self.assertLess(statistics.median(work), 0.05)
                self.assertEqual((got["repairs"], got["emails"]), (2, 1))
                self.assertGreaterEqual(got["heartbeats"], 5)
        # And nothing was lost on the way: four outages of peanut, in order.
        until(lambda: not loop.saved.records and loop.recorder.flush(1)
              and not records.read_lines(loop.recorder.file)[0], 15, "the file to be emptied")
        self.assertEqual(self.rows("SELECT new_status FROM resident.status_change WHERE "
                                   "component = 'peanut' ORDER BY id"),
                         [("Answering",)] + [("Silent",), ("Answering",)] * 4)

    def test_hands_off_counts_and_handling_survive_without_postgres(self):  # §3
        self.pg.stop()
        self.addCleanup(self.pg.start)
        process = self.m.start()
        until(lambda: self.m.log.count("Waiting -> Answering") == 6, what="six answers")
        self.m.psma("hands-off", "postgres", "--for", "1h", "--reason", "x")
        self.m.freeze("peanut")
        until(lambda: self.component().handling is Handling.ALERTED, 15, "the alert")
        until(lambda: not self.saved().outbox, what="the email to leave")
        process.kill()
        process.wait()
        self.m.start()
        until(lambda: self.m.log.count("PSMA started") >= 6, what="the second start")
        time.sleep(1.5)
        after = self.saved().state.components
        self.assertEqual((after["peanut"].handling, len(after["peanut"].attempts)),
                         (Handling.ALERTED, 2))
        self.assertIs(after["postgres"].handling, Handling.HANDS_OFF)
        self.assertEqual((len(self.m.mail.caught), len(self.m.helper.commands)), (1, 2))


# ---------------------------------------------------------------- 3

class WriteCutInHalf(WithEverything):  # every byte: test_edges.CutInHalf
    def test_killed_half_way_through_state_json(self):
        self.m.works.add("peanut")
        self.killed("half of state.json written", "peanut")
        half = pathlib.Path(self.m.settings.state_dir, ".state.json.new")
        self.assertTrue(half.exists())
        self.assertIs(self.component().status, Status.ANSWERING)  # the pass before
        self.restart_and_settle(1)
        self.assertEqual(self.m.helper.commands, [PEANUT])
        self.assertNotIn("starting without it", self.m.log)

    def test_records_file_cut_while_postgres_was_down(self):
        self.pg.refuse()
        self.addCleanup(self.pg.accept)
        process = self.m.start()
        until(lambda: self.m.log.count("Waiting -> Answering") == 7, what="seven answers")
        file = pathlib.Path(self.m.settings.state_dir, "records.jsonl")
        until(lambda: len(records.read_lines(file)[0]) >= 8, what="eight records")
        process.kill()
        process.wait()
        kept = len(records.read_lines(file)[0]) - 1
        file.write_bytes(file.read_bytes()[:-40])
        self.pg.accept()
        self.m.start()
        until(lambda: file.read_bytes() == b"" and not self.saved().records, 15, "the copy")
        self.assertGreaterEqual(self.rows("SELECT (SELECT count(*) FROM resident.run) + "
                                          "(SELECT count(*) FROM resident.status_change)")[0][0],
                                kept)
        self.assertEqual(records.set_aside_count(self.m.settings.state_dir), 1)


# ---------------------------------------------------------------- 4

class HelperRefuses(unittest.TestCase):
    def test_anything_but_a_listed_name(self):
        m = Machine(mail=False)
        self.addCleanup(m.close)
        for request in (b"", b"\n", b"ha04", b"HA03", b" ha03", b"ha03 ", b"ha03\n\n", b"ha03\r\n",
                        b"ha03\nnut\n", b"ha03 nut", b"ha03;reboot", b"ha03-matter", b"psma-pg",
                        b"nut-server.service", b"nut.target", b"all", b"--help", b"../ha03",
                        b"/usr/bin/docker restart ha03", b"$(reboot)", b"ha03\0", b"\xff\xfe",
                        b'{"component": "ha03"}', b"ha03" * 5000):
            with self.subTest(request=request[:40]):
                self.assertEqual(set(m.helper.ask(request)), {"refused"})
        self.assertIn("in time", m.helper.ask(b"ha03", finish=False)["refused"])
        self.assertEqual(m.helper.commands, [])
        self.assertFalse(list(m.folder.glob("marks/*.json")))
        self.assertEqual(m.helper.ask(b"ha03\n")["exit_code"], 0)  # it was listening all along


if __name__ == "__main__":
    unittest.main()
