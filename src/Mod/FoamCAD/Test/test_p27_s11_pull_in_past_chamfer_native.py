# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4278 family (PLAN-027 step 11 lane A, run-7 flag m7ch3 Face4 -2): an end face pulled in past its chamfer.

The trimmed region (BUG-3764) accepted only pieces whose faces lie on the moved plane or on a direct neighbour of
the pulled face. Past a 1 mm chamfer the region beyond the moved plane is also bounded by the shaft wall, a
neighbour of the chamfer, so the pull fell back to the slab and left a ring of the end standing round a pocket
(dV = end area x d). Walls running along the pull now count: the end moves in and the part gets shorter. A boss
pushed into its plate (the plate top lies across the pull) stays a pocket. Run under FoamCADCmd.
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
    from foamcad.direct import stack


def _top(shape, z):
    return "Face%d" % next(n for n, f in enumerate(shape.Faces, 1)
                           if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - z) < 1e-6)


class PullInPastChamferTests(unittest.TestCase):
    def test_shaft_end_in_past_its_chamfer(self):
        shaft = Part.makeCylinder(10, 40)
        body = shaft.makeChamfer(1.0, [e for e in shaft.Edges if abs(e.CenterOfMass.z - 40) < 1e-6
                                       and type(e.Curve).__name__ == "Circle"])
        result = stack.compute_pull_planar(body, [_top(body, 40)], -2.0)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        # the chamfer ring and the 1 mm of shaft under it go: a plain r 10 shaft 38 long, no rim
        self.assertAlmostEqual(result.Volume, math.pi * 100.0 * 38.0, delta=1e-3)
        self.assertAlmostEqual(result.BoundBox.ZMax, 38.0, delta=1e-6)
        self.assertEqual(len(result.Faces), 3)

    def test_inside_the_chamfer_is_unchanged(self):
        shaft = Part.makeCylinder(10, 40)
        body = shaft.makeChamfer(1.0, [e for e in shaft.Edges if abs(e.CenterOfMass.z - 40) < 1e-6
                                       and type(e.Curve).__name__ == "Circle"])
        result = stack.compute_pull_planar(body, [_top(body, 40)], -0.5)
        # the frustum r 9..10 over the top 0.5 mm goes; the chamfer stays, shortened
        self.assertAlmostEqual(body.Volume - result.Volume, math.pi * 0.5 * (81 + 9.5 ** 2 + 9 * 9.5) / 3, delta=1e-3)

    def test_boss_pushed_into_its_plate_is_a_pocket(self):
        plate = Part.makeBox(40, 40, 10)
        boss = Part.makeCylinder(5, 4, FoamApp.Vector(20, 20, 10))
        body = plate.fuse(boss).removeSplitter()
        result = stack.compute_pull_planar(body, [_top(body, 14)], -6.0)
        self.assertTrue(result.isValid())
        self.assertAlmostEqual(result.BoundBox.ZMax, 10.0, delta=1e-6)       # the plate top is still there
        self.assertAlmostEqual(body.Volume - result.Volume, math.pi * 25.0 * 6.0, delta=1e-3)


if __name__ == '__main__':
    unittest.main()
