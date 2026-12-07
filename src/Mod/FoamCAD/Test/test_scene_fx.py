# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 SR-1: the pure parts of Gui/scene_fx (gizmo geometry, picking, drags, the cached box, the light
nodes, the panel field tables) and the Display > Scene ribbon group. Plain CPython, no Coin or Qt."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.scene import model as m  # noqa: E402
from Gui.scene_fx import light_card, panels  # noqa: E402
from Gui.scene_fx import light_display as lights  # noqa: E402
from Gui.scene_fx import scene_box as bounds  # noqa: E402
from Gui.scene_fx import gizmo_math as g  # noqa: E402


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class GizmoGeometry(unittest.TestCase):
    def test_extent_of_box_and_none(self):
        self.assertEqual(g.extent_of(None), ((0.0, 0.0, 0.0), 0.0, 50.0))
        centre, zmin, radius = g.extent_of((0, 0, -5, 30, 40, 10))
        self.assertEqual(centre, (15.0, 20.0, -5))
        self.assertEqual(zmin, -5)
        self.assertAlmostEqual(radius, 25.0)

    def test_spot_cone_grip_on_ring(self):
        grips, ring, radius = g.spot_grips((0, 0, 100), (0, 0, 0), 45.0)
        self.assertAlmostEqual(radius, 100.0)
        self.assertAlmostEqual(g.length(g.sub(grips["cone"], (0, 0, 0))), 100.0)
        self.assertEqual(len(ring), 72)
        self.assertTrue(all(abs(p[2]) < 1e-9 for p in ring))

    def test_point_foot_on_floor(self):
        grips = g.point_grips((5, 6, 80), ((0, 0, 0), -3.0, 10.0))
        self.assertEqual(grips["foot"], (5, 6, -3.0))

    def test_sun_badge_on_source_side(self):
        extent = ((0, 0, 0), 0.0, 10.0)
        grips, arc = g.sun_grips(extent, 90.0, 30.0)
        self.assertGreater(grips["badge"][0], 0)        # azimuth 90: from +X
        self.assertGreater(grips["badge"][2], 0)        # above the horizon
        self.assertEqual(len(arc), 41)
        self.assertTrue(close(arc[-1], grips["elevation"]))

    def test_ray_helpers(self):
        self.assertTrue(close(g.hit_plane(((0, 0, 10), (0, 0, -1)), (0, 0, 0), (0, 0, 1)), (0, 0, 0)))
        self.assertIsNone(g.hit_plane(((0, 0, 10), (1, 0, 0)), (0, 0, 0), (0, 0, 1)))
        t = g.closest_on_line(((5, -10, 0), (0, 1, 0)), (0, 0, 0), (1, 0, 0))
        self.assertAlmostEqual(t, 5.0)
        self.assertAlmostEqual(g.seg_dist((0, 5), (-10, 0), (10, 0)), 5.0)


class Picking(unittest.TestCase):
    SCREEN = {"badge": (100, 100), "target": (200, 100), "cone": (200, 140),
              "axis-x": (170, 100), "axis-y": (100, 30), "axis-z": (100, 170), "plane": (133, 67)}

    def test_unselected_picks_only_its_badge(self):
        # PLAN-028 PA (GZ30, upstream): a press on any light's badge selects it; its grips need a selection
        self.assertEqual(g.pick("Spot", False, self.SCREEN, (100, 100)), "badge")
        self.assertIsNone(g.pick("Spot", False, self.SCREEN, (201, 101)))

    def test_grip_beats_badge(self):
        self.assertEqual(g.pick("Spot", True, self.SCREEN, (201, 101)), "target")
        self.assertEqual(g.pick("Spot", True, self.SCREEN, (100, 102)), "badge")
        self.assertEqual(g.pick("Spot", True, self.SCREEN, (150, 101)), "axis-x")
        self.assertIsNone(g.pick("Spot", True, self.SCREEN, (400, 400)))

    def test_sun_badge_selects_but_does_not_drag(self):
        screen = {"badge": (100, 100), "azimuth": (150, 150), "elevation": (150, 50)}
        self.assertEqual(g.pick("Directional", True, screen, (100, 100)), "badge")
        self.assertFalse(g.drags("Directional", "badge"))
        self.assertEqual(g.pick("Directional", True, screen, (150, 151)), "azimuth")

    def test_size_factor_scales_reach(self):
        self.assertIsNone(g.pick("Point", True, {"badge": (0, 0)}, (25, 0), k=1.0))
        self.assertEqual(g.pick("Point", True, {"badge": (0, 0)}, (25, 0), k=1.25), "badge")


