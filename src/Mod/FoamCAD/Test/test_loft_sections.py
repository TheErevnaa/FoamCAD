# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-06: the pure point logic behind loft section normalisation.

Plain CPython. The kernel half (fitting, deviation, the loft) is checked by
`loft_normalize_native_check.py` under FoamCADCmd.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import loft_sections as ls  # noqa: E402


def ring(n=16, start=0.0, z=0.0, clockwise=False):
    sign = -1.0 if clockwise else 1.0
    return [(math.cos(start + sign * 2 * math.pi * k / n), math.sin(start + sign * 2 * math.pi * k / n), z)
            for k in range(n)]


class TestOrientation(unittest.TestCase):
    def test_newell_normal_follows_the_winding(self):
        self.assertGreater(ls.newell_normal(ring())[2], 0.0)
        self.assertLess(ls.newell_normal(ring(clockwise=True))[2], 0.0)

    def test_a_clockwise_section_is_reversed_to_follow_the_axis(self):
        points, reversed_ = ls.orient_closed(ring(clockwise=True), (0, 0, 1), (1, 0, 0))
        self.assertTrue(reversed_)
        self.assertGreater(ls.newell_normal(points)[2], 0.0)

    def test_a_section_already_following_the_axis_is_kept(self):
        _, reversed_ = ls.orient_closed(ring(), (0, 0, 1), (1, 0, 0))
        self.assertFalse(reversed_)

    def test_an_open_section_runs_with_the_reference_chord(self):
        points, reversed_ = ls.orient_open([(1, 0, 0), (0, 1, 0), (-1, 0, 0)], (1, 0, 0))
        self.assertTrue(reversed_)
        self.assertEqual(points[0], (-1, 0, 0))


class TestSeam(unittest.TestCase):
    def test_the_seam_is_the_point_furthest_along_the_reference(self):
        # Two sections whose own starts differ by a quarter turn start at the same place.
        a, _ = ls.orient_closed(ring(start=0.0), (0, 0, 1), (0, 1, 0))
        b, _ = ls.orient_closed(ring(start=math.pi / 2 + 0.2), (0, 0, 1), (0, 1, 0))
        for points in (a, b):
            self.assertAlmostEqual(points[0][0], 0.0, delta=0.21)
            self.assertGreater(points[0][1], 0.97)

    def test_reversal_keeps_the_seam(self):
        points, reversed_ = ls.orient_closed(ring(clockwise=True), (0, 0, 1), (0, 1, 0))
        self.assertTrue(reversed_)
        self.assertEqual(points[0], max(points, key=lambda p: p[1]))


class TestPick(unittest.TestCase):
    def test_closed_picks_do_not_repeat_the_start(self):
        points = list(range(100))
        picked = ls.pick([(p, 0, 0) for p in points], 10, closed=True)
        self.assertEqual([p[0] for p in picked], list(range(0, 100, 10)))

    def test_open_picks_include_both_ends(self):
        picked = ls.pick([(p, 0, 0) for p in range(101)], 5, closed=False)
        self.assertEqual([p[0] for p in picked], [0, 25, 50, 75, 100])


if __name__ == "__main__":
    unittest.main()
