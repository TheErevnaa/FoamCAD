# SPDX-License-Identifier: LGPL-2.1-or-later
"""Erevnaa.AI hosting (Handover_for_FoamCAD, 2026-12-18): the agent drives the FoamCAD window the host shows.

FOAMCAD_HOST_WINDOW_FILE names the host's FoamCAD process (or a parent of it); under FOAMCAD_HOSTED=1 the launcher
never starts a window; under either, the window is chosen at a tool call, again while attached to nothing.
Without the variables nothing changes. Plain CPython.
"""
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from foamcad.agent import app_endpoint, mcp
from foamcad.agent.app_endpoint import (HOSTED_REFUSAL, AppEndpoint, AppEndpointServer, launcher_choice,
                                        process_tree)
from foamcad.agent.mcp import Server, serve

from test_app_endpoint import _Host

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
HAND_PID = 999999  # a FoamCAD the person started by hand


def call(server, name, /, **arguments):
    reply = server.dispatch({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                             "params": {"name": name, "arguments": arguments}})
    return reply["result"]["structuredContent"]


class HostedChoice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "host-window.json"
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name,
                                                "FOAMCAD_HOST_WINDOW_FILE": str(self.file)})
        self.env.start()
        os.environ.pop("FOAMCAD_HOSTED", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def host_pid(self, pid):
        self.file.write_text(json.dumps({"pid": pid, "project": self.tmp.name, "updated": "2026-12-18T09:58:55Z"}),
                             encoding="utf-8")

    def window(self, sessions, pid=None):
        host = _Host(self.tmp.name)
        host.sessions = sessions
        server = AppEndpointServer(AppEndpoint(host))
        server.start()
        self.addCleanup(server.stop)
        if pid is not None:
            meta = json.loads(server.discovery_file.read_text(encoding="utf-8"))
            server.discovery_file.write_text(json.dumps({**meta, "pid": pid}), encoding="utf-8")
        return server

    def test_no_tab_under_the_host_refuses_and_starts_nothing(self):
        # Acceptance 2: no file, then a null pid, then a dead pid; never "start"
        os.environ["FOAMCAD_HOSTED"] = "1"
        for state in (None, {"pid": None}, {"pid": HAND_PID}):
            if state is not None:
                self.file.write_text(json.dumps(state), encoding="utf-8")
            with mock.patch.object(app_endpoint, "process_tree", return_value=set()):
                choice = launcher_choice()
            self.assertEqual(choice["action"], "refuse", state)
            self.assertEqual(choice["message"], HOSTED_REFUSAL)
            self.assertIn("open_app", choice["message"])

    def test_several_tabs_and_none_chosen_is_said(self):
        # BUG-4907: no window is guessed, also with one endpoint only, and nothing is started
        self.window({"A": "sid-tab"})
        self.file.write_text(json.dumps({"pid": None, "choose": True}), encoding="utf-8")
        for hosted in ("1", "0"):
            os.environ["FOAMCAD_HOSTED"] = hosted
            choice = launcher_choice()
            self.assertEqual((choice["action"], choice["message"]), (
                "refuse", "Several FoamCAD tabs are open. Call `open_app` with app `foamcad` to choose one."))
        self.file.write_text(json.dumps({"pid": os.getpid(), "choose": True}), encoding="utf-8")
        self.assertEqual(launcher_choice()["session_id"], "sid-tab", "a pid is a choice")

    def test_hosted_without_a_window_file_never_starts(self):
        self.env.stop()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name, "FOAMCAD_HOSTED": "1"}):
            os.environ.pop("FOAMCAD_HOST_WINDOW_FILE", None)
            self.assertEqual(launcher_choice()["message"], HOSTED_REFUSAL)
        self.env.start()

    def test_the_host_window_wins_over_a_hand_started_one(self):
        # Acceptance 3: two windows, no BUG-072 ambiguity refusal: the host's is chosen
        self.window({"A": "sid-tab"})
        self.window({"A": "sid-hand"}, pid=HAND_PID)
        self.assertEqual(launcher_choice()["action"], "refuse", "no pid in the file yet: BUG-072 as before")
        self.host_pid(os.getpid())
        self.assertEqual(launcher_choice()["session_id"], "sid-tab")
        self.assertEqual(launcher_choice(pid=HAND_PID)["session_id"], "sid-hand", "-ProcessId still names one")

    def test_a_restarted_tab_is_followed(self):
        # Acceptance 4: the file names the new pid; the next choice is that window
        self.window({"A": "sid-new"})
        self.window({"A": "sid-old"}, pid=HAND_PID)
        self.host_pid(HAND_PID)
        with mock.patch.object(app_endpoint, "process_tree", side_effect=lambda pid: {pid}):
            self.assertEqual(launcher_choice()["session_id"], "sid-old")
            self.host_pid(os.getpid())
            self.assertEqual(launcher_choice()["session_id"], "sid-new")

    def test_a_host_window_still_starting_is_called_again(self):
        self.window({"A": "sid-hand"}, pid=HAND_PID)
        self.host_pid(4242)
        with mock.patch.object(app_endpoint, "process_tree", return_value={4242}):
            choice = launcher_choice(running=True)
        self.assertEqual((choice["action"], choice.get("retryable")), ("refuse", True))
        self.assertIn("process 4242", choice["message"])

    @unittest.skipUnless(os.name == "nt", "process snapshot")
    def test_a_child_of_the_host_process_matches(self):
        self.assertIn(os.getpid(), process_tree(os.getppid()))
        self.assertEqual(process_tree(HAND_PID * 4 + 3), set())
        self.window({"A": "sid-child"})
        self.window({"A": "sid-hand"}, pid=HAND_PID)
        self.host_pid(os.getppid())  # the host started a launcher, which started this FoamCAD
        self.assertEqual(launcher_choice()["session_id"], "sid-child")

    def test_standalone_is_unchanged(self):
        # Acceptance 5
        self.env.stop()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name}):
            for name in ("FOAMCAD_HOSTED", "FOAMCAD_HOST_WINDOW_FILE"):
                os.environ.pop(name, None)
            self.assertEqual(launcher_choice(), {"action": "start"})
        self.env.start()


