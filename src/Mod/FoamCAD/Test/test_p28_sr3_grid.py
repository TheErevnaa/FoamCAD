# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A5 (SR-3): the dynamic grid's geometry and placement, and the live turntable's timing.

Plain CPython: foamcad.scene.grid and Gui/scene_fx/turntable_live's pure parts (no Coin, no Qt)."""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.scene import grid as g  # noqa: E402
from foamcad.scene import model as m  # noqa: E402


class ExtentTests(unittest.TestCase):
    def test_lines_reach_a_multiple_of_the_spacing(self):
        self.assertEqual(g.extent(100, 10), (5, 10.0, False))
        self.assertEqual(g.extent(105, 10), (5, 10.0, False))
        self.assertEqual(g.extent(5, 10)[0], 1)  # never less than one line a side

    def test_too_many_lines_are_limited(self):
        steps, _spacing, limited = g.extent(1e6, 0.01)
        self.assertTrue(limited)
        self.assertEqual(steps, g.MAX_LINES // 2)

    def test_square_lines_leave_the_axes_out(self):
        points, counts = g.square_lines(2, 10.0)
        self.assertEqual(counts, [2] * 8)  # i = -2, -1, 1, 2: one line each way
        self.assertEqual(len(points), 16)
        self.assertNotIn((-20.0, 0.0, 0.0), points)
        self.assertIn((-20.0, 10.0, 0.0), points)
        self.assertTrue(all(abs(c) <= 20.0 for p in points for c in p))

    def test_rose_and_ground(self):
        points, counts = g.rose(50.0)
        self.assertEqual(sum(counts), len(points))
        self.assertAlmostEqual(points[0][1], 50.0)  # the circle starts at north (+Y)
        self.assertEqual(len(g.ground_outline(50.0, "Grid")), 4)
        self.assertEqual(len(g.ground_outline(50.0, "Compass rose")), g.ROSE_SEGMENTS)
        self.assertEqual(m.GRID_STYLES, ("Grid", "Compass rose"))


class PlacementTests(unittest.TestCase):
    BOX = (-10.0, 20.0, -5.0, 30.0, 60.0, 15.0)

    def test_dynamic_grid_sits_on_the_lowest_point(self):
        self.assertEqual(g.position(self.BOX, True, 0.0, False), (0.0, 0.0, -5.0))
        self.assertEqual(g.position(self.BOX, True, -2.5, False), (0.0, 0.0, -7.5))

    def test_centred_under_the_scene(self):
        self.assertEqual(g.position(self.BOX, True, 0.0, True), (10.0, 40.0, -5.0))

    def test_fixed_grid_and_empty_scene_stay_at_the_origin(self):
        self.assertEqual(g.position(self.BOX, False, 3.0, True), (0.0, 0.0, 3.0))
        self.assertEqual(g.position(None, True, 3.0, True), (0.0, 0.0, 3.0))


class TurntableTests(unittest.TestCase):
    def setUp(self):
        from Gui.scene_fx import turntable_live

        self.live = turntable_live

    def test_one_turn_per_period_and_negative_reverses(self):
        self.assertAlmostEqual(self.live.angle_at(7.5, 15.0), math.pi)
        self.assertAlmostEqual(self.live.angle_at(15.0, -15.0), -2 * math.pi)

    def test_period_comes_from_the_scene(self):
        field = next(f for f in m.SCENE_FIELDS if f.key == "turntable_period")
        scene = types.SimpleNamespace(PropertiesList=[field.name, m.TYPE_PROPERTY], TurntablePeriod=-8.0,
                                      **{m.TYPE_PROPERTY: m.TYPE_SCENE})
        doc = types.SimpleNamespace(Objects=[scene])
        self.assertEqual(self.live.period_of(doc), -8.0)
        self.assertEqual(self.live.period_of(types.SimpleNamespace(Objects=[])), field.default)
        self.assertEqual(self.live.period_of(None), field.default)
        self.assertFalse(self.live.running())


if __name__ == "__main__":
    unittest.main()
