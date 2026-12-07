# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 MCP lane: the tool registration hook and the tools it contributes, without a GUI.

- the hook (`foamcad.agent.tool_hooks`): every listed module that exists keeps the contract, names are unique, the
  schema checks every client gets, and every GUI bridge target names a public function of the GUI package;
- `param_slider` on a document stub that counts undo steps: a coalesced edit is one step, a set without a token is
  one step, cancel leaves none, values snap to the slider's stops, the range preview is refused headless;
- `scene_grid` sends one CAD.SCENE.GRID.SET; `scene_preferences` / `scene_gui` are refused headless and checked;
- a live session stand-in: the call is one TOOL event, GUI actions reach `gui_bridge`, the client waits long enough;
- the MCP server runs a contributed tool headless.

`Test/p28_mcp_gui_check.py` drives the same tools against a live FoamCAD.
"""
from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent import mcp, param_tools, scene_tools, tool_hooks  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.session import SessionClient, SessionService  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from test_param_edit import _Edit  # noqa: E402

MODULE = Path(__file__).resolve().parents[1]
AGENT = MODULE / "foamcad" / "agent"
CONTRIBUTED = ("param_slider", "scene_grid", "scene_preferences", "scene_gui")


def _refused(test, code, fn, *args, **kwargs):
    with test.assertRaises(CadApiError) as caught:
        fn(*args, **kwargs)
    test.assertEqual(caught.exception.code, code, str(caught.exception))
    return str(caught.exception)


class _Recording(tool_hooks.ToolContext):
    """Records commands; answers with a committed result."""

    def __init__(self):
        self.sent = []

    def command(self, operation_id, params):
        self.sent.append((operation_id, params))
        return {"ok": True, "operation": operation_id, "status": "COMMITTED", "message": "", "revision": "r1",
                "warnings": [], "artifacts": []}


class HookContractTests(unittest.TestCase):
    def test_every_listed_module_that_exists_keeps_the_contract(self):
        present = [name for name in tool_hooks.MODULES if (AGENT / f"{name}.py").is_file()]
        self.assertTrue({"param_tools", "scene_tools"} <= set(present))
        loaded = [module.__name__.rpartition(".")[2] for module in tool_hooks._modules()]
        self.assertEqual(loaded, present, "a listed module that exists was not loaded (or the order changed)")
        for module in tool_hooks._modules():
            for row in module.TOOLS:
                with self.subTest(tool=row[0]):
                    self.assertEqual(len(row), 4)
                    name, description, properties, required = row
                    self.assertTrue(name and description)
                    self.assertTrue(set(required) <= set(properties))
                    self.assertIs(tool_hooks.owner(name), module)

    def test_contributed_tools_are_listed_once_at_the_tail_of_tools_list(self):
        names = [row[0] for row in mcp.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(tuple(names[-len(tool_hooks.names()):]), tool_hooks.names())
        self.assertTrue(set(CONTRIBUTED) <= set(tool_hooks.names()))

    def test_a_name_contributed_twice_is_refused(self):
        twin = SimpleNamespace(__name__="foamcad.agent.twin", TOOLS=[param_tools.TOOLS[0]], run=lambda *a: {})
        saved = list(tool_hooks._LOADED)
        tool_hooks._LOADED[:] = [(param_tools, twin)]
        try:
            with self.assertRaises(ValueError):
                tool_hooks.tools()
        finally:
            tool_hooks._LOADED[:] = saved

    def test_schema_checks(self):
        validate = tool_hooks.validate
        self.assertIn("nope", _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_gui",
                                       {"action": "card_state", "nope": 1}))
        _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_gui", {"action": "fly"})
        _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_gui", {})
        _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_grid", {"fit": "yes"})
        _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_gui", [])
        _refused(self, ErrorCode.INVALID_INPUT, tool_hooks.owner, "no_such_tool")

    def test_every_gui_bridge_target_is_a_public_gui_function(self):
        targets = set()
        for name in tool_hooks.MODULES:
            path = AGENT / f"{name}.py"
            if path.is_file():
                targets |= set(re.findall(r'"(agent_\w+:\w+)"', path.read_text(encoding="utf-8")))
        self.assertTrue(targets)
        for target in sorted(targets):
            module, _sep, function = target.partition(":")
            with self.subTest(target=target):
                self.assertFalse(function.startswith("_"))
                source = MODULE / "Gui" / f"{module}.py"
                self.assertTrue(source.is_file(), f"{source} does not exist")
                tree = ast.parse(source.read_text(encoding="utf-8"))
                defs = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
                self.assertIn(function, defs)

    def test_the_gui_bridge_only_runs_agent_modules(self):
        source = (MODULE / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        self.assertIn("self.service.gui_bridge = self._gui_bridge", source)
        self.assertIn('not module_name.startswith("agent_")', source)


class ParamSliderTests(_Edit):
    def setUp(self):
        super().setUp()
        self.ctx = tool_hooks.HeadlessContext(self.facade)

    def call(self, **args):
        return tool_hooks.run(self.ctx, "param_slider", args)

    def test_list_names_each_control(self):
        rows = {row["export_name"]: row for row in self.call(action="list")["parameters"]}
        self.assertEqual(set(rows), {"span", "depth"})
        self.assertEqual(rows["span"]["control"], "slider")
        self.assertEqual(rows["span"]["unit"], "mm")
        self.assertGreater(rows["span"]["positions"], 1)
        self.assertEqual([r["export_name"] for r in self.call(action="list", parameters=["depth"])["parameters"]],
                         ["depth"])
        _refused(self, ErrorCode.MISSING_REFERENCE, self.call, action="list", parameters=["nope"])

    def test_a_coalesced_edit_is_one_undo_step(self):
        token = self.call(action="begin", parameters=["span"])["token"]
        self.assertTrue(token)
        self.assertEqual(self.call(action="list")["edit"]["token"], token)
        for value in (25.0, 33.3, 42.37):
            reply = self.call(action="set", token=token, values={"span": value})
            self.assertTrue(reply["accepted"], reply)
            self.assertTrue(reply["coalesced"])
        self.assertEqual(reply["values"], {"span": 42.4})  # the slider's stop nearest 42.37
        self.assertEqual(self.document.UndoCount, 0)
        reply = self.call(action="commit", token=token)
        self.assertTrue(reply["committed"])
        self.assertEqual(self.document.UndoCount, 1)
        self.assertEqual(self.document.a.Length, 42.4)
        self.assertIsNone(self.call(action="list")["edit"])

    def test_cancel_puts_the_values_back_and_leaves_no_step(self):
        token = self.call(action="begin", parameters=["span"])["token"]
        self.call(action="set", token=token, values={"span": 60.0})
        self.assertEqual(self.document.a.Length, 60.0)
        self.call(action="cancel", token=token)
        self.assertEqual(self.document.a.Length, 20.0)
        self.assertEqual(self.values()["span"], 20.0)
        self.assertEqual(self.document.UndoCount, 0)

    def test_set_without_a_token_is_one_step_and_snap_false_sends_as_typed(self):
        reply = self.call(action="set", values={"span": 42.37}, snap=False)
        self.assertTrue(reply["undo_step"])
        self.assertEqual(reply["values"], {"span": 42.37})
        self.assertEqual(self.document.a.Length, 42.37)
        self.call(action="set", values={"depth": 50.0})
        self.assertEqual(self.document.UndoCount, 2)

    def test_the_range_preview_needs_the_gui(self):
        self.assertIn("headless", _refused(self, ErrorCode.UNSUPPORTED_OPERATION, self.call, action="preview"))
        _refused(self, ErrorCode.UNSUPPORTED_OPERATION, self.call, action="preview_status")
        _refused(self, ErrorCode.UNSUPPORTED_OPERATION, self.call, action="preview_stop")

    def test_bad_arguments_are_refused(self):
        for args in ({"action": "begin"}, {"action": "set", "values": {}}, {"action": "set", "values": {"span": "x"}},
                     {"action": "commit"}, {"action": "commit", "token": "t", "values": {"span": 1}},
                     {"action": "preview", "steps": 0}, {"action": "preview", "directory": "relative"},
                     {"action": "preview", "wait": False, "timeout_s": 5}, {"action": "list", "parameters": []}):
            with self.subTest(args=args):
                _refused(self, ErrorCode.INVALID_INPUT, tool_hooks.validate, "param_slider", args)
        self.assertEqual(param_tools.reply_seconds("param_slider", {"action": "preview", "timeout_s": 9}), 9.0)
        self.assertEqual(param_tools.reply_seconds("param_slider", {"action": "preview", "wait": False}), 0.0)

    def test_the_mcp_server_runs_it_headless(self):
        server = mcp.Server(SimpleNamespace(facade=self.facade))
        server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        listed = server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        self.assertTrue(set(CONTRIBUTED) <= {tool["name"] for tool in listed["result"]["tools"]})
        reply = server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                 "params": {"name": "param_slider", "arguments": {"action": "list"}}})
        result = reply["result"]
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["tool"], "param_slider")
        self.assertEqual({r["export_name"] for r in result["structuredContent"]["parameters"]}, {"span", "depth"})
        refused = server.dispatch({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                   "params": {"name": "scene_gui", "arguments": {"action": "card_state"}}})
        self.assertTrue(refused["result"]["isError"])


class SceneToolTests(unittest.TestCase):
    def test_scene_grid_is_one_grid_command(self):
        for args, params in (({"size": 500.0, "style": "Compass rose"}, {"size": 500.0, "style": "Compass rose"}),
                             ({"fit": True}, {"fit": True}), ({"fit": False, "spacing": 5.0}, {"spacing": 5.0}),
                             ({"remove": True}, {"remove": True})):
            with self.subTest(args=args):
                ctx = _Recording()
                reply = tool_hooks.run(ctx, "scene_grid", args)
                self.assertEqual(ctx.sent, [(m.OP_GRID_SET, params)])
                self.assertEqual(reply["tool"], "scene_grid")

    def test_scene_grid_refuses_what_the_panel_cannot_do(self):
        for args in ({}, {"remove": True, "size": 10.0}, {"remove": False}, {"size": 0.0}, {"style": "Hex"}):
            with self.subTest(args=args):
                _refused(self, ErrorCode.INVALID_INPUT, tool_hooks.validate, "scene_grid", args)

    def test_gui_only_tools_are_refused_headless(self):
        ctx = tool_hooks.HeadlessContext(None)
        for tool, args in (("scene_preferences", {"action": "get"}), ("scene_gui", {"action": "turntable_status"}),
                           ("scene_gui", {"action": "select_light", "light": "FoamCADLight"})):
            with self.subTest(tool=tool, args=args):
                self.assertIn("GUI session", _refused(self, ErrorCode.UNSUPPORTED_OPERATION, tool_hooks.run, ctx,
                                                      tool, args))

    def test_scene_preferences_values_are_checked(self):
        validate = tool_hooks.validate
        field = m.SCENE_FIELDS[0]
        validate("scene_preferences", {"action": "set", "values": {"GizmoSize": "L", "ShowGizmos": False,
                                                                   "TextureTileSize": 25, field.name: field.default}})
        for args in ({"action": "set"}, {"action": "get", "values": {"ShowGizmos": True}},
                     {"action": "set", "values": {}}, {"action": "set", "values": {"Nope": 1}},
                     {"action": "set", "values": {"GizmoSize": "XL"}}, {"action": "set", "values": {"SnapTarget": 1}},
                     {"action": "set", "values": {"TextureTileSize": -1}}):
            with self.subTest(args=args):
                _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_preferences", args)
        self.assertEqual(set(scene_tools.preference_keys()) - {f.name for f in m.SCENE_FIELDS},
                         set(m.GUI_PREFERENCES) - set(m.PB_PREFERENCES))  # PB keys: scene_pb_preferences

    def test_scene_gui_light_argument(self):
        validate = tool_hooks.validate
        validate("scene_gui", {"action": "card_pin", "light": "FoamCADLight"})
        for args in ({"action": "select_light"}, {"action": "card_pin", "light": " "},
                     {"action": "turntable_start", "light": "FoamCADLight"}):
            with self.subTest(args=args):
                _refused(self, ErrorCode.INVALID_INPUT, validate, "scene_gui", args)


class _Response:
    ok, message, after_revision, status, warnings, artifacts = True, "", "r1", "COMMITTED", [], []


def _live(bridge=True):
    service = SessionService(SimpleNamespace(document=SimpleNamespace(Name="Doc"), head="r0"),
                             session_id="p28-mcp-test", owner_mode="live_gui")
    service.set_owner_dispatcher(lambda callback: callback())
    calls, requests = [], []

    def gui_bridge(target, args):
        calls.append((target, args))
        return {"answered": target}

    def execute(request, wait=True):
        requests.append(request)
        return _Response()

    if bridge:
        service.gui_bridge = gui_bridge
    service.execute_command = execute
    return service, calls, requests


class LiveSessionTests(unittest.TestCase):
    def test_a_gui_action_reaches_the_bridge_and_is_one_tool_event(self):
        service, calls, requests = _live()
        reply = service.extension_tool("scene_gui", {"action": "select_light", "light": "Key"})
        self.assertEqual(calls, [("agent_scene_tools:scene_gui", {"action": "select_light", "light": "Key"})])
        self.assertEqual(reply, {"ok": True, "answered": "agent_scene_tools:scene_gui", "tool": "scene_gui"})
        self.assertEqual(requests, [])
        events = [e for e in service.get_events() if e["event_type"] == "TOOL"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["data"]["tool"], "scene_gui")

    def test_a_command_goes_through_execute_command(self):
        service, calls, requests = _live()
        reply = service.extension_tool("scene_grid", {"fit": True})
        self.assertEqual([(r.operation_id, r.params) for r in requests], [(m.OP_GRID_SET, {"fit": True})])
        self.assertEqual(requests[0].session_id, "p28-mcp-test")
        self.assertTrue(reply["ok"])
        self.assertEqual(calls, [])

    def test_without_a_bridge_gui_actions_are_refused(self):
        service, _calls, _requests = _live(bridge=False)
        _refused(self, ErrorCode.UNSUPPORTED_OPERATION, service.extension_tool, "scene_preferences",
                 {"action": "get"})
        self.assertFalse(tool_hooks.LiveContext(service).live)

    def test_the_gui_thread_does_not_wait_on_itself(self):
        service, _calls, _requests = _live()
        context = tool_hooks.LiveContext(service)
        self.assertTrue(context.live)
        self.assertFalse(context.can_wait())  # the stand-in dispatcher runs on this thread

    def test_the_client_waits_for_a_range_preview(self):
        client = object.__new__(SessionClient)
        plain = client.reply_bound({"type": "tool", "tool": "scene_gui", "args": {"action": "card_state"}})
        preview = client.reply_bound({"type": "tool", "tool": "param_slider",
                                      "args": {"action": "preview", "timeout_s": 120}})
        self.assertAlmostEqual(preview - plain, 120.0)
        self.assertIn("param_slider", str(SessionClient._no_answer({"type": "tool", "tool": "param_slider"}, 5)))


if __name__ == "__main__":
    unittest.main()
