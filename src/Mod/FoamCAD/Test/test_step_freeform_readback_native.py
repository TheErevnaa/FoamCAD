"""BUG-095: STEP read-back judges freeform solids on meshes, not the BRep volume integral."""
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.publish.handlers import PublishError, _check_export  # noqa: E402


def trimmed_blade():
    """A twisted B-spline blade fused to a hub and trimmed by a cylinder, the
    way the quadcopter prop is built; its BRep volume reads ~0.1 % apart
    after a STEP round trip although the geometry is the same."""
    import Part
    V = FoamApp.Vector
    wires = []
    for i in range(8):
        r, a, c = 10 + 60 * i / 7, math.radians(30 * (1 - i / 7)), 18 * (1 - 0.6 * i / 7)
        pts = []
        for k in range(24):
            t = 2 * math.pi * k / 24
            x, z = 0.5 * c * math.cos(t), 0.06 * c * math.sin(t) * (1 + 0.3 * math.cos(t))
            pts.append(V(x * math.cos(a) - z * math.sin(a), r, x * math.sin(a) + z * math.cos(a)))
        curve = Part.BSplineCurve()
        curve.interpolate(pts, PeriodicFlag=True)
        wires.append(Part.Wire(curve.toShape()))
    blade = Part.makeLoft(wires, True, False)
    shape = blade.fuse(Part.makeCylinder(8, 8, V(0, 0, -4)))
    shape = shape.common(Part.makeCylinder(55, 40, V(0, 0, -20))).removeSplitter()
    shape = Part.Solid(shape.Solids[0])
    shape.scale(10)
    return shape


@unittest.skipIf(FoamApp is None, native_reason())
class StepFreeformReadbackTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("StepFreeformReadback")
        self.part = self.doc.addObject("Part::Feature", "Prop")
        self.part.Shape = trimmed_blade()
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def test_freeform_part_reads_back(self):
        path = os.path.join(self.dir, "prop.step")
        self.part.Shape.exportStep(path)
        import Part
        back = Part.read(path)
        self.assertGreater(abs(back.Volume - self.part.Shape.Volume), self.part.Shape.Volume * 2e-6,
                           "fixture no longer shows the BRep integral drift")
        evidence = _check_export("DOC.EXPORT.STEP", path, [self.part], {})
        self.assertEqual(evidence["roundtrip_volume_method"], "mesh")

    def test_wrong_freeform_file_is_still_refused(self):
        path = os.path.join(self.dir, "wrong.step")
        wrong = self.part.Shape.copy()
        wrong.scale(1.02)   # 6 % more volume
        wrong.exportStep(path)
        with self.assertRaisesRegex(PublishError, "did not read back as the model"):
            _check_export("DOC.EXPORT.STEP", path, [self.part], {})

    def test_analytic_part_keeps_the_strict_check(self):
        import Part
        box = self.doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(10, 10, 10)
        path = os.path.join(self.dir, "box.step")
        Part.makeBox(10, 10, 10.01).exportStep(path)   # 0.1 %: a mesh would pass it
        with self.assertRaisesRegex(PublishError, "did not read back as the model"):
            _check_export("DOC.EXPORT.STEP", path, [box], {})


if __name__ == "__main__":
    unittest.main()
