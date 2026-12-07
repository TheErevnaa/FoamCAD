# SPDX-License-Identifier: LGPL-2.1-or-later
"""The view_* MCP tools (ADR-MCP-001, MCP plan P4), without a GUI.

Argument checks, the headless refusals (SessionService and the MCP server),
and with a stand-in view controller: a call is a VIEW session event and never
moves the revision. `Test/mcp_view_tools_gui_check.py` drives the real view.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.agent.view_tools import TOOLS, VIEW_TOOLS, ordered_setup, validate, validate_setup  # noqa: E402


class _Facade:
    def __init__(self):
        self.document = SimpleNamespace(Name="Doc")
        self.head = "r0"


def _live():
    service = SessionService(_Facade(), session_id="view-test", owner_mode="live_gui")
    service.set_owner_dispatcher(lambda callback: callback())
    calls = []

    def controller(tool, args):
        calls.append((tool, args))
        return {"applied": sorted(args), "state": {"tool": tool}}

    service.view_controller = controller
    return service, calls


class ValidateTests(unittest.TestCase):
    def test_every_tool_is_typed(self):
        self.assertEqual([row[0] for row in TOOLS], list(VIEW_TOOLS))
        for name, _description, properties, _required in TOOLS:
            self.assertTrue(properties, name)
            for key, schema in properties.items():
                self.assertTrue(schema, f"{name}.{key} has an empty schema")
                self.assertTrue("type" in schema or "enum" in schema, f"{name}.{key} is untyped")
        self.assertIn("view_set", {row[0] for row in mcp.TOOLS})

    def test_good_calls_pass(self):
        validate("view_set", {"camera": "top", "fit": "all"})
        validate("view_style", {"style": "wireframe"})
        validate("view_overlay", {"axes": True})
        validate("view_regions", {"color_by_region": True})
        validate("view_section", {"enabled": True, "point": [0, 0, 0], "normal": [0, 0, 1]})
        validate("view_section", {"enabled": False})
        validate("view_section", {"enabled": True, "point": [0, 0, 0], "normal": [0, 0, 1], "cap": False})
        validate("view_focus", {"faces": ["Box.Face6"], "mode": "wireframe", "scope": "part"})
        validate("view_focus", {})  # the GUI's selected faces
        validate("view_focus", {"exit": True})
        validate("view_select", {"select": "visible"})
        validate("view_style", {"random_color": True, "objects": ["Box"]})

    def test_refusals_name_the_problem(self):
        for tool, args, text in (
            ("view_set", {}, "at least one"),
            ("view_set", {"camera": "sideways"}, "camera"),
            ("view_set", {"zoom": 0}, "zoom"),
            ("view_set", {"fit": "objects"}, "objects"),
            ("view_style", {"style": "cartoon"}, "style"),
            ("view_overlay", {"grid": "yes"}, "grid"),
            ("view_section", {"enabled": True, "normal": [0, 0]}, "normal"),
            ("view_set", {"colour": "red"}, "colour"),
            ("view_section", {"enabled": False, "cap": True}, "cap"),
            ("view_focus", {"faces": ["Box.Edge3"]}, "Obj.FaceN"),
            ("view_focus", {"faces": ["Box.Face0"]}, "Obj.FaceN"),
            ("view_focus", {"faces": []}, "Obj.FaceN"),
            ("view_focus", {"mode": "dim"}, "mode"),
            ("view_focus", {"exit": True, "mode": "hidden"}, "exit"),
            ("view_focus", {"exit": False}, "exit"),
            ("view_select", {}, "select"),
            ("view_select", {"select": "some"}, "select"),
            ("view_style", {"random_color": False}, "random_color"),
            ("view_style", {"objects": ["Box"]}, "random_color"),
        ):
            with self.subTest(tool=tool, args=args):
                with self.assertRaises(CadApiError) as caught:
                    validate(tool, args)
                self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)
                self.assertIn(text, caught.exception.message)

    def test_setup_orders_tools(self):
        setup = {"view_style": {"style": "shaded"}, "view_set": {"camera": "iso"}}
        validate_setup(setup)
        self.assertEqual([tool for tool, _ in ordered_setup(setup)], ["view_set", "view_style"])
        with self.assertRaises(CadApiError):
            validate_setup({"view_nonsense": {}})


class SessionTests(unittest.TestCase):
    def test_headless_session_refuses(self):
        service = SessionService(_Facade(), session_id="headless")
        with self.assertRaises(CadApiError) as caught:
            service.view("view_set", {"camera": "top"})
        self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
        self.assertIn("headless", caught.exception.message)

    def test_a_view_call_is_an_event_not_a_revision(self):
        service, calls = _live()
        value = service.view("view_set", {"camera": "top"})
        self.assertEqual(calls, [("view_set", {"camera": "top"})])
        self.assertEqual(value["revision"], "r0")
        self.assertEqual(service.facade.head, "r0")
        events = [e for e in service.get_events() if e["event_type"] == "VIEW"]
        self.assertEqual([e["data"]["tool"] for e in events], ["view_set"])

    def test_capture_setup_applies_tools_first(self):
        service, calls = _live()
        captured = []
        service.view_capturer = lambda args: captured.append(args) or {"path": args["path"]}
        value = service.capture({"path": "C:/x.png" if sys.platform == "win32" else "/x.png",
                                 "setup": {"view_style": {"style": "wireframe"}, "view_set": {"camera": "top"}}})
        self.assertEqual([tool for tool, _ in calls], ["view_set", "view_style"])
        self.assertEqual(captured[0]["view"], "current")   # the capture keeps view_set's camera
        self.assertNotIn("setup", captured[0])
        self.assertEqual(len(value["setup"]), 2)


class QueryProviderTests(unittest.TestCase):
    """BUG-2825: a live session's query reads the GUI services the host binds (the selection)."""

    def _ask(self, service):
        from unittest import mock

        seen = []

        def facade(_facade, providers=None):
            seen.append(providers)
            return SimpleNamespace(execute=lambda query: SimpleNamespace(to_dict=lambda: {"query": query.query_id}))

        with mock.patch("foamcad.query.query_facade", facade):
            reply = service.query({"query_id": "QUERY.CURRENT_SELECTION", "params": {}})
        return reply, seen

    def test_the_host_providers_reach_the_query(self):
        service, _calls = _live()
        selection = object()
        service.query_providers = lambda: {"selection": selection}
        reply, seen = self._ask(service)
        self.assertEqual(reply, {"query": "QUERY.CURRENT_SELECTION"})
        self.assertEqual(seen, [{"selection": selection}])

    def test_no_host_binds_none(self):
        service, _calls = _live()
        self.assertEqual(self._ask(service)[1], [None])


