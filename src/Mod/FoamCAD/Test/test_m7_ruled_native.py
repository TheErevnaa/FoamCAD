# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 MD-A0056 (D-B040-1): Ruled Surface's Direction Reverse pairs the curves end to opposite end."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest`
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from foamcad.cad.surface_create import ruled  # noqa: E402

    V = FoamApp.Vector


class RuledDirection(unittest.TestCase):
    def curves(self):
        arch = Part.BSplineCurve()
        arch.interpolate([V(0, 0, 0), V(20, 0, 23), V(60, 0, 0)])
        return arch.toShape(), Part.LineSegment(V(0, 40, 10), V(60, 40, 10)).toShape()

    def test_reverse_twists_the_surface(self):
        lower, upper = self.curves()
        keep, info = ruled(lower, upper, "keep")
        flip, flipped = ruled(lower, upper, "reverse")
        self.assertEqual((info["align"], flipped["align"]), ("keep", "reverse"))
        self.assertGreater(abs(flip.Area - keep.Area), 1.0)
        ends = [{tuple(round(c, 6) for c in v.Point) for v in e.Vertexes} for e in flip.Edges]
        self.assertIn({(0, 0, 0), (60, 40, 10)}, ends)  # a ruling from the arch's start to the line's end
        auto, _ = ruled(lower, upper, "auto")
        self.assertAlmostEqual(auto.Area, keep.Area, places=6)

    def test_reverse_of_a_wire(self):
        lower, _ = self.curves()
        wire = Part.Wire([Part.LineSegment(V(0, 40, 0), V(30, 40, 5)).toShape(),
                          Part.LineSegment(V(30, 40, 5), V(60, 40, 0)).toShape()])
        keep, _ = ruled(lower, wire, "keep")
        flip, _ = ruled(lower, wire, "reverse")
        self.assertGreater(abs(flip.Area - keep.Area), 1.0)


if __name__ == "__main__":
    unittest.main()
