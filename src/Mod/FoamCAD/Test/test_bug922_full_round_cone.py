# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-922: the exact full round of three planar faces, prism and cone (pure arithmetic; plain CPython).

The solid is built and cut in ``Test/bug922_full_round_native_check.py`` (FoamCADCmd)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import section_blend as sb  # noqa: E402


def unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v)


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def norm(v):
    return math.sqrt(sum(x * x for x in v))


# top z = 10 (material below), side A x >= 0, side B closes at x = 10 (prism) or x + s*y = 10 (taper)
def planes(slope):
    return [((0.0, 0.0, -1.0), (0.0, 0.0, 10.0)), ((1.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (unit((-1.0, -slope, 0.0)), (10.0, 0.0, 0.0))]


class TangentBallLine(unittest.TestCase):
    def test_parallel_sides_are_a_cylinder(self):
        x0, w = sb.tangent_ball_line(planes(0.0))
        self.assertAlmostEqual(w[3], 0.0, places=12)          # radius does not change
        self.assertAlmostEqual(abs(w[1]), 1.0, places=12)     # the centre runs along y
        _k, c, r = sb.ball_at_slice(x0, w, (0.0, 1.0, 0.0), (0.0, 0.0, -1.0), 3.0)
        self.assertAlmostEqual(r, 5.0, places=9)
        self.assertAlmostEqual(c[0], 5.0, places=9)
        self.assertAlmostEqual(c[2], 5.0, places=9)

    def test_every_ball_touches_all_three_planes(self):
        for slope in (0.0, 0.1, -0.2, 0.5):
            pl = planes(slope)
            x0, w = sb.tangent_ball_line(pl)
            for k in (-3.0, 0.0, 2.5, 40.0):
                c = tuple(x0[i] + k * w[i] for i in range(3))
                r = x0[3] + k * w[3]
                for m, q in pl:
                    self.assertAlmostEqual(sum(a * (b - d) for a, b, d in zip(m, c, q)), r, places=9)

    def test_tapered_sides_give_a_cone_with_the_apex_on_the_axis(self):
        pl = planes(0.1)
        x0, w = sb.tangent_ball_line(pl)
        self.assertGreater(abs(w[3]), 1e-6)                   # the radius changes along the axis
        # the apex: where all three planes meet, r = 0
        k0 = -x0[3] / w[3]
        apex = tuple(x0[i] + k0 * w[i] for i in range(3))
        for m, q in pl:
            self.assertAlmostEqual(sum(a * (b - d) for a, b, d in zip(m, apex, q)), 0.0, places=9)

    def test_contact_points_of_one_ball_share_one_slice_and_one_circle(self):
        pl = planes(0.15)
        x0, w = sb.tangent_ball_line(pl)
        axis = unit(w[:3])
        m_t = pl[0][0]
        for b in (2.0, 4.0, 6.5):
            _k, c, r = sb.ball_at_slice(x0, w, axis, m_t, b)
            touches = [tuple(c[i] - m[i] * r for i in range(3)) for m, _q in pl]
            for t in touches:  # same axial coordinate
                self.assertAlmostEqual(sum(a * d for a, d in zip(axis, t)), b, places=9)
            o = tuple(c[i] + axis[i] * (b - sum(a * d for a, d in zip(axis, c))) for i in range(3))
            radii = [norm(sub(t, o)) for t in touches]
            self.assertAlmostEqual(radii[0], radii[1], places=9)   # one circle: the cone is circular
            self.assertAlmostEqual(radii[0], radii[2], places=9)

    def test_two_parallel_planes_refuse(self):
        bad = [((0, 0, -1.0), (0, 0, 10.0)), ((0, 0, -1.0), (0, 0, 20.0)), ((1.0, 0, 0), (0, 0, 0))]
        with self.assertRaises(ValueError):
            sb.tangent_ball_line(bad)


if __name__ == "__main__":
    unittest.main()