class McpTests(unittest.TestCase):
    def test_unattached_server_refuses_each_view_tool(self):
        server = mcp.Server(SimpleNamespace())
        server.initialized = True
        for tool in VIEW_TOOLS:
            if tool in ("scene_set", "scene_light"):  # BUG-4303: run headless (test_bug4303_headless_scene_render)
                continue
            with self.subTest(tool=tool):
                reply = server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                         "params": {"name": tool, "arguments": {"enabled": False}
                                                    if tool == "view_section" else {"restore": True}
                                                    if tool == "view_regions" else {"axes": True}
                                                    if tool == "view_overlay" else {"style": "shaded"}
                                                    if tool == "view_style" else {"exit": True}
                                                    if tool == "view_focus" else {"select": "all"}
                                                    if tool == "view_select" else {"action": "list"}
                                                    if tool == "view_named" else {"directory": "C:/f"}
                                                    if tool == "view_turntable" else {"shadows": True}
                                                    if tool == "scene_set" else {"action": "delete", "light": "Sun"}
                                                    if tool == "scene_light" else {"camera": "top"}}})
                text = json.dumps(reply)
                self.assertIn("no GUI session is attached", text)
                self.assertIn("UNSUPPORTED_OPERATION", text)


class Wave4ATests(unittest.TestCase):
    """PLAN-024 lane 4-A: projection and Box Zoom on view_set (BUG-2780, BUG-2857, BUG-2962), named views
    (BUG-2779), the turntable (BUG-2859) and capture background / size (BUG-2784)."""

    def test_the_new_calls_pass(self):
        validate("view_set", {"projection": "orthographic"})
        validate("view_set", {"projection": "perspective", "camera": "iso"})
        validate("view_set", {"region": [10, 20, 300, 200]})
        validate("view_set", {"region": [300, 200, 10, 20]})  # dragged up-left
        for args in ({"action": "list"}, {"action": "apply", "name": "Front"}, {"action": "save", "name": "A b"},
                     {"action": "delete", "name": "A"}, {"action": "rename", "name": "A", "new_name": "B"}):
            validate("view_named", args)
        validate("view_turntable", {"directory": "C:/frames", "frames": 12, "degrees": 720, "width": 16384,
                                    "height": 16, "background": "transparent", "video": "gif", "fps": 24})

    def test_the_new_refusals_name_the_problem(self):
        for tool, args, text in (
            ("view_set", {"projection": "fisheye"}, "projection"),
            ("view_set", {"region": [0, 0, 1, 100]}, "empty box"),
            ("view_set", {"region": [0, 0, 100]}, "four numbers"),
            ("view_set", {"region": [0, 0, 100, True]}, "four numbers"),
            ("view_set", {"region": [0, 0, 100, 100], "fit": "all"}, "not both"),
            ("view_named", {}, "action"),
            ("view_named", {"action": "open"}, "action"),
            ("view_named", {"action": "apply"}, "name"),
            ("view_named", {"action": "save", "name": "   "}, "name"),
            ("view_named", {"action": "save", "name": "x" * 61}, "1..60"),
            ("view_named", {"action": "rename", "name": "A"}, "new_name"),
            ("view_named", {"action": "delete", "name": "A", "new_name": "B"}, "new_name"),
            ("view_named", {"action": "list", "name": "A"}, "list"),
            ("view_turntable", {}, "directory"),
            ("view_turntable", {"directory": "C:/f", "frames": 1}, "frames"),
            ("view_turntable", {"directory": "C:/f", "frames": 2.5}, "frames"),
            ("view_turntable", {"directory": "C:/f", "degrees": 0}, "degrees"),
            ("view_turntable", {"directory": "C:/f", "degrees": -90}, "degrees"),
            ("view_turntable", {"directory": "C:/f", "video": "webm"}, "video"),
            ("view_turntable", {"directory": "C:/f", "width": 16385}, "width"),
            ("view_turntable", {"directory": "C:/f", "fps": 10}, "video"),
            ("view_turntable", {"directory": "C:/f", "background": "transparent", "video": "mp4"}, "transparency"),
        ):
            with self.subTest(tool=tool, args=args):
                with self.assertRaises(CadApiError) as caught:
                    validate(tool, args)
                self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)
                self.assertIn(text, caught.exception.message)

    def test_a_capture_setup_runs_only_display_tools(self):
        from foamcad.agent.view_tools import SETUP_TOOLS

        self.assertNotIn("view_named", SETUP_TOOLS)
        self.assertNotIn("view_turntable", SETUP_TOOLS)
        for tool in ("view_named", "view_turntable"):
            with self.assertRaisesRegex(CadApiError, "capture can set up"):
                validate_setup({tool: {"action": "list"}})

    def test_the_mcp_schema_lists_the_new_tools_and_keys(self):
        tools = {row[0]: row for row in mcp.TOOLS}
        for name in ("view_named", "view_turntable"):
            self.assertIn(name, tools)
        self.assertIn("projection", tools["view_set"][2])
        self.assertIn("region", tools["view_set"][2])
        self.assertEqual(tools["view_capture"][2]["background"]["enum"], ["current", "white", "black",
                                                                          "transparent"])


