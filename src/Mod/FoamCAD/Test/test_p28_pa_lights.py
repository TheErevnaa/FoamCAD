# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PA, lights area: the quick actions of a light (light card and light panel), the aim of a spot as a
compass direction and height, the automatic sun at the upstream intensity, rig folders, spot defaults, the sun
presets and colour swatches, the scene panel's light rows and the PA MCP tools on a stand-in live session.
Plain CPython; the GUI side is Test/p28_pa_lights_gui_check.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_scene_ops import Doc, payload, run  # noqa: E402

from foamcad.agent import scene_pa_tools as pa  # noqa: E402
from foamcad.agent import tool_hooks as hooks  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.facade.dispatch import iter_top_level_objects  # noqa: E402
from foamcad.scene import handlers as h  # noqa: E402
from foamcad.scene import light_actions as la  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import objects as so  # noqa: E402
from Gui.scene_fx import light_card, panels  # noqa: E402

BOX = (-10.0, -10.0, 0.0, 10.0, 10.0, 20.0)
VIEW = {"view_direction": [0.0, 1.0, 0.0], "view_up": [0.0, 0.0, 1.0], "eye": [0.0, -500.0, 50.0],
        "target": [0.0, 0.0, 5.0], "scene_box": list(BOX), "kind": "Spot"}


class Actions(unittest.TestCase):  # PN16, LT38
    def test_each_kind_has_its_actions(self):
        self.assertEqual(la.KIND_ACTIONS[m.KIND_SPOT], (la.AIM_AT_MODEL, la.FROM_VIEW))
        self.assertEqual(la.KIND_ACTIONS[m.KIND_POINT], (la.ABOVE_MODEL, la.AT_CAMERA))
        self.assertEqual(la.KIND_ACTIONS[m.KIND_DIRECTIONAL], (la.FROM_VIEW, "morning", "noon", "evening"))

    def test_aim_at_model(self):
        out = la.action_params(m.KIND_SPOT, la.AIM_AT_MODEL, {"Location": (0, -100, 50)}, box=BOX)
        self.assertEqual(out, {"target": [0.0, 0.0, 10.0]})
        with self.assertRaisesRegex(la.ActionError, "centre"):
            la.action_params(m.KIND_SPOT, la.AIM_AT_MODEL, {"Location": (0, 0, 10)}, box=BOX)
        with self.assertRaisesRegex(la.ActionError, "box"):
            la.action_params(m.KIND_SPOT, la.AIM_AT_MODEL, {}, box=None)

    def test_above_model_and_at_camera(self):
        out = la.action_params(m.KIND_POINT, la.ABOVE_MODEL, {}, box=BOX)
        diagonal = (20 ** 2 * 3) ** 0.5
        self.assertEqual(out["location"][:2], [0.0, 0.0])
        self.assertAlmostEqual(out["location"][2], 10.0 + diagonal * 0.9)
        self.assertEqual(la.action_params(m.KIND_POINT, la.AT_CAMERA, {}, eye=(1, 2, 3)), {"location": [1, 2, 3]})
        with self.assertRaisesRegex(la.ActionError, "camera"):
            la.action_params(m.KIND_POINT, la.AT_CAMERA, {})

    def test_from_view(self):
        self.assertEqual(la.action_params(m.KIND_DIRECTIONAL, la.FROM_VIEW, {}, view=VIEW),
                         {"direction": [0.0, 1.0, 0.0]})
        self.assertEqual(la.action_params(m.KIND_SPOT, la.FROM_VIEW, {}, view=VIEW),
                         {"location": [0.0, -500.0, 50.0], "target": [0.0, 0.0, 5.0]})
        with self.assertRaisesRegex(la.ActionError, "live view"):
            la.action_params(m.KIND_SPOT, la.FROM_VIEW, {}, view=None)

    def test_presets_and_wrong_kind(self):
        self.assertEqual(la.action_params(m.KIND_DIRECTIONAL, "noon", {}), {"azimuth": 180, "elevation": 62})
        with self.assertRaisesRegex(la.ActionError, "has no 'noon' action"):
            la.action_params(m.KIND_SPOT, "noon", {})
        with self.assertRaisesRegex(la.ActionError, "has no 'aim_at_model'"):
            la.action_params(m.KIND_POINT, la.AIM_AT_MODEL, {}, box=BOX)


