"""The settings reader. Run from the repo root: python3 -m unittest discover -t . -s tests"""
import pathlib
import unittest
from datetime import timedelta

from psma_resident.config import Settings, SettingsError, parse_duration, read_settings
from psma_resident.model import COMPONENTS

EXAMPLE = pathlib.Path(__file__).resolve().parent.parent / "examples" / "resident.toml.example"


class Reading(unittest.TestCase):
    def test_empty_file_gives_the_design_values(self):
        self.assertEqual(read_settings(""), Settings())

    def test_example_file_is_the_design_values(self):
        self.assertEqual(read_settings(EXAMPLE.read_text()), Settings())

    def test_design_values(self):
        s, sec = Settings(), lambda n: timedelta(seconds=n)
        self.assertEqual(
            (s.pass_every, s.probe_deadline, s.silent_after, s.wait_for_others),
            (sec(30), sec(8), sec(180), sec(90)))
        self.assertEqual((s.grace_after_boot, s.grace_after_restart), (sec(600), sec(180)))
        self.assertEqual((s.attempts, s.repairs_in_a_day), (5, 5))
        self.assertEqual([s.wait_after(n).seconds for n in range(1, 8)],
                         [10, 20, 40, 80, 160, 300, 300])
        self.assertEqual([s.settle_for(c).seconds for c in ("ha03", "postgres", "nut")],
                         [120, 120, 60])

    def test_every_number_is_adjustable(self):
        s = read_settings('[timing]\nsilent_after = "5m"\n[repair]\nattempts = 2\n'
                          '[alerts]\nreminder_every = "12h"')
        self.assertEqual((s.silent_after, s.attempts, s.reminder_every),
                         (timedelta(minutes=5), 2, timedelta(hours=12)))

    def test_one_settling_time_leaves_the_others(self):
        s = read_settings('[repair.settle]\nha03 = "3m"\ndefault = "45s"')
        self.assertEqual([s.settle_for(c).seconds for c in ("ha03", "postgres", "nut")],
                         [180, 120, 45])

    def test_repairs_can_be_switched_off(self):  # §10.43
        self.assertEqual(Settings().switched_off, ())
        self.assertEqual(read_settings('[repair]\nswitched_off = ["nut", "ha03"]').switched_off,
                         ("ha03", "nut"))
        self.assertEqual(read_settings('[repair]\nswitched_off = "all"').switched_off,
                         tuple(COMPONENTS))

    def test_durations(self):
        for text, seconds in {"90s": 90, "3m": 180, "24h": 86400, "1h 30m": 5400}.items():
            with self.subTest(text=text):
                self.assertEqual(parse_duration(text), timedelta(seconds=seconds))

    def test_mistakes_are_refused_by_name(self):
        cases = {
            "[timing]\nsilent_aftr = \"3m\"": "timing.silent_aftr",
            "[timng]": "timng",
            "attempts = 5": "attempts",
            "[timing]\nsilent_after = 180": "timing.silent_after",
            "[timing]\nsilent_after = \"soon\"": "timing.silent_after",
            "[timing]\nsilent_after = \"0s\"": "timing.silent_after",
            "[repair]\nattempts = 0": "repair.attempts",
            "[repair]\nattempts = true": "repair.attempts",
            "[repair]\nattempts = \"5\"": "repair.attempts",
            "[repair]\nsettle = \"60s\"": "repair.settle",
            "[repair]\nswitched_off = [\"ha3\"]": "ha3",
            "[repair]\nswitched_off = \"ha03\"": "repair.switched_off",
            "[repair]\nswitched_off = true": "repair.switched_off",
            "[repair.settle]\nha3 = \"60s\"": "repair.settle.ha3",
            "[timing]\nprobe_deadline = \"40s\"": "timing.probe_deadline",
            "[timing]\nsilent_after = \"20s\"": "timing.silent_after",
            "[timing": "TOML",
        }
        for text, named in cases.items():
            with self.subTest(text=text), self.assertRaises(SettingsError) as caught:
                read_settings(text)
            self.assertIn(named, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
