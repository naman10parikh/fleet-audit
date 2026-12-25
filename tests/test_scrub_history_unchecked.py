import shutil
import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.history import plan
from fleet_audit.scrub import line, scrub


class HistoryUncheckedTest(unittest.TestCase):
    def test_a_pattern_the_history_search_cannot_run_is_never_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo = repos.leaky(t)
            repos.commit_all(repo, {"notes.txt": "nothing here\n"}, "tidy notes")
            pats = t / "look.txt"
            pats.write_text("(?<=contact )jane\n")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual(r["tree"], {})
            self.assertFalse(r["clean"])
            self.assertEqual(r["history_unchecked"], ["p1"])
            self.assertIn("unchecked p1", line(r))

    def test_an_optional_escape_after_a_bracket_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            pats = t / "plain.txt"
            pats.write_text("zebra(\\d?)x\n")
            r = scrub(repos.bare(t), pats, skip_leaks=True)
            self.assertEqual(r["history_unchecked"], [])
            self.assertTrue(r["clean"])

    @unittest.skipUnless(shutil.which("git-filter-repo"), "git-filter-repo is not installed")
    def test_the_history_plan_names_the_unchecked_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            pats = t / "look.txt"
            pats.write_text("(?<=contact )jane\n")
            r = plan(str(repos.leaky(t)), pats, t / "out")
            self.assertEqual(r["after"]["history_unchecked"], ["p1"])
            self.assertFalse(r["after"]["clean"])


if __name__ == "__main__":
    unittest.main()