class HostedServer(unittest.TestCase):
    """§1: the choice runs at a tool call, not at the handshake, and again while attached to nothing."""

    def test_the_handshake_runs_no_launcher_under_the_host(self):
        ran = []
        service = SimpleNamespace(launcher=lambda: ran.append(1) or {"--unavailable": "x"})
        for env in ({"FOAMCAD_HOSTED": "1"}, {"FOAMCAD_HOST_WINDOW_FILE": "w.json"}):
            with mock.patch.dict(os.environ, env):
                serve(service, io.StringIO(json.dumps(INIT) + "\n"), io.StringIO())
        self.assertEqual(ran, [])
        with mock.patch.dict(os.environ):
            for name in ("FOAMCAD_HOSTED", "FOAMCAD_HOST_WINDOW_FILE"):
                os.environ.pop(name, None)
            with mock.patch.object(Server, "start_launch") as start:
                serve(service, io.StringIO(json.dumps(INIT) + "\n"), io.StringIO())
            start.assert_called_once()  # standalone: at the handshake, as before

    def test_a_tab_opened_later_is_found_by_the_next_call(self):
        # Acceptance 1: refused while no tab is open, attached once it is
        answers = [{"--unavailable": HOSTED_REFUSAL}, {"--session": "sid-tab"}]
        server = Server(SimpleNamespace())
        server.resolve = lambda: answers.pop(0)
        server.launch_wait = 5
        server.dispatch(INIT)
        self.assertEqual(call(server, "workflow_state")["message"], HOSTED_REFUSAL)
        attached = []
        with mock.patch.object(Server, "attach", lambda self, sid, pid=None: attached.append(sid)):
            call(server, "session_status")
        self.assertEqual(attached, ["sid-tab"])
        self.assertEqual(answers, [])

    def test_the_file_is_read_at_every_call_also_while_attached(self):
        # BUG-4907: the person or the agent chooses another tab between two calls
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "w.json"
            ran, attached = [], []
            server = Server(SimpleNamespace())
            server.launch_wait = 5
            server.resolve = lambda: ran.append(1) or {"--unavailable": "chosen again"}

            def attach(pid):
                server.live, server.live_pid, server.unavailable = SimpleNamespace(close=lambda: None), pid, None

            def step(state, name="workflow_state"):
                if state is not None:
                    file.write_text(state if isinstance(state, str) else json.dumps(state), encoding="utf-8")
                ran.clear()
                call(server, name)
                attached.append((bool(ran), server.live is not None))
                return attached[-1]

            env = {"FOAMCAD_HOST_WINDOW_FILE": str(file)}
            with mock.patch.dict(os.environ, env), mock.patch.object(Server, "drop_gone_live"), \
                    mock.patch.object(Server, "check_live_owner"):
                server.dispatch(INIT)
                attach(11)
                self.assertEqual(step({"pid": 11}), (False, True))
                self.assertEqual(step({"pid": 11, "updated": "later"}), (False, True))
                self.assertEqual(step("{"), (False, True), "half a file is no choice")
                self.assertEqual(step({"pid": None}), (False, True), "no tab chosen anew")
                self.assertEqual(step({"pid": 22}, "session_list"), (False, True))
                self.assertEqual(step(None), (True, False), "another tab")
                attach(22)
                self.assertEqual(step(None), (False, True))
                self.assertEqual(step({"pid": None, "choose": True}), (True, False), "several, none chosen")
                attach(33)  # session_attach by hand: kept until the file names another tab
                self.assertEqual(step(None), (False, True))
                self.assertEqual(step({"pid": 33}), (False, True), "the tab it is attached to")

    def test_no_choice_while_attached_or_after_a_detach_by_hand(self):
        ran = []
        server = Server(SimpleNamespace())
        server.resolve = lambda: ran.append(1) or {"--unavailable": HOSTED_REFUSAL}
        server.dispatch(INIT)
        server.live = object()
        with mock.patch.object(Server, "drop_gone_live"), mock.patch.object(Server, "check_live_owner"):
            server.dispatch({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                             "params": {"name": "session_list", "arguments": {}}})
        server.live = None
        call(server, "session_detach")
        call(server, "workflow_state")
        self.assertEqual(ran, [])


