import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.scrub import ere, scrub


class HistoryRegexTest(unittest.TestCase):
    def test_perl_style_patterns_find_a_hit_that_is_only_in_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo = repos.leaky(t)
            repos.commit_all(repo, {"notes.txt": "nothing here\n"}, "tidy notes")
            pats = t / "perl.txt"
            pats.write_text("[\\w.\\-]+@example\ncontact (?:jane|john)\n")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual(r["tree"], {})
            self.assertEqual(sorted(r["history_commits"]), ["p1", "p2"])

    def test_translations_that_every_platform_needs(self):
        self.assertEqual(ere(r"\d{3}"), "[0-9]{3}")
        self.assertEqual(ere(r"[\d.\-]+"), "[0-9.-]+")
        self.assertEqual(ere(r"[A-Z\-_-]+"), "[A-Z_-]+")  # one hyphen at the end, never a backwards range
        self.assertEqual(ere(r"[^\s\d]+"), "[^[:space:]0-9]+")
        self.assertEqual(ere("[A-Za-z0-9._%+-]+"), "[A-Za-z0-9._%+-]+")


if __name__ == "__main__":
    unittest.main()
