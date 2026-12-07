"""BUG-2164: a refine that inflates edge tolerances is dropped, with a warning.

On a body swept round an ellipse, refining a cut (two duct intakes through the
floor duct of the pavilion walkway) leaves edges with a 1.5 km tolerance. The
solid still passes isValid(), but STEP write/read rebuilds those edges wrongly,
so DOC.EXPORT.STEP refuses the body.
"""
import math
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
from foamcad.cad.handlers import register_all, _max_tolerance  # noqa: E402

A, B = 50000.0, 25000.0


def _sweep(pts):
    import Part
    V = FoamApp.Vector
    vs = [V(A + u, 0, z) for u, z in pts]
    path = Part.Wire([Part.Ellipse(V(0, 0, 0), A, B).toShape()])
    return path.makePipeShell([Part.makePolygon(vs + [vs[0]])], True, True)


def _intake(t):
    import Part
    V = FoamApp.Vector
    p = V(A * math.cos(t), B * math.sin(t), 0)
    tan = V(-A * math.sin(t), B * math.cos(t), 0)
    tan.normalize()
    box = Part.makeBox(3400.0, 600.0, 300.0)
    box.translate(V(0, -300.0, -400.0))
    turn = FoamApp.Rotation(V(0, 0, 1), math.degrees(math.atan2(-tan.x, tan.y)))
    box.Placement = FoamApp.Placement(p, turn).multiply(box.Placement)
    return box


@unittest.skipIf(FoamApp is None, native_reason())
class NativeRefineToleranceTests(unittest.TestCase):
    def setUp(self):
        import Part
        self.doc = FoamApp.newDocument('RefineToleranceTest')
        self.doc.UndoMode = 1
        outer = _sweep([(-2700, -500), (2700, -500), (3100, 2200), (0, 3900), (-3100, 2200)])
        inner = _sweep([(-2600, 0), (2600, 0), (3000, 2150), (0, 3780), (-3000, 2150)])
        duct = _sweep([(-300, -400), (300, -400), (300, -100), (-300, -100)])
        self.shell = outer.cut(inner).cut(duct)
        self.intakes = Part.Compound([_intake(math.pi / 2), _intake(3 * math.pi / 2)])
        self.doc.addObject('Part::Feature', 'Shell').Shape = self.shell
        self.doc.addObject('Part::Feature', 'Intakes').Shape = self.intakes
        self.doc.addObject('Part::Feature', 'Block').Shape = Part.makeBox(100, 100, 100)
        self.doc.addObject('Part::Feature', 'Notch').Shape = Part.makeBox(20, 100, 20, FoamApp.Vector(40, 0, 80))
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_tolerance_inflating_refine_is_dropped_and_reported(self):
        native = _max_tolerance(self.shell.cut(self.intakes).removeSplitter())
        result = self.run_op('CAD.BOOLEAN.CUT', base='Shell', tool='Intakes', name='Out', refine=True)
        self.assertTrue(result.succeeded, result.message)
        out = self.doc.getObject('Out')
        self.assertLess(_max_tolerance(out.Shape), 1.0)
        self.assertGreater(native, 1000.0, 'fixture no longer reproduces the refine defect')
        # The refine is not in effect: dropped by the command, or skipped by Part's own check (BUG-2478 core patch).
        self.assertFalse(out.Refine and not getattr(out, 'RefineSkipped', False))
        # The refine rules run in a fixed order (BUG-092 invalid, BUG-219 off surface, BUG-2164 tolerance) and the
        # first defect found is the one reported. On build 3 this refine also merges 3 faces past a seam, so the
        # off-surface rule can name it first; what must hold is that it is dropped and said so.
        self.assertTrue(any('refining Out ' in w and 'kept the unrefined result' in w for w in result.warnings),
                        result.warnings)
        repair = [a.payload for a in result.artifacts if a.kind == 'boolean_repair']
        self.assertIn(repair[0]['strategy'], ('unrefined', 'unrefined_off_surface', 'unrefined_tolerance'))
        if repair[0]['strategy'] == 'unrefined_tolerance':
            self.assertGreater(repair[0]['refined_max_tolerance_mm'], 1000.0)

    def test_ordinary_refine_is_kept(self):
        result = self.run_op('CAD.BOOLEAN.CUT', base='Block', tool='Notch', name='Cut', refine=True)
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(self.doc.getObject('Cut').Refine)
        self.assertFalse(any('raised its largest edge tolerance' in w for w in result.warnings), result.warnings)


if __name__ == '__main__':
    unittest.main()