class Drags(unittest.TestCase):
    START = {"Location": (0.0, 0.0, 100.0), "Target": (0.0, 0.0, 0.0), "CutOffAngle": 30.0,
             "Azimuth": 0.0, "Elevation": 45.0}

    def test_plane_move_keeps_offset(self):
        ray = ((10.0, 0.0, 200.0), (0.0, 0.0, -1.0))
        start = g.begin_drag("plane", self.START, ray, (0, 0, -1))
        moved = g.drag_values("plane", start, ((30.0, 5.0, 200.0), (0.0, 0.0, -1.0)), (0, 0, -1), None)
        self.assertTrue(close(moved["Location"], (20.0, 5.0, 100.0)))

    def test_axis_move(self):
        ray = ((0.0, -50.0, 100.0), (0.0, 1.0, 0.0))
        start = g.begin_drag("axis-x", self.START, ray, (0, 1, 0))
        moved = g.drag_values("axis-x", start, ((12.0, -50.0, 100.0), (0.0, 1.0, 0.0)), (0, 1, 0), None)
        self.assertTrue(close(moved["Location"], (12.0, 0.0, 100.0)))

    def test_cone_angle_clamped(self):
        ray = ((100.0, 0.0, 0.0001), (0.0, 0.0, -1.0))
        cone = g.drag_values("cone", self.START, ray, (0, 0, -1), None)
        self.assertAlmostEqual(cone["CutOffAngle"], 45.0, places=3)
        far = g.drag_values("cone", self.START, ((1e6, 0.0, 1.0), (0.0, 0.0, -1.0)), (0, 0, -1), None)
        self.assertLessEqual(far["CutOffAngle"], g.CONE_MAX)

    def test_sun_azimuth_and_elevation(self):
        extent = ((0.0, 0.0, 0.0), 0.0, 10.0)
        az = g.drag_values("azimuth", self.START, ((10.0, 0.0, 50.0), (0.0, 0.0, -1.0)), (0, 0, -1), extent)
        self.assertAlmostEqual(az["Azimuth"], 90.0)
        el = g.drag_values("elevation", self.START, ((-50.0, 10.0, 10.0), (1.0, 0.0, 0.0)), (1, 0, 0), extent)
        self.assertAlmostEqual(el["Elevation"], 45.0)

    def test_drag_params_are_one_light_set(self):
        params = g.drag_params("FoamCADLight", {"Location": (1.0, 2.0, 3.0), "CutOffAngle": 20.0, "offset": 1})
        self.assertEqual(params, {"light": "FoamCADLight", "location": [1.0, 2.0, 3.0], "cut_off_angle": 20.0})
        self.assertTrue(set(g.DRAG_KEYS.values()) <= {f.key for f in m.LIGHT_FIELDS})

    def test_chip_text(self):
        self.assertEqual(g.chip_text("cone", {"CutOffAngle": 29.6}), "Cone 30°")
        self.assertEqual(g.chip_text("badge", {"Location": (1, 2, 3)}), "X 1.0   Y 2.0   Z 3.0")


class _BoundBox:
    def __init__(self, *v):
        self.XMin, self.YMin, self.ZMin, self.XMax, self.YMax, self.ZMax = v


class _Shape:
    def __init__(self, *v):
        self.BoundBox = _BoundBox(*v)


