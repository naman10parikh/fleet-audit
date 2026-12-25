"""The history plan works with a relative --out folder."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import ROOT

import repos


class HistoryOutTest(unittest.TestCase):
    def test_filter_repo_can_open_its_files_from_the_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo, pats = repos.bare(t), repos.patterns_file(t)
            fake = t / "bin" / "git-filter-repo"  # called as: --force --replace-text <file> ...
            fake.parent.mkdir()
            fake.write_text('#!/bin/sh\n[ -f "$3" ]\n')
            fake.chmod(0o755)
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "FLEET_AUDIT_RUNLOG": "off",
                   "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
            out = subprocess.run([sys.executable, "-m", "fleet_audit", "history", str(repo), "--patterns", str(pats),
                                  "--out", "plan"], cwd=t, env=env, capture_output=True, text=True, timeout=120)
            self.assertNotIn("filter-repo failed", out.stdout)
            self.assertIn('"commits_after": 1', out.stdout)


if __name__ == "__main__":
    unittest.main()
