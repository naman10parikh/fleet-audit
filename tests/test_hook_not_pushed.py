"""A push sends every commit that the remote does not have, so text that a later commit takes out still goes with it."""

import tempfile
import unittest
from pathlib import Path

from . import ROOT  # noqa: F401  (puts evals/ on the path)

import repos
from .test_hook_target import fire


class HookNotPushedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = Path(tmp.name)
        self.repo, self.pats = repos.bare(t), repos.patterns_file(t)
        repos.git(t, "init", "-q", "--bare", "-b", "main", "remote.git")
        repos.git(self.repo, "remote", "add", "origin", str(t / "remote.git"))
        repos.git(self.repo, "push", "-q", "origin", "main")

    def push(self):
        return fire("git push origin main", self.repo, self.pats)

    def commit(self, files, message="work"):
        repos.commit_all(self.repo, files, message)

    def test_taking_the_text_out_in_a_later_commit_does_not_open_the_push(self):
        self.commit({"notes.txt": f"contact {repos.EMAIL}\n"})
        self.commit({"notes.txt": "contact us\n"})
        out = self.push()
        self.assertEqual(out.returncode, 2)
        self.assertIn("not pushed yet", out.stderr)
        self.assertNotIn(repos.EMAIL, out.stderr)
        repos.git(self.repo, "reset", "-q", "--soft", "origin/main")  # what the message tells the agent to do
        self.commit({})
        self.assertEqual(self.push().returncode, 0)

    def test_a_message_a_file_name_and_a_file_that_git_calls_binary_count_too(self):
        for files, message in (({"a.txt": "a\n"}, f"thanks {repos.EMAIL}"), ({f"{repos.EMAIL}.txt": "a\n"}, "work"),
                               ({".gitattributes": "*.csv -diff\n", "p.csv": f"{repos.EMAIL}\n"}, "work")):
            self.commit(files, message)
            for name in files:
                (self.repo / name).unlink()
            self.commit({"b.txt": "b\n"})
            self.assertEqual(self.push().returncode, 2, files)
            repos.git(self.repo, "reset", "-q", "--hard", "origin/main")

    def test_text_that_only_a_merge_or_a_dropped_branch_holds_counts_too(self):
        repos.git(self.repo, "checkout", "-q", "-b", "side")
        self.commit({"side.txt": f"{repos.EMAIL}\n"})
        repos.git(self.repo, "checkout", "-q", "main")
        self.commit({"main.txt": "m\n"})
        repos.git(self.repo, "merge", "-q", "-s", "ours", "side", "-m", "keep ours")
        self.assertFalse((self.repo / "side.txt").exists())
        self.assertEqual(self.push().returncode, 2)

    def test_what_the_remote_has_a_lock_file_and_a_co_author_stop_nothing(self):
        self.commit({"notes.txt": f"contact {repos.EMAIL}\n"})
        self.commit({"notes.txt": "contact us\n"})
        repos.git(self.repo, "push", "-q", "origin", "main")
        self.commit({"poetry.lock": f"{repos.EMAIL}\n"}, f"work\n\nCo-Authored-By: Jane <{repos.EMAIL}>")
        self.assertEqual(self.push().returncode, 0)


if __name__ == "__main__":
    unittest.main()