class _Response:
    def __init__(self, ok=True, message="", after="r1"):
        self.ok, self.message, self.after_revision, self.status = ok, message, after, "COMMITTED" if ok else "FAILED"

    def to_dict(self):
        return {"ok": self.ok, "status": self.status, "after_revision": self.after_revision}


def _named_live(read=None):
    service, calls = _live()
    requests = []

    def controller(tool, args):
        calls.append((tool, args))
        if args.get("action") == "read":
            return read or {"camera": {"eye": [0, -100, 0], "target": [0, 0, 0], "up": [0, 0, 1],
                                       "projection": "orthographic", "ortho_height": 50, "width": 640,
                                       "height": 480},
                            "view": {"style": "Shaded", "hidden": [], "shown": ["Box"]}}
        return {"names": ["Front"], "applied": args.get("name")}

    def execute(request, wait=True):
        requests.append(request)
        service.facade.head = "r1"
        return _Response()

    service.view_controller = controller
    service.execute_command = execute
    return service, calls, requests


class NamedViewSessionTests(unittest.TestCase):
    """BUG-2779: list and apply are display only; save / delete / rename are one facade command each."""

    def test_list_and_apply_only_touch_the_view(self):
        service, calls, requests = _named_live()
        self.assertEqual(service.view("view_named", {"action": "list"})["names"], ["Front"])
        service.view("view_named", {"action": "apply", "name": "Front"})
        self.assertEqual([args["action"] for _tool, args in calls], ["list", "apply"])
        self.assertEqual(requests, [])
        self.assertEqual(service.facade.head, "r0")

    def test_save_reads_the_view_then_stores_it_with_one_command(self):
        service, calls, requests = _named_live()
        value = service.view("view_named", {"action": "save", "name": "  My   view "})
        self.assertEqual(calls[0], ("view_named", {"action": "read"}))
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.operation_id, "CAD.CAMERA.SET")
        self.assertEqual(request.params["name"], "My view")
        self.assertEqual(request.params["projection"], "orthographic")
        self.assertEqual(request.params["view"], {"style": "Shaded", "hidden": [], "shown": ["Box"]})
        self.assertEqual(request.expected_revision, "r0")
        self.assertEqual(value["revision"], "r1")
        self.assertTrue(value["committed"])

    def test_delete_and_rename_are_facade_commands(self):
        service, _calls, requests = _named_live()
        service.view("view_named", {"action": "delete", "name": "Front"})
        service.view("view_named", {"action": "rename", "name": "Front", "new_name": "Side"})
        self.assertEqual([(r.operation_id, r.params) for r in requests], [
            ("CAD.CAMERA.DELETE", {"name": "Front"}),
            ("CAD.CAMERA.SET", {"name": "Side", "rename_from": "Front"})])

    def test_a_refused_command_is_an_error_with_its_reason(self):
        service, _calls, _requests = _named_live()
        service.execute_command = lambda request, wait=True: _Response(False, "no camera 'X'; stored: []")
        with self.assertRaises(CadApiError) as caught:
            service.view("view_named", {"action": "delete", "name": "X"})
        self.assertIn("no camera 'X'", caught.exception.message)

    def test_save_camera_on_a_capture_stores_a_document_camera(self):
        service, _calls, requests = _named_live()
        exact = {"eye": [1, 2, 3], "target": [0, 0, 0], "up": [0, 0, 1], "projection": "perspective", "fov": 40,
                 "width": 320, "height": 240}
        service.view_capturer = lambda args: {"path": args["path"], "camera_to_save": exact}
        value = service.capture({"path": "C:/x.png" if sys.platform == "win32" else "/x.png",
                                 "save_camera": "side"})
        self.assertEqual([(r.operation_id, r.params["name"], r.params["fov"]) for r in requests],
                         [("CAD.CAMERA.SET", "side", 40)])
        self.assertNotIn("camera_to_save", value)
        self.assertEqual(value["saved_camera"], "side")


