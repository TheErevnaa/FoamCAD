# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2261: MCP document_save with `path` equal to the document's own file is a plain Save.

The second Save As to the same .foamcad failed in core with a false "read-only"
error while a pathless save worked; the endpoint now saves such a call the
pathless way, however the path is spelled.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent.app_endpoint import AppEndpoint  # noqa: E402
from test_app_endpoint import _Host  # noqa: E402


class SameFileSave(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.host = _Host(self.tmp.name)
        self.file = self.host.docs["A"]
        Path(self.file).write_bytes(b"FCStd")
        self.calls = []

        def save_document(name, path):
            self.calls.append(path)
            if path is not None:
                raise OSError("Unable to save document because file is marked as read-only")
            return self.file

        self.host.save_document = save_document
        self.endpoint = AppEndpoint(self.host, endpoint_id="app-test")

    def save(self, path):
        return self.endpoint.handle_message({"type": "app", "method": "save",
                                             "args": {"document": "A", "path": path}})

    def test_same_path_in_any_spelling_saves_without_a_path(self):
        spellings = [self.file, self.file.replace("\\", "/"),
                     os.path.join(os.path.dirname(self.file), ".", os.path.basename(self.file))]
        if os.name == "nt":
            spellings.append(self.file.upper())
        for spelling in spellings:
            reply = self.save(spelling)
            self.assertNotIn("error", reply, spelling)
            self.assertTrue(reply["result"]["saved"], spelling)
        self.assertEqual(self.calls, [None] * len(spellings))

    def test_another_path_is_still_a_save_as(self):
        other = os.path.join(self.tmp.name, "b.foamcad")
        reply = self.save(other)
        self.assertIn("error", reply)
        self.assertEqual(self.calls, [other])


if __name__ == "__main__":
    unittest.main()
