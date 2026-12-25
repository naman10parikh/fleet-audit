"""A repository with bytes that are not UTF-8 is still scanned and scrubbed."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from . import ROOT  # noqa: F401  (puts src and evals on the path)

import repos
from fleet_audit.scan import scan_clone
from fleet_audit.scrub import scrub


class NotUtf8Test(unittest.TestCase):
    def test_latin_1_in_the_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = repos.bare(Path(tmp))
            (repo / "README.md").write_bytes(b"# bare\n\n## Setup\n\ncaf\xe9\n")
            repos.git(repo, "commit", "-q", "-a", "-m", "setup")
            self.assertTrue(scan_clone(repo, offline=True)["readme"]["quick_start"])

    def test_an_accented_pattern_matches_a_latin_1_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.bare(Path(tmp)), Path(tmp) / "accent.txt"
            pats.write_text("caf\u00e9\n", encoding="utf-8")
            # `git commit` would convert the message to UTF-8, so write the commit object itself
            raw = subprocess.run(["git", "cat-file", "commit", "HEAD"], cwd=repo, check=True, capture_output=True).stdout
            sha = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=repo, check=True,
                                 input=raw + b"\ncaf\xe9, thanks\n", capture_output=True).stdout.decode().strip()
            repos.git(repo, "update-ref", "refs/heads/main", sha)
            self.assertEqual(scrub(repo, pats, skip_leaks=True)["message_commits"], {"p1": 1})


if __name__ == "__main__":
    unittest.main()
