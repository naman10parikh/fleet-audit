import tempfile
import unittest
from pathlib import Path

import repos
from fleet_audit.kit import kit
from fleet_audit.scan import licence_kind

BUSL = ("Business Source License 1.1\n\nParameters\n\nLicensor: Some One\nLicensed Work: bare\n"
        "Change Date: 2030-01-01\nChange License: Apache License, Version 2.0\n")
BOOST = "Boost Software License - Version 1.0 - August 17th, 2003\n\nPermission is hereby granted, free of charge\n"


class LicenceKindTest(unittest.TestCase):
    def test_a_licence_that_only_mentions_another_is_not_named_as_it(self):
        self.assertEqual(licence_kind(BUSL), "other")
        self.assertEqual(licence_kind(BOOST), "other")
        with tempfile.TemporaryDirectory() as tmp:
            repo = repos.bare(Path(tmp))
            (repo / "LICENSE").write_text(BUSL)
            kit(repo, {"kind": "list"}, "someone", "Some One")
            notice = (repo / "NOTICE").read_text()
            self.assertNotIn("Apache", notice)
            self.assertIn("See LICENSE for the terms.", notice)


if __name__ == "__main__":
    unittest.main()
