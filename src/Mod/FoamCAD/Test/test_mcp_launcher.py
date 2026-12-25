# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-830: the foamcad MCP server must start and say why when no FoamCAD window is usable.

Seen as "Connection closed": Launch-FoamCAD-MCP.ps1 -Gui attached to a hung FoamCAD whose pipe never
accepted, waited ~20 s (WinError 121), printed a refusal on stderr and exited 2, before the client's
connect timeout. Plain CPython.

BUG-2727: the -Gui launcher starts the server first; the server answers the handshake and only then has the
launcher choose or start the FoamCAD window (in the background, through -Resolve).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from foamcad.agent import app_endpoint
from foamcad.agent.errors import CadApiError, ErrorCode
from foamcad.agent.mcp import Server

MODULE = Path(__file__).resolve().parents[1]
LAUNCHER = MODULE.parents[2] / "Launch-FoamCAD-MCP.ps1"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}


class ChoiceTimeout(unittest.TestCase):
    def test_a_window_that_never_answers_is_refused_within_the_timeout(self):
        release = threading.Event()

        def hung(document, running, pid):
            release.wait(30)
            return {"action": "start"}

        started = time.monotonic()
        try:
            choice = app_endpoint.choose_with_timeout(None, True, None, timeout=0.3, choose=hung)
        finally:
            release.set()
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(choice["action"], "refuse")
        self.assertTrue(choice["hung"])
        self.assertIn("did not answer", choice["message"])
        self.assertIn("-ProcessId", choice["message"])

    def test_an_answer_is_passed_through(self):
        choice = app_endpoint.choose_with_timeout(
            None, False, None, timeout=5, choose=lambda document, running, pid: {"action": "start"})
        self.assertEqual(choice, {"action": "start"})

    def test_errors_become_refusals_never_exceptions(self):
        def broken(document, running, pid):
            raise OSError("[WinError 121] The semaphore timeout period has expired")

        choice = app_endpoint.choose_with_timeout(None, True, None, timeout=5, choose=broken)
        self.assertEqual(choice["action"], "refuse")
        self.assertIn("WinError 121", choice["message"])

        def bug(document, running, pid):
            raise KeyError("x")

        choice = app_endpoint.choose_with_timeout(None, True, None, timeout=5, choose=bug)
        self.assertEqual(choice["action"], "refuse")
        self.assertIn("helper failed", choice["message"])


class UnavailableServer(unittest.TestCase):
    def server(self, message):
        server = Server(SimpleNamespace())
        server.unavailable = message
        server.dispatch(INIT)
        return server

    def test_handshake_and_tool_list_work_and_a_tool_call_names_the_cause(self):
        server = self.server("FoamCAD (process 65820) did not answer")
        listed = server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        self.assertTrue(listed["result"]["tools"])
        reply = server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                 "params": {"name": "workflow_state", "arguments": {}}})
        text = repr(reply)
        self.assertIn("did not answer", text)
        self.assertNotIn("Traceback", text)

    def call(self, server, name, **arguments):
        return server.dispatch({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})

    def test_session_less_tools_work_while_the_launcher_refused(self):
        # BUG-1492: several windows -> refusal at launch; session_list and a named-pid app_quit still run.
        server = self.server("Several FoamCAD windows are open (processes 1, 2).")
        listed = self.call(server, "session_list")
        self.assertNotIn("Several FoamCAD windows", repr(listed))
        self.assertIn("sessions", repr(listed))
        quit_reply = self.call(server, "app_quit", pid=999999, discard_unsaved=True)
        self.assertNotIn("Several FoamCAD windows", repr(quit_reply))
        self.assertIn("No FoamCAD app endpoint for process 999999", repr(quit_reply))

    def test_tools_that_need_an_attached_window_still_name_the_cause(self):
        server = self.server("Several FoamCAD windows are open (processes 1, 2).")
        for name, args in (("workflow_state", {}), ("app_quit", {"discard_unsaved": True}),
                           ("document_create", {})):
            self.assertIn("Several FoamCAD windows", repr(self.call(server, name, **args)), name)

    def test_a_normal_server_has_no_unavailable_message(self):
        self.assertIsNone(Server(SimpleNamespace()).unavailable)


