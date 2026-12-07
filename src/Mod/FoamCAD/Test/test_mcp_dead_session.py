# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2347: a gone FoamCAD session must not lock the MCP host.

Seen 2026-11-11: the launcher's server waited on a session that was never published (its deadline had
long passed, the launched pid still alive), and every tool call -- session_list and session_detach
included -- answered BUSY_DOCUMENT. The owner side here is a plain CPython child publishing a real
SessionServer on a named pipe in a private LOCALAPPDATA, so no other session on the machine is seen
or touched. The child exits by itself (stdin command), never by a kill. Plain CPython, Windows only.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter  # noqa: E402

from foamcad.agent.mcp import Server  # noqa: E402

MODULE = Path(__file__).resolve().parents[1]
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
OWNER = (
    "import os, sys\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "from types import SimpleNamespace\n"
    "from foamcad.agent.session import SessionService, SessionServer\n"
    "server = SessionServer(SessionService(SimpleNamespace(document=SimpleNamespace(Name='Doc'), head='r0'),\n"
    "                                      session_id=sys.argv[1]))\n"
    "server.start()\n"
    "print('ready', flush=True)\n"
    "if sys.stdin.readline().strip() == 'stop':\n"
    "    server.stop()\n"
    "os._exit(0)\n"
)


@unittest.skipUnless(os.name == "nt", "named pipes")
class DeadSession(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.saved = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = self.folder.name
        self.sessions = Path(self.folder.name) / "FoamCAD" / "sessions"
        self.owners = []

    def tearDown(self):
        for owner in self.owners:
            if owner.poll() is None:
                owner.stdin.close()
                owner.wait(60)
        if self.saved is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self.saved
        self.folder.cleanup()

    def owner(self):
        session_id = str(uuid.uuid4())
        process = subprocess.Popen([python_interpreter(), "-c", OWNER, session_id, str(MODULE)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                   env={**os.environ, "PYTHONPATH": ""})
        self.owners.append(process)
        self.assertEqual(process.stdout.readline().strip(), "ready")
        return session_id, process

    def end(self, process, how):
        process.stdin.write(how + "\n")
        process.stdin.flush()
        process.wait(60)  # exiting is "eventually": a loaded machine can take over 10 s to end the child

    def server(self):
        server = Server(SimpleNamespace(state=lambda: {"standalone": True}))
        server.dispatch(INIT)
        return server

    def call(self, server, name, **arguments):
        reply = server.dispatch({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments}})
        return reply["result"]["structuredContent"], reply["result"]["isError"]

    def test_a_pending_launch_past_its_deadline_does_not_block_the_session_tools(self):
        # The 2026-11-11 state: the launched pid is alive (this process) and never published.
        server = self.server()
        server.pending = (str(uuid.uuid4()), time.monotonic() - 1, os.getpid())
        value, error = self.call(server, "session_list")
        self.assertFalse(error, value)
        self.assertEqual(value, {"sessions": []})
        value, error = self.call(server, "session_detach")
        self.assertFalse(error, value)
        self.assertIsNone(server.pending)
        value, error = self.call(server, "document_open", path="x.FCStd")
        self.assertNotEqual(value.get("code"), "BUSY_DOCUMENT", value)

    def test_a_pending_launch_past_its_deadline_is_reported_once_then_dropped(self):
        server = self.server()
        server.pending = (str(uuid.uuid4()), time.monotonic() - 1, os.getpid())
        value, error = self.call(server, "workflow_state")
        self.assertTrue(error)
        self.assertNotEqual(value.get("code"), "BUSY_DOCUMENT", value)
        self.assertIn("session_list", value.get("message", ""))
        self.assertIsNone(server.pending)
        value, error = self.call(server, "workflow_state")
        self.assertEqual((value, error), ({"standalone": True}, False))

    def test_a_window_that_could_not_start_its_session_says_why(self):
        session_id = str(uuid.uuid4())
        from foamcad.agent.session import write_start_failure
        write_start_failure(session_id, "RuntimeError: boom")
        server = self.server()
        server.pending = (session_id, time.monotonic() + 600, os.getpid())
        value, error = self.call(server, "workflow_state")
        self.assertTrue(error)
        self.assertEqual(value["code"], "INTERNAL_FAILURE", value)
        self.assertIn("RuntimeError: boom", value["message"])
        self.assertIsNone(server.pending)
        self.assertFalse((self.sessions / f"{session_id}.failed").exists())

    def test_the_launched_process_is_followed_by_handle_not_by_a_reusable_pid(self):
        from foamcad.agent.mcp import _hold_process
        child = subprocess.Popen([python_interpreter(), "-c", "import sys; sys.stdin.readline()"],
                                 stdin=subprocess.PIPE)
        server = self.server()
        # the pid in the record now names a live process (this one): what a reused pid looks like
        server.pending = (str(uuid.uuid4()), time.monotonic() + 600, os.getpid())
        server.pending_process = _hold_process(child.pid)
        child.stdin.close()
        child.wait(60)
        value, error = self.call(server, "workflow_state")
        self.assertEqual(value.get("code"), "INTERNAL_FAILURE", value)
        self.assertIn("exited before publishing", value["message"])
        self.assertIsNone(server.pending)

    def test_session_attach_replaces_a_pending_launch(self):
        session_id, _process = self.owner()
        server = self.server()
        server.pending = (str(uuid.uuid4()), time.monotonic() + 600, os.getpid())
        value, error = self.call(server, "session_attach", session_id=session_id)
        self.assertFalse(error, value)
        self.assertIsNone(server.pending)
        self.assertEqual(server.live.session_id, session_id)

    def check_owner_gone(self, how):
        session_id, process = self.owner()
        server = self.server()
        value, error = self.call(server, "session_attach", session_id=session_id)
        self.assertFalse(error, value)
        self.end(process, how)
        value, error = self.call(server, "session_list")
        self.assertEqual((value, error), ({"sessions": []}, False))
        value, error = self.call(server, "workflow_state")
        self.assertEqual((value, error), ({"standalone": True}, False))  # dropped, not a pipe error
        self.assertIsNone(server.live)
        self.assertFalse((self.sessions / f"{session_id}.json").exists())
        value, error = self.call(server, "document_open", path="x.FCStd")
        self.assertTrue(error)
        self.assertEqual(value.get("code"), "INVALID_INPUT", value)  # "name the window": nothing to open in
        value, error = self.call(server, "session_detach")
        self.assertEqual((value, error), ({"attached": False}, False))
        # A new window's session attaches on the same host.
        second, _ = self.owner()
        value, error = self.call(server, "session_attach", session_id=second)
        self.assertFalse(error, value)
        self.assertEqual(value["session_id"], second)

    def test_owner_closed_cleanly(self):
        self.check_owner_gone("stop")

    def test_owner_gone_without_cleanup_leaves_no_stale_record(self):
        session_id, process = self.owner()
        server = self.server()
        self.call(server, "session_attach", session_id=session_id)
        self.end(process, "exit")
        self.assertTrue((self.sessions / f"{session_id}.json").exists())  # the stale record a crash leaves
        value, error = self.call(server, "document_open", path="x.FCStd")
        self.assertNotIn(value.get("code"), ("BUSY_DOCUMENT", "INTERNAL_FAILURE"), value)
        self.assertIsNone(server.live)
        self.assertFalse((self.sessions / f"{session_id}.json").exists())

    def test_a_live_owner_is_kept(self):
        session_id, _process = self.owner()
        server = self.server()
        self.call(server, "session_attach", session_id=session_id)
        value, error = self.call(server, "session_status")
        self.assertFalse(error, value)
        self.assertEqual(server.live.session_id, session_id)
        self.assertTrue(json.loads((self.sessions / f"{session_id}.json").read_text(encoding="utf-8"))["pid"])


WINDOWS = (
    "import sys, threading\n"
    "from PySide6 import QtCore, QtWidgets\n"
    "app = QtWidgets.QApplication([])\n"
    "main = QtWidgets.QMainWindow(); main.setWindowTitle('FoamCAD 1.1 - Doc'); main.show()\n"
    "dock = QtWidgets.QWidget(main, QtCore.Qt.Tool); dock.setWindowTitle('Model'); dock.show()\n"
    "owned = QtWidgets.QMessageBox(main); owned.setWindowTitle('FoamCAD migration'); owned.show()\n"
    "alone = QtWidgets.QMessageBox(); alone.setWindowTitle('FoamCAD Document Recovery'); alone.show()\n"
    "done = threading.Event()\n"
    "threading.Thread(target=lambda: (sys.stdin.readline(), done.set()), daemon=True).start()\n"
    "timer = QtCore.QTimer(); timer.timeout.connect(lambda: done.is_set() and app.quit()); timer.start(50)\n"
    "QtCore.QTimer.singleShot(500, lambda: print('ready', flush=True))\n"
    "app.exec()\n"
)


@unittest.skipUnless(os.name == "nt", "window enumeration")
class StartupDialogs(unittest.TestCase):
    """BUG-2347: a startup dialog is named even when its title starts with "FoamCAD"."""

    def test_window_kind_not_title_decides(self):
        from foamcad.agent.mcp import _is_dialog
        # styles as Qt 6 sets them (seen 2026-11-12): only the main window has WS_MINIMIZEBOX
        self.assertFalse(_is_dialog("FoamCAD 1.1 - Doc", False, 0x9ECF0000, 0x100))  # main window
        self.assertTrue(_is_dialog("FoamCAD Document Recovery", False, 0x96C80000, 0x100))  # parentless
        self.assertTrue(_is_dialog("FoamCAD migration", True, 0x9EC80000, 0x100))  # parented
        self.assertFalse(_is_dialog("Model", True, 0x9ECC0000, 0x180))  # floating dock / tool window
        self.assertFalse(_is_dialog("", True, 0x96C80000, 0x100))

    def test_qt_message_boxes_titled_foamcad_are_named_and_the_main_window_is_not(self):
        from foamcad.agent.mcp import _dialog_titles
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("PySide6")
        # The windows must be native: under discover, options_offscreen_check (imported at load time by
        # test_manipulator_offscreen) has already set QT_QPA_PLATFORM=offscreen in this process, and a child
        # inheriting it shows no window to enumerate.
        env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
        child = subprocess.Popen([python_interpreter(), "-c", WINDOWS], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True, env=env)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            titles = sorted(_dialog_titles(child.pid))
        finally:
            child.stdin.write("quit\n")
            child.stdin.flush()
            child.wait(20)
        self.assertEqual(titles, ["FoamCAD Document Recovery", "FoamCAD migration"])


if __name__ == "__main__":
    unittest.main()
