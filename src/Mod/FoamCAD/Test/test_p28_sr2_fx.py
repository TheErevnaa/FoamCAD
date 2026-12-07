# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (lane SR-2): shadows, shadow catcher, ambient occlusion, fluid navigation, capture with effects.

Everything that runs without OpenGL: the maths of ``foamcad/scene/fx.py``, the capture plan, the light node
choice, the Display > Scene ribbon block and its commands, and the MCP ``view_style`` effect keys. The pixels
are checked by ``Test/p28_sr2_*_gui_check.py`` in a live view.
"""
from __future__ import annotations

import math
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.agent.view_tools import SCENE_EFFECTS, TOOLS, validate  # noqa: E402
from foamcad.scene import fx  # noqa: E402
from foamcad.scene import model as m  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)
with _STUBS:
    from Gui import commands_scenefx, icon_map, ribbon_spec  # noqa: E402
    from Gui.scene_fx import capture, lights  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _scene(**values):
    props = {m.TYPE_PROPERTY: m.TYPE_SCENE, "Name": m.SCENE_OBJECT, **values}
    return SimpleNamespace(PropertiesList=list(props), **props)


def _light(name, **values):
    props = {m.TYPE_PROPERTY: m.TYPE_LIGHT, "Name": name, "Label": name, "Visibility": True, **values}
    return SimpleNamespace(PropertiesList=list(props), **props)


class ContractTests(unittest.TestCase):
    """fx reads the scene contract's own names and defaults (foamcad/scene/model.py)."""

    def test_defaults_match_the_contract(self):
        fields = m.fields_by_name(m.SCENE_FIELDS)
        settings = fx.Settings()
        self.assertEqual(settings.shadow_darkness, fields["ShadowDarkness"].default)
        self.assertEqual(settings.shadow_softness, fields["ShadowSoftness"].default)
        self.assertEqual(settings.shadow_quality, fields["ShadowQuality"].default)
        self.assertEqual(settings.ao_intensity, fields["AOIntensity"].default)
        self.assertEqual(settings.ao_quality, fields["AOQuality"].default)
        self.assertEqual(settings.navigation_mode, fields["WhileNavigating"].default)
        self.assertEqual(settings.resume_delay_ms, fields["NavigationResumeDelay"].default)
        self.assertEqual(fx.MAP_SIZE, {"Low": 1024, "Medium": 2048, "High": 4096})
        self.assertEqual(fx.NAVIGATION_MODES, m.NAVIGATION_MODES)
        self.assertEqual(fx.AO_AUTO_FRACTION, 0.06)

    def test_toggle_keys_are_scene_set_keys(self):
        keys = m.fields_by_key(m.SCENE_FIELDS)
        for key, prop in fx.TOGGLES.items():
            self.assertEqual(keys[key].name, prop)
        self.assertEqual(tuple(fx.TOGGLES), SCENE_EFFECTS)
        self.assertEqual(fx.SCENE_SET, m.OP_SET)

    def test_reads_scene_and_lights_by_their_type(self):
        sun = _light("FoamCADLight", Kind="Directional", CastShadows=True, Direction=(0, 0, -2))
        other = SimpleNamespace(Name="FoamCADLightish", PropertiesList=[])  # a name is not a type
        doc = SimpleNamespace(Objects=[_scene(Shadows=True), sun, other])
        self.assertIs(fx.scene_object(doc).Shadows, True)
        self.assertEqual([o.Name for o in fx.light_objects(doc)], ["FoamCADLight"])
        self.assertIsNone(fx.scene_object(SimpleNamespace(Objects=[])))
        self.assertTrue(fx.is_scene_object(sun))
        self.assertFalse(fx.is_scene_object(other))

    def test_settings_are_clamped(self):
        s = fx.read_settings(_scene(ShadowDarkness=3.0, ShadowQuality="Ultra", AORadius=-1,
                                    WhileNavigating="Nope", NavigationResumeDelay=99999, AmbientOcclusion=True))
        self.assertEqual((s.shadow_darkness, s.shadow_quality, s.ao_radius), (1.0, "High", 0.0))
        self.assertEqual((s.navigation_mode, s.resume_delay_ms), ("Pause all effects", 5000))
        self.assertTrue(s.ao and s.any)
        self.assertFalse(fx.read_settings(None).any)

    def test_light_on_is_visibility_and_a_spot_aims_at_its_target(self):
        spot = fx.read_light(_light("S", Kind="Spot", Location=(0, 0, 10), Target=(10, 0, 0), CastShadows=True))
        self.assertAlmostEqual(spot.direction[0], math.sqrt(0.5))
        self.assertAlmostEqual(spot.direction[2], -math.sqrt(0.5))
        self.assertTrue(spot.casting)
        off = fx.read_light(_light("O", Kind="Directional", CastShadows=True, Visibility=False))
        self.assertFalse(off.casting)
        point = fx.read_light(_light("P", Kind="Point", CastShadows=True))
        self.assertFalse(point.can_cast)  # point lights cannot cast (no cube maps)


