# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: Appearance view style (AP01, AP03-AP10), the PB preference rows (PF01-PF08, PF34, PF41) and the
PB MCP tools, without a GUI.

The live form, page and tools are driven by Test/p28_pb_other_gui_check.py and p28_pb_preferences_gui_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

from foamcad.agent import scene_pb_tools as tools  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.cad import appearance_style as style  # noqa: E402
from foamcad.cad import assembly_operations as ops  # noqa: E402
from foamcad.facade import param_spec  # noqa: E402
from foamcad.scene import model as m  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from Gui import commands_display, preferences_page  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Material:
    def __init__(self, shininess=0.9):
        self.Shininess = shininess


class _View:
    """A view provider stand-in with the stock Part view properties."""

    ENUMS = {"DisplayMode": ["Flat Lines", "Shaded", "Wireframe", "Points"], "Lighting": ["One side", "Two side"],
             "DrawStyle": ["Solid", "Dashed", "Dotted", "Dashdot"]}

    def __init__(self):
        self.DisplayMode, self.Lighting, self.DrawStyle = "Flat Lines", "Two side", "Solid"
        self.PointSize, self.PointColor = 2.0, (0.1, 0.1, 0.1)
        self.ShapeAppearance = [_Material(), _Material()]
        self.PropertiesList = ["DisplayMode", "Lighting", "DrawStyle", "PointSize", "PointColor", "ShapeAppearance"]

    def getEnumerationsOfProperty(self, name):  # noqa: N802
        return self.ENUMS[name]

    def getEditorMode(self, _name):  # noqa: N802
        return []

    def getTypeIdOfProperty(self, name):  # noqa: N802
        return "App::PropertyEnumeration" if name in self.ENUMS else "App::PropertyFloatConstraint"


class _Body:
    def __init__(self, name="Body", view=True):
        self.Name, self.ViewObject = name, _View() if view else None

    def addProperty(self, _kind, name, *_args):
        setattr(self, name, None)


class ViewStyleTests(unittest.TestCase):
    """AP03-AP10: CAD.APPEARANCE.SET's view-style keys."""

    def test_reference_values(self):
        self.assertEqual(style.SHAPE_COLORS, ("#cccccc", "#e59a40", "#3d7cc9", "#c94a3d", "#4f9d5a", "#2b2b2b"))
        self.assertEqual(style.LINE_COLORS, ("#191919", "#ffffff", "#3d7cc9", "#c94a3d"))
        self.assertEqual(set(style.VIEW_STYLE_KEYS),
                         {"shininess", "display_mode", "lighting", "draw_style", "point_color", "point_size"})

    def test_check(self):
        out = style.check_view_style({"shininess": 0.25, "display_mode": "shaded", "lighting": "one side",
                                      "draw_style": "DASHED", "point_color": "#ff0000", "point_size": 4,
                                      "color": "#000000"}, ops._parse_color)
        self.assertEqual(out, {"shininess": 0.25, "display_mode": "Shaded", "lighting": "One side",
                               "draw_style": "Dashed", "point_color": (1.0, 0.0, 0.0), "point_size": 4.0})
        for bad in ({"shininess": 1.5}, {"shininess": True}, {"display_mode": "Hidden"}, {"lighting": 2},
                    {"point_size": 0}, {"point_size": 99}, {"point_color": "red"}):
            with self.assertRaises(ValueError, msg=bad):
                style.check_view_style(bad, ops._parse_color)

    def test_stored_and_shown(self):
        body = _Body()
        ops._style_view(body, {"shininess": 0.3, "point_color": (1.0, 0.0, 0.0), "lighting": "One side"})
        self.assertEqual((body.FoamCADShininess, body.FoamCADPointColor), (0.3, (1.0, 0.0, 0.0)))
        self.assertFalse(hasattr(body, "FoamCADLighting"))  # a view property is never stored on the body
        ops._show_view_style(body, body.ViewObject)
        self.assertEqual([mat.Shininess for mat in body.ViewObject.ShapeAppearance], [0.3, 0.3])
        self.assertEqual(body.ViewObject.PointColor, (1.0, 0.0, 0.0))
        snapshot = ops._appearance_snapshot(body)
        self.assertEqual(snapshot[-1], (0.3, (1.0, 0.0, 0.0)))

    def test_view_plan(self):
        ctx = SimpleNamespace(warnings=[])
        with_view, without = _Body("A"), _Body("B", view=False)
        plan = ops._view_plan(ctx, [with_view, without], {"display_mode": "Wireframe", "point_size": 5.0,
                                                          "shininess": 0.5})
        self.assertEqual(plan, {with_view: {"DisplayMode": "Wireframe", "PointSize": 5.0}})
        self.assertIn("B have no view here", ctx.warnings[0])
        self.assertEqual(ops._view_plan(ctx, [with_view], {"shininess": 0.5}), {})

    def test_param_spec_lists_the_keys(self):
        spec = param_spec.SPEC["CAD.APPEARANCE.SET"]
        self.assertTrue(set(style.VIEW_STYLE_KEYS) <= set(spec))


