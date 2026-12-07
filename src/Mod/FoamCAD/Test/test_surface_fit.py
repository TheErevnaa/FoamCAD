# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3: pure numeric helpers of surface rebuild and boundary patches (needs numpy, not FoamCAD)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import numpy as np
    from foamcad.cad import surface_fit as sf
except ImportError as exc:  # pragma: no cover
    sf = None
    REASON = str(exc)


def bicubic(u, v):
    """A bicubic polynomial surface (exactly representable at degree 3 and by cubic Hermite)."""
    return np.array([u + 0.3 * v * v, v + 0.2 * u ** 3, 0.5 * u * v + u ** 2 * v - v ** 3 * 0.4])


@unittest.skipIf(sf is None, "surface_fit not importable")
class Basis(unittest.TestCase):
    def test_partition_of_unity_and_clamped_ends(self):
        for poles, degree in ((4, 3), (7, 3), (9, 5), (3, 2)):
            knots = sf.uniform_knots(poles, degree)
            matrix = sf.basis_matrix(knots, degree, np.linspace(0, 1, 23))
            self.assertTrue(np.allclose(matrix.sum(axis=1), 1.0))
            self.assertAlmostEqual(matrix[0, 0], 1.0)
            self.assertAlmostEqual(matrix[-1, -1], 1.0)

    def test_too_few_poles_for_the_degree_is_refused(self):
        with self.assertRaises(sf.FitError):
            sf.uniform_knots(3, 3)

    def test_reduced_knots_keep_ends_and_drop_a_simple_knot(self):
        distinct, mults = sf.mults_and_knots(sf.uniform_knots(6, 3))  # one interior pair? 6 poles -> 2 inner knots
        knots, degree = sf.reduced_knots(distinct, mults, 3)
        self.assertEqual(degree, 2)
        self.assertEqual(list(knots), [0.0] * 3 + [1.0] * 3)


@unittest.skipIf(sf is None, "surface_fit not importable")
class Fit(unittest.TestCase):
    def grid(self, fn, m, n):
        return np.array([[fn(u, v) for v in np.linspace(0, 1, n)] for u in np.linspace(0, 1, m)])

    def test_a_bicubic_is_recovered_by_a_cubic_fit_to_rounding(self):
        q = self.grid(bicubic, 17, 15)
        ku, kv = sf.uniform_knots(4, 3), sf.uniform_knots(4, 3)
        poles = sf.fit_poles(q, ku, 3, kv, 3)
        back = sf.evaluate(poles, ku, 3, kv, 3, np.linspace(0, 1, 17), np.linspace(0, 1, 15))
        self.assertLess(np.abs(back - q).max(), 1e-6)

    def test_more_poles_fit_a_wavy_patch_better_and_keep_the_boundary(self):
        def wavy(u, v):
            return np.array([u, v, 0.4 * np.sin(5 * u) * np.cos(4 * v)])
        q = self.grid(wavy, 41, 41)
        gaps, edges = [], []
        for n in (5, 9, 14):
            ku = kv = sf.uniform_knots(n, 3)
            poles = sf.fit_poles(q, ku, 3, kv, 3)
            back = sf.evaluate(poles, ku, 3, kv, 3, np.linspace(0, 1, 41), np.linspace(0, 1, 41))
            gaps.append(np.abs(back - q).max())
            edge = max(np.abs(back[0] - q[0]).max(), np.abs(back[-1] - q[-1]).max(),
                       np.abs(back[:, 0] - q[:, 0]).max(), np.abs(back[:, -1] - q[:, -1]).max())
            edges.append(edge)
        self.assertLess(edges[-1], 1e-3, "the boundary rows are weighted so the patch keeps its boundary")
        self.assertGreater(edges[0], edges[-1])
        self.assertGreater(gaps[0], gaps[1])
        self.assertGreater(gaps[1], gaps[2])
        self.assertLess(gaps[2], 5e-3)

    def test_too_many_poles_for_the_samples_is_refused(self):
        q = self.grid(bicubic, 5, 5)
        with self.assertRaises(sf.FitError):
            sf.fit_poles(q, sf.uniform_knots(8, 3), 3, sf.uniform_knots(4, 3), 3)


