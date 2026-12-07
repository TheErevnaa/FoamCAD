# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-10): the local support bundle a user can make after a crash (nothing is uploaded)."""

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.release import support_bundle as bundle  # noqa: E402


class TestLocalBundle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.diag = self.tmp / "Diagnostics"
        self.diag.mkdir()
        (self.diag / "fault.log").write_text(
            "crash 1 at C:/Users/bob/Documents/part.FCStd mail bob@example.com\n".replace("/", chr(92)),
            encoding="utf-8")
        (self.diag / "crash-1-20261021.dmp").write_bytes(b"MDMP" + b"password=hunter2" * 4)

    def make(self, diag=None):
        stage = self.tmp / "stage"
        inputs, info = bundle.stage_local_inputs(diag if diag is not None else self.diag,
                                                 "report line\nsecret: abc123\n", "FoamCAD 0.1", stage)
        out = self.tmp / "out" / "support.zip"
        manifest = bundle.assemble(stage, out, inputs, candidate_id="local", support_case_id="local")
        return out, manifest, info

    def test_the_bundle_verifies_and_is_redacted(self):
        out, manifest, _ = self.make()
        self.assertEqual(bundle.verify(out), ())
        with zipfile.ZipFile(out) as archive:
            fault = archive.read("fault.log").decode()
            report = archive.read("report-view.txt").decode()
        self.assertNotIn("bob@example.com", fault)
        self.assertNotIn("Users" + chr(92) + "bob", fault)
        self.assertNotIn("abc123", report)
        self.assertEqual({e["path"] for e in manifest["entries"]},
                         {"fault.log", "report-view.txt", "system.txt", "crash-dumps.txt"})

    def test_a_dump_is_listed_but_never_copied(self):
        out, _, info = self.make()
        with zipfile.ZipFile(out) as archive:
            self.assertNotIn("crash-1-20261021.dmp", archive.namelist())
            listing = archive.read("crash-dumps.txt").decode()
        self.assertIn("crash-1-20261021.dmp", listing)
        self.assertIn("not included", listing)
        self.assertEqual(info["dumps"], 1)

    def test_no_diagnostics_folder_still_makes_a_bundle(self):
        out, manifest, info = self.make(diag=self.tmp / "nowhere")
        self.assertEqual(bundle.verify(out), ())
        self.assertEqual(info["dumps"], 0)
        self.assertNotIn("fault.log", {e["path"] for e in manifest["entries"]})


if __name__ == "__main__":
    unittest.main()
