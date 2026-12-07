# SPDX-License-Identifier: LGPL-2.1-or-later
"""B4 / SF-7: the conic, rolling-ball, variable-section and hold-line blend options (pure part).

`blend_ext_native_check.py` builds the real surfaces and measures them with SM-30.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import blend as bl  # noqa: E402
from foamcad.cad import blend_rational as br  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import Quantity, params  # noqa: E402


def Q(value):  # noqa: N802
    return Quantity(value, "mm")



def rational_point(poles, weights, t):
    """Point of a Bezier curve with weights at t (de Casteljau in homogeneous coordinates)."""
    hom = [[w * x for x in p] + [w] for p, w in zip(poles, weights)]
    while len(hom) > 1:
        hom = [[(1 - t) * a + t * b for a, b in zip(h0, h1)] for h0, h1 in zip(hom, hom[1:])]
    *xyz, w = hom[0]
    return tuple(x / w for x in xyz)


class Conic(unittest.TestCase):
    def test_tangent_meet(self):
        s, t, met = br.tangent_lengths((0, 0, 0), (1, 0, 0), (10, 10, 0), (0, -1, 0), 14.1)
        self.assertTrue(met)
        self.assertAlmostEqual(s, 10.0)
        self.assertAlmostEqual(t, 10.0)

    def test_parallel_tangents_fall_back_to_half_the_gap(self):
        s, t, met = br.tangent_lengths((0, 0, 0), (1, 0, 0), (10, 0, 0), (-1, 0, 0), 10.0)
        self.assertFalse(met)
        self.assertEqual((s, t), (5.0, 5.0))

    def test_rho_half_is_a_parabola_and_shoulder_follows_rho(self):
        p0, p1 = (0.0, 0.0, 0.0), (10.0, 10.0, 0.0)
        d0, d1 = (1.0, 0.0, 0.0), (0.0, -1.0, 0.0)
        tip, mid = (10.0, 0.0, 0.0), (5.0, 5.0, 0.0)
        for rho in (0.2, 0.5, 0.8):
            poles, weights, met = br.conic_row(p0, d0, p1, d1, rho)
            self.assertTrue(met)
            shoulder = rational_point(poles, weights, 0.5)
            ratio = math.dist(shoulder, mid) / math.dist(tip, mid)
            self.assertAlmostEqual(ratio, rho, places=9)

    def test_inner_poles_lie_on_the_tangent_lines(self):
        poles, weights, _ = br.conic_row((0, 0, 0), (1, 0, 0), (10, 4, 7), (0, -0.6, -0.8), 0.6)
        self.assertAlmostEqual(poles[1][1], 0.0)
        self.assertAlmostEqual(poles[1][2], 0.0)
        cross = [poles[2][i] - poles[3][i] for i in range(3)]
        d1 = (0, -0.6, -0.8)
        self.assertAlmostEqual(sum(c * d for c, d in zip(cross, d1)) ** 2, sum(c * c for c in cross))

    def test_weight_of_rho(self):
        self.assertAlmostEqual(br.conic_weight(0.5), 1.0)
        self.assertAlmostEqual(br.conic_weight(0.8), 4.0)


class Arc(unittest.TestCase):
    def test_arc_row_is_the_circle(self):
        centre, r = (1.0, 2.0, 3.0), 5.0
        a0, a1 = math.radians(20), math.radians(110)
        pa = (centre[0] + r * math.cos(a0), centre[1] + r * math.sin(a0), centre[2])
        pb = (centre[0] + r * math.cos(a1), centre[1] + r * math.sin(a1), centre[2])
        poles, weights = br.arc_row(centre, pa, pb)
        for t in (0.0, 0.25, 0.5, 0.9, 1.0):
            point = rational_point(poles, weights, t)
            self.assertAlmostEqual(math.dist(point, centre), r, places=9)

    def test_half_turn_is_refused(self):
        with self.assertRaises(ValueError):
            br.arc_row((0, 0, 0), (1, 0, 0), (-1, 0.001, 0))

    def test_homogeneous_channels(self):
        weighted, plain = br.homogeneous([[(1, 2, 3), (2, 2, 2)]], [[1.0, 2.0]])
        self.assertEqual(weighted, [[(1.0, 2.0, 3.0), (4.0, 4.0, 4.0)]])
        self.assertEqual(plain, [[1.0, 2.0]])


class BallGuess(unittest.TestCase):
    def test_guess_is_a_radius_from_a_flat_gap(self):
        c = bl.ball_centre_guess((-3, 0, 0), (3, 0, 0), (0, 0, 1), (0, 0, 1), 5.0, 1.0)
        self.assertAlmostEqual(c[2], 4.0)
        c = bl.ball_centre_guess((-3, 0, 0), (3, 0, 0), (0, 0, 1), (0, 0, 1), 5.0, -1.0)
        self.assertAlmostEqual(c[2], -4.0)

    def test_shared_edge_uses_the_bisector(self):
        # Normals 90 degrees apart meeting at the origin: centre at r / cos(45 deg) along the bisector.
        c = bl.ball_centre_guess((0, 0, 0), (0, 0, 0), (1, 0, 0), (0, 1, 0), 2.0, 1.0)
        self.assertAlmostEqual(math.dist(c, (0, 0, 0)), 2.0 / math.cos(math.radians(45)), places=9)


class Options(unittest.TestCase):
    def test_defaults(self):
        extra = bl.extras({})
        self.assertEqual(extra["section"], "cubic")
        self.assertEqual(extra["mode"], "hermite")
        self.assertEqual(extra["rho"], 0.5)
        self.assertIsNone(extra["tensions_end"])
        self.assertEqual(extra["ball_side"], "normal")
        self.assertEqual(bl.resolve_continuity({}, extra), "G2")

    def test_variable_section(self):
        extra = bl.extras({"first_tension": 1.0, "first_tension_end": 3, "second_tension": 2})
        self.assertEqual(extra["tensions_end"], (3.0, 2.0))
        extra = bl.extras({"rho": 0.3, "section": "conic", "rho_end": 0.8})
        self.assertEqual((extra["rho"], extra["rho_end"]), (0.3, 0.8))

    def test_conic_and_rolling_are_g1(self):
        for p in ({"section": "conic"}, {"mode": "rolling_ball", "radius": Q(3)}):
            extra = bl.extras(p)
            self.assertEqual(bl.resolve_continuity(p, extra), "G1")
            with self.assertRaisesRegex(GeometryError, "G1"):
                bl.resolve_continuity({**p, "continuity": "G2"}, extra)
            self.assertEqual(bl.resolve_continuity({**p, "continuity": "g1"}, extra), "G1")

    def test_refusals(self):
        cases = [
            ({"section": "elliptic"}, "section must be"),
            ({"section": "conic", "rho": 0.99}, "rho must be from"),
            ({"section": "conic", "rho_end": 0.0}, "rho_end must be from"),
            ({"first_tension_end": 0}, "first_tension_end must be from 0.05 to 10"),
            ({"mode": "fillet"}, "mode must be"),
            ({"mode": "rolling_ball"}, "radius is required"),
            ({"mode": "rolling_ball", "radius": Q(-2)}, "radius must be positive"),
            ({"mode": "rolling_ball", "radius": Q(3), "ball_side": "up"}, "ball_side must be"),
            ({"mode": "rolling_ball", "radius": Q(3), "first_hold": "A.Edge1"}, "hold lines"),
            ({"mode": "rolling_ball", "radius": Q(3), "section": "conic"}, "rolling_ball"),
        ]
        for p, message in cases:
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                bl.extras(p)

    def test_declared(self):
        for key in ("section", "rho", "rho_end", "first_tension_end", "second_tension_end", "mode",
                    "radius", "ball_side", "first_hold", "second_hold"):
            self.assertIn(key, params.DECLARED[bl.OP], key)
        self.assertTrue(params.bare_number_allowed(bl.OP, "rho"))
        self.assertTrue(params.bare_number_allowed(bl.OP, "first_tension_end"))


if __name__ == "__main__":
    unittest.main()