@unittest.skipIf(sf is None, "surface_fit not importable")
class Hermite(unittest.TestCase):
    def test_cubic_hermite_reproduces_value_and_slope_at_both_ends(self):
        h0, h1 = sf.hermite(1, 0.0), sf.hermite(1, 1.0)
        self.assertEqual(h0, [1.0, 0.0, 0.0, 0.0])
        self.assertEqual(h1, [0.0, 0.0, 1.0, 0.0])
        e = 1e-6
        slope = [(a - b) / e for a, b in zip(sf.hermite(1, e), sf.hermite(1, 0.0))]
        self.assertAlmostEqual(slope[1], 1.0, places=4)

    def test_quintic_hermite_has_unit_second_derivative_slots(self):
        e = 1e-4
        second = [(a - 2 * b + c) / e ** 2 for a, b, c in
                  zip(sf.hermite(2, 2 * e), sf.hermite(2, e), sf.hermite(2, 0.0))]
        self.assertAlmostEqual(second[2], 1.0, places=2)

    def fields(self, fn):
        """Boundary and cross-derivative fields of fn (a callable of (u, v) with analytic partials)."""
        h = 1e-5

        def d(u, v, du, dv, k_u, k_v):
            """k-th partial by central differences (test data)."""
            f = fn
            if (k_u, k_v) == (0, 0):
                return f(u, v)
            if k_u + k_v == 1:
                return (f(u + h * du, v + h * dv) - f(u - h * du, v - h * dv)) / (2 * h)
            return (f(u + h * du, v + h * dv) - 2 * f(u, v) + f(u - h * du, v - h * dv)) / (h * h)

        v_fields = [lambda k, u, e=e: d(u, e, 0, 1, 0, k) if k else fn(u, e) for e in (0.0, 1.0)]
        u_fields = [lambda k, v, e=e: d(e, v, 1, 0, k, 0) if k else fn(e, v) for e in (0.0, 1.0)]
        return v_fields, u_fields

    def test_boundary_sum_reproduces_a_bicubic_exactly_at_order_1(self):
        v_fields, u_fields = self.fields(bicubic)
        patch = sf.BoundarySum(v_fields, u_fields, (1, 1))
        grid = patch.grid(9, 9)
        ref = np.array([[bicubic(u, v) for v in np.linspace(0, 1, 9)] for u in np.linspace(0, 1, 9)])
        self.assertLess(np.abs(grid - ref).max(), 1e-5)

    def test_boundary_sum_keeps_the_boundary_and_the_cross_slope_for_any_twist_data(self):
        """Position and dS/dv on the v = 0 edge are the prescribed fields, not whatever the corners say."""
        def curve(u):
            return np.array([u, 0.2 * np.sin(3 * u), 0.0])
        def slope(u):
            return np.array([0.0, 1.0, 0.5 + 0.3 * u])
        v_low = lambda k, u: curve(u) if k == 0 else slope(u) if k == 1 else np.zeros(3)
        v_high = lambda k, u: curve(u) + np.array([0, 1.0, 1.0]) if k == 0 else np.array([0, 1.0, 1.0]) if k == 1 else np.zeros(3)
        u_low = lambda k, v: np.array([0, v, 0.5 * v]) if k == 0 else np.array([1.0, 0.6, 0.0]) if k == 1 else np.zeros(3)
        u_high = lambda k, v: np.array([1, v + 0.2 * np.sin(3), 0.5 * v]) if k == 0 else np.array([1.0, 0.0, 0.0]) if k == 1 else np.zeros(3)
        patch = sf.BoundarySum([v_low, v_high], [u_low, u_high], (1, 1))
        n = 41
        g = patch.grid(n, n)
        for i, u in enumerate(np.linspace(0, 1, n)):
            self.assertLess(np.abs(g[i, 0] - curve(u)).max(), 1e-9)
        step = 1.0 / (n - 1)
        for i in range(1, n - 1):
            cross = (g[i, 1] - g[i, 0]) / step
            self.assertLess(abs(cross[1] - 1.0), 0.1)  # first-order stencil, loose bound: slope not collapsed


if __name__ == "__main__":
    unittest.main()
