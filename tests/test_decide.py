"""One test per rule, with a fake clock. Run from the repo root:

    python3 -m unittest discover -t . -s tests -v

Class names carry the section they prove: "§" is the design description (final draft) or the
exploration page (§10.x); "D" is docs/DESIGN.md.
"""
import copy
import itertools
import unittest
from datetime import datetime, timedelta

from psma_resident.config import Settings
from psma_resident.decide import decide, start
from psma_resident.model import (ALL, COMPONENTS, Handling, HandlingChange, HandsOff,
                                 HandsOffEntered, Mail, MailKind, MailQueued, Problem, Repair,
                                 RepairFinished, RepairStarted, RunStarted, Seen, Status,
                                 StatusChange)
from tests.world import HOME, World, mins, secs

T0 = datetime(2026, 12, 28, 10, 0, tzinfo=HOME)
N, R, A, H = Handling.NORMAL, Handling.REPAIRING, Handling.ALERTED, Handling.HANDS_OFF
W, OK, S = Status.WAITING, Status.ANSWERING, Status.SILENT
DAY = timedelta(hours=24)


class Rules(unittest.TestCase):
    def world(self, **kw):
        kw.setdefault("settled", True)
        w = World(T0, **kw)
        w.t0 = w.now
        return w

    def after(self, w, kind, component=None):
        """Seconds from w.t0 to each action of this kind."""
        return [int((at - w.t0).total_seconds()) for at, _ in w.seen(kind, component) if at > w.t0]

    def mails(self, w):
        return [a.kind for at, a in w.seen(Mail) if at > w.t0]

    def alerted(self, w, *names):
        """Make these components Alerted (repairs do not help), then set t0 to now."""
        w.stop(*(p for n in names for p in COMPONENTS[n].parts))
        w.run(mins(20))
        for n in names:
            self.assertEqual(w.handling(n), A)
        w.t0 = w.now
        return w


# ---------------------------------------------------------------- the function itself

class PureFunction(Rules):
    def test_decide_does_not_change_what_it_is_given(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(5))
        before = copy.deepcopy(w.state)
        decide(w.state, Seen(), w.now + mins(10), w.settings)
        self.assertEqual(w.state, before)

    def test_same_input_same_output(self):
        w = self.world()
        now = w.now + mins(10)
        self.assertEqual(decide(w.state, Seen(), now, w.settings),
                         decide(w.state, Seen(), now, w.settings))

    def test_records_come_before_the_things_to_do(self):
        w = self.world()
        w.stop("nut", "peanut")
        w.run(mins(4))
        kinds = [isinstance(a, (Repair, Mail)) for at, a in w.log if at == w.log[-1][0]]
        self.assertEqual(kinds, sorted(kinds))

    def test_a_quiet_pass_produces_nothing(self):
        w = self.world()
        w.run(mins(60))
        self.assertEqual([a for at, a in w.log if at > w.t0], [])


# ---------------------------------------------------------------- §2

class TwoPartsOneComponent(Rules):  # §2, §10.33
    def test_seven_components(self):
        self.assertEqual(list(COMPONENTS), ["ha03", "llmfm", "postgres", "uptime-kuma", "nut",
                                            "peanut", "ups-logger"])

    def test_silent_when_either_part_is(self):
        for part, other in (("ha03", "ha03-matter"), ("ha03-matter", "ha03")):
            with self.subTest(part=part):
                w = self.world()
                w.stop(part)
                w.run(mins(3))
                self.assertEqual(w.status("ha03"), S)
                fact = w.seen(StatusChange, "ha03")[-1][1].fact
                self.assertIn(f"{part}:", fact)
                self.assertNotIn(f"{other}:", fact)

    def test_both_silent_is_one_component_and_one_repair(self):
        w = self.world()
        w.stop("ha03", "ha03-matter")
        w.run(mins(4))
        self.assertEqual([a.component for _, a in w.seen(Repair)], ["ha03"])
        self.assertEqual(self.mails(w), [])

    def test_ha03_is_first(self):
        self.assertEqual(COMPONENTS["ha03"].parts, ("ha03", "ha03-matter"))

    def test_answers_that_never_coincide_are_not_an_answer(self):
        w = self.world()
        for _ in range(4):
            w.stop("ha03"); w.revive("ha03-matter"); w.run(secs(30))
            w.stop("ha03-matter"); w.revive("ha03"); w.run(secs(30))
        self.assertEqual(w.status("ha03"), S)


# ---------------------------------------------------------------- §4: status

class StatusRules(Rules):
    def test_silent_after_three_minutes_not_before(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(179))
        self.assertEqual(w.status("nut"), OK)
        w.run(secs(1))
        self.assertEqual(w.status("nut"), S)

    def test_five_missed_questions_are_forgiven(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(150))
        w.revive("nut")
        w.run(mins(10))
        self.assertEqual(self.after(w, StatusChange), [])

    def test_waiting_ends_with_an_answer(self):
        w = World(T0, after_boot=True)
        self.assertEqual({c.status for c in w.state.components.values()}, {W})
        w.run(secs(0))
        self.assertEqual({c.status for c in w.state.components.values()}, {OK})

    def test_grace_after_a_boot_is_ten_minutes(self):
        w = World(T0, after_boot=True)
        w.stop("ha03")
        w.run(secs(599))
        self.assertEqual((w.status("ha03"), w.handling("ha03")), (W, N))
        w.run(secs(1))
        self.assertEqual(w.status("ha03"), S)

    def test_grace_after_a_restart_of_psma_is_three_minutes(self):
        w = World(T0)
        w.stop("ha03")
        w.run(secs(179))
        self.assertEqual(w.status("ha03"), W)
        w.run(secs(1))
        self.assertEqual(w.status("ha03"), S)

    def test_every_change_is_recorded_with_its_fact(self):
        w = self.world()
        w.stop("nut", detail="connection refused")
        w.run(mins(3))
        w.revive("nut")
        w.run(mins(1))
        changes = [a for at, a in w.seen(StatusChange, "nut") if at > w.t0]
        self.assertEqual([(c.old, c.new) for c in changes], [(OK, S), (S, OK)])
        self.assertIn("connection refused", changes[0].fact)

    def test_a_reported_time_counts_from_that_time(self):  # D2 [R]
        w = self.world()
        w.freeze_report("llmfm")
        w.run(secs(179))
        self.assertEqual(w.status("llmfm"), OK)
        w.run(secs(1))
        self.assertEqual(w.status("llmfm"), S)

    def test_the_older_of_two_reported_times_counts(self):
        w = self.world()
        w.freeze_report("ha03-matter")
        w.run(mins(3))
        self.assertEqual(w.status("ha03"), S)

    def test_an_old_reported_time_is_not_an_answer_at_startup(self):
        w = World(T0)
        w.reports["ups-logger"] = T0 - mins(30)
        w.run(mins(2))
        self.assertEqual(w.status("ups-logger"), W)

    def test_a_reported_time_in_the_future_does_not_hide_silence(self):
        w = self.world()
        w.reports["llmfm"] = w.now + mins(60)
        w.run(secs(30))
        w.stop("llmfm")
        w.run(mins(3))
        self.assertEqual(w.status("llmfm"), S)


