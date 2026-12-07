"""BUG-219: a refine that puts a face off its surface is dropped, with a warning.

Part's face uniter merges the two faces a common leaves either side of the
seam of a closed, non-periodic B-spline surface into one face on the
surface's extrapolation: a valid solid with the wrong volume (32 % on the
Porsche body). The loft here shows the same merge at 1.1e-4.
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402


def _volume(shape):
    return float(shape.copy().preciseVolume(1e-9)[0])


@unittest.skipIf(FoamApp is None, native_reason())
class NativeRefineVolumeTests(unittest.TestCase):
    def setUp(self):
        import Part
        V = FoamApp.Vector
        self.doc = FoamApp.newDocument('RefineVolumeTest')
        self.doc.UndoMode = 1
        wires = [Part.Wire(Part.Ellipse(V(0, 0, 0), 40, 20).toShape()),
                 Part.Wire(Part.Ellipse(V(0, 0, 100), 50, 25).toShape()),
                 Part.Wire(Part.Ellipse(V(10, 0, 200), 30, 15).toShape())]
        # Lateral face: a U-closed, non-periodic B-spline with its seam at +X.
        self.doc.addObject('Part::Feature', 'Loft').Shape = Part.makeLoft(wires, True, False)
        self.doc.addObject('Part::Feature', 'HalfX').Shape = Part.makeBox(200, 200, 400, V(0, -100, -100))
        # An open B-spline top split by a notch and fused back: a merge refine gets right.
        curve = Part.BSplineCurve()
        curve.interpolate([V(0, 0, 50), V(50, 0, 70), V(100, 0, 55), V(150, 0, 80), V(200, 0, 60)])
        profile = Part.Wire([curve.toShape(), Part.LineSegment(V(200, 0, 60), V(200, 0, 0)).toShape(),
                             Part.LineSegment(V(200, 0, 0), V(0, 0, 0)).toShape(),
                             Part.LineSegment(V(0, 0, 0), V(0, 0, 50)).toShape()])
        block = Part.Face(profile).extrude(V(0, 120, 0)).toNurbs()
        notch = Part.makeBox(40, 30, 200, V(70, 40, -50))
        self.doc.addObject('Part::Feature', 'Notched').Shape = block.cut(notch)
        self.doc.addObject('Part::Feature', 'Plug').Shape = block.common(notch)
        self.block_volume = _volume(block)
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_seam_crossing_refine_is_dropped_and_reported(self):
        loft, half = self.doc.getObject('Loft').Shape, self.doc.getObject('HalfX').Shape
        raw = loft.common(half)
        self.assertGreater(abs(_volume(raw.removeSplitter()) - _volume(raw)) / _volume(raw), 1e-5,
                           'fixture no longer reproduces the refine defect')
        result = self.run_op('CAD.BOOLEAN.COMMON', base='Loft', tool='HalfX', name='Out', refine=True)
        self.assertTrue(result.succeeded, result.message)
        out = self.doc.getObject('Out')
        # The refine is not in effect: dropped by the command, or skipped by Part's own check (BUG-2478 core patch).
        self.assertFalse(out.Refine and not getattr(out, 'RefineSkipped', False))
        self.assertLess(abs(_volume(out.Shape) - _volume(raw)) / _volume(raw), 1e-9)
        # The refine rules run in a fixed order (BUG-092 invalid, BUG-219 off surface, BUG-2164 tolerance) and the
        # first defect found is the one reported. On build 3 this refined common is also an invalid solid (848496 mm3
        # against 334450), so the invalid-shape rule names it first; what must hold is that it is dropped and said so.
        self.assertTrue(any('refining Out ' in w and 'kept the unrefined result' in w for w in result.warnings),
                        result.warnings)
        repair = [a.payload for a in result.artifacts if a.kind == 'boolean_repair']
        self.assertIn(repair[0]['strategy'], ('unrefined', 'unrefined_off_surface', 'unrefined_tolerance'))
        if repair[0]['strategy'] == 'unrefined_off_surface':
            self.assertEqual(len(repair[0]['faces_off_surface']), 1)

    def test_correct_freeform_refine_is_kept(self):
        result = self.run_op('CAD.BOOLEAN.FUSE', base='Notched', tool='Plug', name='Whole', refine=True)
        self.assertTrue(result.succeeded, result.message)
        whole = self.doc.getObject('Whole')
        self.assertTrue(whole.Refine)
        self.assertEqual(len(whole.Shape.Faces), 6)   # the split top is one face again
        self.assertLess(abs(_volume(whole.Shape) - self.block_volume) / self.block_volume, 1e-9)
        self.assertFalse(any('merged freeform faces' in w for w in result.warnings), result.warnings)


if __name__ == '__main__':
    unittest.main()