class LauncherScript(unittest.TestCase):
    """The PowerShell launcher must hand a refusal to the server instead of exiting 2 (source check)."""

    def test_refusal_starts_the_server_in_unavailable_mode(self):
        text = LAUNCHER.read_text(encoding="utf-8")
        self.assertIn("--unavailable", text)
        refuse_block = text[text.index("-eq 'refuse'"):]
        refuse_block = refuse_block[:refuse_block.index("}")]
        self.assertNotIn("exit 2", refuse_block)
        self.assertTrue(re.search(r"--timeout|choice-timeout", text) or "app_endpoint import main" in text)


@unittest.skipUnless(os.name == "nt" and LAUNCHER.is_file()
                     and (LAUNCHER.parent / "build" / "release" / "bin").is_dir(), "needs the Windows build tree")
def _launcher_runtime_missing():
    """The paths Launch-FoamCAD-MCP.ps1 refuses to start without, that this checkout lacks (a lane worktree has
    no .pixi env or build of its own)."""
    root = LAUNCHER.parent
    build = Path(os.environ["FOAMCAD_BUILD_DIR"]) if os.environ.get("FOAMCAD_BUILD_DIR") else root / "build" / "release"
    needed = (root / ".pixi" / "envs" / "default" / "python.exe", root / ".pixi" / "envs" / "default" / "Library" / "bin",
              build / "bin", MODULE / "Host" / "mcp_entry.py")
    return [str(path) for path in needed if not path.exists()]


class LauncherEndToEnd(unittest.TestCase):
    def test_the_headless_launcher_answers_the_handshake_and_lists_tools(self):
        """The foamcad entry in .mcp.json must start: initialize and tools/list answer, exit 0 on EOF."""
        missing = _launcher_runtime_missing()
        if missing:
            self.skipTest("no FoamCAD runtime in this checkout, the launcher would refuse: " + ", ".join(missing))
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}]
        done = subprocess.run(["powershell", "-NoProfile", "-File", str(LAUNCHER)], capture_output=True, text=True,
                              input=chr(10).join(json.dumps(m) for m in lines) + chr(10), timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2], done.stdout)
        self.assertTrue(replies[1]["result"]["tools"])


def _host(name):
    """A Host/ script loaded by path, as mcp_entry.py loads its supervisor (not the Host package)."""
    from importlib import util
    spec = util.spec_from_file_location("foamcad_" + name, MODULE / "Host" / (name + ".py"))
    module = util.module_from_spec(spec)
    with mock.patch.object(sys, "path", list(sys.path)):
        spec.loader.exec_module(module)
    return module


def call(server, name, **arguments):
    reply = server.dispatch({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                             "params": {"name": name, "arguments": arguments}})
    return reply["result"]["structuredContent"]


