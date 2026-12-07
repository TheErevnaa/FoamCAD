# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-920: pure arithmetic of the swept conic blend (foamcad/cad/conic_sweep.py)."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.cad import conic_sweep as cs  # noqa: E402


class PoleOf(unittest.TestCase):
    def test_right_angle_corner(self):
        pole, s, t = cs.pole_of((2, 0, 0), (-1, 0, 0), (0, 3, 0), (0, -1, 0))
        self.assertEqual([round(x, 9) for x in pole], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(s, 2.0)
        self.assertAlmostEqual(t, 3.0)

    def test_skew_lines_give_midpoint_of_closest_approach(self):
        pole, _s, _t = cs.pole_of((1, 0, 0), (-1, 0, 0), (0, 1, 1), (0, -1, 0))
        self.assertAlmostEqual(pole[2], 0.5)

    def test_parallel_lines_refused(self):
        with self.assertRaises(ValueError):
            cs.pole_of((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 0))

    def test_tangent_behind_contact_is_negative(self):
        _pole, s, _t = cs.pole_of((2, 0, 0), (1, 0, 0), (0, 3, 0), (0, -1, 0))
        self.assertLess(s, 0.0)


class CircularWeight(unittest.TestCase):
    def test_right_angle_contacts_give_circle_weight(self):
        w = cs.circular_weight((1, 0, 0), (0, 0, 0), (0, 1, 0))
        self.assertAlmostEqual(w, math.sin(math.pi / 4))

    def test_straight_through_is_weight_one(self):
        self.assertAlmostEqual(cs.circular_weight((1, 0, 0), (0, 0, 0), (-1, 0, 0)), 1.0)

    def test_degenerate_refused(self):
        with self.assertRaises(ValueError):
            cs.circular_weight((0, 0, 0), (0, 0, 0), (0, 1, 0))


if __name__ == "__main__":
    unittest.main()
