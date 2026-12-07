# SPDX-License-Identifier: LGPL-2.1-or-later
"""B5 SF-1: the pure end-handle algebra of the style-spline editor (no FoamCAD needed).

The kernel side is exercised by Test/style_spline_native_check.py.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import style_spline as ss  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402

CUBIC = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (20.0, 10.0, 0.0), (30.0, 10.0, 0.0), (40.0, 0.0, 0.0),
         (50.0, 0.0, 0.0)]


def dist(a, b):
    return math.dist(a, b)


class TestEndInfo(unittest.TestCase):
    def test_start_tangent_length_and_curvature(self):
        info = ss.end_info(CUBIC, 3, "start")
        self.assertEqual(info["point"], (0.0, 0.0, 0.0))
        self.assertAlmostEqual(info["length"], 10.0)
        self.assertAlmostEqual(info["tangent"][0], 1.0)
        # P2 is 10 off the tangent line: k = (p-1)/p * h / a^2 = 2/3 * 10 / 100
        self.assertAlmostEqual(info["kappa"], 2.0 / 3.0 * 10.0 / 100.0)
        self.assertAlmostEqual(info["normal"][1], 1.0)

    def test_end_is_read_from_the_far_end_inward(self):
        info = ss.end_info(CUBIC, 3, "end")
        self.assertEqual(info["point"], (50.0, 0.0, 0.0))
        self.assertAlmostEqual(info["tangent"][0], -1.0)  # inward, into the curve
        self.assertAlmostEqual(info["kappa"], 2.0 / 3.0 * 10.0 / 100.0)
        self.assertAlmostEqual(info["normal"][1], 1.0)

    def test_degenerate_end_is_refused(self):
        bad = [(0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)]
        with self.assertRaises(GeometryError):
            ss.end_info(bad, 3, "start")


class TestHandles(unittest.TestCase):
    def test_tangent_length_moves_only_pole_two(self):
        out = ss.with_tangent(CUBIC, 3, "start", length=5.0)
        self.assertEqual(out[0], CUBIC[0])
        self.assertAlmostEqual(dist(out[0], out[1]), 5.0)
        self.assertEqual(out[2:], CUBIC[2:])

    def test_tangent_direction_keeps_length(self):
        out = ss.with_tangent(CUBIC, 3, "start", direction=(0.0, 1.0, 0.0))
        self.assertAlmostEqual(dist(out[0], out[1]), 10.0)
        self.assertAlmostEqual(out[1][1], 10.0)
        self.assertAlmostEqual(out[1][0], 0.0)

    def test_zero_length_and_zero_direction_refused(self):
        with self.assertRaises(GeometryError):
            ss.with_tangent(CUBIC, 3, "start", length=0.0)
        with self.assertRaises(GeometryError):
            ss.with_tangent(CUBIC, 3, "start", direction=(0.0, 0.0, 0.0))

    def test_curvature_round_trip_both_ends(self):
        for end in ("start", "end"):
            for kappa in (0.0, 0.02, 0.1):
                out = ss.with_curvature(CUBIC, 3, end, kappa)
                self.assertAlmostEqual(ss.end_info(out, 3, end)["kappa"], kappa, places=12)

    def test_curvature_on_a_straight_end_needs_a_normal(self):
        straight = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (20.0, 0.0, 0.0), (30.0, 0.0, 0.0)]
        with self.assertRaises(GeometryError):
            ss.with_curvature(straight, 3, "start", 0.05)
        out = ss.with_curvature(straight, 3, "start", 0.05, normal=(0.0, 0.0, 1.0))
        self.assertAlmostEqual(ss.end_info(out, 3, "start")["kappa"], 0.05, places=12)
        self.assertAlmostEqual(out[2][2], 0.05 * 3.0 / 2.0 * 100.0)

    def test_negative_curvature_is_refused(self):
        with self.assertRaises(GeometryError):
            ss.with_curvature(CUBIC, 3, "start", -0.1)

    def test_degree_one_has_no_curvature_handle(self):
        with self.assertRaises(GeometryError):
            ss.with_curvature(CUBIC, 1, "start", 0.1)


class TestMatch(unittest.TestCase):
    def circle_state(self):
        # circle radius 25 about (0, 25): at (0, 0) the neighbour heads +x past the joint
        return (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0 / 25.0, 0.0)

    def test_g0_moves_only_the_end_pole(self):
        point = (1.0, 2.0, 3.0)
        out = ss.matched(CUBIC, 3, "start", point, (1.0, 0.0, 0.0), (0, 0, 0), 0)
        self.assertEqual(out[0], point)
        self.assertEqual(out[1:], CUBIC[1:])

    def test_g1_puts_pole_two_on_the_neighbour_tangent_keeping_length(self):
        p, w, k = self.circle_state()
        out = ss.matched(CUBIC, 3, "start", p, w, k, 1)
        self.assertAlmostEqual(dist(out[0], out[1]), 10.0)
        self.assertAlmostEqual(out[1][1], 0.0)
        self.assertEqual(out[2:], CUBIC[2:])

    def test_g2_gives_the_neighbours_curvature(self):
        p, w, k = self.circle_state()
        out = ss.matched(CUBIC, 3, "start", p, w, k, 2)
        info = ss.end_info(out, 3, "start")
        self.assertAlmostEqual(info["kappa"], 1.0 / 25.0, places=12)
        self.assertGreater(info["normal"][1], 0.0)  # towards the circle's centre
        self.assertEqual(out[3:], CUBIC[3:])

    def test_g2_at_the_end_uses_the_far_poles(self):
        p, w, k = self.circle_state()
        out = ss.matched(CUBIC, 3, "end", p, w, k, 2)
        self.assertEqual(out[:3], CUBIC[:3])
        self.assertAlmostEqual(ss.end_info(out, 3, "end")["kappa"], 1.0 / 25.0, places=12)
        self.assertAlmostEqual(dist(out[-1], p), 0.0)

    def test_too_few_poles_for_the_level_is_refused(self):
        with self.assertRaises(GeometryError):
            ss.matched(CUBIC[:2], 1, "start", (0, 0, 0), (1, 0, 0), (0, 0, 0), 2)

    def test_tension_sets_the_handle_length(self):
        p, w, k = self.circle_state()
        out = ss.matched(CUBIC, 3, "start", p, w, k, 1, length=4.0)
        self.assertAlmostEqual(dist(out[0], out[1]), 4.0)


class TestComb(unittest.TestCase):
    def test_teeth_point_away_from_the_centre_and_scale_with_curvature(self):
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
        ks = [(0.0, 0.5, 0.0), (0.0, 0.25, 0.0)]
        tips = ss.comb_tips(pts, ks, 2.0)
        self.assertAlmostEqual(tips[0][1], -1.0)
        self.assertAlmostEqual(tips[1][1], -0.5)

    def test_auto_scale_keeps_the_longest_tooth_a_tenth_of_the_length(self):
        scale = ss.auto_comb_scale([0.0, 0.2, 0.1], 100.0)
        self.assertAlmostEqual(scale * 0.2, 10.0)
        self.assertEqual(ss.auto_comb_scale([0.0, 0.0], 100.0), 1.0)


class TestTables(unittest.TestCase):
    def test_actions(self):
        self.assertEqual(ss.STYLE_ACTIONS, ("move_poles", "end_tangent", "end_curvature", "degree", "match", "unlink"))
        self.assertEqual(ss.MATCH_LEVELS, ("G0", "G1", "G2"))


class EndRatioTest(unittest.TestCase):
    """The end curvature of a spline with interior knots carries the knot ratio (found by the OCC measure)."""

    def test_bezier_ratio_is_one_and_uniform_cubic_is_a_half(self):
        self.assertAlmostEqual(ss.end_ratio([0.0, 1.0], [4, 4], 3, "start"), 1.0)
        self.assertAlmostEqual(ss.end_ratio([0.0, 1 / 3, 2 / 3, 1.0], [4, 1, 1, 4], 3, "start"), 0.5)
        self.assertAlmostEqual(ss.end_ratio([0.0, 1 / 3, 2 / 3, 1.0], [4, 1, 1, 4], 3, "end"), 0.5)

    def test_unequal_spans_differ_between_the_ends(self):
        knots, mults = [0.0, 0.2, 1.0], [4, 1, 4]
        self.assertAlmostEqual(ss.end_ratio(knots, mults, 3, "start"), 0.2)  # flat u[4]=0.2, u[5]=1
        self.assertAlmostEqual(ss.end_ratio(knots, mults, 3, "end"), 0.8)  # mirrored: 0.8 of 1.0
        self.assertLess(ss.end_ratio([0.0, 0.1, 0.5, 1.0], [4, 1, 1, 4], 3, "start"), 0.5)
        self.assertGreater(ss.end_ratio([0.0, 0.1, 0.5, 1.0], [4, 1, 1, 4], 3, "end"), 0.5)

    def test_curvature_round_trips_with_the_ratio(self):
        for ratio in (1.0, 0.5, 0.25):
            for end in ("start", "end"):
                out = ss.with_curvature(CUBIC, 3, end, 0.07, ratio=ratio)
                self.assertAlmostEqual(ss.end_info(out, 3, end, ratio)["kappa"], 0.07, places=12)

    def test_the_ratio_scales_the_curvature(self):
        base = ss.end_info(CUBIC, 3, "start", 1.0)["kappa"]
        self.assertAlmostEqual(ss.end_info(CUBIC, 3, "start", 0.5)["kappa"], base * 0.5, places=12)


def _eval(poles, knots, mults, degree, t):
    """Point of a clamped B-spline at *t* (pure reference through the module's own basis)."""
    import numpy as np
    return (ss.basis_matrix(ss.expand_knots(knots, mults), degree, np.array([t])) @ np.array(poles))[0]


class LowerDegreeTest(unittest.TestCase):
    """BUG-951: degree lowering holds the ends, is exact where the curve is representable and otherwise
    refines knots until it is inside the tolerance."""

    CUBIC_K, CUBIC_M = [0.0, 0.5, 1.0], [4, 1, 4]
    CUBIC_P = [(0, 0, 0), (10, 12, 2), (25, 8, 4), (40, 0, 3), (60, 0, 0)]

    def test_a_degree_elevated_cubic_comes_back_exactly(self):
        import numpy as np
        from foamcad.cad import style_spline as s
        p, k, m = self.CUBIC_P, self.CUBIC_K, self.CUBIC_M
        up_p, up_k, up_m = s.elevate_degree(p, k, m, 3, 5)
        out = s.lower_degree(up_p, up_k, up_m, 5, 3, 1e-6)
        self.assertLess(out["max_error_mm"], 1e-6)
        self.assertEqual(len(out["poles"]), len(p))  # no knots were needed
        for t in (0.0, 0.13, 0.5, 0.77, 1.0):
            a = _eval(p, k, m, 3, t)
            b = _eval(out["poles"], out["knots"], out["mults"], 3, t)
            self.assertLess(np.linalg.norm(a - b), 1e-6)

    def test_ends_and_end_tangents_are_held_exactly(self):
        import numpy as np
        from foamcad.cad import style_spline as s
        # a quintic that is not a cubic: lowering needs an approximation
        p5 = [(0, 0, 0), (5, 9, 0), (12, 14, 3), (20, -6, 5), (30, 9, 1), (41, -4, 0), (60, 0, 0)]
        k, m = [0.0, 0.4, 1.0], [6, 1, 6]
        out = s.lower_degree(p5, k, m, 5, 3, 0.05, hold=1)
        self.assertLessEqual(out["max_error_mm"], 0.05)
        pts = out["poles"]
        self.assertLess(np.linalg.norm(np.array(pts[0]) - p5[0]), 1e-9)
        self.assertLess(np.linalg.norm(np.array(pts[-1]) - p5[-1]), 1e-9)
        d_old = s.end_derivative(p5, k, m, 5, "start", 1)
        d_new = s.end_derivative(pts, out["knots"], out["mults"], 3, "start", 1)
        self.assertLess(np.linalg.norm(d_old - d_new), 1e-7)
        d_old = s.end_derivative(p5, k, m, 5, "end", 1)
        d_new = s.end_derivative(pts, out["knots"], out["mults"], 3, "end", 1)
        self.assertLess(np.linalg.norm(d_old - d_new), 1e-7)

    def test_a_tight_tolerance_adds_knots_a_loose_one_does_not(self):
        from foamcad.cad import style_spline as s
        p5 = [(0, 0, 0), (5, 9, 0), (12, 14, 3), (20, -6, 5), (41, -4, 0), (60, 0, 0)]
        k, m = [0.0, 1.0], [6, 6]
        loose = s.lower_degree(p5, k, m, 5, 3, 50.0, hold=0)
        tight = s.lower_degree(p5, k, m, 5, 3, 0.02, hold=0)
        self.assertLessEqual(tight["max_error_mm"], 0.02)
        self.assertGreater(len(tight["poles"]), len(loose["poles"]))

    def test_an_unreachable_tolerance_is_refused_with_the_error_reached(self):
        from foamcad.cad import style_spline as s
        p5 = [(0, 0, 0), (5, 9, 0), (12, 14, 3), (20, -6, 5), (41, -4, 0), (60, 0, 0)]
        with self.assertRaisesRegex(GeometryError, "within"):
            s.lower_degree(p5, [0.0, 1.0], [6, 6], 5, 3, 1e-12, hold=1, max_poles=9)


class AdaptiveCombTest(unittest.TestCase):
    """BUG-952: the comb is sampled finer where the curvature changes fast."""

    def test_a_sharp_curvature_peak_is_resolved_beyond_the_uniform_grid(self):
        from foamcad.cad import style_spline as s
        peak = lambda t: math.exp(-((t - 0.503) / 0.004) ** 2)  # narrow bump between uniform samples
        ts = s.adaptive_params(peak, 20)
        self.assertGreater(len(ts), 20)
        self.assertGreater(max(peak(t) for t in ts), 0.9)
        self.assertEqual(ts[0], 0.0)
        self.assertEqual(ts[-1], 1.0)
        self.assertEqual(ts, sorted(ts))

    def test_a_constant_curvature_keeps_the_requested_count(self):
        from foamcad.cad import style_spline as s
        self.assertEqual(len(s.adaptive_params(lambda t: 0.1, 25)), 25)

    def test_the_total_is_capped(self):
        from foamcad.cad import style_spline as s
        jag = lambda t: math.sin(900 * t)
        self.assertLessEqual(len(s.adaptive_params(jag, 20)), s.COMB_MAX_SAMPLES)


if __name__ == "__main__":
    unittest.main()