class AppearanceFormTests(unittest.TestCase):
    """AP01, AP03-AP10: what the Appearance form starts at and sends."""

    def test_start_values(self):
        view = _View()
        start = commands_display.view_style_start(view)
        self.assertEqual(start, {"shininess": 0.9, "display_mode": "Flat Lines", "lighting": "Two side",
                                 "draw_style": "Solid", "point_size": 2.0, "point_color": "#1a1a1a"})

    def test_only_changes_are_sent(self):
        start = {"shininess": 0.9, "display_mode": "Flat Lines", "point_size": 2, "point_color": "#1a1a1a"}
        same = {"shininess": 0.9, "display_mode": "flat lines", "point_size": 2.0, "point_color": "#1a1a1a"}
        self.assertEqual(commands_display.view_style_changes(start, same), {})
        moved = dict(same, shininess=0.2, display_mode="Shaded", point_color="#ff0000")
        self.assertEqual(commands_display.view_style_changes(start, moved),
                         {"shininess": 0.2, "display_mode": "Shaded", "point_color": "#ff0000"})

    def test_user_texture_folder(self):  # PF06
        import os

        found = style.user_textures("C:/tex", ["b.PNG", "notes.txt", "a.jpg", "Wood"], (".png", ".jpg"),
                                    taken=("Wood", "a.jpg"))
        self.assertEqual(found, [("b.PNG", os.path.join("C:/tex", "b.PNG"))])
        self.assertEqual(style.user_textures("", ["a.png"], (".png",)), [])


class PreferenceRowTests(unittest.TestCase):
    """PF01-PF08, PF24, PF34: the PB rows of the FoamCAD preferences page."""

    def test_rows_match_the_model(self):
        rows = {key: (group, kind, default) for group, key, _l, kind, default, _t in preferences_page._pb_settings()}
        for key, default in m.PB_PREFERENCES.items():
            if key == "PanelGeometry":  # remembered by the panel itself, not a row
                self.assertNotIn(key, rows)
                continue
            self.assertIn(key, rows)
            self.assertEqual(rows[key][0], "/Scene")
            self.assertEqual(rows[key][2], default, key)
        self.assertEqual(rows["StartRig"][1], m.START_RIGS)
        self.assertEqual(rows["PanelEasing"][1], m.PANEL_EASINGS)
        self.assertEqual(rows["FontScale"][1], float)
        self.assertEqual(preferences_page._PB_RANGES["FontScale"][:2], m.FONT_SCALE_RANGE)
        keys = [row[1] for row in preferences_page.SETTINGS + preferences_page._pb_settings()]
        self.assertEqual(len(keys), len(set(keys)))

    def test_choice_text(self):
        self.assertEqual(preferences_page._CHOICE_TEXT["OutQuart"], "OutQuart")

    def test_set_setting(self):
        check = SimpleNamespace(checked=None, setChecked=lambda v: setattr(check, "checked", v))
        preferences_page.set_setting(check, bool, True)
        self.assertTrue(check.checked)
        combo = SimpleNamespace(index=None, setCurrentIndex=lambda i: setattr(combo, "index", i))
        preferences_page.set_setting(combo, m.START_RIGS, "Three-point")
        self.assertEqual(combo.index, 2)


class _Ctx:
    def __init__(self):
        self.calls = []

    def command(self, op, params):
        self.calls.append((op, params))
        return {"ok": True, "operation": op}

    def gui(self, target, args):
        self.calls.append((target, args))
        return {"target": target}