class Presets(unittest.TestCase):  # LT34, LT35, LT39
    def test_upstream_presets_and_colours(self):
        self.assertEqual(m.SUN_PRESETS, {"Morning": (100, 18), "Noon": (180, 62), "Evening": (260, 14)})
        self.assertEqual(m.LIGHT_COLORS, ("#ffffff", "#fff2dc", "#ffe0b3", "#dce8ff", "#ffd2a6"))

    def test_active_preset(self):
        self.assertEqual(la.active_presets(180.2, 61.8), ["Noon"])
        self.assertEqual(la.active_presets(460, 18), ["Morning"])   # 460 = 100 around the compass
        self.assertEqual(la.active_presets(180, 63), [])


class Aim(unittest.TestCase):  # LT36
    def test_round_trip(self):
        for azimuth, elevation in ((0.0, 45.0), (90.0, 30.0), (225.0, 10.0), (300.0, -20.0)):
            back = la.aim_angles(la.aim_direction(azimuth, elevation))
            self.assertAlmostEqual(back[0], azimuth, places=6)
            self.assertAlmostEqual(back[1], elevation, places=6)

    def test_aim_params(self):
        out = la.aim_params(m.KIND_SPOT, 90, 30)
        self.assertEqual(set(out), {"direction"})
        self.assertEqual(la.aim_params(m.KIND_SPOT, 90, 30, current_direction=out["direction"]), {})
        with self.assertRaisesRegex(la.ActionError, "spot"):
            la.aim_params(m.KIND_POINT, 90, 30)

    def test_panel_aim_rows_and_changes(self):
        direction = list(la.aim_direction(90.0, 30.0))
        rows = {r[0]: r for r in panels.light_fields(m.KIND_SPOT, {"direction": direction}, "Spot", True)}
        self.assertAlmostEqual(rows["aim_azimuth"][3], 90.0)
        self.assertAlmostEqual(rows["aim_elevation"][3], 30.0)
        self.assertEqual(rows["aim_azimuth"][4]["group"], "Aim")
        self.assertIn("aim_at_model", rows)
        self.assertNotIn("aim_azimuth", {r[0] for r in panels.light_fields(m.KIND_POINT, {}, "P", True)})
        current = {"direction": direction}
        self.assertEqual(panels.aim_changes(m.KIND_SPOT, {"aim_azimuth": 90.0, "aim_elevation": 30.0}, current), {})
        out = panels.aim_changes(m.KIND_SPOT, {"aim_azimuth": 180.0, "aim_elevation": 30.0}, current)
        self.assertAlmostEqual(la.aim_angles(out["direction"])[0], 180.0)


class InfoAndHint(unittest.TestCase):  # LT40
    def test_chips(self):
        self.assertEqual(la.light_info(m.KIND_SPOT, True, True, True)[1], ("Shadows", "cast", "ok"))
        self.assertEqual(la.light_info(m.KIND_SPOT, True, True, False)[1][2], "warn")
        self.assertEqual(la.light_info(m.KIND_POINT, False, False, True),
                         [("Light", "off (hidden)", "warn"), ("Shadows", "not for point lights", "none")])
        self.assertEqual(la.info_text([("Light", "on", "none"), ("Shadows", "off", "none")]),
                         "Light: on · Shadows: off")

    def test_instructions_carry_status_and_hint(self):
        text = panels.light_instructions(m.KIND_DIRECTIONAL, True, True, True)
        self.assertIn("Shadows: cast", text)
        self.assertIn("compass", text)
        self.assertIn("one undo step", text)


