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
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from foamcad.agent import app_endpoint
from foamcad.agent.app_endpoint import (HOSTED_REFUSAL, AppEndpoint, AppEndpointServer, launcher_choice,
                                        process_tree)
from foamcad.agent.mcp import Server, serve

from test_app_endpoint import _Host

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
HAND_PID = 999999  # a FoamCAD the person started by hand


def call(server, name, **arguments):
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


if __name__ == "__main__":
    unittest.main()