class McpToolTests(unittest.TestCase):
    """The PB tools: rows in the tool_hooks shape, value checks, one command per call."""

    def test_rows(self):
        names = [row[0] for row in tools.TOOLS]
        self.assertEqual(names, ["scene_populate", "appearance_view_style", "scene_pb_preferences", "scene_pb_gui"])
        for name, description, properties, required in tools.TOOLS:
            self.assertTrue(description and isinstance(properties, dict))
            self.assertTrue(set(required) <= set(properties))
        self.assertEqual(set(dict((r[0], r[2]) for r in tools.TOOLS)["scene_populate"]),
                         set(m.POPULATE_KEYS) - {"view_direction", "view_up"})
        self.assertEqual(set(tools.PREFERENCE_TYPES), set(m.PB_PREFERENCES))

    def test_populate(self):
        ctx = _Ctx()
        tools.validate("scene_populate", {"populate": True})
        tools.run(ctx, "scene_populate", {"populate": True, "rig": "Sun"})
        self.assertEqual(ctx.calls, [(m.OP_ENSURE, {"populate": True, "rig": "Sun"})])
        with self.assertRaises(CadApiError):
            tools.validate("scene_populate", {})

    def test_appearance(self):
        ctx = _Ctx()
        args = {"objects": ["Box"], "shininess": 0.4, "shape_preset": 2, "point_preset": 1}
        tools.validate("appearance_view_style", args)
        tools.run(ctx, "appearance_view_style", args)
        self.assertEqual(ctx.calls, [("CAD.APPEARANCE.SET", {"objects": ["Box"], "shininess": 0.4,
                                                             "color": "#e59a40", "point_color": "#191919"})])
        for bad in ({"objects": ["Box"]}, {"objects": []}, {"objects": ["Box"], "shininess": 2},
                    {"objects": ["Box"], "point_size": 20}, {"objects": ["Box"], "shape_preset": 7},
                    {"objects": ["Box"], "color": "#000000", "shape_preset": 1},
                    {"objects": ["Box"], "display_mode": "Hidden"}):
            with self.assertRaises(CadApiError, msg=bad):
                tools.validate("appearance_view_style", bad)

    def test_preferences(self):
        tools.validate("scene_pb_preferences", {"action": "get"})
        tools.validate("scene_pb_preferences", {"action": "set", "values": {"FontScale": 1.2, "StartRig": "Sun",
                                                                            "PanelAnimMs": 300}})
        for bad in ({"action": "set"}, {"action": "get", "values": {}}, {"action": "set", "values": {"X": 1}},
                    {"action": "set", "values": {"FontScale": 3.0}}, {"action": "set", "values": {"AutoScene": 1}},
                    {"action": "set", "values": {"PanelAnimMs": 1.5}},
                    {"action": "set", "values": {"PanelVisibility": "Sideways"}}):
            with self.assertRaises(CadApiError, msg=bad):
                tools.validate("scene_pb_preferences", bad)
        ctx = _Ctx()
        tools.run(ctx, "scene_pb_preferences", {"action": "get"})
        self.assertEqual(ctx.calls[0][0], tools.PREFERENCES_TARGET)

    def test_gui(self):
        tools.validate("scene_pb_gui", {"action": "floating_mode", "mode": "Autohide"})
        tools.validate("scene_pb_gui", {"action": "floating_state"})
        for bad in ({"action": "floating_state", "mode": "Fixed"}, {"action": "floating_mode"}):
            with self.assertRaises(CadApiError, msg=bad):
                tools.validate("scene_pb_gui", bad)
        for target in (tools.PREFERENCES_TARGET, tools.GUI_TARGET):
            module, _sep, function = target.partition(":")
            self.assertTrue(module.startswith("agent_") and function and not function.startswith("_"))
            self.assertTrue((MODULE / "Gui" / (module + ".py")).is_file())
            self.assertIn(f"def {function}(", (MODULE / "Gui" / (module + ".py")).read_text(encoding="utf-8"))

    def test_layering(self):
        text = (MODULE / "foamcad" / "agent" / "scene_pb_tools.py").read_text(encoding="utf-8")
        self.assertNotIn("from Gui", text)
        self.assertNotIn("import Gui", text)


if __name__ == "__main__":
    unittest.main()