class OnlyListedWays(Rules):  # §4, both tables
    STATUS = {(W, OK), (W, S), (OK, S), (S, OK)}
    HANDLING = {(N, R), (N, A), (N, H),          # goes silent; several in one pass; a person
                (R, N), (R, A), (R, H),
                (A, N), (A, H),
                (H, N), (H, R), (H, A)}          # end time, onto a component that is silent

    def test_no_other_way_out_in_any_mix_of_events(self):
        """Three components, every mix of stop, answer and hands-off, one event each 4 min."""
        events = list(itertools.product(("nut", "peanut", "ha03"), ("stop", "revive", "off")))
        ways_s, ways_h = set(), set()
        for script in itertools.product(events, repeat=3):
            w = self.world()
            for name, what in script:
                if what == "off":
                    w.hands_off(name, lasts=mins(6))
                else:
                    getattr(w, what)(name)
                w.run(mins(4))
            w.run(mins(25))
            ways_s |= {(a.old, a.new) for _, a in w.seen(StatusChange)}
            ways_h |= {(a.old, a.new) for _, a in w.seen(HandlingChange)}
        self.assertLessEqual(ways_s, self.STATUS)
        self.assertLessEqual(ways_h, self.HANDLING)

    def test_every_handling_change_has_a_reason(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(20))
        w.revive("nut")
        w.run(mins(5))
        self.assertEqual([(a.old, a.new) for _, a in w.seen(HandlingChange)],
                         [(N, R), (R, A), (A, N)])
        self.assertTrue(all(a.reason for _, a in w.seen(HandlingChange)))


# ---------------------------------------------------------------- §5: repair

class OneIsRepaired(Rules):
    def test_one_silent_component_is_repaired_at_once(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(3))
        self.assertEqual(self.after(w, Repair), [180])
        self.assertEqual(w.handling("nut"), R)
        self.assertEqual(self.mails(w), [])

    def test_a_repair_that_works_sends_no_email(self):
        w = self.world()
        w.works["nut"] = secs(5)
        w.stop("nut")
        w.run(mins(30))
        self.assertEqual(len(self.after(w, Repair)), 1)
        self.assertEqual((w.status("nut"), w.handling("nut")), (OK, N))
        self.assertEqual(self.mails(w), [])

    def test_each_attempt_is_recorded_start_and_finish(self):
        w = self.world()
        w.works["nut"] = secs(5)
        w.stop("nut")
        w.run(mins(5))
        started, finished = w.seen(RepairStarted), w.seen(RepairFinished)
        self.assertEqual([(a.component, a.number) for _, a in started], [("nut", 1)])
        self.assertEqual([(a.number, a.exit_code) for _, a in finished], [(1, 0)])


class SeveralAreNot(Rules):  # §5, §10.34
    def test_two_together_one_email_no_repair(self):
        w = self.world()
        w.stop("nut", "peanut")
        w.run(mins(20))
        self.assertEqual(self.after(w, Repair), [])
        self.assertEqual(self.mails(w), [MailKind.SEVERAL])
        self.assertEqual(w.seen(Mail)[0][1].components, ("nut", "peanut"))
        self.assertEqual((w.handling("nut"), w.handling("peanut")), (A, A))

    def test_all_seven_is_still_one_email(self):
        w = self.world()
        w.stop(*(p for c in COMPONENTS.values() for p in c.parts))
        w.run(mins(20))
        self.assertEqual(self.mails(w), [MailKind.SEVERAL])
        self.assertEqual(len(w.seen(Mail)[0][1].components), 7)

    def test_several_still_silent_when_the_grace_ends(self):
        w = World(T0, after_boot=True)
        w.t0 = w.now
        w.stop("nut", "peanut")
        w.run(mins(30))
        self.assertEqual(self.after(w, Mail), [600])
        self.assertEqual(self.after(w, Repair), [])

    def test_a_second_one_mid_repair_stops_repairs(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(2))
        w.stop("peanut")
        w.run(mins(20))
        # nut is silent at 180 s and is held 90 s because peanut is missing its questions;
        # peanut only turns silent at 300 s.
        self.assertEqual(self.after(w, Repair), [270])
        self.assertEqual(self.after(w, Mail), [300])
        self.assertEqual((w.handling("nut"), w.handling("peanut")), (A, A))
        # the command already running is left to finish, and its result is recorded
        self.assertEqual(len(w.seen(RepairFinished)), 1)


