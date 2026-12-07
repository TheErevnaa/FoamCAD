# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4256 (PLAN-027 audit-8 W1b-2): the w14:19 two-rail sweep in the 30 deg X + 20 deg Z frame failed with
StdFail_NotDone while aligned, X-only and Z-only tilts built it. Rotation(chord, span) of two directions parallel
up to round-off gave a NaN angle at the last station; that section broke the loft. Run under FoamCADCmd.
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.cad import sweep_two_rail


def _frame(ax, az):
    a, z = math.radians(ax), math.radians(az)
    rx = [[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]]
    rz = [[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]]
    return [[sum(rz[i][k] * rx[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _spline(rot, shift, points):
    curve = Part.BSplineCurve()
    curve.interpolate([FoamApp.Vector(*[sum(rot[i][k] * q[k] for k in range(3)) + (shift if i == 0 else 0)
                                        for i in range(3)]) for q in points])
    return curve.toShape()


class TiltedSweep2Tests(unittest.TestCase):
    def test_every_frame_builds_the_same_surface(self):
        areas = []
        for ax, az, shift in ((0, 0, 0), (30, 0, 300), (0, 20, 300), (30, 20, 300)):
            rot = _frame(ax, az)
            rail1 = _spline(rot, shift, [(0, 100, 0), (10, 102, 5), (20, 100, 10)])
            rail2 = _spline(rot, shift, [(0, 120, 0), (10, 122, 5), (20, 120, 10)])
            profile = Part.Wire(_spline(rot, shift, [(0, 100, 0), (0, 110, 4), (0, 120, 0)]))
            surface, _report = sweep_two_rail.sweep2(profile, rail1, rail2, 33, 0.01)
            areas.append(surface.Area)
        for area in areas:
            self.assertAlmostEqual(area, areas[0], delta=1e-3)

    def test_turn_of_parallel_and_opposite_directions(self):
        v = FoamApp.Vector
        self.assertAlmostEqual(sweep_two_rail._turn(FoamApp, v(1, 2, 3), v(2, 4, 6.0000000000001)).Angle, 0.0)
        flip = sweep_two_rail._turn(FoamApp, v(0, 0, 1), v(0, 0, -2))
        self.assertAlmostEqual(flip.Angle, math.pi)
        self.assertLess((flip.multVec(v(0, 0, 1)) - v(0, 0, -1)).Length, 1e-12)


if __name__ == "__main__":
    unittest.main()
