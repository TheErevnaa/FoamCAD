# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-922, curved sides: the 3D rolling ball of a full round (pure arithmetic; plain CPython).

The solids are cut in ``Test/test_e5_agent2_native.py`` (FoamCADCmd)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import rolling_ball as rb  # noqa: E402
from foamcad.cad import section_blend as sb  # noqa: E402

N = (0.0, 0.0, 1.0)  # outward normal of the centre face z = 10


def plane_dist(m, q):
    return lambda c: abs(sum(a * (x - y) for a, x, y in zip(m, c, q)))


def cyl_dist(radius):
    return lambda c: abs(math.hypot(c[0], c[1]) - radius)


class SolveStation(unittest.TestCase):
    def test_parallel_planes_give_half_the_width(self):
        a, r, c = rb.solve_station(plane_dist((1, 0, 0), (0, 0, 0)), plane_dist((1, 0, 0), (10, 0, 0)),
                                   (0.0, 3.0, 10.0), (1.0, 0.0, 0.0), N, 4.0, 3.0, 20.0)
        self.assertAlmostEqual(r, 5.0, places=6)
        self.assertAlmostEqual(a, 5.0, places=6)
        self.assertAlmostEqual(c[2], 5.0, places=6)

    def test_ring_between_two_cylinders(self):
        # outer wall radius 30, inner wall radius 20: the ball sits at radius 25, radius 5
        p = (30.0, 0.0, 10.0)
        a, r, c = rb.solve_station(cyl_dist(30.0), cyl_dist(20.0), p, (-1.0, 0.0, 0.0), N, 4.0, 4.0, 60.0)
        self.assertAlmostEqual(r, 5.0, places=6)
        self.assertAlmostEqual(c[0], 25.0, places=6)
        self.assertAlmostEqual(c[2], 5.0, places=6)

    def test_agrees_with_the_cone_of_three_planes(self):
        # tapered sides: x = 0 and x + 0.1 y = 10, top z = 10. Every station's ball must lie on the cone
        # line of centres found in closed form by section_blend.
        planes = [((0.0, 0.0, -1.0), (0.0, 0.0, 10.0)), ((1.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
                  (tuple(x / math.hypot(1.0, 0.1) for x in (-1.0, -0.1, 0.0)), (10.0, 0.0, 0.0))]
        x0, w = sb.tangent_ball_line(planes)
        mb = planes[2][0]
        for y in (-4.0, 0.0, 6.0):
            p = (0.0, y, 10.0)  # on edge A (x = 0, z = 10); the station plane is y = const (edge A runs along y)
            a, r, c = rb.solve_station(plane_dist((1, 0, 0), (0, 0, 0)), plane_dist(mb, (10, 0, 0)),
                                       p, (1.0, 0.0, 0.0), N, 4.0, 4.0, 20.0)
            k = (r - x0[3]) / w[3]
            on_line = tuple(x0[i] + k * w[i] for i in range(3))
            for got, want in zip(c, on_line):
                self.assertAlmostEqual(got, want, places=5)
            self.assertAlmostEqual(abs(sum(m * (x - q) for m, x, q in zip(mb, c, (10, 0, 0)))), r, places=6)

    def test_no_ball_refuses(self):
        # two faces that diverge from the centre face: both distances grow with a, so the radius law has
        # no positive solution near the guess
        with self.assertRaises(rb.StationError):
            rb.solve_station(lambda c: 5.0 + 0.0 * c[0], lambda c: 7.0 + 0.0 * c[0],
                             (0.0, 0.0, 10.0), (1.0, 0.0, 0.0), N, 1.0, 1.0, 20.0)


class Corner(unittest.TestCase):
    def test_vertical_wall_tangent_meets_the_plane_at_the_corner(self):
        c, r = (5.0, 0.0, 5.0), 5.0
        touch = (0.0, 0.0, 5.0)
        corner, apex = rb.tangent_corner(c, r, touch, N, 10.0)
        self.assertEqual(tuple(round(x, 9) for x in corner), (0.0, 0.0, 10.0))
        self.assertEqual(tuple(round(x, 9) for x in apex), (5.0, 0.0, 10.0))

    def test_leaning_wall_tangent_reaches_past_the_corner_for_a_convex_wall(self):
        # a ball of radius 3 touching a wall that leans away from the material by 10 degrees
        lean = math.radians(10.0)
        c = (5.0, 0.0, 6.0)
        touch = (c[0] - 3.0 * math.cos(lean), 0.0, c[2] - 3.0 * math.sin(lean))
        corner, apex = rb.tangent_corner(c, 3.0, touch, N, 10.0)
        self.assertAlmostEqual(corner[2], 10.0, places=9)
        self.assertLess(corner[0], touch[0])  # beyond the wall: in the air

    def test_a_ball_resting_on_a_floor_has_no_corner(self):
        with self.assertRaises(rb.StationError):
            rb.tangent_corner((0.0, 0.0, 5.0), 5.0, (0.0, 0.0, 0.0), N, 10.0)

    def test_arc_mid_is_on_the_ball_halfway(self):
        c, r = (5.0, 0.0, 5.0), 5.0
        m = rb.arc_mid(c, r, (0.0, 0.0, 5.0), (5.0, 0.0, 10.0))
        self.assertAlmostEqual(math.dist(m, c), r, places=12)
        self.assertAlmostEqual(m[0], 5.0 - 5.0 / math.sqrt(2), places=12)
        self.assertAlmostEqual(m[2], 5.0 + 5.0 / math.sqrt(2), places=12)


if __name__ == "__main__":
    unittest.main()