class BackgroundLaunch(unittest.TestCase):
    """BUG-2727: the handshake never waits for the launcher; tool calls wait for it, bounded."""

    def launching(self, resolve, wait=0.2):
        server = Server(SimpleNamespace())
        server.launch_wait = wait
        server.start_launch(resolve)
        return server

    def test_handshake_and_tool_list_answer_while_the_launcher_is_still_working(self):
        release = threading.Event()
        server = self.launching(lambda: release.wait(30) and {"--unavailable": "no window: test"})
        try:
            started = time.monotonic()
            self.assertEqual(server.dispatch(INIT)["result"]["serverInfo"]["name"], "FoamCAD")
            listed = server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            self.assertLess(time.monotonic() - started, 1)
            plain = Server(SimpleNamespace())
            plain.dispatch(INIT)
            self.assertEqual(listed, plain.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}))

            started = time.monotonic()
            busy = call(server, "workflow_state")
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(busy["code"], ErrorCode.BUSY_DOCUMENT.value)
            self.assertTrue(busy["retryable"])
            self.assertIn("call again", busy["message"])
            self.assertIn("sessions", call(server, "session_list"))  # never waits for the launcher
            self.assertIsNotNone(server.launch)
        finally:
            release.set()
        server.launch[0].join(5)
        self.assertIn("no window: test", call(server, "workflow_state")["message"])  # the same call, retried
        self.assertIsNone(server.launch)
        self.assertEqual(server.unavailable, "no window: test")

    def test_a_tool_call_waits_for_an_answer_that_comes_within_the_wait(self):
        def resolve():
            time.sleep(0.3)
            return {"--unavailable": "late but in time"}

        server = self.launching(resolve, wait=10)
        server.dispatch(INIT)
        self.assertIn("late but in time", call(server, "workflow_state")["message"])

    def test_a_started_foamcad_is_waited_for_like_before(self):
        server = self.launching(lambda: {"--session-wait": "600", "--session-pid": str(os.getpid()),
                                          "--session": "abc"}, wait=5)
        server.dispatch(INIT)
        with mock.patch.object(Server, "attach_pending") as attach_pending:
            call(server, "session_status")
        attach_pending.assert_called_once()
        self.assertEqual(server.pending[0], "abc")
        self.assertEqual(server.pending[2], os.getpid())
        self.assertGreater(server.pending[1], time.monotonic() + 500)

    def test_a_running_foamcad_is_attached_on_the_first_tool_call(self):
        server = self.launching(lambda: {"--session": "abc"}, wait=5)
        server.dispatch(INIT)
        with mock.patch.object(Server, "attach") as attach:
            call(server, "session_status")
        attach.assert_called_once_with("abc", None)  # BUG-3999: the bound window (none here)

    def test_a_launcher_that_fails_is_named_by_the_tool_call(self):
        def broken():
            raise RuntimeError("no answer, exit code 1")

        server = self.launching(broken, wait=5)
        server.dispatch(INIT)
        message = call(server, "workflow_state")["message"]
        self.assertIn("launcher failed", message)
        self.assertIn("exit code 1", message)

    def test_the_gui_route_is_not_supervised_and_the_script_starts_the_server_first(self):
        self.assertFalse(_host("mcp_supervisor").supervised(["--launcher", str(LAUNCHER)]))
        text = LAUNCHER.read_text(encoding="utf-8")
        first = text[text.index("if ($Gui -and -not $Resolve)"):text.index("} elseif ($Gui)")]
        self.assertIn("'--launcher', $PSCommandPath", first)
        for late in ("app_endpoint", "Get-Process", "Start-FoamCADWindow", "--session"):
            self.assertNotIn(late, first)


FAKE_LAUNCHER = """param([switch]$Gui, [switch]$Resolve, [string]$Document, [int]$ProcessId)
Start-Sleep -Milliseconds %d
$gate = '%s'
$held = 'none'
if ($gate) {
    $until = (Get-Date).AddSeconds(120)
    while (-not (Test-Path -LiteralPath $gate) -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 50 }
    $held = if (Test-Path -LiteralPath $gate) { 'opened' } else { 'timed-out' }
}
[Console]::Error.WriteLine('[fake launcher] working')
$told = "gate=$held gui=$Gui resolve=$Resolve document=$Document pid=$ProcessId path=$($env:PATH) pythonpath=$($env:PYTHONPATH) "
$told += "left=$($env:FOAMCAD_LAUNCH_PATH)$($env:FOAMCAD_LAUNCH_PYTHONPATH)"
ConvertTo-Json -Compress @('--unavailable', $told)
"""


