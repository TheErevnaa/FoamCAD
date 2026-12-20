# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4414: document_close with discard_unsaved closed the attached document, which detached the MCP server, and
every later close was answered UNSUPPORTED_OPERATION "This headless server works on ... and cannot close it": with no
pid and no attachment the call fell to the headless-server path, even on a server bound to its window
(FOAMCAD_MCP_BIND_PID; ``document_call`` applied the bound window only when a pid was passed). Now a close (or save)
goes to the bound window, else the window whose attached document the server just closed, and with no document named
it takes that window's active document.

BUG-4415: ui_state with no session attached (after such a close, or after document_open before session_attach) was
refused, so a harness reading ``documents`` saw an empty list until session_attach. Now it reads the same window
through one of its live document sessions (the active document's first) without attaching, so documents[] lists
every open document right after document_open returns."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402

WINDOW = 17228


class FakeWindow:
    """One FoamCAD window's documents, as its app endpoint answers list and close."""

    def __init__(self, *names, active=None):
        self.docs = {name: f"s-{name}" for name in names}
        self.active = active or names[0]
        self.closed = []

    def rows(self):
        return [{"document": name, "label": name, "file_path": "", "active": name == self.active, "modified": True,
                 "session_id": sid} for name, sid in self.docs.items()]


class FakeAppClient:
    window = None

    def __init__(self, meta):
        pass

    def call(self, method, **args):
        window = FakeAppClient.window
        if method == "list":
            return {"documents": window.rows()}
        if method == "close":
            if args["document"] not in window.docs:
                raise CadApiError("MISSING_REFERENCE", f"No open document named {args['document']!r}")
            assert args.get("discard_unsaved") is True
            del window.docs[args["document"]]
            window.closed.append(args["document"])
            if window.active == args["document"]:
                window.active = next(iter(window.docs), None)
            return {"document": args["document"], "closed": True}
        raise AssertionError(method)

    def close(self):
        pass


class FakeSession:
    reads = []

    def __init__(self, session_id, auth_token=None):
        self.session_id = session_id
        self.pipe_name = "p-" + session_id

    def status(self):
        return {"session_id": self.session_id}

    def input(self, tool, args):
        FakeSession.reads.append((self.session_id, tool))
        rows = FakeAppClient.window.rows()
        return {"document": {"session": self.session_id[2:]},
                "documents": [{"name": r["document"], "modified": True} for r in rows]}

    def close(self):
        pass


class _Setup(unittest.TestCase):
    def setUp(self):
        self.window = FakeAppClient.window = FakeWindow("sk", "shdoc2", "sk5", active="sk5")
        FakeSession.reads = []
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        for name, sid in self.window.docs.items():
            (folder / f"{sid}.json").write_text(json.dumps(
                {"session_id": sid, "pid": WINDOW, "owner_mode": "live_gui", "document_id": name,
                 "pipe_name": "p-" + sid}), encoding="utf-8")
        (folder / "s-other.json").write_text(json.dumps(
            {"session_id": "s-other", "pid": 7608, "owner_mode": "live_gui", "document_id": "other",
             "pipe_name": "p-s-other"}), encoding="utf-8")
        patches = [mock.patch("foamcad.agent.session._get_discovery_dir", return_value=folder),
                   mock.patch("foamcad.agent.session.pipe_alive", return_value=True),
                   mock.patch("foamcad.agent.session.SessionClient", FakeSession),
                   mock.patch("foamcad.agent.app_endpoint.AppClient", FakeAppClient),
                   mock.patch("foamcad.agent.app_endpoint.find_app_endpoint",
                              side_effect=lambda pid=None: {"pid": pid} if pid in (None, WINDOW) else None),
                   mock.patch("foamcad.agent.input_tools.enabled", return_value=True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def server(self, bound):
        server = mcp.Server.__new__(mcp.Server)
        server.live, server.pending, server.bound_pid = None, None, bound
        server.initialized, server.launch, server.unavailable, server.inflight = True, None, None, None
        server.resolve, server.hand_detached = None, False  # the Erevnaa.AI host's chooser (8651f39ddd): not hosted
        # a headless server's own document: the path the unattached close wrongly fell to (BUG-4414)
        server.service = types.SimpleNamespace(facade=types.SimpleNamespace(
            document=types.SimpleNamespace(Name="Unnamed", Label="Unnamed", FileName="")))
        return server

    @staticmethod
    def call(server, name, **arguments):
        reply = server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments}})
        return reply["result"]

    def ok(self, result):
        self.assertFalse(result.get("isError"), json.dumps(result)[:400])
        return result["structuredContent"]


class CloseAfterCloseTests(_Setup):
    """R19 s5.py: close, close, close with discard_unsaved and no document named."""

    def _closes_every_document(self, bound):
        server = self.server(bound)
        self.ok(self.call(server, "session_attach", session_id="s-sk5", **({} if bound else {"pid": WINDOW})))
        self.assertEqual(self.ok(self.call(server, "document_close", discard_unsaved=True))["document"], "sk5")
        self.assertIsNone(server.live)  # BUG-148: closing the attached document detaches
        self.assertEqual(self.ok(self.call(server, "document_close", discard_unsaved=True))["document"], "sk",
                         "the next close takes the window's active document, not the headless server's")
        self.assertEqual(self.ok(self.call(server, "document_close", document="shdoc2",
                                           discard_unsaved=True))["document"], "shdoc2")
        self.assertEqual(self.window.closed, ["sk5", "sk", "shdoc2"])
        refused = self.call(server, "document_close", discard_unsaved=True)
        self.assertTrue(refused["isError"])
        self.assertIn("no open document", json.dumps(refused).lower())

    def test_bound_server(self):
        self._closes_every_document(WINDOW)

    def test_unbound_server_remembers_the_window_it_closed_in(self):
        self._closes_every_document(None)

    def test_session_detach_forgets_the_window_of_an_unbound_server(self):
        server = self.server(None)
        self.ok(self.call(server, "session_attach", session_id="s-sk5", pid=WINDOW))
        self.ok(self.call(server, "document_close", discard_unsaved=True))
        self.ok(self.call(server, "session_detach"))
        refused = self.call(server, "document_close", discard_unsaved=True)
        self.assertTrue(refused["isError"])
        self.assertEqual(self.window.closed, ["sk5"])