class Handlers(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_automatic_sun_is_upstream_strength(self):  # SC20
        run(self.doc, m.OP_SET, shadows=True)
        sun, = so.lights_of(self.doc)
        self.assertEqual(sun.Kind, m.KIND_DIRECTIONAL)
        self.assertAlmostEqual(sun.Intensity, h.AUTO_SUN_INTENSITY)
        self.assertAlmostEqual(h.AUTO_SUN_INTENSITY, 0.4)

    def test_rig_folders(self):  # LT30
        out = payload(run(self.doc, m.OP_RIG, rig=m.RIG_STUDIO))
        folder = self.doc.getObject(out["folder"])
        self.assertEqual(folder.Label, "Studio lights")
        self.assertEqual(sorted(o.Name for o in folder.Group), sorted(out["added"]))
        self.assertTrue(m.is_scene_object(folder))
        self.assertIn(folder, so.scene_of(self.doc).Group)
        out = payload(run(self.doc, m.OP_RIG, rig=m.RIG_SUN))
        self.assertIsNone(out["folder"])
        self.assertEqual(list(iter_top_level_objects(self.doc)), [])

    def test_spot_and_point_defaults(self):  # LT16, LT11
        run(self.doc, m.OP_ENSURE)
        spot = so.make_light(self.doc, so.scene_of(self.doc), m.KIND_SPOT, {})  # a spot with nothing given
        self.assertEqual(tuple(spot.Target), (-50.0, -1.0, 0.0))
        self.assertEqual(tuple(spot.Direction), (-1.0, 0.0, 0.0))
        self.assertEqual(tuple(m.KIND_DEFAULTS[m.KIND_SPOT]["Direction"]), (-1.0, 0.0, 0.0))
        location = next(f for f in m.LIGHT_FIELDS if f.name == "Location")
        self.assertEqual(tuple(location.default), (0.0, -1.0, 0.0))


class ScenePanel(unittest.TestCase):  # LT33
    LIGHTS = [("FoamCADLight", "Sun", m.KIND_DIRECTIONAL, {"Intensity": 0.4, "CastShadows": True, "on": True}),
              ("FoamCADLight001", "Lamp", m.KIND_POINT, {"Intensity": 0.8, "on": False})]

    def test_rows(self):
        rows = {r[0]: r for r in panels.scene_light_rows(self.LIGHTS)}
        self.assertEqual(rows["light_FoamCADLight_intensity"][3], 0.4)
        self.assertEqual(rows["light_FoamCADLight_on"][4]["group"], "Light: Sun")
        self.assertIn("light_FoamCADLight_cast", rows)
        self.assertNotIn("light_FoamCADLight001_cast", rows)   # point lights cast no shadows
        self.assertEqual(panels.scene_light_rows([]), [])
        self.assertIn("No lights yet", panels.NO_LIGHTS)

    def test_changes(self):
        values = {"light_FoamCADLight_on": True, "light_FoamCADLight_intensity": 0.4,
                  "light_FoamCADLight_cast": False, "light_FoamCADLight001_on": True,
                  "light_FoamCADLight001_intensity": 0.5}
        self.assertEqual(panels.scene_light_changes(self.LIGHTS, values),
                         {"FoamCADLight": {"cast_shadows": False},
                          "FoamCADLight001": {"on": True, "intensity": 0.5}})
        self.assertEqual(panels.scene_light_changes(self.LIGHTS, {}), {})


class Card(unittest.TestCase):  # PN17, PN19
    def test_close_until_another_light(self):
        self.assertEqual(light_card.closed_for(None, ("D", "A")), (False, None))
        self.assertEqual(light_card.closed_for(("D", "A"), ("D", "A")), (True, ("D", "A")))
        self.assertEqual(light_card.closed_for(("D", "A"), ("D", "B")), (False, None))
        self.assertEqual(light_card.closed_for(("D", "A"), None), (False, None))
        self.assertEqual(light_card.HINT, "Double click for every option")
        self.assertEqual(light_card.CARD_ACTIONS, pa.CARD_ACTIONS)


class SunRig(unittest.TestCase):  # LT31
    def test_ribbon_button(self):
        from Gui import ribbon_spec

        def walk(buttons):
            for button in buttons:
                yield button
                yield from walk(button.menu)

        buttons = [b for tab in ribbon_spec.RIBBON_SPEC for group in tab.groups for b in walk(group.buttons)
                   if b.action == "FoamCAD_RigSun"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].facade, "CAD.SCENE.RIG")