class WaitForOthers(Rules):  # D4 [R]
    def test_staggered_failures_are_caught(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(60))
        w.stop("peanut")
        w.run(mins(10))
        self.assertEqual(self.after(w, Repair), [])
        self.assertEqual(self.after(w, Mail), [240])

    def test_the_repair_goes_ahead_when_the_other_answers(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(150))
        w.stop("peanut")
        w.run(secs(60))
        w.revive("peanut")
        w.run(secs(30))
        self.assertEqual(self.after(w, Repair), [240])

    def test_ninety_seconds_at_most(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(150))
        w.stop("peanut")
        w.run(secs(120))
        self.assertEqual(self.after(w, Repair), [270])

    def test_only_before_the_first_repair_of_an_outage(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(200))
        self.assertEqual(self.after(w, Repair), [180])
        w.stop("peanut")
        w.run(secs(90))    # second attempt is due while peanut misses, before it is silent
        self.assertEqual(self.after(w, Repair), [180, 270])

    def test_alerted_and_hands_off_components_are_not_waited_for(self):
        w = self.alerted(self.world(), "peanut")
        w.hands_off("llmfm", lasts=mins(60))
        w.stop("llmfm")
        w.run(mins(5))
        w.t0 = w.now
        w.stop("nut")
        w.run(mins(4))
        self.assertEqual(self.after(w, Repair, "nut"), [180])


    def test_a_hands_off_component_that_has_just_stopped_is_not_waited_for(self):
        w = self.world()
        w.hands_off("llmfm", lasts=mins(60))
        w.stop("nut")
        w.run(secs(90))
        w.stop("llmfm")
        w.run(secs(120))
        self.assertEqual(self.after(w, Repair), [180])


class LateOnesJoin(Rules):  # D4, decided by José at the phase 1 gate, 28 Dec 2026
    def test_one_that_turns_silent_just_after_joins_the_email(self):
        w = self.world()
        w.stop("nut", "peanut")
        w.run(secs(40))
        w.stop("llmfm")                     # last answer at 30 s, silent at 210 s
        w.run(mins(30))
        self.assertEqual(self.after(w, Mail), [210])
        self.assertEqual(w.seen(Mail)[0][1].components, ("llmfm", "nut", "peanut"))
        self.assertEqual(self.after(w, Repair), [])
        self.assertEqual(w.handling("llmfm"), A)

    def test_nobody_missing_means_no_delay(self):
        w = self.world()
        w.stop("nut", "peanut")
        w.run(mins(5))
        self.assertEqual(self.after(w, Mail), [180])

    def test_the_email_goes_when_the_missing_one_answers(self):
        w = self.world()
        w.stop("nut", "peanut")
        w.run(secs(100))
        w.stop("llmfm")
        w.run(secs(100))
        w.revive("llmfm")
        w.run(mins(5))
        self.assertEqual(self.after(w, Mail), [210])
        self.assertEqual(w.seen(Mail)[0][1].components, ("nut", "peanut"))

    def test_ninety_seconds_at_most_however_many_are_late(self):
        w = self.world()
        w.stop("nut", "peanut")
        for name, wait in (("llmfm", 50), ("uptime-kuma", 60), ("postgres", 60)):
            w.run(secs(wait))
            w.stop(name)                    # silent at 210, 270 and 330 s
        w.run(secs(110))
        self.assertEqual(self.after(w, Mail), [270])
        self.assertEqual(w.seen(Mail)[0][1].components, ("llmfm", "uptime-kuma", "nut", "peanut"))
        self.assertEqual(self.after(w, Repair), [])

    def test_no_new_repair_starts_during_the_hold(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(181))                    # attempt 1 at 180 s, attempt 2 would be at 270 s
        w.stop("peanut")                    # silent at 360 s
        w.run(secs(100))
        w.stop("llmfm")                     # last answer at 270 s, silent at 450 s
        w.run(mins(10))
        self.assertEqual(self.after(w, Mail), [450])
        self.assertTrue(all(t < 360 for t in self.after(w, Repair)))

    def test_back_to_one_during_the_hold_is_one_silent_component(self):
        w = self.world()
        w.works["nut"] = secs(5)
        w.stop("nut", "peanut")
        w.run(secs(100))
        w.stop("llmfm")
        w.run(secs(85))                     # held since 180 s
        w.revive("peanut", "llmfm")
        w.run(mins(10))
        self.assertEqual([a.component for _, a in w.seen(Repair)], ["nut"])
        self.assertEqual(self.mails(w), [])

    def test_each_event_gets_its_own_ninety_seconds(self):
        w = self.world()
        for _ in range(2):
            w.t0 = w.now
            w.stop("nut", "peanut")
            w.run(secs(40))
            w.stop("llmfm")
            w.run(secs(320))                # back in step with the 30 s passes
            self.assertEqual(self.after(w, Mail), [210])
            w.revive("nut", "peanut", "llmfm")
            w.run(mins(30))

    def test_a_hold_that_came_to_nothing_does_not_shorten_the_next(self):
        w = self.world()
        w.stop("nut", "peanut")
        w.run(secs(100))
        w.stop("llmfm")
        w.run(secs(80))                     # held since 180 s
        w.revive("nut", "peanut", "llmfm")
        w.run(mins(20))
        w.t0 = w.now
        w.stop("nut", "peanut")
        w.run(secs(40))
        w.stop("llmfm")
        w.run(mins(5))
        self.assertEqual(self.after(w, Mail), [210])

    def test_a_second_event_right_after_the_email_gets_its_own_hold(self):
        w = self.world()
        w.stop("nut", "peanut")             # silent at 180 s, held until 270 s
        w.run(secs(130))
        w.stop("llmfm", "uptime-kuma")      # silent at 300 s
        w.run(secs(60))
        w.stop("postgres")                  # silent at 360 s
        w.run(mins(5))
        self.assertEqual(self.after(w, Mail), [270, 360])
        self.assertEqual(self.after(w, Repair), [])

    def test_a_hands_off_component_does_not_hold_it(self):
        w = self.world()
        w.hands_off("llmfm", lasts=mins(60))
        w.stop("nut", "peanut")
        w.run(secs(100))
        w.stop("llmfm")
        w.run(mins(5))
        self.assertEqual(self.after(w, Mail), [180])


