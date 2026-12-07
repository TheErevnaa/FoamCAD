# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4265 (PLAN-027 step 11): Pull Cylindrical +1 on M8's tube bore (R15) gave dV -27,608 where the R15-R16 band
is at most 20,164: the cut tool was the whole new-radius cylinder, so the branch pipes standing into the bore were
removed with it. A bore wall with openings now grows by its own skin, as a boss does (BUG-3792). Run under FoamCADCmd.
"""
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


class BoreKeepsWhatStandsInIt(unittest.TestCase):
    def test_growing_the_bore_keeps_the_branch_stub(self):
        v = FoamApp.Vector
        tube = Part.makeCylinder(25, 100).cut(Part.makeCylinder(15, 100))
        stub = Part.makeCylinder(4, 30, v(5, 0, 50), v(1, 0, 0))
        hole = Part.makeCylinder(2, 40, v(0, 0, 50), v(1, 0, 0))
        shape = tube.fuse(stub).cut(hole).removeSplitter()
        index = next(i for i, f in enumerate(shape.Faces, 1)
                     if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 15) < 1e-9)
        inside = Part.makeCylinder(14.99, 100)
        kept = shape.common(inside).Volume
        self.assertGreater(kept, 100.0)  # the stub stands into the bore

        result = stack.compute_pull_cylindrical(shape, ["Face%d" % index], 1.0)

        self.assertEqual(len(result.Solids), 1)
        self.assertTrue(result.isValid())
        self.assertAlmostEqual(result.common(inside).Volume, kept, delta=1e-3 * kept)
        band = shape.common(Part.makeCylinder(16, 100).cut(Part.makeCylinder(15, 100))).Volume
        self.assertLess(shape.Volume - result.Volume, band)  # the stub's wall through the band stays


if __name__ == "__main__":
    unittest.main()
