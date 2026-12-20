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


class TestBundleStatusLine(unittest.TestCase):
    def test_the_saved_and_cancelled_lines_get_the_room_to_show_whole(self):
        """M7 D-B028-8: "support bundle saved: C:/U..." lost the file name at 1280 x 800."""
        root = Path(__file__).resolve().parents[1] / "Gui"
        support = (root / "commands_support.py").read_text(encoding="utf-8")
        self.assertEqual(support.count('nothing was saved\\n"), whole=True)'), 2)
        self.assertIn("whole=True)  # M7 D-B028-8", support)
        status = (root / "statusbar.py").read_text(encoding="utf-8")
        self.assertIn("def user_message(text, whole=False):", status)
        # merged with lane d (D-B052-5): every notice with text gets room, so whole=True ones do
        self.assertIn("        if text:\n            try:\n                _make_room(", status)


if __name__ == "__main__":
    unittest.main()
