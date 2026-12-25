"""The history plan finds the facts file it was given, or says that it cannot."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import ROOT

import repos


class FactsDirTest(unittest.TestCase):
    def history(self, t, repo, out, facts_dir):
        fake = t / "bin" / "git-filter-repo"  # stands in for git-filter-repo, which is optional
        fake.parent.mkdir(exist_ok=True)
        fake.write_text("#!/bin/sh\nexit 0\n")
        fake.chmod(0o755)
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "FLEET_AUDIT_RUNLOG": "off", "HOME": str(t),
               "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run([sys.executable, "-m", "fleet_audit", "history", ".", "--patterns",
                               str(repos.patterns_file(t)), f"--facts-dir={facts_dir}", "--out", str(t / out)],
                              cwd=repo, env=env, capture_output=True, text=True, timeout=120)

    def test_the_facts_file_is_found_or_the_command_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo = repos.bare(t)
            (t / "facts").mkdir()
            (t / "facts" / "bare.json").write_text(json.dumps({"internal_files": ["README.md"]}))
            out = self.history(t, repo, "plan", "~/facts")
            result = json.loads(out.stdout.rsplit("mirrors in", 1)[0])[0]
            self.assertEqual(result["internal_dropped"], ["README.md"])
            typo = self.history(t, repo, "plan-two", "~/fcats")
            self.assertEqual(typo.returncode, 2)
            self.assertIn("no facts folder", typo.stderr)


if __name__ == "__main__":
    unittest.main()
