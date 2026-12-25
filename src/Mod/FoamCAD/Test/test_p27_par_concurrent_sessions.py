# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3999: four GUI test sessions at once. gui_evidence wrote one shared evidence file and printed no record path;
an MCP server attached by session id could act on another packet's FoamCAD window. Now each run writes its own
evidence file and prints its record and pid, and a server bound to a window (FOAMCAD_MCP_BIND_PID) or attaching
while several windows are live never lands on someone else's window."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "Distribution"))

import gui_evidence as ge  # noqa: E402
from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402


class _Discovery:
    """A temporary session discovery folder with sessions of given (id, pid, owner_mode)."""

    def __init__(self, *sessions):
        self.sessions = sessions

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        for session_id, pid, mode in self.sessions:
            (folder / f"{session_id}.json").write_text(json.dumps(
                {"session_id": session_id, "pid": pid, "owner_mode": mode, "pipe_name": "p-" + session_id}),
                encoding="utf-8")
        self.patches = [mock.patch("foamcad.agent.session._get_discovery_dir", return_value=folder),
                        mock.patch("foamcad.agent.session.pipe_alive", return_value=True)]
        for patch in self.patches:
            patch.start()
        return folder

    def __exit__(self, *exc):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()


def _server(bound=None):
    server = mcp.Server.__new__(mcp.Server)
    server.live, server.pending, server.bound_pid = None, None, bound
    server.resolve, server.hand_detached = None, False
    return server


class FakeClient:
    def __init__(self, session_id, auth_token=None):
        self.session_id = session_id
        self.pipe_name = "p-" + session_id

    def status(self):
        return {"session_id": self.session_id}

    def close(self):
        pass


class BoundServer(unittest.TestCase):
    def test_bind_pid_comes_from_the_environment(self):
        self.assertIsNone(mcp.bound_pid({}))
        self.assertEqual(mcp.bound_pid({mcp.BIND_PID_ENV: "41468"}), 41468)

    def test_bound_server_refuses_another_windows_session(self):
        server = _server(bound=41468)
        with _Discovery(("mine", 41468, "live_gui"), ("theirs", 7608, "live_gui")), \
                mock.patch("foamcad.agent.session.SessionClient", FakeClient):
            with self.assertRaises(CadApiError) as refused:
                server.attach("theirs", server.attach_pid("theirs", None))
            self.assertIn("7608", str(refused.exception))
            self.assertIsNone(server.live)
            with self.assertRaises(CadApiError):
                server.attach_pid("theirs", 7608)  # naming the other window is refused too
            self.assertTrue(server.attach("mine", server.attach_pid("mine", None))["attached"])
            self.assertEqual(server.live.session_id, "mine")

    def test_bound_server_does_not_open_or_quit_in_another_window(self):
        server = _server(bound=41468)
        for call in (lambda: server.document_call("open", {"path": "D:/x.foamcad", "pid": 7608}),
                     lambda: server.quit_app({"discard_unsaved": True, "pid": 7608})):
            with self.assertRaises(CadApiError) as refused:
                call()
            self.assertIn("bound to FoamCAD process 41468", str(refused.exception))


class DriftAfterAttach(unittest.TestCase):
    """P3a (2026-11-24): the bridge's attachment moved to another agent's session and a click plus Return committed
    a Fillet in that window. Every call after attach checks the session still belongs to the attached (and bound)
    window; a re-attach to another window is refused and keeps the attachment."""

    def _dispatching(self, bound):
        server = _server(bound)
        server.initialized, server.launch, server.unavailable, server.inflight = True, None, None, None
        return server

    @staticmethod
    def _call(server, name, **arguments):
        reply = server.dispatch({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments}})
        return reply["result"]

    def _drift(self, bound, attach_pid):
        server = self._dispatching(bound)
        with _Discovery(("mine", 41468, "live_gui"), ("work1", 7608, "live_gui")) as folder,                 mock.patch("foamcad.agent.session.SessionClient", FakeClient):
            self.assertFalse(self._call(server, "session_attach", session_id="mine",
                                         **({"pid": attach_pid} if attach_pid else {}))["isError"])
            # another window's session attach (what a stray caller sends) is refused, the attachment stays
            refused = self._call(server, "session_attach", session_id="work1")
            self.assertTrue(refused["isError"], refused)
            self.assertEqual(server.live.session_id, "mine")
            # the attached session's record now names another process: the next call refuses and detaches
            (folder / "mine.json").write_text(json.dumps({"session_id": "mine", "pid": 7608, "owner_mode": "live_gui",
                                                          "pipe_name": "p-mine"}), encoding="utf-8")
            drifted = self._call(server, "input_keys", keys=["Return"])
            self.assertTrue(drifted["isError"], drifted)
            self.assertIn("now belongs to FoamCAD process 7608", json.dumps(drifted))
            self.assertIsNone(server.live)

    def test_bound_server_refuses_after_drift(self):
        self._drift(bound=41468, attach_pid=None)

    def test_unbound_server_attached_with_a_pid_refuses_after_drift(self):
        self._drift(bound=None, attach_pid=41468)