class ShadowMathTests(unittest.TestCase):
    def test_map_size_is_capped_by_the_gpu(self):
        self.assertEqual(fx.shadow_map_size("High", 16384), 4096)
        self.assertEqual(fx.shadow_map_size("High", 2048), 2048)
        self.assertEqual(fx.shadow_map_size("Medium", 3000), 2048)
        self.assertEqual(fx.shadow_map_size("Low", None), 1024)

    def test_precision_rounds_up_to_the_wanted_size(self):
        for quality, cap in (("High", 16384), ("Medium", 8192), ("Low", 4096), ("High", 2048)):
            wanted = fx.shadow_map_size(quality, cap)
            size = fx.shadow_precision(quality, cap) * cap
            self.assertEqual(2 ** math.ceil(math.log2(size)), wanted, (quality, cap))

    def test_fit_box(self):
        self.assertEqual(fx.fit_box(None), ((0.0, 0.0, 0.0), (-1.0, -1.0, -1.0)))
        center, size = fx.fit_box((0, 0, 0, 10, 20, 0))
        self.assertEqual(center, (5.0, 10.0, 0.0))
        self.assertGreater(size[2], 0.0)  # a flat model still gets a depth


class AmbientOcclusionTests(unittest.TestCase):
    def test_radius_zero_is_six_percent_of_the_scene(self):
        box = (0, 0, 0, 300, 400, 0)  # diagonal 500
        self.assertAlmostEqual(fx.ao_radius(0.0, box), 30.0)
        self.assertEqual(fx.ao_radius(12.5, box), 12.5)
        self.assertEqual(fx.ao_radius(0.0, None), 0.0)

    def test_texture_sizes(self):
        depth, occlusion = fx.ao_texture_sizes(1920, 1080, "Low")
        self.assertEqual(depth, (1920, 1080))
        self.assertEqual(occlusion, (960, 540))
        depth, _ = fx.ao_texture_sizes(16000, 4000, "High", max_texture=8000)
        self.assertEqual(depth, (8000, 2000))