class CaptureSizeAndBackgroundTests(unittest.TestCase):
    """BUG-2784: view_capture takes the Capture dialog's background and its 16..16384 px sizes."""

    def test_the_dialog_range_and_backgrounds_pass(self):
        for args in ({"width": 16384, "height": 16}, {"background": "white"}, {"background": "transparent"}):
            mcp.validate_view_capture({"path": "C:/a.png", **args})

    def test_out_of_range_or_window_background_is_refused(self):
        for args, text in (({"width": 16385}, "16..16384"), ({"height": 15}, "16..16384"),
                           ({"background": "white", "target": "window"}, "background")):
            with self.subTest(args=args):
                with self.assertRaises(CadApiError) as caught:
                    mcp.validate_view_capture({"path": "C:/a.png", **args})
                self.assertIn(text, caught.exception.message)

    def test_background_needs_the_live_view(self):
        from foamcad.agent.capture_headless import headless_refusal

        self.assertIn("background", headless_refusal({"path": "C:/a.png", "camera": "A", "background": "white"}))


class StyleReadsTheDocumentsOwnView(unittest.TestCase):
    """P24-W6C3 (mcp_journey view_style): the style is the document's own viewer's, not the active window's."""

    @staticmethod
    def _view(mode):
        class Viewer:
            def getOverrideMode(self):
                if mode is None:
                    raise AttributeError("no getter")
                return mode

        class View:
            def getViewer(self):
                return Viewer()
        return View()

    def test_the_viewers_override_mode_wins_over_the_checked_entry(self):
        from Gui.view_tools import _style_of
        self.assertEqual(_style_of(self._view("Wireframe"), lambda: "As Is"), "Wireframe")

    def test_no_override_is_as_is(self):
        from Gui.view_tools import _style_of
        self.assertEqual(_style_of(self._view(""), lambda: "Shaded"), "As Is")

    def test_a_viewer_without_the_getter_falls_back(self):
        from Gui.view_tools import _style_of
        self.assertEqual(_style_of(self._view(None), lambda: "Shaded"), "Shaded")


if __name__ == "__main__":
    unittest.main()
