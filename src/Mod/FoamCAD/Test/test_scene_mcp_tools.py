# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 SR-1: the scene_set / scene_light MCP tools, without a GUI.

Schemas come from scene/model.py, the checks refuse what CAD.SCENE.* would refuse, and with a stand-in view
controller every call reads the live view only when it needs it and then runs exactly one CAD.SCENE.* command
(one undo step). `Test/p28_sr1_scene_gui_check.py` drives the real view.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.agent.view_tools import (SCENE_TOOLS, SETUP_TOOLS, TOOLS, from_view_values, scene_command,  # noqa: E402
                                      validate)
from foamcad.scene import model as m  # noqa: E402

VIEW = {"view_direction": [0.0, 1.0, 0.0], "view_up": [0.0, 0.0, 1.0], "eye": [0.0, -500.0, 50.0],
        "target": [0.0, 0.0, 0.0], "scene_box": [-10, -10, 0, 10, 10, 20], "kind": "Spot"}


class _Response:
    def __init__(self, ok=True, message=""):
        self.ok, self.message, self.after_revision = ok, message, "r1"
        self.status = "COMMITTED" if ok else "FAILED"
        self.warnings = ["Left out: Key"] if ok else []
        self.artifacts = [{"kind": "scene", "payload": {"lights": [{"name": "FoamCADLight"}]}}]


def _live():
    service = SessionService(SimpleNamespace(document=SimpleNamespace(Name="Doc"), head="r0"),
                             session_id="scene-test", owner_mode="live_gui")
    service.set_owner_dispatcher(lambda callback: callback())
    calls, requests = [], []

    def controller(tool, args):
        calls.append((tool, args))
        return dict(VIEW)

    def execute(request, wait=True):
        requests.append(request)
        return _Response()

    service.view_controller = controller
    service.execute_command = execute
    return service, calls, requests


class SchemaTests(unittest.TestCase):
    def test_tools_are_listed_typed_and_not_capture_setup(self):
        names = {row[0] for row in mcp.TOOLS}
        for tool in SCENE_TOOLS:
            self.assertIn(tool, names)
            self.assertNotIn(tool, SETUP_TOOLS)
        rows = {row[0]: row for row in TOOLS}
        self.assertTrue({f.key for f in m.SCENE_FIELDS} <= set(rows["scene_set"][2]))
        self.assertTrue({f.key for f in m.LIGHT_FIELDS} <= set(rows["scene_light"][2]))
        for tool in SCENE_TOOLS:
            for key, schema in rows[tool][2].items():
                self.assertTrue("type" in schema or "enum" in schema, f"{tool}.{key}")
        self.assertEqual(rows["scene_light"][2]["action"]["enum"], ["add", "set", "delete", "rig"])
        self.assertEqual(rows["scene_set"][2]["shadow_quality"]["enum"], list(m.SHADOW_QUALITIES))


class ValidateTests(unittest.TestCase):
    def test_good_calls_pass(self):
        validate("scene_set", {"shadows": True, "shadow_darkness": 0.4})
        validate("scene_set", {"reset": "factory"})
        validate("scene_light", {"action": "add", "kind": "Spot", "intensity": 0.5})
        validate("scene_light", {"action": "set", "light": "Sun", "azimuth": 120})
        validate("scene_light", {"action": "delete", "lights": ["Key", "Fill"]})
        validate("scene_light", {"action": "rig", "rig": "Studio"})

    def test_refusals_name_the_problem(self):
        for tool, args, text in (
            ("scene_set", {}, "at least one"),
            ("scene_set", {"reset": "factory", "shadows": True}, "reset"),
            ("scene_set", {"shadow_darkness": 3}, "shadow_darkness"),
            ("scene_set", {"turntable_period": 0}, "turntable_period"),
            ("scene_light", {"action": "set", "intensity": 0.3}, "needs light"),
            ("scene_light", {"action": "set", "light": "Sun"}, "at least one change"),
            ("scene_light", {"action": "delete"}, "light or lights"),
            ("scene_light", {"action": "rig"}, "needs rig"),
            ("scene_light", {"action": "rig", "rig": "Studio", "intensity": 1}, "does not take"),
            ("scene_light", {"action": "add", "intensity": 2}, "intensity"),
            ("scene_light", {"action": "add", "label": " "}, "label"),
        ):
            with self.subTest(tool=tool, args=args):
                with self.assertRaises(CadApiError) as caught:
                    validate(tool, args)
                self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)
                self.assertIn(text, caught.exception.message)