class WhoCounts(Rules):  # §6 last line, §10.35, §10.36
    def test_alerted_does_not_count(self):
        w = self.alerted(self.world(), "peanut")
        w.works["nut"] = secs(5)
        w.stop("nut")
        w.run(mins(10))
        self.assertEqual(len(self.after(w, Repair, "nut")), 1)
        self.assertEqual(self.mails(w), [])

    def test_hands_off_does_not_count(self):
        w = self.world()
        w.hands_off("peanut", lasts=mins(60))
        w.stop("peanut", "nut")
        w.works["nut"] = secs(5)
        w.run(mins(10))
        self.assertEqual([a.component for _, a in w.seen(Repair)], ["nut"])
        self.assertEqual(self.mails(w), [])

    def test_waiting_does_not_count(self):
        w = World(T0, after_boot=True)
        w.t0 = w.now
        w.stop("peanut")            # Waiting until 600 s
        w.run(secs(30))
        w.stop("nut")               # last answer at 30 s
        w.run(secs(300))
        self.assertEqual((w.status("peanut"), w.status("nut")), (W, S))
        self.assertEqual([a.component for _, a in w.seen(Repair)][:1], ["nut"])
        self.assertEqual(self.mails(w), [])


class AttemptLimit(Rules):  # §5, §10.30
    def test_waits_double_and_start_after_settling(self):
        w = self.world()
        w.command_takes = secs(0)
        w.stop("nut")
        w.run(mins(30))
        # settle 60 s, then 10, 20, 40, 80 s; seen on the next 30 s pass
        self.assertEqual(self.after(w, Repair), [180, 270, 360, 480, 630])

    def test_ha03_settles_for_longer(self):
        w = self.world()
        w.command_takes = secs(0)
        w.stop("ha03")
        w.run(mins(30))
        self.assertEqual(self.after(w, Repair), [180, 330, 480, 660, 870])

    def test_five_attempts_then_one_email(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(60))
        self.assertEqual(len(self.after(w, Repair)), 5)
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])
        self.assertEqual(w.handling("nut"), A)

    def test_time_to_an_alert_is_what_the_design_says(self):  # D3
        """True for restart commands that return at once; each second they take is added 5 times."""
        for name, low, high in (("nut", 11, 12), ("postgres", 16, 18), ("ha03", 16, 18)):
            with self.subTest(name=name):
                w = self.world()
                w.command_takes = secs(1)
                w.stop(name)
                w.run(mins(30))
                self.assertTrue(low * 60 <= self.after(w, Mail)[0] <= high * 60)

    def test_attempts_come_back_after_ten_healthy_minutes(self):
        w = self.world()
        w.works["nut"] = secs(5)
        for _ in range(3):
            w.stop("nut")
            w.run(mins(5))
        self.assertEqual(len(w.state.components["nut"].attempts), 3)
        w.run(mins(12))
        self.assertEqual(w.state.components["nut"].attempts, [])

    def test_attempts_do_not_come_back_before(self):
        w = self.world()
        w.works["nut"] = secs(5)
        for _ in range(5):                  # five outages, each fixed, never healthy for 10 min
            w.stop("nut")
            w.run(mins(6))
        w.stop("nut")
        w.run(mins(4))
        self.assertEqual(len(self.after(w, Repair)), 5)
        self.assertEqual(w.handling("nut"), A)

    def test_a_command_that_never_reports_does_not_block(self):
        w = self.world()
        w.command_takes = mins(600)
        w.stop("nut")
        w.run(mins(8))
        self.assertEqual([a.exit_code for _, a in w.seen(RepairFinished)], [None])
        w.run(mins(2))
        self.assertEqual(len(self.after(w, Repair)), 2)

    def test_no_second_command_while_one_runs(self):
        w = self.world()
        w.command_takes = secs(200)
        w.stop("nut")
        w.run(mins(6))
        self.assertEqual(len(self.after(w, Repair)), 1)


