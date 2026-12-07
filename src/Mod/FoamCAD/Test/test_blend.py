# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-24: CAD.SURFACE.BLEND pure helpers and option validation, without FoamCAD.

`blend_native_check.py` builds real blends and checks them with SM-30.
"""

from __future__ import annotations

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
    from foamcad.cad import blend as bl  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.facade import params  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def bezier(poles, t):
    """de Casteljau point on a Bezier curve."""
    pts = [tuple(p) for p in poles]
    while len(pts) > 1:
        pts = [tuple(a + t * (b - a) for a, b in zip(p, q)) for p, q in zip(pts, pts[1:])]
    return pts[0]


def derivative(poles):
    n = len(poles) - 1
    return [tuple(n * (b - a) for a, b in zip(p, q)) for p, q in zip(poles, poles[1:])]


class HermiteRows(unittest.TestCase):
    # Side 0 at the origin leaving along +y on a plane curving upward (k0 > 0
    # against n0 = +z); side 1 at (0, 10, 5) leaving along -z.
    p0, d0, n0, k0 = (0, 0, 0), (0, 1, 0), (0, 0, 1), 0.02
    p1, d1, n1, k1 = (0, 10, 5), (0, 0, -1), (0, 1, 0), 0.0

    def rows(self, continuity, a0=6.0, a1=4.0):
        return bl.hermite_rows(self.p0, self.d0, self.n0, self.k0, self.p1, self.d1, self.n1,
                               self.k1, a0, a1, continuity)

    def test_g1_ends_and_cross_derivatives(self):
        rows = self.rows("G1")
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0], self.p0)
        self.assertEqual(rows[-1], self.p1)
        first, last = derivative(rows)[0], derivative(rows)[-1]
        for got, want in zip(first + last, (0.0, 6.0, 0.0, 0.0, 0.0, 4.0)):  # a0 d0, -(a1 d1)
            self.assertAlmostEqual(got, want)

    def test_g2_second_derivative_matches_face_curvature(self):
        rows = self.rows("G2")
        self.assertEqual(len(rows), 6)
        d1 = derivative(rows)
        d2 = derivative(d1)
        # C'(0) = a0 d0 and C''(0) = a0^2 k0 n0: the normal curvature of the
        # cross curve equals the face's along d0.
        for got, want in zip(d1[0], (0.0, 6.0, 0.0)):
            self.assertAlmostEqual(got, want)
        for got, want in zip(d2[0], (0.0, 0.0, 36 * 0.02)):
            self.assertAlmostEqual(got, want)
        for got, want in zip(d2[-1], (0.0, 0.0, 0.0)):
            self.assertAlmostEqual(got, want)
        self.assertEqual(bezier(rows, 1.0), self.p1)


class Helpers(unittest.TestCase):
    def test_fractions(self):
        self.assertEqual(bl.fractions(3), [0.0, 0.5, 1.0])

    def test_schedule_doubles_spans(self):
        self.assertEqual(bl.schedule(9), [9, 17, 33, 65, 129, 257])
        self.assertEqual(bl.schedule(9, 20), [9, 17])

    def test_pairing(self):
        self.assertFalse(bl.pair_reversed((0, 0, 0), (10, 0, 0), (0, 5, 0), (10, 5, 0)))
        self.assertTrue(bl.pair_reversed((0, 0, 0), (10, 0, 0), (10, 5, 0), (0, 5, 0)))


class Options(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(bl.options({}), {"continuity": "G2", "tensions": (1.0, 1.0), "reverse": "auto"})
        opts = bl.options({"continuity": "g1", "first_tension": 0.5, "second_tension": 2,
                           "reverse": True})
        self.assertEqual(opts, {"continuity": "G1", "tensions": (0.5, 2.0), "reverse": True})

    def test_refusals(self):
        cases = [
            ({"continuity": "G3"}, "continuity must be G1 or G2"),
            ({"first_tension": 0}, "from 0.05 to 10"),
            ({"second_tension": 11}, "from 0.05 to 10"),
            ({"first_tension": "x"}, "must be a number"),
            ({"reverse": "yes"}, "reverse must be"),
        ]
        for p, message in cases:
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                bl.options(p)


class Declared(unittest.TestCase):
    def test_params(self):
        for key in ("first_edge", "first_face", "second_edge", "second_face", "continuity",
                    "first_tension", "second_tension", "reverse", "name"):
            self.assertIn(key, params.DECLARED[bl.OP])
        self.assertTrue(params.bare_number_allowed(bl.OP, "first_tension"))
        self.assertIn(bl.OP, bl.BLEND_HANDLERS)


if __name__ == "__main__":
    unittest.main()
