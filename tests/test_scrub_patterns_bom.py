import codecs
import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.scrub import patterns, scrub


class PatternsBomTest(unittest.TestCase):
    def test_a_byte_order_mark_does_not_hide_the_first_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            pats = t / "bom.txt"
            pats.write_bytes(codecs.BOM_UTF8 + b"jane\\.doe\n")
            self.assertEqual([p.regex for p in patterns(pats)], ["jane\\.doe"])
            r = scrub(repos.leaky(t), pats, tree_only=True)
            self.assertEqual(r["tree"], {"p1": {"notes.txt": 1}})
            self.assertFalse(r["clean"])


if __name__ == "__main__":
    unittest.main()
