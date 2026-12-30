"""Records against a real Postgres 18, in a throwaway container (§3, §10.38, §10.39, D6)."""
import pathlib
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta
from unittest import mock

from psma_resident import probes, records, state
from psma_resident.model import (Handling, HandlingChange, HandsOff, HandsOffEntered, MailKind,
                                 MailNotSent, MailQueued, MailSent, RepairFinished,
                                 RepairStarted, RunGap, RunStarted, RunStopped, Status,
                                 StatusChange)
from psma_resident.records import Recorder
from psma_resident.state import Entry
from tests.stand_ins import TABLES, postgres
from tests.world import HOME, mins

T0 = datetime(2026, 12, 28, 10, 0, tzinfo=HOME)


def entry(record, rec_id=None) -> Entry:
    return Entry(rec_id or str(uuid.uuid4()), record)


def change(n: int, fact=None) -> Entry:
    return entry(StatusChange(T0 + mins(n), "nut", Status.ANSWERING, Status.SILENT,
                              fact or f"fact {n}"))


class WithPostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pg = postgres()

    def setUp(self):
        self.pg.empty()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.said = pathlib.Path(folder.name), []

    def recorder(self, dsn=None, deadline=5.0):
        return Recorder(dsn or self.pg.dsn, self.folder, log=self.said.append, deadline=deadline)

    def give(self, recorder, *entries) -> set[str]:
        recorder.submit(entries)
        self.assertTrue(recorder.flush(15))
        return recorder.take_settled()

    def facts(self):
        return [f for f, in self.pg.sql("SELECT fact FROM resident.status_change ORDER BY id")]

    def in_file(self):
        return [e.record.fact for e in records.read_lines(self.folder / "records.jsonl")[0]]


class Tables(WithPostgres):
    def test_every_kind_of_record_has_its_row(self):
        off = HandsOff(str(uuid.uuid4()), "nut", "cable", "jose", T0, T0 + mins(60))
        mail_id = str(uuid.uuid4())
        kinds = [RunStarted(T0, True), RunStopped(T0), RunGap(T0, T0 - mins(9), False, True),
                 StatusChange(T0, "nut", Status.WAITING, Status.SILENT, "x"),
                 HandlingChange(T0, "nut", Handling.NORMAL, Handling.REPAIRING, "x"),
                 RepairStarted(T0, "nut", 1), RepairFinished(T0, "nut", 1, 0, "ok", 21.3),
                 RepairFinished(T0, "nut", 2, None, "no result"),
                 HandsOffEntered(T0, off, None),
                 MailQueued(T0, MailKind.CANNOT_SAVE, (), "s"),
                 MailSent(T0, mail_id, MailKind.SEVERAL, ("nut", "ha03"), "s"),
                 MailNotSent(T0, MailKind.BACK, ("nut",), "s")]
        self.assertEqual({type(k) for k in kinds}, set(state.Record.__args__))
        entries = [entry(k) for k in kinds]
        self.assertEqual(self.give(self.recorder(), *entries), {e.rec_id for e in entries})
        self.assertEqual({t: self.pg.sql(f"SELECT count(*) FROM resident.{t}")[0][0]
                          for t in TABLES},
                         {"run": 3, "status_change": 1, "handling_change": 1, "repair": 3,
                          "hands_off": 1, "alert": 3})
        self.assertEqual(self.pg.sql("SELECT ts, component, attempt, exit_code, seconds::float, "
                                     "output FROM resident.repair WHERE exit_code = 0"),
                         [(T0, "nut", 1, 0, 21.3, "ok")])
        self.assertEqual(self.pg.sql("SELECT mail_id, components FROM resident.alert "
                                     "WHERE event = 'sent'"), [(mail_id, ["nut", "ha03"])])
        self.assertEqual(self.said, [])

    def test_repairs_and_hands_offs_are_apart(self):  # §5
        columns = dict(self.pg.sql(
            "SELECT table_name::text, array_agg(column_name::text) FROM information_schema.columns"
            " WHERE table_schema = 'resident' GROUP BY 1"))
        self.assertEqual(set(columns), set(TABLES))
        self.assertNotIn("reason", columns["repair"])
        self.assertNotIn("attempt", columns["hands_off"])

    def test_nothing_can_be_edited_or_removed(self):  # §3
        self.give(self.recorder(), change(1))
        for table in TABLES:
            for text in (f"UPDATE resident.{table} SET ts = now()", f"DELETE FROM resident.{table}",
                         f"TRUNCATE resident.{table}", f"DROP TABLE resident.{table}"):
                with self.subTest(text=text), self.assertRaisesRegex(
                        Exception, "permission denied|must be owner"):
                    self.pg.sql(text, dsn=self.pg.dsn)
        self.assertEqual(self.facts(), ["fact 1"])