class CatcherTests(unittest.TestCase):
    def test_low_light_is_held_at_the_upstream_slope(self):
        # Upstream (MIN_SLOPE 0.25): the unit direction's z is clamped to -0.25, x and y kept (CA02).
        for direction in ((1, 0, 0), (1, 1, -0.01), (0, 1, 0.5)):
            unit = fx.normalized(direction)
            up_sx, up_sy = unit[0] / 0.25, unit[1] / 0.25
            sx, sy = fx.catcher_slopes(direction)
            self.assertAlmostEqual(sx, up_sx)
            self.assertAlmostEqual(sy, up_sy)
        self.assertAlmostEqual(fx.elevation_deg(fx.clamp_elevation((1, 0, 0))), math.degrees(math.atan(0.25)))
        self.assertAlmostEqual(fx.CATCHER_MIN_ELEVATION_DEG, math.degrees(math.asin(0.25)))
        just_above = (math.cos(math.radians(14.6)), 0.0, -math.sin(math.radians(14.6)))
        self.assertEqual(fx.clamp_elevation(just_above), fx.normalized(just_above))  # not touched
        high = fx.clamp_elevation((0, 0, -1))
        self.assertAlmostEqual(fx.elevation_deg(high), 90.0)
        azimuth = fx.clamp_elevation((3, 4, 0))
        self.assertAlmostEqual(azimuth[1] / azimuth[0], 4 / 3)  # the compass direction is kept

    def test_matrix_puts_a_point_on_its_shadow(self):
        direction = (1.0, 0.0, -1.0)  # 45 degrees: a point h above the ground falls h further along x
        matrix = fx.catcher_matrix(direction, z0=2.0, flatten=0.0)
        x, y, z = 1.0, 3.0, 7.0
        row = (x, y, z, 1.0)
        out = [sum(row[i] * matrix[i * 4 + j] for i in range(4)) for j in range(4)]
        self.assertAlmostEqual(out[0], x + (z - 2.0))
        self.assertAlmostEqual(out[1], y)
        self.assertAlmostEqual(out[2], 2.0)

    def test_footprint_holds_the_shadow(self):
        cx, cy, side, z0 = fx.catcher_footprint((0, 0, 0, 10, 10, 10), (1.0, 0.0, -1.0))
        self.assertEqual(z0, 0)
        self.assertGreaterEqual(side, 20.0)  # model 10 wide plus a 10 long shadow
        self.assertAlmostEqual(cx, 10.0)

    def test_direction_from_the_first_casting_light(self):
        lights_list = [fx.Light("P", "P", kind=fx.POINT, casts=True),
                       fx.Light("S", "S", kind=fx.DIRECTIONAL, casts=True, direction=(0, 1, -1))]
        self.assertEqual(fx.catcher_direction(lights_list), (0, 1, -1))
        self.assertEqual(fx.catcher_direction([]), fx.DEFAULT_CATCHER_DIRECTION)


class BudgetAndNavigationTests(unittest.TestCase):
    def test_casters_are_kept_first(self):
        lights_list = [fx.Light(f"L{i}", f"L{i}", kind=fx.POINT) for i in range(6)]
        lights_list.append(fx.Light("Sun", "Sun", kind=fx.DIRECTIONAL, casts=True))
        kept, dropped = fx.light_budget(lights_list, used_by_view=3)
        self.assertIn("Sun", [k.name for k in kept])
        self.assertEqual(len([k for k in kept if k.on]), 5)
        self.assertEqual([d.name for d in dropped], ["L4", "L5"])

    def test_what_pauses(self):
        self.assertEqual(fx.paused_effects("Pause all", True), {"shadows": True, "ao": True})
        self.assertEqual(fx.paused_effects("Pause AO", True), {"shadows": False, "ao": True})
        self.assertEqual(fx.paused_effects("Keep", True), {"shadows": False, "ao": False})
        self.assertEqual(fx.paused_effects("Pause all", False), {"shadows": False, "ao": False})


class ToggleTests(unittest.TestCase):
    def test_params_name_only_the_change(self):
        settings = fx.Settings(shadows=True)
        self.assertEqual(fx.toggle_params({"shadows": True, "ambient_occlusion": True}, settings),
                         {"ambient_occlusion": True})
        self.assertEqual(fx.toggle_params({"shadows": True}, settings), {})
        with self.assertRaises(ValueError):
            fx.toggle_params({"bloom": True}, settings)
        # CAD.SCENE.SET accepts them as they are
        self.assertEqual(m.validate(m.SCENE_FIELDS, {"shadow_catcher": True}), {"ShadowCatcher": True})

    def test_command_flips_through_one_scene_set(self):
        calls = []
        doc = SimpleNamespace(Objects=[_scene(Shadows=False, ShadowCatcher=True)])
        original = commands_scenefx._invoke
        commands_scenefx._invoke = lambda command_id, then=None, **params: calls.append((command_id, params))
        try:
            self.assertEqual(commands_scenefx.toggle(doc, "shadows"), {"shadows": True})
            self.assertEqual(commands_scenefx.toggle(doc, "shadow_catcher"), {"shadow_catcher": False})
        finally:
            commands_scenefx._invoke = original
        self.assertEqual(calls, [("CAD.SCENE.SET", {"shadows": True}), ("CAD.SCENE.SET", {"shadow_catcher": False})])

    def test_commands_name_the_operation(self):
        for name, command in commands_scenefx.COMMANDS.items():
            self.assertEqual(command.operation_id, "CAD.SCENE.SET", name)
            self.assertIn(command.key, fx.TOGGLES)


