# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3941 (PLAN-027 step 11 lane A): a pattern of a surface body.

Linear and Circular Pattern of K15_surface were refused with "the pattern copies could not be fused into one valid
solid": the copies of a surface were sent to the solid fuse. They are now kept side by side. Run under FoamCADCmd.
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
    from foamcad.cad import pattern_ext



class SurfacePatternTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("SurfacePattern")

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def _pattern(self, shape, spec):
        base = self.doc.addObject("Part::Feature", "Sheet")
        base.Shape = shape
        obj = self.doc.addObject("Part::FeaturePython", "Pattern")
        pattern_ext.ShapePattern.setup(obj, base, spec)
        self.doc.recompute()
        return obj

    def test_a_linear_pattern_of_a_sheet_keeps_every_copy(self):
        sheet = Part.Face(Part.makePolygon([FoamApp.Vector(*p) for p in
                                            ((0, 0, 0), (40, 0, 0), (40, 30, 0), (0, 30, 0), (0, 0, 0))]))
        obj = self._pattern(sheet, {"kind": "linear", "direction": [1, 0, 0], "count": 3, "spacing": 50.0})
        self.assertNotIn("Invalid", obj.State)
        self.assertEqual(len(obj.Shape.Faces), 3)
        self.assertAlmostEqual(obj.Shape.Area, 3 * 1200.0, places=6)
        self.assertAlmostEqual(obj.Shape.BoundBox.XMax, 140.0, places=6)

    def test_a_solid_pattern_still_fuses(self):
        obj = self._pattern(Part.makeBox(10, 10, 10),
                            {"kind": "linear", "direction": [1, 0, 0], "count": 2, "spacing": 5.0})
        self.assertEqual(len(obj.Shape.Solids), 1)
        self.assertAlmostEqual(obj.Shape.Volume, 1500.0, places=6)


if __name__ == "__main__":
    unittest.main()
