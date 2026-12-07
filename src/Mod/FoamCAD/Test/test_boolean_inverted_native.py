"""BUG-093: booleans refuse an inside-out solid instead of returning its complement."""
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


@unittest.skipIf(FoamApp is None, native_reason())
class NativeInvertedBooleanTests(unittest.TestCase):
    def setUp(self):
        import Part
        self.doc = FoamApp.newDocument('InvertedBooleanTest')
        self.doc.UndoMode = 1
        self.doc.addObject('Part::Feature', 'Inside').Shape = Part.makeBox(40, 30, 20).reversed()
        tool = self.doc.addObject('Part::Box', 'Tool')
        tool.Length = tool.Width = tool.Height = 5
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_inverted_operand_is_refused_and_named(self):
        head = self.facade.head
        for op in ('CAD.BOOLEAN.CUT', 'CAD.BOOLEAN.COMMON'):
            result = self.run_op(op, base='Inside', tool='Tool', name='Out')
            self.assertFalse(result.succeeded)
            self.assertIn('Inside holds an inside-out solid', result.message)
            self.assertIsNone(self.doc.getObject('Out'))
        self.assertEqual(self.facade.head, head)

    def test_measure_reports_inverted_solids(self):
        result = self.run_op('CAD.MEASURE', target='Inside')
        props = next(a.payload for a in result.artifacts if a.kind == 'measurement')
        self.assertEqual(props['inverted_solids'], 1)
        self.assertTrue(props['is_valid'])   # the reason the guard exists

    def test_normal_boolean_still_commits(self):
        self.doc.addObject('Part::Box', 'Big')   # 10 mm cube; Tool takes a 5 mm corner
        self.doc.recompute()
        result = self.run_op('CAD.BOOLEAN.CUT', base='Big', tool='Tool', name='Notched')
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.doc.getObject('Notched').Shape.Volume, 1000 - 125, places=3)

    def test_invalid_refined_result_falls_back_to_unrefined(self):
        # BUG-092: refine can turn a valid boolean result invalid; keep the unrefined one.
        from unittest import mock
        from foamcad.cad import handlers
        # Import the modules that bind _recompute by name before patching it: the commit's
        # refresh hook imports cfd (and prep) lazily, and inside the patch they would keep
        # the fake for the rest of the session (41 later native failures, BUG-219 round).
        import foamcad.cfd.handlers, foamcad.prep.handlers  # noqa: F401,E401
        # The same for partdesign (the commit hook imports it) and datum_ops: every datum
        # goes through them, so a bound fake failed 38 later datum tests (datum-tool-20261015).
        import foamcad.cad.partdesign, foamcad.cad.datum_ops  # noqa: F401,E401
        GeometryError = handlers.GeometryError
        real = handlers._recompute

        def refine_breaks(ctx, obj):
            real(ctx, obj)
            if getattr(obj, 'Refine', False):
                raise GeometryError('produced an invalid shape')

        self.doc.addObject('Part::Box', 'Big')
        self.doc.recompute()
        with mock.patch.object(handlers, '_recompute', refine_breaks):
            result = self.run_op('CAD.BOOLEAN.CUT', base='Big', tool='Tool', name='Notched', refine=True)
        self.assertTrue(result.succeeded, result.message)
        notched = self.doc.getObject('Notched')
        self.assertFalse(notched.Refine)
        self.assertAlmostEqual(notched.Shape.Volume, 1000 - 125, places=3)
        self.assertTrue(any('kept the unrefined result' in w for w in result.warnings))


if __name__ == '__main__':
    unittest.main()
