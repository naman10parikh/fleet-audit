"""The pre-push hook scrubs the repository that is pushed, not only the one the session is in."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import ROOT

import repos


def fire(command, cwd, patterns):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    return subprocess.run([sys.executable, str(ROOT / "hooks" / "prepush_scrub_hook.py")], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "FLEET_AUDIT_PATTERNS": str(patterns)})


class HookTargetTest(unittest.TestCase):
    def test_a_push_in_another_folder_scrubs_that_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            leaky, clean, pats = repos.leaky(t), repos.bare(t), repos.patterns_file(t)
            for command in (f"git -C {leaky} push", "git -C ../leaky push", f"cd {leaky} && git push",
                            f'cd "{leaky}"; git push origin main', f"cd {t}\ncd leaky\ngit push",
                            f"cd {t};cd leaky;git push", f"cd {leaky} || exit 1; git push",
                            f"git -c a.b='c d' --no-pager -C {t} -C leaky push", f"cd {leaky} && /usr/bin/git -P push"):
                out = fire(command, clean, pats)
                self.assertEqual(out.returncode, 2, command)
                self.assertIn("p1 in notes.txt", out.stderr)
            self.assertEqual(fire(f"git -C {leaky} push", t, pats).returncode, 2)  # the session is in no repository
            self.assertEqual(fire(f"git -C {clean} push", clean, pats).returncode, 0)
            self.assertEqual(fire(f"git -C {t / 'gone'} push", clean, pats).returncode, 0)


if __name__ == "__main__":
    unittest.main()