class _Broken:
    @property
    def BoundBox(self):  # noqa: N802
        raise RuntimeError("null shape")


class CachedBox(unittest.TestCase):
    def test_union(self):
        self.assertIsNone(bounds.union([]))
        self.assertEqual(bounds.union([(0, 0, 0, 1, 1, 1), None, (-1, 2, 0, 0, 3, 5)]), (-1, 0, 0, 1, 3, 5))

    def test_measure_skips_broken_and_void(self):
        snapshot = [_Shape(0, 0, 0, 10, 10, 10), _Broken(), _Shape(1e100, 0, 0, -1e100, 0, 0), _Shape(-5, 0, 0, 0, 1, 1)]
        self.assertEqual(bounds.measure(snapshot), (-5, 0, 0, 10, 10, 10))
        self.assertIsNone(bounds.measure([]))

    def test_cache_lookups(self):
        class Doc:
            Name = "BoxDoc"

        bounds._BOXES["BoxDoc"] = (0, 0, 0, 1, 1, 1)
        try:
            self.assertTrue(bounds.measured(Doc))
            self.assertEqual(bounds.box(Doc), (0, 0, 0, 1, 1, 1))
        finally:
            bounds.forget("BoxDoc")
        self.assertFalse(bounds.measured(Doc))


class LightNodes(unittest.TestCase):
    """A drag shows values on the light as rig would build the stored light (lights.py writes the nodes)."""

    def test_live_values_become_the_drawn_light(self):
        light = lights.as_light("Spot", m.KIND_SPOT, {"Location": (1, 2, 3), "Direction": (0, 0, -2),
                                                      "CutOffAngle": 30, "DropOffRate": 0.5, "Intensity": 0.8,
                                                      "on": False}, "Key")
        self.assertEqual((light.name, light.label, light.kind), ("Spot", "Key", m.KIND_SPOT))
        self.assertEqual(light.location, (1.0, 2.0, 3.0))
        self.assertTrue(close(light.direction, (0, 0, -1)))
        self.assertEqual(light.cutoff_deg, 30.0)
        self.assertFalse(light.on)
        self.assertEqual(light.intensity, 0.8)

    def test_spot_aims_at_its_target(self):
        light = lights.as_light("Spot", m.KIND_SPOT, {"Location": (0, 0, 10), "Target": (10, 0, 10)})
        self.assertTrue(close(light.direction, (1, 0, 0)))
        self.assertTrue(light.on)


