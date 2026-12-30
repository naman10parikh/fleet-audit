"""The history plan stops when the facts folder has no file for a source. Going on without it would keep the internal
notes in every commit, and the plan could still say clean."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import ROOT  # noqa: F401  (puts src on the path)

from fleet_audit import cli


class FactsNameTest(unittest.TestCase):
    def history(self, facts_dir, source):
        """The exit code, what was said, and the facts that the plan got."""
        got, err = [], io.StringIO()

        def plan(_source, _patterns, _out, facts):
            got.append(facts)
            return {"after": {"clean": True}}

        with mock.patch.object(cli, "plan", plan), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["history", source, "--patterns", "p.txt", "--facts-dir", str(facts_dir), "--out", "o"])
        return code, err.getvalue(), got

    def test_a_source_with_no_facts_file_of_its_name_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            facts = Path(tmp)
            (facts / "bare.json").write_text(json.dumps({"internal_files": ["NOTES.md"]}))
            for source in ("..", "bare/.git", "bare-public"):  # a parent, a .git folder, a clone under another name
                with self.subTest(source=source):
                    code, said, got = self.history(facts, source)
                    self.assertEqual((code, got), (2, []))
                    self.assertIn("no facts file", said)
            self.assertEqual(self.history(facts, "ada/bare")[2], [{"internal_files": ["NOTES.md"]}])

    def test_an_empty_facts_file_says_that_there_are_no_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "bare.json").write_text("{}")
            self.assertEqual(self.history(tmp, "ada/bare"), (0, "", [{}]))


if __name__ == "__main__":
    unittest.main()
