import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.scrub import scrub


class MessageLinesTest(unittest.TestCase):
    def test_an_anchored_pattern_reads_every_line_of_every_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo = repos.init(t, "anchored")
            repos.commit_all(repo, {"a.txt": "a\n"}, "Ticket: one")
            repos.commit_all(repo, {"a.txt": "b\n"}, "second\n\nTicket: two")
            repos.commit_all(repo, {"a.txt": "c\n"}, "tidy")
            pats = t / "anchored.txt"
            pats.write_text("^Ticket: \n")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual(r["message_commits"], {"p1": 2})
            self.assertFalse(r["clean"])


if __name__ == "__main__":
    unittest.main()