class Failover(WithPostgres):
    def through(self, fail, restore, deadline=5.0):
        """Records before, during and after a failure: all there, in order, once."""
        r = self.recorder(deadline=deadline)
        self.give(r, change(1))
        self.assertFalse((self.folder / "records.jsonl").exists())  # §10.39: only on failure
        fail()
        try:
            for n in (2, 3):
                self.assertEqual(len(self.give(r, change(n))), 1)
            self.assertEqual(self.in_file(), ["fact 2", "fact 3"])  # the one that failed is first
        finally:
            restore()
        self.assertEqual(self.give(r), set())  # the nudge that every pass gives
        self.assertEqual(self.facts(), ["fact 1", "fact 2", "fact 3"])
        self.assertEqual((self.folder / "records.jsonl").read_bytes(), b"")
        self.give(r, change(4))
        self.assertEqual(self.facts()[-1], "fact 4")
        self.assertEqual(self.in_file(), [])

    def test_stopped(self):
        self.through(self.pg.stop, self.pg.start)

    def test_frozen(self):
        self.through(self.pg.freeze, self.pg.unfreeze, deadline=0.5)

    def test_login_refused(self):
        self.through(self.pg.refuse, self.pg.accept)

    def test_a_record_waits_its_turn_behind_the_file(self):
        records.append_line(self.folder / "records.jsonl", state.to_json(change(1)))
        self.give(self.recorder(), change(2))
        self.assertEqual(self.facts(), ["fact 1", "fact 2"])

    def test_a_crash_after_the_commit_stores_nothing_twice(self):
        file, entries = self.folder / "records.jsonl", [change(n) for n in range(3)]
        for e in entries:
            records.append_line(file, state.to_json(e))
        before = file.read_bytes()
        self.give(self.recorder())
        file.write_bytes(before)  # as if it had not been emptied
        self.give(self.recorder(), entries[2], change(3))  # and state.json still had one
        self.assertEqual(self.facts(), [f"fact {n}" for n in range(4)])

    def test_a_long_file_goes_in_order(self):
        file = self.folder / "records.jsonl"
        file.write_text("".join(state.json.dumps(state.to_json(change(n))) + "\n"
                                for n in range(1203)))
        self.give(self.recorder())
        self.assertEqual(self.facts(), [f"fact {n}" for n in range(1203)])

    def test_a_line_cut_in_half_is_kept_aside(self):
        file = self.folder / "records.jsonl"
        records.append_line(file, state.to_json(change(1)))
        with open(file, "ab") as f:
            f.write(b'{"rec_id": "0f')
        self.give(self.recorder(), change(2))
        self.assertEqual(self.facts(), ["fact 1", "fact 2"])
        self.assertEqual(records.set_aside_count(self.folder), 1)
        self.assertEqual(file.read_bytes(), b"")

    def test_a_disk_that_refuses_the_file_loses_nothing(self):
        r, e = self.recorder("host=127.0.0.1 port=1 dbname=x user=x"), change(1)
        with mock.patch.object(records, "append_line", side_effect=OSError(28, "full")):
            self.assertEqual(self.give(r, e), set())  # so it stays in state.json
        self.assertEqual(r.problem, state.Problem.DISK_FULL)
        r.dsn = self.pg.dsn
        self.assertEqual(self.give(r), {e.rec_id})
        self.assertIsNone(r.problem)


class Refused(WithPostgres):  # D6 [R]
    def test_one_bad_record_does_not_block_the_others(self):
        bad = [change(1, "a\0b"), change(2, "\ud800"), Entry("not-a-uuid", change(3).record),
               entry(RepairStarted(T0, "nut", 10 ** 12))]
        self.give(self.recorder(), change(0), *bad, change(9))
        self.assertEqual(self.facts(), ["fact 0", "fact 9"])
        self.assertEqual(records.set_aside_count(self.folder), 4)
        self.assertFalse((self.folder / "records.jsonl").exists())
        for line in (self.folder / "records-rejected.jsonl").read_text().splitlines():
            self.assertTrue(state.json.loads(line)["error"])

    def test_a_missing_table(self):
        self.pg.sql("ALTER TABLE resident.run RENAME TO gone")
        self.addCleanup(self.pg.sql, "ALTER TABLE resident.gone RENAME TO run")
        self.give(self.recorder(), entry(RunStarted(T0, False)), change(1))
        self.assertEqual((self.facts(), records.set_aside_count(self.folder)), (["fact 1"], 1))

    def test_a_read_only_postgres_is_a_failure_and_not_a_refusal(self):
        self.pg.sql("ALTER ROLE psma_resident SET default_transaction_read_only = on")
        self.addCleanup(self.pg.sql, "ALTER ROLE psma_resident RESET default_transaction_read_only")
        self.give(self.recorder(), change(1))
        self.assertEqual((self.in_file(), records.set_aside_count(self.folder)), (["fact 1"], 0))


class AskingPostgres(WithPostgres):  # §2, D2
    def ask(self, dsn=None, seconds=3.0):
        return probes.ask_postgres(dsn or self.pg.dsn, probes.Line(seconds))

    def test_it_answers(self):
        got = self.ask()
        self.assertTrue(got.at and not got.login_rejected)
        self.assertLess(datetime.now().astimezone() - got.at, timedelta(seconds=5))

    def test_a_wrong_password_and_a_refused_login_are_answers(self):
        self.assertTrue(self.ask(self.pg.dsn.replace("test-only", "wrong")).login_rejected)
        self.pg.refuse()
        self.addCleanup(self.pg.accept)
        self.assertTrue(self.ask().login_rejected)

    def test_frozen_is_silence_within_the_deadline(self):
        self.pg.freeze()
        self.addCleanup(self.pg.unfreeze)
        started = datetime.now()
        with self.assertRaises(TimeoutError):
            self.ask(seconds=0.5)
        self.assertLess(datetime.now() - started, timedelta(seconds=1))


if __name__ == "__main__":
    unittest.main()
