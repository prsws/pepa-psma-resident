"""The scenarios José reads are the ones the rules produce."""
import unittest

from tests.simulator import TIMELINES, ScriptError, all_timelines, timeline


class Scenarios(unittest.TestCase):
    maxDiff = None

    def test_timelines_file_is_current(self):
        """If a rule changed on purpose: python3 -m tests.simulator --write, then read the diff."""
        self.assertEqual(TIMELINES.read_text(), all_timelines())

    def test_a_mistake_in_a_script_names_its_line(self):
        for bad in ("10:31 hao3 stops answering", "10:31 nut explodes", "nut stops answering",
                    "10:29 nut stops answering"):
            with self.subTest(bad=bad), self.assertRaises(ScriptError) as caught:
                timeline(f"# title\n10:30 PSMA starts\n{bad}\n")
            self.assertIn("line 3", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
