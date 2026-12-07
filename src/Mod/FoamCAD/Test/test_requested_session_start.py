# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2347: the launcher's requested session (Gui/agent_session._start_requested), with fakes.

A window started by Launch-FoamCAD-MCP.ps1 -Gui -Document opens the file in time slices
(BUG-2252). After 5 s the old code stopped waiting and opened the file a second time, blocking,
while the stepped open still ran; a failure there was only printed to the console, so the MCP host
waited out its whole deadline. Plain CPython.
"""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import agent_session, open_session  # noqa: E402


class FakeApp:
    def __init__(self):
        self.Console = types.SimpleNamespace(PrintMessage=lambda *a: None, PrintError=lambda *a: None)
        self.opened = []

    def listDocuments(self):
        return {}

    def openDocument(self, path):
        self.opened.append(path)
        raise RuntimeError("second open of %s" % path)

    def newDocument(self):
        raise RuntimeError("no document")


class RequestedStart(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.app = FakeApp()
        self.timers = []
        qtcore = types.SimpleNamespace(QTimer=types.SimpleNamespace(
            singleShot=lambda ms, fn: self.timers.append(fn)))
        modules = {"FoamApp": self.app, "PySide": types.SimpleNamespace(QtCore=qtcore),
                   "PySide.QtCore": qtcore, "Gui.commands": types.SimpleNamespace(session=lambda doc: doc)}
        patcher = patch_modules(modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.folder.name})
        env.start()
        self.addCleanup(env.stop)

    def test_it_keeps_waiting_while_the_stepped_open_of_its_file_runs(self):
        path = os.path.join(self.folder.name, "Big.FCStd")
        with mock.patch.object(open_session, "request_state", return_value="pending"):
            agent_session._start_requested("sid", path, attempt=60)
        self.assertEqual(self.app.opened, [])
        self.assertEqual(len(self.timers), 1)

    def test_a_failure_is_recorded_for_the_waiting_host(self):
        agent_session._start_requested("sid-failed", "")
        record = Path(self.folder.name) / "FoamCAD" / "sessions" / "sid-failed.failed"
        self.assertIn("RuntimeError: no document", record.read_text(encoding="utf-8"))

    def test_agent_access_that_fails_to_start_tells_the_waiting_host(self):
        broken = mock.patch.object(agent_session, "_install_agent_access", side_effect=OSError("pipe denied"))
        with broken, mock.patch.dict(os.environ, {"FOAMCAD_AGENT_SESSION": "sid-access"}):
            with self.assertRaises(OSError):
                agent_session.install_agent_access()
            self.assertNotIn("FOAMCAD_AGENT_SESSION", os.environ)
        record = Path(self.folder.name) / "FoamCAD" / "sessions" / "sid-access.failed"
        self.assertIn("OSError: pipe denied", record.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
