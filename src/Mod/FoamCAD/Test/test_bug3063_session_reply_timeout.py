# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3063: SessionClient never waits forever for a FoamCAD that does not answer.

A fake session peer on a real named pipe signs the client in and then reads requests without ever answering
(a FoamCAD whose Python cannot run, or one that died without closing the pipe). The client must give up after
its bound, close the connection and raise a CadApiError that says FoamCAD did not answer; the next request
reconnects. The bounds must stay longer than the server's own (owner dispatcher, offload wall limit).
"""
import ast
import os
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.session import SessionClient, SessionService, _recv_json, _send_json  # noqa: E402


def _dispatcher_bounds():
    """START_TIMEOUT / RUN_TIMEOUT of Gui/agent_session._QtOwnerDispatcher, read without importing Gui."""
    tree = ast.parse((MODULE / "Gui" / "agent_session.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "_QtOwnerDispatcher":
            values = {}
            for item in node.body:
                if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
                    values[item.targets[0].id] = ast.literal_eval(item.value)
            return values["START_TIMEOUT"], values["RUN_TIMEOUT"]
    raise AssertionError("_QtOwnerDispatcher not found")


class _Peer:
    """A session pipe that signs clients in; it answers requests only while ``answer`` is set."""

    def __init__(self, answer_auth=True):
        from multiprocessing.connection import Listener

        self.session_id = "bug3063-" + uuid.uuid4().hex[:12]
        self.listener = Listener(rf"\\.\pipe\foamcad-session-{self.session_id}", family="AF_PIPE")
        self.answer_auth, self.answer = answer_auth, threading.Event()
        self.received, self.connections, self._conns = [], 0, []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn = self.listener.accept()
            except Exception:  # noqa: BLE001 - listener closed
                return
            self.connections += 1
            self._conns.append(conn)
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        try:
            _recv_json(conn)
            if not self.answer_auth:
                conn.recv_bytes()  # never answers; returns when the client closes
                return
            _send_json(conn, {"ok": True, "authenticated": True})
            while True:
                message = _recv_json(conn)
                self.received.append(message)
                if self.answer.is_set():
                    _send_json(conn, {"ok": True, "result": {"echo": message.get("type")}})
        except Exception:  # noqa: BLE001 - the client closed the pipe
            pass

    def close(self):
        for conn in self._conns:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        self.listener.close()


class _ShortClient(SessionClient):
    OWNER_START_S = 0.2
    OWNER_RUN_S = 0.3
    JOB_WALL_S = 0.1
    MARGIN_S = 0.1


class ReplyBounds(unittest.TestCase):
    def test_bounds_exceed_the_servers_own(self):
        start, run = _dispatcher_bounds()
        self.assertEqual((SessionClient.OWNER_START_S, SessionClient.OWNER_RUN_S), (start, run),
                         "the client's copy of the owner dispatcher bounds is out of date")
        from foamcad.offload import service as offload

        tree = ast.parse(Path(offload.__file__).read_text(encoding="utf-8"))
        walls = [ast.literal_eval(d) for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef) and node.name == "__init__"
                 for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults) if a.arg == "wall_seconds"]
        self.assertEqual(walls, [SessionClient.JOB_WALL_S])
        client = SessionClient.__new__(SessionClient)
        self.assertEqual(client.reply_bound({"type": "input", "tool": "input_keys", "args": {"wait_ms": 5000}}),
                         5 + 2 * start + 30)
        self.assertEqual(client.reply_bound({"type": "input", "tool": "input_probe", "args": {}}), 2 + 2 * start + 30)
        self.assertEqual(client.reply_bound({"type": "execute", "request": {}}), 2 * run + 3600 + 30)
        self.assertEqual(client.reply_bound({"type": "execute", "request": {}, "wait": False}), run + 30)
        self.assertEqual(client.reply_bound({"type": "capture", "args": {"setup": {"view_set": {}}}}),
                         3 * run + SessionService.VIEW_PREPARE_TIMEOUT + 30)
        for kind in ("status", "inspect", "workflow", "job_status", "view", "query"):
            bound = client.reply_bound({"type": kind})
            self.assertGreater(bound, run)
            self.assertLess(bound, float("inf"))


@unittest.skipUnless(os.name == "nt", "named pipes")
class NoAnswer(unittest.TestCase):
    def setUp(self):
        self.peer = _Peer()
        self.addCleanup(self.peer.close)

    def _timed(self, call):
        began = time.monotonic()
        with self.assertRaises(CadApiError) as caught:
            call()
        return caught.exception, time.monotonic() - began

    def test_status_gives_up_and_closes(self):
        client = _ShortClient(self.peer.session_id, "token")
        self.addCleanup(client.close)
        error, took = self._timed(client.status)
        self.assertLess(took, 5.0)
        self.assertEqual(error.code, ErrorCode.INTERNAL_FAILURE)
        self.assertIn("FoamCAD did not answer the status request", error.message)
        self.assertEqual(error.details["reason"], "no_answer")
        self.assertTrue(client._conn.closed)

    def test_input_says_it_may_still_be_delivered(self):
        client = _ShortClient(self.peer.session_id, "token")
        self.addCleanup(client.close)
        error, took = self._timed(lambda: client.input("input_keys", {"keys": ["Escape"], "wait_ms": 100}))
        self.assertLess(took, 5.0)
        self.assertIn("did not answer the input_keys tool", error.message)
        self.assertIn("read ui_state", error.message)
        self.assertAlmostEqual(error.details["timeout_s"], 0.6, places=1)

    def test_execute_says_it_may_still_commit(self):
        from foamcad.agent.protocol import ApiRequest

        client = _ShortClient(self.peer.session_id, "token")
        self.addCleanup(client.close)
        request = ApiRequest.from_dict({"operation_id": "DOC.RECOMPUTE", "session_id": self.peer.session_id})
        error, _took = self._timed(lambda: client.execute(request))
        self.assertIn("did not answer session_execute", error.message)
        self.assertIn("read session_status", error.message)

    def test_next_request_reconnects_and_is_answered(self):
        client = _ShortClient(self.peer.session_id, "token")
        self.addCleanup(client.close)
        self._timed(client.inspect)
        self.peer.answer.set()
        self.assertEqual(client.inspect(), {"echo": "inspect"})
        self.assertEqual(self.peer.connections, 2)

    def test_answering_peer_is_unaffected(self):
        self.peer.answer.set()
        client = SessionClient(self.peer.session_id, "token")  # production bounds
        self.addCleanup(client.close)
        self.assertEqual(client.inspect(), {"echo": "inspect"})
        self.assertEqual(client.input("ui_state", {}), {"echo": "input"})


@unittest.skipUnless(os.name == "nt", "named pipes")
class NoSignIn(unittest.TestCase):
    def test_unanswered_sign_in_gives_up(self):
        peer = _Peer(answer_auth=False)
        self.addCleanup(peer.close)
        began = time.monotonic()
        with self.assertRaises(CadApiError) as caught:
            _ShortClient(peer.session_id, "token")
        self.assertLess(time.monotonic() - began, 5.0)
        self.assertIn("did not answer the session sign-in", caught.exception.message)


if __name__ == "__main__":
    unittest.main()