class Tools(unittest.TestCase):
    """Through tool_hooks, as every MCP client calls them: the schema checks, then the module's own."""

    def test_validate(self):
        hooks.validate("scene_light_action", {"light": "Spot", "action": "aim_at_model"})
        hooks.validate("scene_light_action", {"light": "Spot", "aim_azimuth": 90, "aim_elevation": 30})
        hooks.validate("scene_light_card", {"action": "state"})
        for tool, args, text in (
                ("scene_light_action", {"action": "noon"}, "needs light"),
                ("scene_light_action", {"light": " ", "action": "noon"}, "needs light"),
                ("scene_light_action", {"light": "S", "action": "dance"}, "action must be one of"),
                ("scene_light_action", {"light": "S"}, "takes action, or"),
                ("scene_light_action", {"light": "S", "action": "noon", "aim_azimuth": 1}, "not both"),
                ("scene_light_action", {"light": "S", "aim_azimuth": 1}, "both aim_azimuth"),
                ("scene_light_action", {"light": "S", "aim_azimuth": 400, "aim_elevation": 0}, "0..360"),
                ("scene_light_action", {"light": "S", "aim_azimuth": True, "aim_elevation": 0}, "number"),
                ("scene_light_action", {"light": "S", "action": "noon", "x": 1}, "does not accept x"),
                ("scene_light_card", {"action": "close"}, "needs light"),
                ("scene_light_card", {"action": "pin"}, "must be one of"),
                ("scene_light_card", {"light": "S"}, "needs action"),
                ("scene_nope", {}, "unknown tool")):
            with self.assertRaisesRegex(CadApiError, text, msg=(tool, args)):
                hooks.validate(tool, args)

    def test_tool_rows(self):
        self.assertIn("scene_pa_tools", hooks.MODULES)
        self.assertEqual(pa.TOOL_NAMES, ("scene_light_action", "scene_light_card"))
        self.assertTrue(set(pa.TOOL_NAMES) <= set(hooks.names()))
        for name, description, properties, required in pa.TOOLS:
            self.assertTrue(description)
            self.assertTrue(set(required) <= set(properties), name)
        self.assertFalse({"select", "pin", "unpin"} & set(pa.CARD_ACTIONS))  # scene_gui's select_light / card_pin

    def test_command(self):
        op, params = pa.command({"light": "Spot", "action": "aim_at_model"}, m.KIND_SPOT,
                                {"Location": (0, -100, 0)}, VIEW)
        self.assertEqual((op, params), (m.OP_LIGHT_SET, {"light": "Spot", "target": [0.0, 0.0, 10.0]}))
        op, params = pa.command({"light": "Spot", "aim_azimuth": 90, "aim_elevation": 30}, m.KIND_SPOT, {}, None)
        self.assertEqual(set(params), {"light", "direction"})
        with self.assertRaisesRegex(CadApiError, "noon"):
            pa.command({"light": "Spot", "action": "noon"}, m.KIND_SPOT, {}, VIEW)


class _Response:
    def __init__(self, ok=True, message=""):
        self.ok, self.message, self.after_revision, self.status = ok, message, "r1", "COMMITTED"
        self.warnings = []


def _live(doc):
    """A LiveContext on a SessionService with a stand-in GUI bridge and command path."""
    service = SessionService(SimpleNamespace(document=doc, head="r0"), session_id="pa-test", owner_mode="live_gui")
    service.set_owner_dispatcher(lambda callback: callback())
    calls, requests = [], []

    def bridge(target, args):
        calls.append((target, args))
        return dict(VIEW) if target == pa.VIEW_TARGET else {"action": args["action"], "card": {"shown": True}}

    service.gui_bridge = bridge
    service.execute_command = lambda request, wait=True: requests.append(request) or _Response()
    return hooks.LiveContext(service), service, calls, requests


