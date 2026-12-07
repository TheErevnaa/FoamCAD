"""BUG-220: an invalid boolean result that ShapeFix repairs is committed, with a warning.

The Porsche BODY_Skin_Closed x BODY_Underside common is one solid whose shell
cannot be oriented ("Unorientable shape"); ShapeFix makes it valid and the
volume closure against the operands holds (3.75e-7). The fixture here is a
box whose shell has one face reversed: invalid, and ShapeFix repairs it. It
stands in for the OCCT result through the merge-gap boolean, whose
``fuzzy_boolean.compute`` is the one place both the feature and the fallback
take the raw result from.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad import fuzzy_boolean  # noqa: E402


def _misoriented_box():
    """A 10 mm box solid with one face reversed against its neighbours."""
    import Part
    box = Part.makeBox(10, 10, 10)
    faces = list(box.Faces)
    faces[0] = faces[0].reversed()
    return Part.Solid(Part.Shell(faces))


class _Unfixable:
    """An invalid result ShapeFix cannot repair: fix() leaves it invalid."""

    def __init__(self, shape):
        self._shape = shape

    def __getattr__(self, name):
        return getattr(self._shape, name)

    def isValid(self):  # noqa: N802 - Part API
        return False

    def copy(self):
        return self

    def fix(self, *_args):
        return False


@unittest.skipIf(FoamApp is None, native_reason())
class NativeShapeFixFallbackTests(unittest.TestCase):
    def setUp(self):
        import Part
        self.doc = FoamApp.newDocument('ShapeFixFallbackTest')
        self.graph = RevisionGraph()
        self.doc.UndoMode = 1
        self.doc.addObject('Part::Feature', 'A').Shape = Part.makeBox(10, 10, 10)
        self.doc.addObject('Part::Feature', 'B').Shape = Part.makeBox(10, 10, 10, FoamApp.Vector(5, 0, 0))
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_fixture_is_invalid_and_fixable(self):
        shape = _misoriented_box()
        self.assertFalse(shape.isValid(), 'fixture no longer reproduces an invalid result')
        fixed = shape.copy()
        fixed.fix(1e-7, 1e-7, 1e-3)
        self.assertTrue(fixed.isValid())

    def test_invalid_result_is_repaired_non_parametric_and_reported(self):
        head = self.facade.head
        with mock.patch.object(fuzzy_boolean, 'compute', lambda *a, **k: _misoriented_box()):
            result = self.run_op('CAD.BOOLEAN.COMMON', base='A', tool='B', name='Out', merge_gap=Quantity(0.001, 'mm'))
        self.assertTrue(result.succeeded, result.message)
        self.assertNotEqual(self.facade.head, head)
        out, raw = self.doc.getObject('Out'), self.doc.getObject('Out_Raw')
        self.assertEqual(out.TypeId, 'Part::Feature')       # non-parametric
        self.assertTrue(out.Shape.isValid())
        self.assertEqual(len(out.Shape.Solids), 1)
        self.assertAlmostEqual(out.Shape.Volume, 1000.0, places=6)
        self.assertIsNotNone(raw)
        self.assertEqual(raw.TypeId, 'Part::Feature')
        self.assertFalse(raw.Shape.isValid())                # the raw result, kept as it was
        self.assertFalse(raw.Visibility)
        warning = [w for w in result.warnings if 'ShapeFix repaired' in w]
        self.assertEqual(len(warning), 1, result.warnings)
        self.assertIn('NON-parametric', warning[0])
        self.assertIn('Out_Raw', warning[0])
        repair = [a.payload for a in result.artifacts if a.kind == 'boolean_repair']
        self.assertEqual(repair[0]['strategy'], 'shapefix')
        self.assertEqual(repair[0]['raw'], 'Out_Raw')
        self.assertFalse(repair[0]['parametric'])
        self.assertIn('Out', self.graph.get(self.facade.head).body_inventory)
        created = {ref.identifier for ref in result.created}
        self.assertTrue({'Out', 'Out_Raw'} <= created, created)

    def test_unfixable_result_still_refuses_cleanly(self):
        head = self.facade.head
        with mock.patch.object(fuzzy_boolean, 'compute', lambda *a, **k: _Unfixable(_misoriented_box())):
            result = self.run_op('CAD.BOOLEAN.COMMON', base='A', tool='B', name='Out', merge_gap=Quantity(0.001, 'mm'))
        self.assertFalse(result.succeeded)
        self.assertIn('Also tried: ShapeFix on the invalid result', result.message)
        self.assertEqual(self.facade.head, head)
        self.assertIsNone(self.doc.getObject('Out'))
        self.assertIsNone(self.doc.getObject('Out_Raw'))

    def test_valid_result_is_never_touched(self):
        result = self.run_op('CAD.BOOLEAN.COMMON', base='A', tool='B', name='Out')
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.doc.getObject('Out').TypeId, 'Part::Common')
        self.assertIsNone(self.doc.getObject('Out_Raw'))
        self.assertFalse(any(a.kind == 'boolean_repair' for a in result.artifacts))
        self.assertFalse(any('ShapeFix' in w for w in result.warnings), result.warnings)


if __name__ == '__main__':
    unittest.main()
