# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI input MCP tools (PLAN-023A), without a GUI.

Schemas, argument checks, the off-by-default refusals (MCP server and
SessionService), the headless refusal, the blocked-target rule, and with a
stand-in input controller: a call is an INPUT session event that waits for its
events off the GUI thread. `Test/mcp_input_gui_check.py` drives a real window.
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.input_tools import (BLOCKED_WIDGETS, ENV, INPUT_TOOLS, TOOLS, blocked, enabled,  # noqa: E402
                                       parse_chord, validate)
from foamcad.agent.session import SessionService  # noqa: E402

_ON = {ENV: "1"}


class _Facade:
    def __init__(self):
        self.document = SimpleNamespace(Name="Doc")
        self.head = "r0"


class _Waiter:
    """Stands in for Gui/input_tools.Sequence: events delivered off the request."""

    def __init__(self, owner_thread=-1):
        self.owner_thread = owner_thread
        self.waited = None
        self.cancelled = False

    def wait(self, timeout):
        self.waited = timeout
        return True

    def cancel(self):
        self.cancelled = True

    def report(self):
        return {"completed": True, "events_sent": 3, "events": 3}


def _live(value=None, enabled_=True):
    service = SessionService(_Facade(), session_id="input-test", owner_mode="live_gui")
    service.set_owner_dispatcher(lambda callback: callback())
    calls = []

    def controller(tool, args):
        calls.append((tool, args))
        return value if value is not None else {"state": tool}

    service.input_controller = controller
    service.input_enabled = enabled_
    return service, calls


def _call(server, tool, args):
    reply = server.dispatch({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                             "params": {"name": tool, "arguments": args}})
    return reply["result"]


class SchemaTests(unittest.TestCase):
    def test_four_tools_are_listed_and_typed(self):
        self.assertEqual(INPUT_TOOLS, ("input_pointer", "input_keys", "input_probe", "ui_state"))
        for name, description, properties, _required in TOOLS:
            self.assertIn("FOAMCAD_MCP_INPUT", description + TOOLS[0][1], name)
            for key, schema in properties.items():
                self.assertTrue("type" in schema or "enum" in schema, f"{name}.{key} is untyped")
        server = mcp.Server(SimpleNamespace())
        server.initialized = True
        listed = {tool["name"]: tool for tool in
                  server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
        for name in INPUT_TOOLS:
            self.assertIn(name, listed)
        self.assertEqual(listed["input_pointer"]["inputSchema"]["required"], ["action"])
        self.assertIn("native OS dialogs", listed["input_pointer"]["description"])


class ValidateTests(unittest.TestCase):
    def test_good_calls_pass(self):
        for tool, args in (
            ("input_pointer", {"action": "click", "point": [100, 80]}),
            ("input_pointer", {"action": "click", "point": [0, 0, 10], "modifiers": ["ctrl"]}),
            ("input_pointer", {"action": "drag", "path": [[10, 10], [60, 40]], "steps": 12, "button": "middle"}),
            ("input_pointer", {"action": "scroll", "point": [5, 5], "delta": -3}),
            ("input_pointer", {"action": "click", "button": "right", "widget": "Model", "item": "Box"}),
            ("input_pointer", {"action": "click", "item": "Delete"}),
            ("input_keys", {"text": "25", "keys": ["Enter"]}),
            ("input_keys", {"keys": ["Escape"], "target": "view"}),
            ("input_probe", {"point": [20, 30], "window_point": [5, 5]}),
            ("ui_state", {}),
            ("ui_state", {"screenshot": str(Path.cwd() / "x.png"), "screenshot_widget": "Model"}),
        ):
            with self.subTest(tool=tool, args=args):
                self.assertIs(validate(tool, args), args)

    def test_refusals_name_the_problem(self):
        for tool, args, text in (
            ("input_pointer", {}, "needs action"),
            ("input_pointer", {"action": "tap", "point": [1, 1]}, "action"),
            ("input_pointer", {"action": "click"}, "Name the target"),
            ("input_pointer", {"action": "click", "point": [1]}, "point"),
            ("input_pointer", {"action": "click", "point": [1, True]}, "point"),
            ("input_pointer", {"action": "drag", "path": [[1, 1]]}, "2..50"),
            ("input_pointer", {"action": "drag", "path": [[1, 1], [1, 1, 1]]}, "all be"),
            ("input_pointer", {"action": "drag", "path": [[1, 1], [2, 2]], "point": [1, 1]}, "do not also pass"),
            ("input_pointer", {"action": "click", "point": [1, 1], "path": [[1, 1], [2, 2]]}, "action=drag"),
            ("input_pointer", {"action": "scroll", "point": [1, 1]}, "needs delta"),
            ("input_pointer", {"action": "scroll", "point": [1, 1], "delta": 50}, "delta"),
            ("input_pointer", {"action": "click", "point": [1, 1], "delta": 1}, "action=scroll"),
            ("input_pointer", {"action": "move", "point": [1, 1], "button": "left"}, "move takes no button"),
            ("input_pointer", {"action": "click", "item": "A", "point": [1, 1]}, "not both"),
            ("input_pointer", {"action": "click", "widget": "W", "point": [1, 1, 1]}, "3D view"),
            ("input_pointer", {"action": "click", "point": [1, 1], "modifiers": ["meta"]}, "modifiers"),
            ("input_pointer", {"action": "click", "point": [1, 1], "wait_ms": 99999}, "wait_ms"),
            ("input_pointer", {"action": "click", "widget": " "}, "widget"),
            ("input_pointer", {"action": "click", "point": [1, 1], "x": 1}, "does not accept x"),
            ("input_keys", {}, "keys and/or text"),
            ("input_keys", {"keys": []}, "1..50"),
            ("input_keys", {"keys": ["Hyper+A"]}, "not a modifier"),
            ("input_keys", {"keys": ["Banana"]}, "unknown key"),
            ("input_keys", {"text": ""}, "1..2000"),
            ("input_keys", {"text": "a", "target": "view", "widget": "W"}, "not both"),
            ("input_probe", {"window_point": [1, 2, 3]}, "window_point"),
            ("ui_state", {"screenshot": "relative.png"}, "absolute .png"),
            ("ui_state", {"screenshot": str(Path.cwd() / "x.jpg")}, "absolute .png"),
            ("ui_state", {"screenshot_widget": "Model"}, "pass screenshot"),
        ):
            with self.subTest(tool=tool, args=args):
                with self.assertRaises(CadApiError) as caught:
                    validate(tool, args)
                self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)
                self.assertIn(text, caught.exception.message)

    def test_chords(self):
        self.assertEqual(parse_chord("Escape"), ((), "Escape"))
        self.assertEqual(parse_chord("esc"), ((), "Escape"))
        self.assertEqual(parse_chord("Ctrl+Shift+s"), (("ctrl", "shift"), "s"))
        self.assertEqual(parse_chord("shift+tab"), (("shift",), "Tab"))
        self.assertEqual(parse_chord("Ctrl++"), (("ctrl",), "+"))
        self.assertEqual(parse_chord("+"), ((), "+"))
        self.assertEqual(parse_chord("F12"), ((), "F12"))