class _Headless(hooks.ToolContext):
    """No GUI (ctx.gui refuses, as headless); commands recorded."""

    def __init__(self, doc):
        self.doc, self.commands = doc, []

    def read(self, fn):
        return fn(SimpleNamespace(document=self.doc))

    def command(self, operation_id, params):
        self.commands.append((operation_id, params))
        return {"ok": True, "operation": operation_id, "status": "COMMITTED", "message": "", "revision": "r1",
                "warnings": [], "artifacts": []}


class Session(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        run(self.doc, m.OP_LIGHT_ADD, kind=m.KIND_SPOT, location=[0, -100, 0])
        self.spot = so.lights_of(self.doc)[-1].Name

    def test_action_reads_the_view_then_runs_one_command(self):
        ctx, _service, calls, requests = _live(self.doc)
        value = hooks.run(ctx, "scene_light_action", {"light": self.spot, "action": "aim_at_model"})
        self.assertEqual(calls, [(pa.VIEW_TARGET, {"light": self.spot})])
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].operation_id, m.OP_LIGHT_SET)
        self.assertEqual(requests[0].params["target"], [0.0, 0.0, 10.0])
        self.assertEqual(requests[0].expected_revision, "r0")
        self.assertTrue(value["ok"])
        self.assertEqual((value["tool"], value["revision"]), ("scene_light_action", "r1"))

    def test_card_goes_through_the_gui_bridge(self):
        ctx, _service, calls, requests = _live(self.doc)
        value = hooks.run(ctx, "scene_light_card", {"action": "open_panel", "light": self.spot})
        self.assertEqual(calls, [(pa.CARD_TARGET, {"action": "open_panel", "light": self.spot})])
        self.assertEqual(requests, [])
        self.assertFalse(value["committed"])
        self.assertEqual(value["tool"], "scene_light_card")

    def test_bridge_targets_exist(self):
        from Gui import agent_scene_pa_tools as gui_end

        for target in (pa.VIEW_TARGET, pa.CARD_TARGET):
            module, _sep, function = target.partition(":")
            self.assertEqual(module, "agent_scene_pa_tools")
            self.assertTrue(callable(getattr(gui_end, function)), target)

    def test_refusals(self):
        ctx, service, _calls, _requests = _live(self.doc)
        with self.assertRaises(CadApiError) as caught:
            hooks.run(ctx, "scene_light_action", {"light": "Nobody", "action": "aim_at_model"})
        self.assertIn("no light", caught.exception.message)
        self.assertIs(caught.exception.code, ErrorCode.MISSING_REFERENCE)
        with self.assertRaises(CadApiError) as caught:
            hooks.run(ctx, "scene_light_action", {"light": self.spot, "action": "noon"})
        self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)
        service.execute_command = lambda request, wait=True: _Response(False, "refused here")
        value = hooks.run(ctx, "scene_light_action", {"light": self.spot, "action": "aim_at_model"})
        self.assertFalse(value["ok"])
        self.assertEqual(value["message"], "refused here")

    def test_headless(self):
        ctx = _Headless(self.doc)
        with self.assertRaises(CadApiError) as caught:
            hooks.run(ctx, "scene_light_card", {"action": "state"})
        self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
        with self.assertRaises(CadApiError) as caught:  # needs the view
            hooks.run(ctx, "scene_light_action", {"light": self.spot, "action": "aim_at_model"})
        self.assertIs(caught.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
        value = hooks.run(ctx, "scene_light_action", {"light": self.spot, "aim_azimuth": 90, "aim_elevation": 30})
        self.assertTrue(value["ok"])
        (operation_id, params), = ctx.commands
        self.assertEqual((operation_id, set(params)), (m.OP_LIGHT_SET, {"light", "direction"}))


if __name__ == "__main__":
    unittest.main()