class CommandTests(unittest.TestCase):
    def test_each_call_maps_to_one_scene_operation(self):
        self.assertEqual(scene_command("scene_set", {"reset": "preferences"}), (m.OP_RESET, {"factory": False}))
        self.assertEqual(scene_command("scene_set", {"shadows": True}), (m.OP_SET, {"shadows": True}))
        op, params = scene_command("scene_light", {"action": "add", "kind": "Point"}, VIEW)
        self.assertEqual(op, m.OP_LIGHT_ADD)
        self.assertEqual(params, {"kind": "Point", "scene_box": VIEW["scene_box"]})
        op, params = scene_command("scene_light", {"action": "rig", "rig": "Sun"}, VIEW)
        self.assertEqual((op, params["view_direction"]), (m.OP_RIG, VIEW["view_direction"]))
        op, params = scene_command("scene_light", {"action": "set", "light": "Spot", "from_view": True}, VIEW)
        self.assertEqual(op, m.OP_LIGHT_SET)
        self.assertEqual((params["location"], params["target"]), (VIEW["eye"], VIEW["target"]))
        self.assertNotIn("from_view", params)

    def test_from_the_view(self):
        self.assertEqual(from_view_values("Directional", VIEW), {"direction": VIEW["view_direction"]})
        self.assertEqual(from_view_values("Point", VIEW), {"location": VIEW["eye"]})


class SessionTests(unittest.TestCase):
    def test_add_reads_the_view_then_runs_one_command(self):
        service, calls, requests = _live()
        value = service.view("scene_light", {"action": "add", "kind": "Spot"})
        self.assertEqual(calls, [("scene_light", {"action": "read"})])
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].operation_id, m.OP_LIGHT_ADD)
        self.assertEqual(requests[0].params["scene_box"], VIEW["scene_box"])
        self.assertEqual(requests[0].expected_revision, "r0")
        self.assertTrue(value["committed"])
        self.assertEqual(value["warnings"], ["Left out: Key"])
        self.assertEqual(value["scene"]["lights"][0]["name"], "FoamCADLight")
        events = [e for e in service.get_events() if e["event_type"] == "VIEW"]
        self.assertEqual([e["data"]["tool"] for e in events], ["scene_light"])

    def test_settings_need_no_view_read(self):
        service, calls, requests = _live()
        service.view("scene_set", {"ambient_occlusion": True})
        service.view("scene_light", {"action": "delete", "light": "Sun"})
        self.assertEqual(calls, [])
        self.assertEqual([r.operation_id for r in requests], [m.OP_SET, m.OP_LIGHT_DELETE])

    def test_a_refused_command_is_an_error_with_its_reason(self):
        service, _calls, _requests = _live()
        service.execute_command = lambda request, wait=True: _Response(False, "no light 'X'")
        with self.assertRaises(CadApiError) as caught:
            service.view("scene_light", {"action": "delete", "light": "X"})
        self.assertIn("no light 'X'", caught.exception.message)

    def test_headless_refuses(self):
        service = SessionService(SimpleNamespace(document=SimpleNamespace(Name="Doc"), head="r0"),
                                 session_id="headless")
        with self.assertRaises(CadApiError) as caught:
            service.view("scene_set", {"shadows": True})
        self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)


if __name__ == "__main__":
    unittest.main()