@unittest.skipUnless(os.name == "nt", "the launcher is a PowerShell script")
class LauncherProcess(unittest.TestCase):
    def fake(self, delay_ms, gate=""):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        script = Path(folder.name) / "fake launcher.ps1"
        script.write_text(FAKE_LAUNCHER % (delay_ms, str(gate).replace("'", "''")), encoding="utf-8")
        return script

    def test_the_launcher_runs_with_its_arguments_and_the_environment_the_first_launcher_had(self):
        before = os.environ["PATH"]
        changed = {"FOAMCAD_LAUNCH_PATH": before, "PATH": "X:\\added;" + before, "PYTHONPATH": "X:\\bin",
                   "FOAMCAD_LAUNCH_PYTHONPATH": ""}
        with mock.patch.dict(os.environ, changed):
            found = _host("mcp_entry").run_launcher(self.fake(0), "D:\\a b\\m.foamcad", 4242)
        self.assertEqual(list(found), ["--unavailable"])
        told = found["--unavailable"]
        self.assertIn("gui=True resolve=True document=D:\\a b\\m.foamcad pid=4242 ", told)
        self.assertIn(" path=" + before + " pythonpath= left=", told)
        self.assertTrue(told.endswith(" left="), told)

    def test_the_server_answers_the_handshake_before_a_slow_launcher_has_finished(self):
        """The real entry point over stdio: initialize and tools/list first, the launcher's answer after.

        The fake launcher cannot finish until the test opens its gate file after the handshake, and its answer says
        whether the gate opened or it gave up after 120 s; "gate=opened" proves the handshake did not wait for the
        launcher, however slow the machine is (a fixed 4 s launcher delay measured from process start failed whenever
        interpreter start-up under suite load took longer than that)."""
        gate_folder = tempfile.TemporaryDirectory()
        self.addCleanup(gate_folder.cleanup)
        gate = Path(gate_folder.name) / "open"
        started = time.monotonic()
        server = subprocess.Popen([sys.executable, str(MODULE / "Host" / "mcp_entry.py"), "--launcher",
                                   str(self.fake(0, gate))], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        try:
            def ask(number, method, params=None):
                server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method,
                                               "params": params or {}}) + chr(10))
                server.stdin.flush()
                return json.loads(server.stdout.readline()), time.monotonic() - started

            reply, initialized = ask(1, "initialize")
            self.assertEqual(reply["result"]["serverInfo"]["name"], "FoamCAD")
            reply, listed = ask(2, "tools/list")
            self.assertTrue(reply["result"]["tools"])
            gate.write_text("x", encoding="utf-8")   # only now can the launcher finish
            opened = time.monotonic() - started
            reply, answered = ask(3, "tools/call", {"name": "workflow_state", "arguments": {}})
            # answered after the gate opened, not by a launcher that gave up waiting for it
            self.assertIn("gate=opened gui=True resolve=True", reply["result"]["structuredContent"]["message"])
        finally:
            gate.touch()
            server.stdin.close()
            errors = server.stderr.read()
            self.assertEqual(server.wait(30), 0, errors)
            server.stdout.close()
            server.stderr.close()
        self.assertIn("[fake launcher] working", errors)
        print(f"BUG-2727 stdio: initialize {initialized:.2f} s, tools/list {listed:.2f} s, launcher released "
              f"{opened:.2f} s, first tool call {answered:.2f} s", file=sys.stderr)


@unittest.skipUnless(os.name == "nt" and LAUNCHER.is_file(), "the launcher is a PowerShell script")
class IgnoredArguments(unittest.TestCase):
    """BUG-4804: an argument the chosen route does not use is named on stderr. The real script runs in a folder laid
    out as a release whose python.exe is a harmless system tool, so no server and no FoamCAD starts."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "bin").mkdir()
        (root / "Mod" / "FoamCAD" / "Host").mkdir(parents=True)
        shutil.copy(LAUNCHER, root)
        shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "where.exe", root / "bin" / "python.exe")
        (root / "bin" / "FoamCAD.exe").touch()
        (root / "Mod" / "FoamCAD" / "Host" / "mcp_entry.py").touch()
        cls.script = root / LAUNCHER.name

    def notes(self, *arguments):
        done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.script),
                               *arguments], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertNotIn("[FoamCAD MCP]", done.stdout)  # stdout belongs to the MCP protocol
        self.assertNotIn("Missing FoamCAD runtime path", done.stderr)
        return [line for line in done.stderr.splitlines() if "[FoamCAD MCP]" in line]

    def test_checkpoints_with_gui_is_named(self):
        notes = self.notes("-Gui", "-Checkpoints", "X:\\cp")
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("-Checkpoints is not used with -Gui", notes[0])

    def test_process_id_without_gui_is_named(self):
        notes = self.notes("-ProcessId", "4242")
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("-ProcessId is only used with -Gui", notes[0])

    def test_arguments_that_are_used_say_nothing(self):
        self.assertEqual(self.notes("-Gui", "-ProcessId", "4242"), [])
        self.assertEqual(self.notes("-Checkpoints", "X:\\cp"), [])


if __name__ == "__main__":
    unittest.main()