class UnboundAttach(unittest.TestCase):
    def test_several_windows_need_a_pid(self):
        server = _server()
        with _Discovery(("mine", 41468, "live_gui"), ("theirs", 7608, "live_gui")), \
                mock.patch("foamcad.agent.session.SessionClient", FakeClient):
            with self.assertRaises(CadApiError) as refused:
                server.attach_pid("mine", None)
            self.assertIn("Several FoamCAD windows", str(refused.exception))
            self.assertEqual(server.attach_pid("mine", 41468), 41468)
            with self.assertRaises(CadApiError):
                server.attach("theirs", 41468)  # a pid that does not own the session
            self.assertTrue(server.attach("mine", 41468)["attached"])

    def test_one_window_or_a_headless_session_needs_no_pid(self):
        server = _server()
        with _Discovery(("mine", 41468, "live_gui"), ("cmd", 9000, "headless")):
            self.assertIsNone(server.attach_pid("mine", None))
        with _Discovery(("mine", 41468, "live_gui"), ("theirs", 7608, "live_gui"), ("cmd", 9000, "headless")):
            self.assertIsNone(server.attach_pid("cmd", None))

    def test_session_attach_takes_a_pid(self):
        row = next(row for row in mcp.TOOLS if row[0] == "session_attach")
        self.assertIn("pid", row[2])
        self.assertIsNone(mcp.argument_problem(row, {"session_id": "s", "pid": 1}))
        self.assertIsNone(mcp.argument_problem(row, {"session_id": "s"}))  # pid stays optional


class EvidenceFiles(unittest.TestCase):
    def test_each_run_has_its_own_evidence_file(self):
        root = Path("D:/r")
        first = ge.default_evidence_path(root, [Path("replay_r4.py")], now=0, pid=11)
        second = ge.default_evidence_path(root, [Path("replay_r3.py")], now=0, pid=12)
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, root / "build" / "release" / "gui-evidence")
        self.assertTrue(first.name.startswith("replay_r4-") and first.name.endswith("-11.json"))

    def test_record_path_and_pid_are_always_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / "session.json"
            result = ge.GuiSessionResult(ok=False, returncode=1, timed_out=False, session_file=str(record), pid=5)
            self.assertEqual(ge.record_lines(result), [f"session record: none written (expected at {record})",
                                                       "FoamCAD pid: 5"])
            record.write_text("{}", encoding="utf-8")
            self.assertEqual(ge.record_lines(result)[0], f"session record: {record}")
        self.assertEqual(ge.record_lines(ge.GuiSessionResult(ok=False, returncode=None, timed_out=False)),
                         ["session record: none written", "FoamCAD pid: not started"])
        self.assertIn("session_file", result.to_dict())

    def test_main_prints_the_record_and_writes_its_own_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "x_check.py").write_text("print('[PASS] x')\n", encoding="utf-8")
            record = root / "session.json"
            record.write_text("{}", encoding="utf-8")
            result = ge.GuiSessionResult(ok=True, returncode=0, timed_out=False, verdict="PASS",
                                         session_file=str(record), pid=4242)
            out = io.StringIO()
            with mock.patch.object(ge.dirlock, "acquire", return_value=contextlib.nullcontext()), \
                    mock.patch.object(ge, "run_gui_session", return_value=result), \
                    mock.patch.object(ge, "evidence_document", return_value={"ok": True}), \
                    contextlib.redirect_stdout(out):
                code = ge.main(["--script", str(root / "x_check.py"), "--root", str(root), "--skip-build-check"])
            text = out.getvalue()
            self.assertEqual(code, 0)
            self.assertIn(f"session record: {record}", text)
            self.assertIn("FoamCAD pid: 4242", text)
            written = [p for p in (root / "build" / "release" / "gui-evidence").glob("x_check-*.json")]
            self.assertEqual(len(written), 1)
            self.assertFalse((root / "build" / "release" / "foamcad-gui-evidence.json").exists())

    def test_driver_binds_mcp_servers_to_its_own_window(self):
        self.assertIn('os.environ["FOAMCAD_MCP_BIND_PID"] = str(os.getpid())', ge._DRIVER)
        self.assertEqual(mcp.BIND_PID_ENV, "FOAMCAD_MCP_BIND_PID")


if __name__ == "__main__":
    unittest.main()
