"""The history plan sees a file whose name is not ASCII."""

import tempfile
import unittest
from pathlib import Path

from . import ROOT  # noqa: F401  (puts src and evals on the path)

import repos
from fleet_audit.history import paths_in_history


class HistoryNamesTest(unittest.TestCase):
    def test_a_name_that_is_not_ascii_is_listed_as_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = repos.init(Path(tmp), "notes")
            name = "\u65e5\u8a8c.md"
            repos.commit_all(repo, {name: "internal\n", "README.md": "# notes\n"}, "first")
            self.assertEqual(paths_in_history(repo), {name, "README.md"})


if __name__ == "__main__":
    unittest.main()
