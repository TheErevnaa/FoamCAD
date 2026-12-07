# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-30 / SM-33: the pure math behind surface continuity and deviation.

Plain CPython. The kernel half (boundary sampling, distances, the Facade
round trip) is checked by `surface_analysis_native_check.py` under FoamCADCmd.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import surface_analysis as sa  # noqa: E402


def cylinder_derivatives(radius, u, v):
    """Su, Sv, Suu, Suv, Svv and the outward normal of (R cos u, R sin u, v)."""
    c, s = math.cos(u), math.sin(u)
    return ((-radius * s, radius * c, 0.0), (0.0, 0.0, 1.0), (-radius * c, -radius * s, 0.0),
            (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)), (c, s, 0.0)


def sphere_derivatives(radius, u, v):
    """(R cos v cos u, R cos v sin u, R sin v) and its outward normal."""
    cu, su, cv, sv = math.cos(u), math.sin(u), math.cos(v), math.sin(v)
    p_u = (-radius * cv * su, radius * cv * cu, 0.0)
    p_v = (-radius * sv * cu, -radius * sv * su, radius * cv)
    p_uu = (-radius * cv * cu, -radius * cv * su, 0.0)
    p_uv = (radius * sv * su, -radius * sv * cu, 0.0)
    p_vv = (-radius * cv * cu, -radius * cv * su, -radius * sv)
    return (p_u, p_v, p_uu, p_uv, p_vv), (cv * cu, cv * su, sv)


class TestVectors(unittest.TestCase):
    def test_angle_is_signed_by_direction_not_absolute(self):
        self.assertAlmostEqual(sa.angle_deg((1, 0, 0), (0, 1, 0)), 90.0)
        self.assertAlmostEqual(sa.angle_deg((0, 0, 1), (0, 0, -1)), 180.0)
        self.assertAlmostEqual(sa.angle_deg((0, 0, 1), (0, math.sin(0.01), math.cos(0.01))),
                               math.degrees(0.01), places=9)

    def test_angle_of_a_zero_vector_is_refused(self):
        with self.assertRaises(ValueError):
            sa.angle_deg((0, 0, 0), (1, 0, 0))

    def test_tangent_frame_is_orthonormal_and_follows_the_tangent(self):
        e1, e2 = sa.tangent_frame((1.0, 0.0, 0.3), (0.0, 0.0, 1.0))
        self.assertAlmostEqual(sa.norm(e1), 1.0)
        self.assertAlmostEqual(sa.dot(e1, (0, 0, 1)), 0.0)
        self.assertAlmostEqual(sa.dot(e1, e2), 0.0)
        self.assertEqual(tuple(round(c, 12) for c in e2), (0.0, 1.0, 0.0))
        self.assertIsNone(sa.tangent_frame((0, 0, 2), (0, 0, 1)))

    def test_orientation_from_boundary_traversal(self):
        self.assertTrue(sa.orientation_consistent(1, -1))
        self.assertFalse(sa.orientation_consistent(1, 1))


class TestShapeOperator(unittest.TestCase):
    def test_plane_has_zero_shape_operator(self):
        s3 = sa.shape_operator((1, 0, 0), (0, 2, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 1))
        self.assertTrue(all(abs(x) < 1e-15 for row in s3 for x in row))

    def test_cylinder_curvature_is_one_over_radius_across_the_axis(self):
        derivs, n = cylinder_derivatives(4.0, 0.7, 2.0)
        s3 = sa.shape_operator(*derivs, n)
        around = (-math.sin(0.7), math.cos(0.7), 0.0)
        frame = sa.tangent_frame(around, n)
        m = sa.restrict(s3, *frame)
        self.assertAlmostEqual(abs(m[0][0]), 0.25, places=12)
        self.assertAlmostEqual(m[1][1], 0.0, places=12)
        self.assertAlmostEqual(m[0][1], 0.0, places=12)
        self.assertAlmostEqual(sa.spectral_norm2(m), 0.25, places=12)

    def test_reversing_the_normal_flips_the_sign(self):
        derivs, n = cylinder_derivatives(4.0, 0.2, 0.0)
        a = sa.shape_operator(*derivs, n)
        b = sa.shape_operator(*derivs, sa.scale(n, -1.0))
        self.assertTrue(all(abs(a[i][j] + b[i][j]) < 1e-15 for i in range(3) for j in range(3)))

    def test_sphere_is_umbilic_in_any_frame_and_parameterisation(self):
        derivs, n = sphere_derivatives(5.0, 1.1, 0.4)
        s3 = sa.shape_operator(*derivs, n)
        for t in ((1, 0, 0), (0, 1, 0), (0.3, -0.2, 0.9)):
            frame = sa.tangent_frame(t, n)
            m = sa.restrict(s3, *frame)
            values, _ = sa.sym2_eigen(m)
            self.assertAlmostEqual(abs(values[0]), 0.2, places=12)
            self.assertAlmostEqual(abs(values[1]), 0.2, places=12)

    def test_degenerate_derivatives_are_refused(self):
        self.assertIsNone(sa.shape_operator((1, 0, 0), (2, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 1)))


