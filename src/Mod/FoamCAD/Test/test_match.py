# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-27: pure helpers and option parsing of CAD.SURFACE.MATCH (no FoamCAD needed)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from foamcad.cad import match
    from foamcad.cad.handlers import GeometryError
    from foamcad.facade.envelope import Quantity
except ImportError as exc:  # pragma: no cover - the kernel side imports FoamCAD lazily
    match = None
    REASON = str(exc)


@unittest.skipIf(match is None, "match not importable")
class MatchHelpers(unittest.TestCase):
    def test_orders(self):
        self.assertEqual([match.order_of(c) for c in ("G0", "G1", "G2")], [0, 1, 2])

    def test_locks_name_the_adjacent_sides(self):
        self.assertEqual(match.adjacent("v0"), ("u0", "u1"))
        self.assertEqual(match.adjacent("u1"), ("v0", "v1"))
        # a lock keeps order + 1 columns at its end of the seam
        self.assertEqual(match.lock_counts("v0", ("u0",), 2), (3, 0))
        self.assertEqual(match.lock_counts("u0", ("v0", "v1"), 1), (2, 2))
        self.assertEqual(match.lock_counts("v1", (), 2), (0, 0))

    def test_stations_cover_every_span_and_both_ends(self):
        params = match.station_params([0.0, 0.5, 1.0], per_span=2)
        self.assertEqual(params, [0.0, 0.125, 0.375, 0.625, 0.875, 1.0])

    def test_back_solve_inverts_the_triangular_combination(self):
        # cubic clamped basis on [0, 1]: M0..M2 values and derivatives at 0
        d = [(1.0, -3.0, 6.0), (0.0, 3.0, -12.0), (0.0, 0.0, 6.0)]
        rows = [2.0, 5.0, -1.0]
        combo = [sum(rows[j] * d[j][k] for j in range(3)) for k in range(3)]
        self.assertEqual([round(x, 12) for x in match.back_solve(combo, d, 2)], rows)
        self.assertEqual(match.back_solve(combo[:2], d, 1), rows[:2])

    def test_met_checks_only_the_requested_orders(self):
        report = {"g0": "pass", "g1": "pass", "g2": "fail"}
        self.assertTrue(match.met(report, 1))
        self.assertFalse(match.met(report, 2))

    def test_registered_op(self):
        self.assertEqual(list(match.MATCH_HANDLERS), ["CAD.SURFACE.MATCH"])


@unittest.skipIf(match is None, "match not importable")
class MatchOptions(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(match.options({}), {"continuity": "G2", "side": "auto", "locks": (),
                                             "max_deformation": None, "curvature_scale": 1.0})

    def test_values(self):
        opts = match.options({"continuity": "g1", "side": "u1", "locks": ["v0"],
                              "max_deformation": Quantity(0.002, "m")})
        self.assertEqual(opts["continuity"], "G1")
        self.assertEqual(opts["locks"], ("v0",))
        self.assertAlmostEqual(opts["max_deformation"], 2.0)

    def test_refusals(self):
        for bad in ({"continuity": "G3"}, {"side": "top"}, {"locks": "u0"}, {"locks": ["w0"]},
                    {"locks": ["u0", "u0"]}, {"max_deformation": 2.0},
                    {"max_deformation": Quantity(0, "mm")}):
            with self.assertRaises(GeometryError, msg=repr(bad)) as caught:
                match.options(bad)
            self.assertIn("CAD.SURFACE.MATCH", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
