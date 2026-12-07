"""BUG-3755: document_open on a document that is already open brings it to the front."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.app_endpoint import AppEndpoint  # noqa: E402
from test_app_endpoint import _Host  # noqa: E402


class OpenFocus(unittest.TestCase):
    def test_reopen_activates(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = _Host(tmp)
            Path(host.docs["A"]).write_bytes(b"FCStd")
            endpoint = AppEndpoint(host, lambda cb: cb(), endpoint_id="app-p27")
            host.new_document("B")
            self.assertEqual(host.active, "B")
            reply = endpoint.handle_message({"type": "app", "method": "open", "args": {"path": host.docs["A"]}})
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(host.active, "A")
            self.assertTrue(reply["result"]["active"])
            self.assertEqual(host.opened, [])


if __name__ == "__main__":
    unittest.main()