class UiStateUnattachedTests(_Setup):
    def test_bound_server_reads_the_window_through_the_active_documents_session(self):
        server = self.server(WINDOW)
        state = self.ok(self.call(server, "ui_state"))
        self.assertEqual(sorted(row["name"] for row in state["documents"]), ["shdoc2", "sk", "sk5"])
        self.assertFalse(state["attached"])
        self.assertEqual(FakeSession.reads, [("s-sk5", "ui_state")])
        self.assertIsNone(server.live)  # a read does not attach

    def test_after_a_close_the_rest_of_the_window_is_listed(self):
        server = self.server(None)
        self.ok(self.call(server, "session_attach", session_id="s-sk5", pid=WINDOW))
        self.ok(self.call(server, "document_close", discard_unsaved=True))
        state = self.ok(self.call(server, "ui_state"))
        self.assertEqual(sorted(row["name"] for row in state["documents"]), ["shdoc2", "sk"])

    def test_acting_input_tools_still_need_an_attachment(self):
        server = self.server(WINDOW)
        refused = self.call(server, "input_keys", keys=["Escape"])
        self.assertTrue(refused["isError"])
        self.assertEqual(FakeSession.reads, [])

    def test_unbound_server_with_no_window_still_refuses(self):
        refused = self.call(self.server(None), "ui_state")
        self.assertTrue(refused["isError"])
        self.assertIn("session_attach", json.dumps(refused))


class FollowTheWindowTests(_Setup):
    """D-B025-6: the attached document went in the window (replaced by a model opened from a ribbon list, or
    closed there); the window stays, and the next tool follows its document in front instead of finding no
    session until FoamCAD restarts."""

    def gone_in_the_window(self, server, name):
        del self.window.docs[name]
        self.window.active = next(iter(self.window.docs), None)
        alive = mock.patch("foamcad.agent.session.pipe_alive", side_effect=lambda pipe: pipe != "p-s-" + name)
        nap = mock.patch.object(mcp.time, "sleep")
        for patch in (alive, nap):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_next_tool_attaches_to_the_document_in_front(self):
        server = self.server(WINDOW)
        self.ok(self.call(server, "session_attach", session_id="s-sk5"))
        self.gone_in_the_window(server, "sk5")
        self.ok(self.call(server, "input_keys", keys=["Escape"]))
        self.assertEqual(server.live.session_id, "s-sk")

    def test_after_document_close_the_window_is_followed(self):
        server = self.server(None)
        self.ok(self.call(server, "session_attach", session_id="s-sk5", pid=WINDOW))
        self.ok(self.call(server, "document_close", discard_unsaved=True))
        self.ok(self.call(server, "input_keys", keys=["Escape"]))
        self.assertEqual(server.live.session_id, "s-sk")

    def test_session_detach_is_not_followed(self):
        server = self.server(WINDOW)
        self.ok(self.call(server, "session_attach", session_id="s-sk5"))
        self.ok(self.call(server, "session_detach"))
        self.assertTrue(self.call(server, "input_keys", keys=["Escape"])["isError"])
        self.assertIsNone(server.live)


class EmptyWindowTests(_Setup):
    """PLAN-032: connecting to a window with no model open makes no document; the first tool that needs one does."""

    def setUp(self):
        super().setUp()
        self.window.docs, self.window.active = {}, None
        self.calls = calls = []
        folder, window, plain = Path(self.tmp.name), self.window, FakeAppClient.call

        def answer(client, method, **args):
            calls.append(method)
            if method in ("files", "project"):
                return {"files": []}
            if method == "create":
                window.docs["Design_00"], window.active = "s-Design_00", "Design_00"
                (folder / "s-Design_00.json").write_text(json.dumps(
                    {"session_id": "s-Design_00", "pid": WINDOW, "owner_mode": "live_gui",
                     "document_id": "Design_00", "pipe_name": "p-s-Design_00"}), encoding="utf-8")
                return window.rows()[0]
            return plain(client, method, **args)

        patch = mock.patch.object(FakeAppClient, "call", answer)
        patch.start()
        self.addCleanup(patch.stop)

    def connected(self):
        server = self.server(None)
        server.launch_wait = 5
        server.start_launch(lambda: {"--window-pid": str(WINDOW)})
        return server

    def test_listing_the_files_opens_nothing(self):
        server = self.connected()
        self.ok(self.call(server, "document_list"))
        self.ok(self.call(server, "project_folder"))
        self.assertEqual((self.window.docs, server.live), ({}, None))

    def test_a_tool_that_needs_a_model_gets_one_new_document(self):
        server = self.connected()
        self.ok(self.call(server, "ui_state"))
        self.assertEqual((list(self.window.docs), server.live.session_id), (["Design_00"], "s-Design_00"))
        self.ok(self.call(server, "ui_state"))
        self.assertEqual(self.calls.count("create"), 1)

    def test_a_document_made_by_name_is_the_one_worked_in(self):
        server = self.connected()
        self.ok(self.call(server, "document_create"))
        self.ok(self.call(server, "ui_state"))
        self.assertEqual((self.calls.count("create"), server.live.session_id), (1, "s-Design_00"))


if __name__ == "__main__":
    unittest.main()