class TestG2Comparison(unittest.TestCase):
    def test_cylinder_against_tangent_plane_jumps_by_one_over_radius(self):
        derivs, n = cylinder_derivatives(10.0, 0.0, 0.0)
        cyl = sa.shape_operator(*derivs, n)
        plane = ((0.0,) * 3,) * 3
        result = sa.g2_compare(cyl, plane, (0, 0, 1), n, n, 1e-5, 0.01)
        self.assertAlmostEqual(result["difference_per_mm"], 0.1, places=12)
        self.assertAlmostEqual(result["allowed_per_mm"], 1e-5 + 0.001, places=12)
        self.assertGreater(result["ratio"], 1.0)
        self.assertAlmostEqual(result["relative"], 1.0)
        # The jump is across the seam (around the cylinder), not along it.
        self.assertAlmostEqual(abs(sa.dot(result["direction"], (0, 1, 0))), 1.0, places=9)

    def test_same_surface_has_no_difference(self):
        derivs, n = sphere_derivatives(5.0, 0.3, 0.2)
        s3 = sa.shape_operator(*derivs, n)
        result = sa.g2_compare(s3, s3, (0, 0, 1), n, n, 1e-5, 0.01)
        self.assertLess(result["difference_per_mm"], 1e-14)
        self.assertLess(result["ratio"], 1.0)

    def test_allowed_bound_follows_the_plan(self):
        self.assertAlmostEqual(sa.g2_allowed(0.1, 0.2, 1e-5, 0.01), 1e-5 + 0.002)

    def test_gaussian_match_alone_is_not_enough(self):
        # Two saddles with equal Gaussian curvature, rotated 90 degrees: S differs.
        a = ((0.1, 0.0, 0.0), (0.0, -0.1, 0.0), (0.0, 0.0, 0.0))
        b = ((-0.1, 0.0, 0.0), (0.0, 0.1, 0.0), (0.0, 0.0, 0.0))
        n = (0.0, 0.0, 1.0)
        result = sa.g2_compare(a, b, (1, 0, 0), n, n, 1e-5, 0.01)
        self.assertAlmostEqual(result["difference_per_mm"], 0.2, places=12)


class TestEigen(unittest.TestCase):
    def test_eigen_of_a_rotated_matrix(self):
        c, s = math.cos(0.3), math.sin(0.3)
        lam1, lam2 = 2.0, -0.5
        m = ((lam1 * c * c + lam2 * s * s, (lam1 - lam2) * c * s),
             ((lam1 - lam2) * c * s, lam1 * s * s + lam2 * c * c))
        values, vectors = sa.sym2_eigen(m)
        self.assertAlmostEqual(values[0], 2.0)
        self.assertAlmostEqual(values[1], -0.5)
        self.assertAlmostEqual(abs(vectors[0][0] * c + vectors[0][1] * s), 1.0)

    def test_diagonal_and_scalar_matrices(self):
        values, vectors = sa.sym2_eigen(((0.0, 0.0), (0.0, -3.0)))
        self.assertEqual(values[0], -3.0)
        self.assertEqual(vectors[0], (0.0, 1.0))
        values, vectors = sa.sym2_eigen(((1.0, 0.0), (0.0, 1.0)))
        self.assertEqual(values, [1.0, 1.0])
        self.assertNotEqual(vectors[0], vectors[1])


