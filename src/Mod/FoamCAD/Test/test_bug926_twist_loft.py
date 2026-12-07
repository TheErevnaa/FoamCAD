# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-926 pure maths: the multi-profile law sweep (centreline loft with twist / scale / guide) and the
collocated tangent field of an exact loft section. The native builds are in test_e5_rows_native.py."""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import loft_conditions as lc  # noqa: E402
    from foamcad.cad import sweep_laws as sl  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def cubic_c0():
    """Two cubic Bezier spans joined C0: knots 0, 1, 2 with the middle one of full multiplicity."""
    return [0.0, 1.0, 2.0], [4, 3, 4], 3


class Collocation(unittest.TestCase):
    def test_basis_is_a_partition_of_unity(self):
        knots, mults, p = cubic_c0()
        t = lc.full_knots(knots, mults)
        for u in (0.0, 0.3, 0.999, 1.0, 1.7, 2.0):
            row = lc.basis_row(t, p, u)
            self.assertAlmostEqual(sum(row.values()), 1.0, places=12)
            self.assertTrue(all(v >= -1e-12 for v in row.values()))

    def test_greville_count_and_ends(self):
        knots, mults, p = cubic_c0()
        g = lc.greville(knots, mults, p)
        self.assertEqual(len(g), 7)               # sum(mults) - degree - 1
        self.assertEqual((g[0], g[-1]), (0.0, 2.0))
        self.assertAlmostEqual(g[3], 1.0)         # the C0 knot is interpolated

    def test_reproduces_a_polynomial_the_basis_holds_exactly(self):
        knots, mults, p = cubic_c0()
        g = lc.greville(knots, mults, p)
        f = lambda u: (u, 2.0 * u * u - u, u ** 3)  # noqa: E731
        poles = lc.collocate(knots, mults, p, [f(u) for u in g])
        t = lc.full_knots(knots, mults)
        for u in (0.0, 0.4, 1.0, 1.3, 2.0):
            value = [0.0, 0.0, 0.0]
            for j, w in lc.basis_row(t, p, u).items():
                value = [a + w * b for a, b in zip(value, poles[j])]
            for a, b in zip(value, f(u)):
                self.assertAlmostEqual(a, b, places=9)

    def test_a_jump_at_a_c0_knot_is_still_one_valued(self):
        # a corner in the direction field (the two spans want different values at u = 1): collocation stays
        # well posed and takes one value there
        knots, mults, p = cubic_c0()
        g = lc.greville(knots, mults, p)
        values = [(1.0, 0.0, 0.0) if u <= 1.0 else (0.0, 1.0, 0.0) for u in g]
        poles = lc.collocate(knots, mults, p, values)
        self.assertEqual(len(poles), 7)
        self.assertEqual(poles[3], (1.0, 0.0, 0.0))

    def test_value_count_is_checked(self):
        knots, mults, p = cubic_c0()
        with self.assertRaises(ValueError):
            lc.collocate(knots, mults, p, [(0, 0, 0)] * 3)


class ProfileStations(unittest.TestCase):
    PATH_S = [i / 10.0 for i in range(11)]
    PATH_P = [(10.0 * s, 0.0, 0.0) for s in PATH_S]

    def test_ends_are_pinned_and_interior_profiles_find_their_station(self):
        out = sl.profile_stations(self.PATH_S, self.PATH_P, [(0, 0, 0), (3.1, 2.0, 0.0), (10, 0, 0)])
        self.assertEqual(out, [0.0, 0.3, 1.0])

    def test_out_of_order_profiles_are_refused(self):
        with self.assertRaisesRegex(ValueError, "path order"):
            sl.profile_stations(self.PATH_S, self.PATH_P, [(0, 0, 0), (7, 0, 0), (4, 0, 0), (10, 0, 0)])

    def test_one_profile_is_refused(self):
        with self.assertRaises(ValueError):
            sl.profile_stations(self.PATH_S, self.PATH_P, [(0, 0, 0)])


class BlendLocals(unittest.TestCase):
    def test_two_profiles_blend_linearly(self):
        a = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
        b = [(2.0, 0.0, 0.0), (5.0, 0.0, 0.0)]
        mid = sl.blend_locals([a, b], [0.0, 1.0], 0.25)
        self.assertAlmostEqual(mid[0][0], 0.5)
        self.assertAlmostEqual(mid[1][0], 2.0)

    def test_passes_through_every_profile(self):
        rows = [[(0.0, 1.0, 0.0)], [(3.0, 1.0, 0.0)], [(3.5, 2.0, 0.0)]]
        ss = [0.0, 0.4, 1.0]
        for row, s in zip(rows, ss):
            got = sl.blend_locals(rows, ss, s)[0]
            for x, y in zip(got, row[0]):
                self.assertAlmostEqual(x, y, places=12)

    def test_does_not_overshoot_three_profiles(self):
        rows = [[(0.0, 0.0, 0.0)], [(1.0, 0.0, 0.0)], [(1.0, 0.0, 0.0)]]
        ss = [0.0, 0.5, 1.0]
        for i in range(101):
            self.assertLessEqual(sl.blend_locals(rows, ss, i / 100.0)[0][0], 1.0 + 1e-12)


if __name__ == "__main__":
    unittest.main()
