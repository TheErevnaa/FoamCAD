# SPDX-License-Identifier: LGPL-2.1-or-later
"""App endpoint save/open edge cases: BUG-226 (renamed save) and BUG-240 (interrupted save)."""

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent.app_endpoint import AppEndpoint  # noqa: E402
from foamcad.agent.errors import ErrorCode  # noqa: E402
from test_app_endpoint import _Host  # noqa: E402


class SavePaths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.host = _Host(self.tmp.name)
        self.endpoint = AppEndpoint(self.host, endpoint_id="app-test")

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, method, **args):
        return self.endpoint.handle_message({"type": "app", "method": method, "args": args})

    def test_paths_core_would_rename_are_refused_before_saving(self):
        for name in ("CON", "x.FCStd.", "x.FCStd ", "plain"):
            reply = self.call("save", document="A", path=os.path.join(self.tmp.name, name))
            self.assertEqual(reply["error"]["code"], ErrorCode.INVALID_INPUT.value, name)
        self.assertEqual(self.host.saved, [])

    def test_a_save_that_lands_under_another_name_is_refused(self):
        requested = os.path.join(self.tmp.name, "b.FCStd")
        written = os.path.join(self.tmp.name, "b.FCStd.FCStd")

        def save_document(name, path):
            Path(written).write_bytes(b"FCStd")
            return written

        self.host.save_document = save_document
        reply = self.call("save", document="A", path=requested)
        self.assertEqual(reply["error"]["code"], ErrorCode.EXPORT_FAILURE.value)
        self.assertEqual(reply["error"]["details"]["written"], written)

    def test_open_of_missing_file_reports_an_interrupted_save(self):
        target = os.path.join(self.tmp.name, "lost.FCStd")
        temp = target + ".0f8fad5b-d9cb-469f-a165-70867728950e"
        with zipfile.ZipFile(temp, "w") as archive:
            archive.writestr("Document.xml", "<Document/>")
        reply = self.call("open", path=target)
        self.assertEqual(reply["error"]["code"], ErrorCode.MISSING_REFERENCE.value)
        self.assertIn("interrupted", reply["error"]["message"])
        self.assertEqual(reply["error"]["details"]["interrupted_save"]["source"], temp)

    def test_open_of_plainly_missing_file_is_unchanged(self):
        reply = self.call("open", path=os.path.join(self.tmp.name, "nothing.FCStd"))
        self.assertEqual(reply["error"]["code"], ErrorCode.MISSING_REFERENCE.value)
        self.assertNotIn("interrupted", reply["error"]["message"])


if __name__ == "__main__":
    unittest.main()
