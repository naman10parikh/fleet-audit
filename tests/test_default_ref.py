import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.scrub import scrub


class DefaultRefTest(unittest.TestCase):
    def test_a_dangling_origin_head_does_not_make_a_leaky_tree_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.leaky(Path(tmp)), repos.patterns_file(Path(tmp))
            repos.git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
            r = scrub(repo, pats, tree_only=True)
            self.assertEqual((r["ref"], r["clean"]), ("HEAD", False))
            self.assertEqual(r["tree"], {"p1": {"notes.txt": 1}})


if __name__ == "__main__":
    unittest.main()
