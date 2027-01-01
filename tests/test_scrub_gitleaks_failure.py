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

    def test_without_gitleaks_it_is_never_clean_unless_secrets_are_left_out_on_purpose(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo, pats = repos.bare(t), repos.patterns_file(t)
            with mock.patch("fleet_audit.scrub.shutil.which", return_value=None):
                r = scrub(repo, pats)
                self.assertFalse(r["clean"])
                self.assertIn("secrets not installed", line(r))
                self.assertTrue(scrub(repo, pats, skip_leaks=True)["clean"])


if __name__ == "__main__":
    unittest.main()