class BlockedTests(unittest.TestCase):
    def test_review_widgets_and_their_children_are_blocked(self):
        for name in BLOCKED_WIDGETS:
            with self.subTest(name=name):
                self.assertTrue(blocked(["qt_scrollarea_viewport", "", name, "MainWindow"]))
        self.assertTrue(blocked(["FoamCADProposalConfirm", "FoamCADAgentProposals"]))
        self.assertEqual(blocked(["FoamCADOptions", "Model", "FoamCADStructure", "FoamCADRibbon_Part_Box"]), "")

    def test_review_menu_entries_are_blocked(self):
        self.assertTrue(blocked([], ["&Accept mapping"]))
        self.assertTrue(blocked([], ["Reject Mapping..."]))
        self.assertTrue(blocked([], ["Zuordnung annehmen"], ["Zuordnung annehmen"]))
        self.assertEqual(blocked([], ["Delete", "Rename"]), "")

    def test_blocked_names_exist_in_the_gui(self):
        """A renamed review control would silently stop being blocked."""
        source = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "Gui").glob("*.py"))
        built = {  # names Gui/ builds from a prefix and a key or label
            "FoamCADRegionsAcceptMapping": ('"FoamCADRegions" + label', '"Accept Mapping"'),
            "FoamCADRegionsRejectMapping": ('"FoamCADRegions" + label', '"Reject Mapping"'),
            "FoamCADPref_AgentSessionsAutomatic": ('"FoamCADPref_" + key', '"AgentSessionsAutomatic"'),
        }
        for name in BLOCKED_WIDGETS:
            with self.subTest(name=name):
                for text in built.get(name, (f'"{name}"',)):
                    self.assertIn(text, source)
        for text in ("Accept mapping", "Reject mapping"):
            self.assertIn(text, source)