class RepairsOff(Rules):  # §10.43
    def off(self, *names, **kw):
        return self.world(settings=Settings(switched_off=names or tuple(COMPONENTS)), **kw)

    def test_an_alert_at_the_moment_a_repair_would_start(self):
        w = self.off()
        w.stop("nut")
        w.run(mins(30))
        self.assertEqual(self.after(w, RepairStarted), [])
        self.assertEqual(self.after(w, Repair), [])
        self.assertEqual(self.after(w, Mail), [180])
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])
        self.assertEqual(w.handling("nut"), A)

    def test_the_email_claims_no_repair(self):
        w = self.off()
        w.stop("nut")
        w.run(mins(5))
        mail = w.seen(Mail)[-1][1]
        self.assertTrue(mail.subject.endswith(", not repaired"), mail.subject)
        self.assertIn("Repairs were switched off for it, so none was tried.", mail.body)
        self.assertNotIn("stopped repairing", mail.body)

    def test_the_handling_record_says_why(self):
        w = self.off()
        w.stop("nut")
        w.run(mins(5))
        self.assertIn("switched off", w.seen(HandlingChange, "nut")[-1][1].reason)

    def test_the_others_are_still_repaired(self):
        w = self.off("peanut")
        w.stop("nut")
        w.run(mins(4))
        self.assertEqual([a.component for _, a in w.seen(Repair)], ["nut"])

    def test_it_waits_for_others_so_that_several_is_still_one_email(self):
        w = self.off()
        w.stop("nut")
        w.run(secs(60))
        w.stop("peanut")
        w.run(mins(10))
        self.assertEqual(self.after(w, Mail), [240])
        self.assertEqual(self.mails(w), [MailKind.SEVERAL])

    def test_ninety_seconds_at_most(self):
        w = self.off()
        w.stop("nut")
        w.run(secs(150))
        w.stop("peanut")
        w.run(secs(120))
        self.assertEqual(self.after(w, Mail), [270])

    def test_postgres_replaying_its_log_is_given_the_same_ten_minutes(self):
        w = self.off()
        w.stop("postgres", detail="starting up")
        w.run(mins(9))
        self.assertEqual(self.mails(w), [])
        w.run(mins(5))
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])

    def test_a_hands_off_covers_it(self):
        w = self.off()
        w.hands_off("nut", lasts=mins(60))
        w.stop("nut")
        w.run(mins(50))
        self.assertEqual(self.mails(w), [])

    def test_reminder_and_back_are_the_same_as_for_any_alert(self):
        w = self.off()
        w.stop("nut")
        w.run(DAY + mins(10))
        w.revive("nut")
        w.run(mins(1))
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT, MailKind.REMINDER, MailKind.BACK])

    def test_it_is_never_counted_as_fixed_by_psma(self):
        w = self.off()
        for _ in range(6):
            w.stop("nut")
            w.run(mins(5))
            w.revive("nut")
            w.run(mins(15))
        self.assertNotIn(MailKind.TOO_MANY_REPAIRS, self.mails(w))

    def test_switched_on_while_alerted_it_is_repaired_only_after_it_has_answered(self):
        w = self.off()
        w.stop("nut")
        w.run(mins(5))
        w.switch_repairs(())
        w.run(mins(60))
        self.assertEqual(w.seen(Repair), [])
        self.assertEqual(w.handling("nut"), A)
        w.revive("nut")
        w.run(mins(1))
        w.stop("nut")
        w.run(mins(4))
        self.assertEqual(len(w.seen(Repair)), 1)

    def test_switched_off_during_an_outage_the_attempts_made_are_told(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(4))
        self.assertEqual(len(w.seen(Repair)), 1)
        w.switch_repairs(("nut",))
        w.run(mins(10))
        self.assertEqual(len(w.seen(Repair)), 1)
        mail = w.seen(Mail)[-1][1]
        self.assertTrue(mail.subject.endswith(", 1 repair tried"), mail.subject)
        self.assertIn("so no more were tried.", mail.body)


class HelperOutOfReach(Rules):  # §10.43: the socket was stopped by a person
    def test_the_attempt_is_given_back_and_the_email_says_so(self):
        w = self.world()
        w.helper_up = False
        w.stop("nut")
        w.run(mins(30))
        self.assertEqual(self.after(w, Repair), [180])
        self.assertEqual(self.after(w, Mail), [210])
        mail = w.seen(Mail)[-1][1]
        self.assertTrue(mail.subject.endswith(", not repaired"), mail.subject)
        self.assertIn("The repair helper could not be reached, so none was tried.", mail.body)
        self.assertEqual(w.state.components["nut"].attempts, [])

    def test_the_record_still_shows_the_request_and_its_end(self):
        w = self.world()
        w.helper_up = False
        w.stop("nut")
        w.run(mins(5))
        self.assertEqual(len(w.seen(RepairStarted)), 1)
        (_, done), = w.seen(RepairFinished)
        self.assertIsNone(done.exit_code)
        self.assertIn("could not reach", done.output)

    def test_attempts_made_before_it_are_told(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(4))
        w.helper_up = False
        w.run(mins(10))
        mail = w.seen(Mail)[-1][1]
        self.assertTrue(mail.subject.endswith(", 1 repair tried"), mail.subject)
        self.assertIn("so no more were tried.", mail.body)

    def test_the_next_outage_starts_afresh(self):
        w = self.world()
        w.helper_up = False
        w.stop("nut")
        w.run(mins(5))
        w.revive("nut")
        w.run(mins(1))
        w.helper_up = True
        w.works["nut"] = secs(5)
        w.stop("nut")
        w.run(mins(5))
        self.assertEqual((w.status("nut"), w.handling("nut")), (OK, N))

    def test_a_hands_off_in_the_same_moment_leaves_nothing_behind(self):
        """The result comes in under the hands-off; when that ends, a repair is tried again."""
        w = self.world()
        w.helper_up = False
        w.stop("nut")
        w.run(mins(3))
        w.hands_off("nut", lasts=mins(10))
        w.run(mins(5))
        w.helper_up = True
        w.run(mins(6))
        self.assertEqual(len(w.seen(Repair)), 2)
        self.assertEqual(self.mails(w), [])


class PostgresStartingUp(Rules):  # D4 [R]
    def test_the_repair_is_held_for_ten_minutes_at_most(self):
        w = self.world()
        w.stop("postgres", detail="starting up")
        w.run(mins(12))
        self.assertEqual(w.status("postgres"), S)
        self.assertEqual(self.after(w, Repair), [630])  # 10 min after it first said so, at 30 s

    def test_no_repair_if_it_comes_up_by_itself(self):
        w = self.world()
        w.stop("postgres", detail="starting up")
        w.run(mins(8))
        w.revive("postgres")
        w.run(mins(5))
        self.assertEqual(self.after(w, Repair), [])
        self.assertEqual(self.mails(w), [])

    def test_a_later_outage_gets_its_own_ten_minutes(self):
        w = self.world()
        w.stop("postgres", detail="starting up")
        w.run(mins(5))
        w.revive("postgres")
        w.run(mins(30))
        w.t0 = w.now
        w.stop("postgres", detail="starting up")
        w.run(mins(9))
        self.assertEqual(self.after(w, Repair), [])

    def test_the_hold_ends_when_it_stops_saying_so(self):
        w = self.world()
        w.stop("postgres", detail="starting up")
        w.run(mins(5))
        w.stop("postgres", detail="connection refused")
        w.run(mins(1))
        self.assertEqual(self.after(w, Repair), [330])


