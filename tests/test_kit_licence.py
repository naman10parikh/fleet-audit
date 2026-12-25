"""The kit respects a licence file spelled LICENCE, as the scan does."""

import json
import tempfile
import unittest
from pathlib import Path

from . import ROOT  # noqa: F401  (puts src and evals on the path)

import repos
from fleet_audit.kit import kit


class KitLicenceTest(unittest.TestCase):
    def test_a_licence_file_is_not_joined_by_an_mit_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = repos.bare(Path(tmp))
            (repo / "LICENCE").write_text("Apache License\nVersion 2.0, January 2004\n")
            wrote = [rel for rel, _ in kit(repo, {}, "someone", "Some One")]
            self.assertNotIn("LICENSE", wrote)
            self.assertFalse((repo / "LICENSE").exists())
            self.assertEqual(json.loads((repo / ".claude-plugin" / "plugin.json").read_text())["license"], "Apache-2.0")


if __name__ == "__main__":
    unittest.main()