class PanelFields(unittest.TestCase):
    def test_labels(self):
        by = m.fields_by_name(m.SCENE_FIELDS)
        self.assertEqual(panels.label_of(by["AOIntensity"]), "AO intensity")
        self.assertEqual(panels.label_of(by["ShadowDarkness"]), "Shadow darkness")
        self.assertEqual(panels.label_of(m.fields_by_name(m.LIGHT_FIELDS)["CutOffAngle"]), "Cut off angle")

    def test_scene_panel_has_every_setting(self):
        names = [row[0] for row in panels.scene_fields({})]
        self.assertEqual(names[:-1], [f.key for f in m.SCENE_FIELDS])
        self.assertEqual(names[-1], "reset")

    def test_light_panel_shows_only_its_kind(self):
        names = {row[0] for row in panels.light_fields(m.KIND_POINT, {}, "Point", True)}
        self.assertIn("location_x", names)
        self.assertNotIn("cut_off_angle", names)
        self.assertNotIn("kind", names)
        spot = {row[0] for row in panels.light_fields(m.KIND_SPOT, {}, "Spot", True)}
        self.assertTrue({"cut_off_angle", "target_z", "from_view", "on", "label"} <= spot)

    def test_changed_params_only_what_changed(self):
        fields = [f for f in m.LIGHT_FIELDS if f.name in m.KIND_FIELDS[m.KIND_SPOT] and f.name != "Kind"]
        current = {"color": (1.0, 1.0, 1.0), "intensity": 0.6, "location": (0.0, 0.0, 100.0),
                   "cut_off_angle": 45.0}
        values = {"color": "#ffffff", "intensity": 0.6, "location_x": 0.0, "location_y": 10.0,
                  "location_z": 100.0, "cut_off_angle": 45.0}
        self.assertEqual(panels.changed_params(fields, values, current), {"location": [0.0, 10.0, 100.0]})
        self.assertEqual(panels.color_text((1.0, 0.5, 0.0)), "#ff8000")

    def test_changed_params_ignores_fields_left_as_shown(self):
        # fix-Q (p28_pa_lights LT36): the panel shows 46.9258 for 46.92582403...; untouched, that rounding must not
        # count as a move, or the spot's location would win over the Aim fields' direction
        fields = [f for f in m.LIGHT_FIELDS if f.name in m.KIND_FIELDS[m.KIND_SPOT] and f.name != "Kind"]
        current = {"location": (46.92582403567252, -11.92582403567252, 53.08131845707604), "intensity": 0.6}
        shown = {"location_x": 46.9258, "location_y": -11.9258, "location_z": 53.0813, "intensity": 0.6}
        self.assertEqual(panels.changed_params(fields, dict(shown), current, shown=shown), {})
        moved = {**shown, "location_y": -5.0}
        self.assertEqual(panels.changed_params(fields, moved, current, shown=shown),
                         {"location": [46.9258, -5.0, 53.0813]})
        self.assertIn("location", panels.changed_params(fields, dict(shown), current))  # without `shown`: as before


class Card(unittest.TestCase):
    def test_height_range(self):
        self.assertEqual(light_card.height_range(((0, 0, 0), -2.0, 10.0)), (-2.0, 38.0))


class Ribbon(unittest.TestCase):
    def test_display_tab_has_scene_group(self):
        from Gui import ribbon_spec

        display = [t for t in ribbon_spec.RIBBON_SPEC if t.label == "Display"][-1]
        groups = [grp.label for grp in display.groups]
        self.assertEqual(groups.count("Scene"), 1, "one Scene group carries every Scene button")
        self.assertEqual(groups.index("Scene"), groups.index("Style") + 1)
        scene = display.groups[groups.index("Scene")]
        actions = [b.action for b in scene.buttons]
        self.assertEqual(actions, ["FoamCAD_SceneShadows", "FoamCAD_SceneShadowCatcher", "FoamCAD_SceneAmbientOcclusion",
                                   "FoamCAD_SceneSettings", "FoamCAD_SceneLights", "FoamCAD_DynamicGrid",
                                   "FoamCAD_TurntableLive"])
        turntable = scene.buttons[actions.index("FoamCAD_TurntableLive")]  # PLAN-028 PC: the one Turntable entry
        self.assertEqual([b.action for b in turntable.menu], ["FoamCAD_Turntable"])
        everywhere = [e.action for g in display.groups for b in g.buttons for e in (b, *b.menu)]
        self.assertEqual(everywhere.count("FoamCAD_Turntable") + everywhere.count("FoamCAD_TurntableLive"), 2)
        menu = [b.action for b in scene.buttons[actions.index("FoamCAD_SceneLights")].menu]
        self.assertEqual(menu, ["FoamCAD_AddSunLight", "FoamCAD_AddSpotLight", "FoamCAD_AddPointLight",
                                "FoamCAD_RigThreePoint", "FoamCAD_RigStudio", "FoamCAD_RigSun"])

    def test_icons_are_stock(self):
        from Gui import icon_map

        for key in ("scenesettings", "scenelight", "scenerig", "scenestudio", "scenesun", "scenespot", "scenepoint",
                    "scenesunrig"):
            self.assertIn(key, icon_map.ICON_MAP)
        self.assertEqual(icon_map.missing_source_icons().keys() & {"scenesettings", "scenelight", "scenerig", "scenesun"},
                         set())


if __name__ == "__main__":
    unittest.main()