# ---------------------------------------------------------------- §6: alerts

class TooManyRepairs(Rules):  # §10.37, D4 [R]
    def outages(self, w, n, gap=mins(20)):
        w.works["nut"] = secs(5)
        for _ in range(n):
            w.stop("nut")
            w.run(gap)

    def test_fifth_fixed_outage_in_a_day_sends_one_email(self):
        w = self.world()
        self.outages(w, 4)
        self.assertEqual(self.mails(w), [])
        self.outages(w, 1)
        self.assertEqual(self.mails(w), [MailKind.TOO_MANY_REPAIRS])

    def test_repairs_continue_and_the_email_is_not_repeated(self):
        w = self.world()
        self.outages(w, 8)
        self.assertEqual(len(self.after(w, Repair)), 8)
        self.assertEqual((w.status("nut"), w.handling("nut")), (OK, N))
        self.assertEqual(self.mails(w), [MailKind.TOO_MANY_REPAIRS])

    def test_it_can_be_sent_again_after_a_day(self):
        w = self.world()
        self.outages(w, 12, gap=mins(180))
        self.assertEqual(self.mails(w), [MailKind.TOO_MANY_REPAIRS])
        self.outages(w, 2, gap=mins(180))
        self.assertEqual(self.mails(w), [MailKind.TOO_MANY_REPAIRS] * 2)

    def test_older_than_a_day_does_not_count(self):
        w = self.world()
        self.outages(w, 10, gap=mins(6 * 60))
        self.assertEqual(self.mails(w), [])

    def test_one_outage_counts_once_however_many_attempts(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(8))
        self.assertGreater(len(self.after(w, Repair)), 1)
        w.revive("nut")
        w.run(mins(1))
        self.assertEqual(len(w.state.components["nut"].fixed), 1)

    def test_an_outage_never_fixed_is_not_counted(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut")
        w.run(mins(1))
        self.assertEqual(w.state.components["nut"].fixed, [])

    def test_a_component_back_without_a_repair_is_not_counted(self):
        w = self.world()
        w.stop("postgres", detail="starting up")
        w.run(mins(8))
        w.revive("postgres")
        w.run(mins(1))
        self.assertEqual(w.state.components["postgres"].fixed, [])


class CannotSave(Rules):  # §10.40 reason 4
    def test_one_email_per_problem_per_day(self):
        w = self.world()
        w.problems = {Problem.DISK_FULL}
        w.run(mins(60))
        self.assertEqual(self.mails(w), [MailKind.CANNOT_SAVE])
        w.problems = {Problem.DISK_FULL, Problem.DISK_READ_ONLY}
        w.run(mins(60))
        self.assertEqual(self.mails(w), [MailKind.CANNOT_SAVE] * 2)
        w.run(DAY - mins(121))
        self.assertEqual(len(self.mails(w)), 2)
        w.run(mins(2))
        self.assertEqual(len(self.mails(w)), 3)

    def test_a_problem_that_comes_and_goes_is_not_repeated(self):
        w = self.world()
        for _ in range(5):
            w.problems = {Problem.DISK_FULL}
            w.run(mins(5))
            w.problems = set()
            w.run(mins(5))
        self.assertEqual(self.mails(w), [MailKind.CANNOT_SAVE])

    def test_a_rejected_login_leaves_postgres_answering(self):
        w = self.world()
        w.problems = {Problem.LOGIN_REJECTED}
        w.run(mins(10))
        self.assertEqual((w.status("postgres"), w.handling("postgres")), (OK, N))
        self.assertEqual(self.after(w, Repair), [])
        self.assertEqual(self.mails(w), [MailKind.CANNOT_SAVE])

    def test_postgres_down_is_not_reason_four(self):
        w = self.world()
        w.stop("postgres")
        w.run(mins(30))
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])


