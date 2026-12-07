# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A1/A2/A4: the scene contract (foamcad/scene/model.py) -- fields, validation, light maths, budget."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.scene import model as m  # noqa: E402


class FieldTableTests(unittest.TestCase):
    def test_a1_fields_and_defaults(self):
        names = {f.name for f in m.SCENE_FIELDS}
        for name in ("Shadows", "ShadowDarkness", "ShadowSoftness", "ShadowQuality", "ShadowCatcher",
                     "AmbientOcclusion", "AOIntensity", "AORadius", "AOQuality", "WhileNavigating",
                     "NavigationResumeDelay", "TurntablePeriod"):
            self.assertIn(name, names)
        d = m.defaults(m.SCENE_FIELDS)
        self.assertEqual(d["ShadowDarkness"], 0.5)
        self.assertEqual(d["ShadowQuality"], "High")
        self.assertEqual(d["NavigationResumeDelay"], 250)
        self.assertEqual(d["AORadius"], 0.0)
        # PLAN-028 PB (SC18): the reference's factory defaults are on; a scene made on the way keeps them off
        self.assertTrue(d["Shadows"])
        self.assertTrue(d["AmbientOcclusion"])
        self.assertEqual(m.SWITCHES, ("Shadows", "AmbientOcclusion", "ShadowCatcher"))
        self.assertEqual(m.SHADOW_MAP_SIZES, {"Low": 1024, "Medium": 2048, "High": 4096})

    def test_a2_fields(self):
        names = {f.name for f in m.LIGHT_FIELDS}
        for name in ("Kind", "Color", "Intensity", "Location", "Target", "Direction", "Azimuth", "Elevation",
                     "CutOffAngle", "DropOffRate", "CastShadows", "ShowManipulator"):
            self.assertIn(name, names)
        self.assertEqual(m.defaults(m.LIGHT_FIELDS)["Intensity"], 0.6)
        for kind, used in m.KIND_FIELDS.items():
            self.assertTrue(set(used) <= names, kind)
        self.assertNotIn("CastShadows", m.KIND_FIELDS[m.KIND_POINT])

    def test_every_field_has_a_property_type_and_unique_keys(self):
        for table in (m.SCENE_FIELDS, m.LIGHT_FIELDS, m.GRID_FIELDS):
            self.assertEqual(len({f.key for f in table}), len(table))
            self.assertEqual(len({f.name for f in table}), len(table))
            for f in table:
                self.assertTrue(f.property_type.startswith("App::Property"))

    def test_ops(self):
        self.assertEqual(set(m.OPERATIONS), {
            "CAD.SCENE.ENSURE", "CAD.SCENE.SET", "CAD.SCENE.RESET", "CAD.SCENE.LIGHT.ADD",
            "CAD.SCENE.LIGHT.SET", "CAD.SCENE.LIGHT.DELETE", "CAD.SCENE.RIG", "CAD.SCENE.GRID.SET"})


class ValidationTests(unittest.TestCase):
    def test_valid_scene_params(self):
        out = m.validate(m.SCENE_FIELDS, {"shadows": True, "shadow_darkness": 0.7, "shadow_quality": "medium",
                                          "ao_radius": Quantity(2.0, "cm"), "navigation_resume_delay": 500})
        self.assertEqual(out, {"Shadows": True, "ShadowDarkness": 0.7, "ShadowQuality": "Medium",
                               "AORadius": 20.0, "NavigationResumeDelay": 500})

    def test_refusals_name_the_reason(self):
        cases = [({"shadow_darkness": 1.5}, "above the maximum"), ({"shadows": 1}, "true or false"),
                 ({"shadow_quality": "Ultra"}, "one of Low, Medium, High"), ({"bogus": 1}, "unknown key"),
                 ({"navigation_resume_delay": 2.5}, "whole number"), ({"turntable_period": 0}, "cannot be 0"),
                 ({"ao_radius": -1}, "below the minimum")]
        for params, reason in cases:
            with self.assertRaisesRegex(m.SceneError, reason, msg=params):
                m.validate(m.SCENE_FIELDS, params)

    def test_colour_forms(self):
        self.assertEqual(m.parse_color("#ff0000"), (1.0, 0.0, 0.0))
        self.assertEqual(m.parse_color([0.5, 0.5, 0.5]), (0.5, 0.5, 0.5))
        self.assertEqual(m.parse_color([255, 0, 0]), (1.0, 0.0, 0.0))
        with self.assertRaises(m.SceneError):
            m.parse_color("red")

    def test_angles_take_quantities(self):
        out = m.validate(m.LIGHT_FIELDS, {"elevation": Quantity(math.pi / 4, "rad")})
        self.assertAlmostEqual(out["Elevation"], 45.0)
        with self.assertRaises(m.SceneError):
            m.validate(m.LIGHT_FIELDS, {"cut_off_angle": 0.5})