class TestPointTriangle(unittest.TestCase):
    """Every closest-point region of the triangle (0,0,0), (2,0,0), (0,2,0)."""

    def nearest(self, p, triangles=(((0, 0, 0), (2, 0, 0), (0, 2, 0)),)):
        import numpy as np  # noqa: PLC0415

        tri = np.array(triangles, dtype=float)
        return sa.point_triangle_nearest(p, tri[:, 0], tri[:, 1], tri[:, 2])

    def assertNearest(self, p, distance, point):
        d, q = self.nearest(p)
        self.assertAlmostEqual(d, distance, places=12)
        for x, y in zip(q, point):
            self.assertAlmostEqual(x, y, places=12)

    def test_regions(self):
        self.assertNearest((0.5, 0.5, 3.0), 3.0, (0.5, 0.5, 0.0))           # interior
        self.assertNearest((-1.0, -1.0, 0.0), math.sqrt(2.0), (0, 0, 0))     # vertex a
        self.assertNearest((3.0, -1.0, 0.0), math.sqrt(2.0), (2, 0, 0))      # vertex b
        self.assertNearest((-1.0, 3.0, 0.0), math.sqrt(2.0), (0, 2, 0))      # vertex c
        self.assertNearest((1.0, -2.0, 0.0), 2.0, (1, 0, 0))                 # edge ab
        self.assertNearest((-2.0, 1.0, 0.0), 2.0, (0, 1, 0))                 # edge ac
        self.assertNearest((2.0, 2.0, 0.0), math.sqrt(2.0), (1, 1, 0))       # edge bc

    def test_closest_of_several_triangles(self):
        d, q = self.nearest((0.5, 0.5, 1.0), (((0, 0, 5), (2, 0, 5), (0, 2, 5)),
                                              ((0, 0, 0), (2, 0, 0), (0, 2, 0))))
        self.assertAlmostEqual(d, 1.0)
        self.assertAlmostEqual(q[2], 0.0)


class TestStatistics(unittest.TestCase):
    def test_percentiles_interpolate_linearly(self):
        values = list(range(1, 101))
        self.assertAlmostEqual(sa.percentile(values, 50), 50.5)
        self.assertAlmostEqual(sa.percentile(values, 95), 95.05)
        self.assertAlmostEqual(sa.percentile(values, 99), 99.01)
        self.assertEqual(sa.percentile([7.0], 99), 7.0)
        with self.assertRaises(ValueError):
            sa.percentile([], 50)

    def test_summary(self):
        s = sa.summary([3.0, 4.0, 0.0])
        self.assertEqual(s["count"], 3)
        self.assertEqual(s["max"], 4.0)
        self.assertAlmostEqual(s["mean"], 7.0 / 3.0)
        self.assertAlmostEqual(s["rms"], math.sqrt(25.0 / 3.0))
        self.assertEqual(s["p50"], 3.0)
        self.assertEqual(sa.summary([]), {"count": 0})

    def test_verdict_fail_beats_inconclusive(self):
        self.assertEqual(sa.verdict([0.0, 0.02], 0.01, 3), "fail")
        self.assertEqual(sa.verdict([0.0, 0.005], 0.01, 1), "inconclusive")
        self.assertEqual(sa.verdict([0.0, 0.01], 0.01, 0), "pass")
        self.assertEqual(sa.verdict([], 0.01, 0), "inconclusive")

    def test_bands_cover_every_value_once(self):
        rows = sa.bands([0.0, 0.1, 0.5, 0.99, 1.0, 5.0], 1.0, 4)
        self.assertEqual(sum(r["count"] for r in rows), 6)
        self.assertEqual(rows[-1]["to_mm"], None)
        self.assertEqual(rows[0]["count"], 2)

    def test_stations_include_both_endpoints(self):
        s = sa.stations(33)
        self.assertEqual(len(s), 33)
        self.assertEqual((s[0], s[-1]), (0.0, 1.0))
        self.assertTrue(set(s) <= set(sa.stations(65)))

    def test_refinement_bisects_only_varying_intervals(self):
        fractions = [0.0, 0.5, 1.0]
        self.assertEqual(sa.refine_fractions(fractions, [0.0, 0.0, 1.0], 1.0), [0.75])
        self.assertEqual(sa.refine_fractions(fractions, [0.0, 0.1, 0.2], 1.0), [])
        self.assertEqual(sa.refine_fractions(fractions, [None, 0.0, 1.0], 1.0), [0.75])

    def test_unresolved_intervals_are_per_metric(self):
        # G1 is smooth; G2 jumps at f = 1 but already fails on both sides of the jump,
        # and G0 jumps at f = 1 while passing: only the G0 interval stays a doubt.
        class Seam:
            g0_tol, g1_tol = 0.01, 0.5

            def measure(self, f):
                return {"status": "ok", "g0": 0.009 if f == 1.0 else 0.0, "g1": 0.2,
                        "g2": {"ratio": 16.0 if f == 1.0 else 17.0}}

        _, _, unresolved = sa._sample_span(Seam(), 5, 2)
        self.assertEqual({key for _, key in unresolved}, {"g0"})
        self.assertEqual(len(unresolved), 1)


if __name__ == "__main__":
    unittest.main()
