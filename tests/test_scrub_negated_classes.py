import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.scrub import ere, scrub


class NegatedClassesTest(unittest.TestCase):
    def test_negated_classes_find_a_hit_that_is_only_in_history(self):
        self.assertEqual(ere(r"\D+"), "[^0-9]+")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo = repos.leaky(t)
            repos.commit_all(repo, {"notes.txt": "nothing here\n"}, "tidy notes")
            pats = t / "negated.txt"
            pats.write_text("contact \\S+@example\ncontact\\Djane\ncontact\\Wjane\n")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual(r["tree"], {})
            self.assertEqual(sorted(r["history_commits"]), ["p1", "p2", "p3"])


if __name__ == "__main__":
    unittest.main()