class SessionTests(unittest.TestCase):
    def test_off_by_default(self):
        self.assertFalse(enabled({}))
        self.assertFalse(enabled({ENV: "0"}))
        self.assertTrue(enabled(_ON))
        service = SessionService(_Facade(), session_id="fresh", owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: callback())
        self.assertFalse(service.input_enabled)
        self.assertFalse(service.status()["input_enabled"])

    def test_headless_session_refuses(self):
        service = SessionService(_Facade(), session_id="headless")
        service.input_enabled = True
        for tool in INPUT_TOOLS:
            with self.subTest(tool=tool):
                with self.assertRaises(CadApiError) as caught:
                    service.input(tool, {})
                self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
                self.assertIn("headless", caught.exception.message)

    def test_window_without_opt_in_refuses_everything(self):
        service, calls = _live(enabled_=False)
        for tool, args in (("input_pointer", {"action": "click", "point": [1, 1]}), ("input_keys", {"keys": ["A"]}),
                           ("input_probe", {}), ("ui_state", {})):
            with self.subTest(tool=tool):
                with self.assertRaises(CadApiError) as caught:
                    service.input(tool, args)
                self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
                self.assertEqual(caught.exception.details["reason"], "input_disabled")
                self.assertIn(ENV, caught.exception.message)
        self.assertEqual(calls, [])

    def test_bad_arguments_never_reach_the_window(self):
        service, calls = _live()
        with self.assertRaises(CadApiError):
            service.input("input_pointer", {"action": "click"})
        self.assertEqual(calls, [])

    def test_a_read_is_an_event_not_a_revision(self):
        service, calls = _live()
        value = service.input("ui_state", {})
        self.assertEqual(value, {"state": "ui_state", "tool": "ui_state"})
        self.assertEqual(calls, [("ui_state", {})])
        self.assertEqual(service.facade.head, "r0")
        events = [e for e in service.get_events() if e["event_type"] == "INPUT"]
        self.assertEqual([e["data"]["tool"] for e in events], ["ui_state"])
        self.assertTrue(service.status()["input_enabled"])

    def test_events_are_waited_for_off_the_gui_thread(self):
        waiter = _Waiter()
        service, _calls = _live(waiter)
        value = service.input("input_keys", {"keys": ["Escape"], "wait_ms": 500})
        self.assertEqual(waiter.waited, 0.5)
        self.assertEqual(value, {"completed": True, "events_sent": 3, "events": 3, "tool": "input_keys"})
        self.assertFalse(waiter.cancelled)

    def test_a_call_on_the_gui_thread_cannot_wait(self):
        waiter = _Waiter(owner_thread=threading.get_ident())
        service, _calls = _live(waiter)
        with self.assertRaises(CadApiError) as caught:
            service.input("input_pointer", {"action": "click", "point": [1, 1]})
        self.assertIn("GUI thread", caught.exception.message)
        self.assertTrue(waiter.cancelled)


def _fake_live(**members):
    return SimpleNamespace(pipe_name="fake", session_id="input-test", **members)


class McpTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch("foamcad.agent.session.pipe_alive", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _server(self, live=None):
        server = mcp.Server(SimpleNamespace())
        server.initialized = True
        server.live = live
        return server

    def test_server_without_opt_in_refuses_each_tool(self):
        live = _fake_live(input=mock.Mock(), status=lambda: {"input_enabled": True})
        server = self._server(live)
        with mock.patch.dict("os.environ", {ENV: ""}):
            for tool in INPUT_TOOLS:
                with self.subTest(tool=tool):
                    result = _call(server, tool, {"action": "click", "point": [1, 1]}
                                   if tool == "input_pointer" else {})
                    self.assertTrue(result["isError"])
                    self.assertIn("input_disabled", json.dumps(result))
                    self.assertIn("UNSUPPORTED_OPERATION", json.dumps(result))
        live.input.assert_not_called()

    def test_unattached_server_refuses(self):
        with mock.patch.dict("os.environ", _ON):
            result = _call(self._server(), "ui_state", {})
        self.assertTrue(result["isError"])
        self.assertIn("no GUI session is attached", json.dumps(result))

    def test_attached_server_forwards_checked_arguments(self):
        live = _fake_live(input=mock.Mock(return_value={"completed": True, "tool": "input_keys"}),
                               status=lambda: {"input_enabled": True})
        with mock.patch.dict("os.environ", _ON):
            server = self._server(live)
            self.assertFalse(_call(server, "input_keys", {"keys": ["Escape"]})["isError"])
            self.assertTrue(_call(server, "input_keys", {"keys": ["Nope"]})["isError"])
        live.input.assert_called_once_with("input_keys", {"keys": ["Escape"]})

    def test_capabilities_say_whether_input_is_enabled(self):
        live = _fake_live(status=lambda: {"input_enabled": False})
        with mock.patch.dict("os.environ", _ON):
            state = self._server(live).input_state()
        self.assertEqual((state["enabled"], state["server"], state["window"]), (False, True, False))
        with mock.patch.dict("os.environ", {ENV: ""}):
            self.assertEqual(self._server().input_state()["enabled"], False)
        gone = _fake_live(status=mock.Mock(side_effect=OSError("pipe closed")))
        with mock.patch.dict("os.environ", _ON):
            self.assertIsNone(self._server(gone).input_state()["window"])


if __name__ == "__main__":
    unittest.main()