class RibbonTests(unittest.TestCase):
    def _group(self):
        tab = next(t for t in ribbon_spec.RIBBON_SPEC if t.label == "Display")
        return next(g for g in tab.groups if g.label == "Scene")

    def test_scene_block_is_contiguous_and_names_the_facade(self):
        buttons = self._group().buttons
        actions = [b.action for b in buttons]
        ours = ["FoamCAD_SceneShadows", "FoamCAD_SceneShadowCatcher", "FoamCAD_SceneAmbientOcclusion"]
        start = actions.index(ours[0])
        self.assertEqual(actions[start:start + 3], ours)
        for button in buttons[start:start + 3]:
            self.assertEqual(button.facade, "CAD.SCENE.SET")
            self.assertEqual(button.label, commands_scenefx.COMMANDS[button.action].menu_text)

    def test_icons_are_the_scene_icons(self):
        # PLAN-028 PI (owner 2026-11-27): the effect toggles use ShowRoom 1.3.0's own icons, no longer stock ones
        root = MODULE.parents[2]
        for button in self._group().buttons[:3]:
            rel = icon_map.ICON_MAP[button.icon]
            self.assertTrue(rel.startswith("src/Mod/FoamCAD/Resources/showroom-icons/"), rel)
            self.assertTrue((root / rel).is_file(), rel)


class CaptureTests(unittest.TestCase):
    def test_crop_keeps_the_asked_aspect(self):
        self.assertEqual(capture.crop_box(1600, 900, 800, 800), (350, 0, 900, 900))
        self.assertEqual(capture.crop_box(800, 1000, 1600, 900), (0, 275, 800, 450))
        self.assertEqual(capture.crop_box(1600, 900, 1920, 1080), (0, 0, 1600, 900))

    def test_frame_holds_the_capture(self):
        self.assertEqual(capture.frame_scale(16 / 9, 4 / 3), 1.0)     # narrower capture: crop the sides
        self.assertAlmostEqual(capture.frame_scale(4 / 3, 16 / 9), (16 / 9) / (4 / 3))  # wider: see more, crop rows
        self.assertAlmostEqual(capture.frame_scale(0.5, 1.0), 1.0)    # a tall view already holds a square
        self.assertAlmostEqual(capture.frame_scale(1.0, 0.5), 2.0)
        for view_aspect, capture_aspect in ((1.6, 2.4), (0.7, 1.3), (2.0, 0.8)):
            s = capture.frame_scale(view_aspect, capture_aspect)
            vw, vh = (s * v for v in capture.extent(view_aspect))
            cw, ch = capture.extent(capture_aspect)
            self.assertGreaterEqual(vw + 1e-9, cw)
            self.assertGreaterEqual(vh + 1e-9, ch)
            self.assertTrue(abs(vw - cw) < 1e-9 or abs(vh - ch) < 1e-9)  # tight on one side
        self.assertAlmostEqual(capture.scaled_zoom("height", 10.0, 1.5), 15.0)
        angle = capture.scaled_zoom("heightAngle", math.radians(45), 2.0)
        self.assertAlmostEqual(math.tan(angle / 2), 2 * math.tan(math.radians(22.5)))

    def test_plan(self):
        self.assertEqual(capture.plan([], "Transparent")["method"], "offscreen")
        self.assertIsNone(capture.plan([], "Current")["note"])
        frame = capture.plan(["shadows"], "Current")
        self.assertEqual((frame["method"], frame["effects"]), ("frame", ["shadows"]))
        fallback = capture.plan(["ambient_occlusion"], "White")
        self.assertEqual(fallback["method"], "offscreen")
        self.assertIn("background current", fallback["note"])