class FollowUps(Rules):  # §6, §10.36, §10.40
    def test_one_reminder_a_day_while_silent(self):
        w = self.alerted(self.world(), "nut")
        w.run(DAY * 3)
        self.assertEqual(self.mails(w), [MailKind.REMINDER] * 3)
        self.assertEqual(self.after(w, Repair), [])

    def test_the_reminder_lists_only_what_is_still_silent(self):
        w = self.alerted(self.world(), "nut", "peanut", "llmfm")
        w.revive("peanut")
        w.run(DAY)
        (_, back), (_, reminder) = w.seen(Mail)[-2:]
        self.assertEqual((back.kind, back.components), (MailKind.BACK, ("peanut",)))
        self.assertEqual((reminder.kind, reminder.components),
                         (MailKind.REMINDER, ("llmfm", "nut")))

    def test_one_reminder_per_alert(self):
        w = self.alerted(self.world(), "nut")
        self.alerted(w, "llmfm")
        w.run(DAY)
        self.assertEqual([a.components for at, a in w.seen(Mail) if at > w.t0],
                         [("nut",), ("llmfm",)])

    def test_back_is_sent_at_once_and_once(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut")
        w.run(DAY * 2)
        self.assertEqual(self.after(w, Mail), [30])
        self.assertEqual(self.mails(w), [MailKind.BACK])
        self.assertEqual(w.handling("nut"), N)

    def test_components_back_together_share_one_email(self):
        w = self.alerted(self.world(), "nut", "peanut")
        w.revive("nut", "peanut")
        w.run(mins(5))
        self.assertEqual([a.components for at, a in w.seen(Mail) if at > w.t0],
                         [("nut", "peanut")])

    def test_silent_again_within_ten_minutes(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut"); w.run(mins(2))
        w.stop("nut"); w.run(mins(5))
        self.assertEqual(self.mails(w), [MailKind.BACK, MailKind.SILENT_AGAIN])

    def test_after_silent_again_the_next_back_waits_for_ten_healthy_minutes(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut"); w.run(mins(2))
        w.stop("nut"); w.run(mins(5))
        w.t0 = w.now
        w.revive("nut"); w.run(mins(10))
        self.assertEqual(self.mails(w), [])
        w.run(mins(1))
        self.assertEqual(self.mails(w), [MailKind.BACK])

    def test_up_and_down_in_between_is_recorded_and_not_emailed(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut"); w.run(mins(2))
        w.stop("nut"); w.run(mins(5))
        w.t0 = w.now
        for _ in range(10):
            w.revive("nut"); w.run(mins(4))
            w.stop("nut"); w.run(mins(5))
        self.assertEqual(self.mails(w), [])
        self.assertEqual(len(self.after(w, StatusChange)), 20)

    def test_the_daily_reminder_continues_through_it(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut"); w.run(mins(2))
        w.stop("nut"); w.run(mins(5))        # silent again
        sent = w.seen(Mail)[-1][0]
        w.revive("nut"); w.run(mins(4))
        w.stop("nut"); w.run(DAY)
        self.assertEqual(w.seen(Mail)[-1][1].kind, MailKind.REMINDER)
        self.assertEqual(w.seen(Mail)[-1][0] - sent, DAY)

    def test_silent_later_than_that_is_a_new_alert(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut"); w.run(mins(30))
        w.stop("nut"); w.run(mins(20))
        self.assertEqual(self.mails(w), [MailKind.BACK, MailKind.REPAIR_LIMIT])
        self.assertEqual(len(self.after(w, Repair)), 5)

    def test_a_new_component_is_never_hidden_by_a_noisy_one(self):
        w = self.alerted(self.world(), "nut", "peanut")
        w.revive("nut", "peanut"); w.run(mins(2))
        w.stop("nut", "peanut"); w.run(mins(5))
        w.revive("nut", "peanut"); w.run(mins(2))
        w.t0 = w.now
        w.stop("nut", "peanut", "llmfm"); w.run(mins(5))
        self.assertEqual(self.mails(w), [MailKind.SEVERAL])
        self.assertIn("llmfm", w.seen(Mail)[-1][1].components)


class OnlyThoseEmails(Rules):  # §6: four reasons and three follow-ups, and only those
    def test_silence_alone_sends_nothing_until_a_reason_exists(self):
        w = self.world()
        w.stop("nut")
        w.run(mins(9))
        self.assertEqual(w.status("nut"), S)
        self.assertEqual(self.mails(w), [])

    def test_every_email_is_recorded(self):
        w = self.alerted(self.world(), "nut", "peanut")
        w.revive("nut", "peanut")
        w.run(mins(5))
        self.assertEqual([(a.kind, a.components, a.subject) for _, a in w.seen(Mail)],
                         [(a.kind, a.components, a.subject) for _, a in w.seen(MailQueued)])


class Wording(Rules):  # D7
    def test_reason_one_matches_the_design_example(self):
        w = World(datetime(2026, 12, 28, 10, 30, tzinfo=HOME))
        w.command_takes = secs(20)
        w.run_until(datetime(2026, 12, 28, 10, 42, tzinfo=HOME))
        w.stop("ha03")
        w.run(mins(1))
        w.stop("ha03-matter")
        w.run(mins(20))
        mail = w.seen(Mail)[0][1]
        self.assertEqual(mail.subject, "[PSMA] ha03 silent since 10:42, 5 repairs tried")
        self.assertIn("ha03 last answered 28 Dec 10:42. ha03-matter answered until 10:43.",
                      mail.body)
        self.assertIn("Repairs: 10:45, ", mail.body)
        self.assertIn("PSMA has stopped repairing it and keeps checking.", mail.body)

    def test_a_single_repair_still_running_says_so(self):
        w = self.world()
        w.command_takes = secs(120)
        w.stop("nut")
        w.run(mins(2))
        w.stop("peanut")
        w.run(mins(4))
        self.assertIn("Repair: 10:15, still running.", w.seen(Mail)[0][1].body)

    def test_a_component_never_heard_from_says_so(self):
        w = World(T0, after_boot=True)
        w.stop("nut")
        w.run(mins(30))
        self.assertIn("has not answered since PSMA started at 28 Dec 10:00",
                      w.seen(Mail)[0][1].body)


# ---------------------------------------------------------------- §7: hands-off

class HandsOffEntry(unittest.TestCase):
    def begin(self, **kw):
        base = dict(id="x", scope="ha03", reason="matter update", who="jose", now=T0,
                    end=T0 + mins(120))
        return HandsOff.begin(**base | kw)

    def test_reason_and_end_are_required(self):
        self.begin()
        for bad in (dict(reason=""), dict(reason="   "), dict(reason=None), dict(end=None),
                    dict(end=T0), dict(end=T0 - mins(1)), dict(scope="hao3")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.begin(**bad)

    def test_ending_early_needs_a_reason_too(self):
        with self.assertRaises(ValueError):
            HandsOff.end_now(id="x", scope="ha03", reason=" ", who="jose", now=T0)


class HandsOffRules(Rules):  # §7, §10.35
    def test_no_repairs_no_emails_status_still_recorded(self):
        w = self.world()
        w.hands_off("nut", lasts=mins(60))
        w.run(mins(1))
        self.assertEqual(w.handling("nut"), H)
        w.stop("nut"); w.run(mins(20))
        w.revive("nut"); w.run(mins(5))
        self.assertEqual(self.after(w, Repair) + self.after(w, Mail), [])
        changes = [(a.old, a.new) for at, a in w.seen(StatusChange) if at > w.t0]
        self.assertEqual(changes, [(OK, S), (S, OK)])

    def test_all_covers_everything_including_reason_four(self):
        w = self.world()
        w.hands_off(ALL, lasts=mins(60))
        w.problems = {Problem.DISK_FULL}
        w.stop("nut", "peanut", "ha03")
        w.run(mins(59))
        self.assertEqual(self.after(w, Repair) + self.after(w, Mail), [])
        w.run(mins(2))
        self.assertEqual(sorted(self.mails(w)), [MailKind.SEVERAL, MailKind.CANNOT_SAVE])

    def test_hands_off_on_postgres_covers_its_rejected_login(self):
        w = self.world()
        w.hands_off("postgres", lasts=mins(60))
        w.problems = {Problem.LOGIN_REJECTED}
        w.run(mins(30))
        self.assertEqual(self.mails(w), [])

    def test_when_it_ends_a_silent_component_is_repaired(self):
        w = self.world()
        w.hands_off("nut", lasts=mins(30))
        w.stop("nut")
        w.run(mins(31))
        self.assertEqual(self.after(w, Repair), [30 * 60])
        self.assertEqual(w.handling("nut"), R)

    def test_all_five_attempts_are_restored_even_after_an_alert(self):
        w = self.alerted(self.world(), "nut")
        w.hands_off("nut", lasts=mins(30))
        w.run(mins(60))
        self.assertEqual(len(self.after(w, Repair)), 5)
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])

    def test_an_alert_after_it_is_never_kept_quiet(self):
        w = self.alerted(self.world(), "nut")
        w.revive("nut"); w.run(mins(2))
        w.stop("nut"); w.run(mins(5))       # "silent again": emails about nut are now held back
        w.t0 = w.now
        w.hands_off("nut", lasts=mins(30))
        w.run(mins(60))
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])

    def test_it_stops_a_repair_and_the_reminders(self):
        w = self.world()
        w.stop("nut"); w.run(mins(4))
        w.t0 = w.now
        w.hands_off("nut", lasts=DAY * 3)
        w.run(DAY * 2)
        self.assertEqual(self.after(w, Repair) + self.after(w, Mail), [])

    def test_no_back_email_under_a_hands_off(self):
        w = self.alerted(self.world(), "nut")
        w.hands_off("nut", lasts=mins(60))
        w.run(mins(5))
        w.revive("nut")
        w.run(mins(120))
        self.assertEqual(self.mails(w), [])
        self.assertEqual(w.handling("nut"), N)

    def test_a_new_entry_replaces_the_old_one(self):  # D4 [R]
        for longer in (True, False):
            with self.subTest(longer=longer):
                w = self.world()
                first = w.hands_off("nut", lasts=mins(60))
                w.run(mins(10))
                w.hands_off("nut", lasts=mins(120) if longer else mins(5))
                w.run(mins(1))
                entered = [a for _, a in w.seen(HandsOffEntered)]
                self.assertEqual([e.replaces for e in entered], [None, first.id])
                w.run(mins(54))
                self.assertEqual(w.handling("nut"), H if longer else N)

    def test_ending_it_early(self):  # D4 [R]
        w = self.world()
        w.hands_off("nut", lasts=mins(60))
        w.stop("nut")
        w.run(mins(10))
        w.end_hands_off("nut")
        w.run(mins(1))
        self.assertEqual(self.after(w, Repair), [630])

    def test_ending_one_leaves_the_one_on_all(self):
        w = self.world()
        w.hands_off(ALL, lasts=mins(60))
        w.hands_off("nut", lasts=mins(60))
        w.run(mins(5))
        w.end_hands_off("nut")
        w.run(mins(5))
        self.assertEqual(w.handling("nut"), H)

    def test_each_entry_is_recorded_once(self):
        w = self.world()
        w.hands_off("nut", lasts=mins(5))
        w.run(mins(30))
        self.assertEqual(len(w.seen(HandsOffEntered)), 1)


# ---------------------------------------------------------------- PSMA itself restarts

class PsmaRestarts(Rules):  # D4 [R]
    def test_the_start_is_recorded(self):
        w = self.world()
        w.start_psma(after_boot=True)
        self.assertEqual([a.after_boot for _, a in w.seen(RunStarted)], [False, True])

    def test_an_alerted_component_causes_no_second_email(self):
        w = self.alerted(self.world(), "nut")
        w.start_psma()
        w.run(mins(60))
        self.assertEqual((w.status("nut"), w.handling("nut")), (S, A))
        self.assertEqual(self.mails(w), [])

    def test_attempts_are_remembered(self):
        w = self.world()
        w.stop("nut")
        w.run(secs(300))
        before = len(self.after(w, Repair))
        w.start_psma()
        w.run(mins(60))
        self.assertEqual(before, 2)
        self.assertEqual(len(self.after(w, Repair)), 5)
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])

    def test_a_command_running_at_the_restart_counts_and_is_not_doubled(self):
        w = self.world()
        w.command_takes = secs(60)
        w.stop("nut")
        w.run(secs(190))            # attempt 1 is running
        w.start_psma()
        self.assertEqual([a.exit_code for _, a in w.seen(RepairFinished)], [None])
        w.run(mins(60))
        self.assertEqual([a.number for _, a in w.seen(RepairStarted)], [1, 2, 3, 4, 5])
        self.assertEqual(self.mails(w), [MailKind.REPAIR_LIMIT])

    def test_a_hands_off_is_remembered(self):
        w = self.world()
        w.hands_off("nut", lasts=mins(60))
        w.run(mins(1))
        w._hands_offs.clear()       # only the saved state knows it now
        w.stop("nut")
        w.start_psma()
        w.run(mins(50))
        self.assertEqual(self.after(w, Repair), [])

    def test_the_status_starts_at_waiting(self):
        w = self.world()
        w.start_psma()
        self.assertEqual({c.status for c in w.state.components.values()}, {W})

    def test_a_first_start_has_nothing_to_remember(self):
        state, actions = start(None, T0, False, Settings())
        self.assertEqual(set(state.components), set(COMPONENTS))
        self.assertEqual(actions, [RunStarted(T0, False)])


if __name__ == "__main__":
    unittest.main()
