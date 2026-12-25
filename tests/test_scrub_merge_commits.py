import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.scrub import scrub


class MergeCommitsTest(unittest.TestCase):
    def test_text_added_by_a_merge_commit_on_another_branch_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo, pats = repos.init(t, "merged"), repos.patterns_file(t)
            repos.commit_all(repo, {"a.txt": "a\n"}, "first")
            repos.git(repo, "checkout", "-q", "-b", "dev")
            repos.commit_all(repo, {"b.txt": "b\n"}, "on dev")
            repos.git(repo, "checkout", "-q", "main")
            repos.commit_all(repo, {"a.txt": "a2\n"}, "on main")
            repos.git(repo, "checkout", "-q", "dev")
            repos.git(repo, "merge", "-q", "--no-ff", "--no-commit", "main")
            repos.commit_all(repo, {"c.txt": f"contact {repos.EMAIL}\n"}, "merge main")
            repos.git(repo, "checkout", "-q", "main")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual(r["tree"], {})
            self.assertIn("p1", r["history_commits"])
            self.assertFalse(r["clean"])


if __name__ == "__main__":
    unittest.main()