class LightNodeTests(unittest.TestCase):
    def test_node_types(self):
        sun = fx.Light("S", "S", kind=fx.DIRECTIONAL, casts=True)
        spot = fx.Light("T", "T", kind=fx.SPOT, casts=True)
        point = fx.Light("P", "P", kind=fx.POINT, casts=True)
        self.assertEqual(lights.node_type(sun, True), "SoShadowDirectionalLight")
        self.assertEqual(lights.node_type(spot, True), "SoShadowSpotLight")
        self.assertEqual(lights.node_type(sun, False), "SoDirectionalLight")
        self.assertEqual(lights.node_type(point, True), "SoPointLight")


class McpTests(unittest.TestCase):
    def test_schema_and_validation(self):
        row = next(r for r in TOOLS if r[0] == "view_style")
        for key in SCENE_EFFECTS:
            self.assertEqual(row[2][key]["type"], "boolean")
        validate("view_style", {"shadows": True})
        validate("view_style", {"ambient_occlusion": False, "style": "shaded"})
        with self.assertRaises(CadApiError):
            validate("view_style", {"shadow_catcher": "yes"})
        with self.assertRaises(CadApiError):
            validate("view_style", {})

    def _service(self, ok=True):
        facade = SimpleNamespace(document=SimpleNamespace(Name="Doc"), head="r0")
        service = SessionService(facade, session_id="sr2", owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: callback())
        views, commands = [], []
        service.view_controller = lambda tool, args: views.append((tool, args)) or {"state": {"effects": ["shadows"]}}

        def execute(request):
            commands.append((request.operation_id, dict(request.params)))
            return SimpleNamespace(ok=ok, message="refused", status="FAILED", after_revision="r1",
                                   warnings=["no light casts shadows, so a Sun (FoamCADLight) was added"])

        service.execute_command = execute
        return service, views, commands

    def test_effects_are_one_scene_set(self):
        service, views, commands = self._service()
        value = service.view("view_style", {"shadows": True, "ambient_occlusion": True, "style": "shaded"})
        self.assertEqual(commands, [("CAD.SCENE.SET", {"shadows": True, "ambient_occlusion": True})])
        self.assertEqual(views, [("view_style", {"style": "shaded"})])
        self.assertEqual((value["operation"], value["revision"]), ("CAD.SCENE.SET", "r1"))
        self.assertIn("Sun", value["warnings"][0])

    def test_effects_alone_touch_no_style(self):
        service, views, commands = self._service()
        service.view("view_style", {"shadow_catcher": False})
        self.assertEqual(views, [("view_style", {})])
        self.assertEqual(len(commands), 1)

    def test_a_refused_set_is_an_error(self):
        service, views, _commands = self._service(ok=False)
        with self.assertRaises(CadApiError):
            service.view("view_style", {"shadows": True})
        self.assertEqual(views, [])


class NamingTests(unittest.TestCase):
    FILES = ["foamcad/scene/fx.py", "Gui/commands_scenefx.py", *sorted(
        str(p.relative_to(MODULE)).replace("\\", "/") for p in (MODULE / "Gui" / "scene_fx").glob("*.py"))]

    def test_no_upstream_identifiers(self):
        for rel in self.FILES:
            for number, line in enumerate((MODULE / rel).read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"FreeCAD|DisplayTools|ShowRoom", line) and not re.search(
                        r"Copyright|LGPL|SPDX|modified for FoamCAD|[Pp]orted", line):
                    self.fail(f"{rel}:{number}: {line.strip()}")

    def test_ported_files_keep_the_upstream_copyright(self):
        for rel in ("Gui/scene_fx/shadows.py", "Gui/scene_fx/shadow_catcher.py", "Gui/scene_fx/ambient_occlusion.py",
                    "Gui/scene_fx/navigation.py", "foamcad/scene/fx.py"):
            head = "".join((MODULE / rel).read_text(encoding="utf-8").splitlines(True)[:6])
            self.assertIn("Copyright (c) 2025-2026 OficineRobotica", head, rel)
            self.assertIn("modified for FoamCAD", head, rel)

    def test_listed_in_cmake(self):
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for rel in [*self.FILES, "Test/test_p28_sr2_fx.py"]:
            self.assertIn(f"    {rel}\n", cmake, rel)


if __name__ == "__main__":
    unittest.main()