class LightMathsTests(unittest.TestCase):
    def test_angles_round_trip(self):
        for az in (0, 45, 90, 135, 180, 270, 359):
            for el in (-60, 0, 15, 45, 89):
                d = m.direction_of(az, el)
                got = m.angles_of(d)
                self.assertAlmostEqual(got[1], el, places=6)
                self.assertAlmostEqual((got[0] - az + 180) % 360 - 180, 0.0, places=6)

    def test_compass_convention(self):
        # azimuth 0: the light comes from +Y, so it travels towards -Y (and down for a positive elevation)
        d = m.direction_of(0, 0)
        self.assertAlmostEqual(d[1], -1.0)
        d = m.direction_of(90, 0)
        self.assertAlmostEqual(d[0], -1.0)
        self.assertEqual(m.angles_of((0, 0, -1)), (None, 90.0))
        self.assertIsNone(m.angles_of((0, 0, 0)))

    def test_directional_linking(self):
        out = m.link_light(m.KIND_DIRECTIONAL, {"Azimuth": 10.0, "Elevation": 20.0}, {"Elevation": 60.0})
        self.assertEqual(out["Azimuth"], 10.0)
        self.assertEqual(out["Direction"], m.direction_of(10.0, 60.0))
        out = m.link_light(m.KIND_DIRECTIONAL, {}, {"Direction": (0, -2, 0)})
        self.assertAlmostEqual(out["Azimuth"], 0.0)
        self.assertAlmostEqual(out["Elevation"], 0.0)
        self.assertEqual(out["Direction"], (0.0, -1.0, 0.0))
        with self.assertRaises(m.SceneError):
            m.link_light(m.KIND_DIRECTIONAL, {}, {"Direction": (0, 0, 0)})

    def test_spot_linking(self):
        cur = {"Location": (0.0, 0.0, 100.0), "Target": (0.0, 0.0, 0.0), "Direction": (0.0, 0.0, -1.0)}
        out = m.link_light(m.KIND_SPOT, cur, {"Location": (100.0, 0.0, 0.0)})
        self.assertEqual(out["Direction"], (-1.0, 0.0, 0.0))
        out = m.link_light(m.KIND_SPOT, cur, {"Direction": (1, 0, 0)})
        self.assertEqual(out["Target"], (100.0, 0.0, 100.0))   # same distance, along the new beam
        with self.assertRaisesRegex(m.SceneError, "same point"):
            m.link_light(m.KIND_SPOT, cur, {"Target": (0.0, 0.0, 100.0)})


class BudgetTests(unittest.TestCase):
    def test_casters_first_with_shadows(self):
        lights = [m.LightSlot(f"P{i}", m.KIND_POINT) for i in range(5)]
        lights.append(m.LightSlot("Sun", m.KIND_DIRECTIONAL, cast_shadows=True))
        kept, left = m.light_budget(lights, shadows=True)
        self.assertEqual(len(kept), 5)
        self.assertIn("Sun", kept)
        self.assertEqual(left, ["P4"])
        kept, left = m.light_budget(lights, shadows=False)
        self.assertEqual(left, ["Sun"])
        self.assertIn("P4", m.budget_notice(["P4"]))
        self.assertEqual(m.budget_notice([]), "")

    def test_off_lights_take_no_slot(self):
        lights = [m.LightSlot(f"L{i}", m.KIND_POINT, on=(i % 2 == 0)) for i in range(10)]
        kept, left = m.light_budget(lights)
        self.assertEqual(kept, ["L0", "L2", "L4", "L6", "L8"])
        self.assertEqual(left, [])

    def test_point_light_never_counts_as_caster(self):
        lights = [m.LightSlot(f"P{i}", m.KIND_POINT, cast_shadows=True) for i in range(5)]
        lights.append(m.LightSlot("Spot", m.KIND_SPOT, cast_shadows=True))
        kept, _left = m.light_budget(lights, shadows=True)
        self.assertIn("Spot", kept)


if __name__ == "__main__":
    unittest.main()
