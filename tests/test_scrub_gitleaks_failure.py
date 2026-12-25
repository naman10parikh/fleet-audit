import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import repos
from fleet_audit.scrub import line, scrub


class GitleaksFailureTest(unittest.TestCase):
    def test_a_failed_gitleaks_run_is_never_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo, pats = repos.bare(t), repos.patterns_file(t)
            fake = t / "bin" / "gitleaks"
            fake.parent.mkdir()
            fake.write_text("#!/bin/sh\nexit 1\n")  # it fails before it writes a report
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}):
                r = scrub(repo, pats)
            self.assertFalse(r["clean"])
            self.assertIsNone(r["secrets"])
            self.assertIn("secrets failed", line(r))


if __name__ == "__main__":
    unittest.main()