class PersonFirst(unittest.TestCase):
    """BUG-5246 (Handover_for_FoamCAD_Person_First): a change waits while the person's own Assistant works."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "agent-work.json"
        env = mock.patch.dict(os.environ, {"FOAMCAD_HOST_WINDOW_FILE": str(Path(tmp.name) / "host-window.json")})
        env.start()
        self.addCleanup(env.stop)
        limits = mock.patch.multiple(mcp, HOLD_WAIT=0.6, HOLD_LOOK=0.02)
        limits.start()
        self.addCleanup(limits.stop)
        self.calls = []
        self.server = Server(SimpleNamespace())
        self.server.live = mock.Mock()
        self.server.live.workflow.side_effect = lambda *args: self.calls.append(args) or {"ok": True}
        self.server.drop_gone_live = self.server.check_live_owner = lambda: None
        self.server.dispatch(INIT)

    def hold(self, seconds=60.0, **more):
        self.file.write_text(json.dumps({"version": 1, "holds": {"foamcad": int((time.time() + seconds) * 1000)},
                                         **more}), encoding="utf-8")

    def change(self):
        return call(self.server, "workflow_put", name="A", steps=[], expected_revision="r")

    def test_no_hold_no_wait(self):
        for text in (None, "{", "[]", "{}", '{"holds": null}', '{"holds": {"foammesh": 99999999999999}}',
                     '{"holds": {"foamcad": 1798450245}}', '{"holds": {"foamcad": "soon"}}', '{"holds": []}'):
            if text is not None:
                self.file.write_text(text, encoding="utf-8")
            self.assertEqual(self.change(), {"ok": True}, text)
        self.hold()
        with mock.patch.dict(os.environ):
            os.environ.pop("FOAMCAD_HOST_WINDOW_FILE")
            self.assertEqual(self.change(), {"ok": True}, "outside Erevnaa.AI")

    def test_a_hold_that_ends_answers_without_the_change(self):
        self.hold(0.2)
        started = time.monotonic()
        answer = self.change()
        self.assertLess(time.monotonic() - started, 0.55)
        self.assertEqual((answer["message"], answer["retryable"], self.calls), (mcp.HOLD_ENDED, True, []))
        self.assertEqual(self.change(), {"ok": True}, "asked again")

    def test_a_hold_that_lasts(self):
        self.hold()
        answer = self.change()
        self.assertEqual((answer["message"], answer["code"], self.calls), (mcp.HOLD_LASTS, "BUSY_DOCUMENT", []))

    def test_which_calls_wait(self):
        waits = mcp.waits_for_person
        for name in ("workflow_run", "model_rebuild", "workflow_put", "workflow_edit", "workflow_suppress",
                     "workflow_restore", "workflow_open_bundle", "document_create", "document_open", "document_save",
                     "document_close", "app_quit", "input_pointer", "view_set", "proposal_submit"):
            self.assertTrue(waits(name, {}), name)
        self.assertTrue(waits("session_execute", {"operation_id": "CAD.PAD"}))
        self.assertFalse(waits("session_execute", {"operation_id": "QUERY.MODEL.TREE"}))
        for name in ("query", "view_capture", "workflow_preview", "session_job_status", "session_cancel"):
            self.assertFalse(waits(name, {}), name)
        self.assertEqual([waits("param_slider", {"action": a}) for a in ("list", "preview_status", "set", "cancel")],
                         [False, False, True, True])
        self.assertEqual([waits("show_steps", {}), waits("show_steps", {"seconds": 1})], [False, True])
        self.assertLessEqual(mcp._NEVER_WAIT | mcp._READ_WITHOUT_ARGUMENTS, {row[0] for row in mcp.TOOLS})

    def served(self, *lines):
        """The answers of serve() by id, in the order they came."""
        out = io.StringIO()
        with mock.patch.object(mcp, "Server", lambda _service: self.server):
            serve(SimpleNamespace(), lines, out)
        return [(row["id"], row["result"].get("structuredContent")) for row in map(json.loads, out.getvalue().splitlines())]

    def line(self, number, name, /, **arguments):
        return json.dumps({"jsonrpc": "2.0", "id": number, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}})

    def test_a_read_asked_for_meanwhile_answers_at_once(self):
        self.hold()
        answers = self.served(self.line(1, "workflow_put", name="A", steps=[], expected_revision="r"),
                              self.line(2, "workflow_state"))
        self.assertEqual([number for number, _value in answers], [2, 1])
        self.assertEqual(answers[1][1]["message"], mcp.HOLD_LASTS)

    def test_a_cancelled_wait_ends_and_changes_nothing(self):
        self.hold()
        started = time.monotonic()
        with mock.patch.object(mcp, "HOLD_WAIT", 30):
            answers = self.served(
                self.line(1, "workflow_put", name="A", steps=[], expected_revision="r"),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual((answers[0][1]["message"], self.calls), (mcp.HOLD_CANCELLED, []))

    def test_no_pauses_while_the_person_does_not_watch(self):
        row = next(row for row in mcp.TOOLS if row[0] == "session_execute")
        hold = self.server.step_hold
        self.assertEqual(hold(row, {}, None), {}, "no file")
        self.file.write_text('{"showSteps": true}', encoding="utf-8")
        self.assertEqual(hold(row, {}, None), {})
        self.file.write_text('{"showSteps": false}', encoding="utf-8")
        self.assertEqual(hold(row, {}, None), {"show_steps_seconds": 0.0})
        self.assertEqual(hold(row, {"show_steps_seconds": 1}, None), {"show_steps_seconds": 1.0}, "the call's own wins")
        self.assertEqual(hold(row, {}, {"X-Show-Steps-Seconds": 2}), {"show_steps_seconds": 2.0})
        other = next(row for row in mcp.TOOLS if row[0] == "query")
        self.assertEqual(hold(other, {}, None), {})


if __name__ == "__main__":
    unittest.main()
