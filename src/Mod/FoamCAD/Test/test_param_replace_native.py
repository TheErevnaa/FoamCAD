"""ISSUE-31: registered parameters are mutable (PARAM.REPLACE, PARAM.UNREGISTER),
and re-binding a target to a new parameter unbinds the old one."""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.param.registry import registry_of  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class ParamReplaceUnregisterTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('ParamReplace')
        self.doc.UndoMode = 1
        box = self.doc.addObject('Part::Box', 'Block')
        box.Length, box.Width, box.Height = 100, 60, 10
        self.doc.recompute()
        self.regions = RegionTable()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=self.regions,
                             capabilities=CapabilityRegistry.from_csv())
        register_param(self.facade)
        self.ok('PARAM.REGISTER', name='Span', value=Quantity(100.0, 'mm'))
        self.ok('PARAM.REGISTER', name='Chord', formula='span * 0.5', dimension='length')
        self.ok('PARAM.BIND.PROPERTY', parameter='chord', object='Block', property='Width')

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def ok(self, op, **params):
        result = self.run_op(op, **params)
        self.assertTrue(result.succeeded, f"{op}: {result.message}")
        return result

    def rows(self):
        return {row['export_name']: row for row in self.facade.parameters()}

    def test_replace_a_formula_keeps_the_binding_and_regenerates(self):
        self.ok('PARAM.REPLACE', parameter='chord', formula='span * 0.4')
        row = self.rows()['chord']
        self.assertEqual(row['formula'], 'span * 0.4')
        self.assertAlmostEqual(row['value'], 40.0)
        self.ok('PARAM.REGENERATE', values={'span': 120.0})
        self.assertAlmostEqual(self.doc.getObject('Block').Width.Value, 48.0)

    def test_replace_frees_a_driven_parameter_then_sets_its_value(self):
        self.ok('PARAM.REPLACE', parameter='chord', formula='', value=Quantity(55.0, 'mm'))
        row = self.rows()['chord']
        self.assertFalse(row['formula'])
        self.assertAlmostEqual(row['value'], 55.0)
        self.ok('PARAM.REGENERATE', values={'chord': 52.0})
        self.assertAlmostEqual(self.doc.getObject('Block').Width.Value, 52.0)

    def test_cycle_is_refused_and_the_definition_kept(self):
        before = self.rows()
        result = self.run_op('PARAM.REPLACE', parameter='span', formula='chord * 2')
        self.assertFalse(result.succeeded)
        self.assertEqual(self.rows(), before)

    def test_unregister_is_refused_while_a_formula_reads_it(self):
        result = self.run_op('PARAM.UNREGISTER', parameter='span')
        self.assertFalse(result.succeeded)
        self.assertIn("Chord", result.message)
        self.ok('PARAM.UNREGISTER', parameter='chord')
        self.ok('PARAM.UNREGISTER', parameter='span')
        self.assertEqual(self.rows(), {})
        # The target keeps the value it holds; BUG-2484: binding chord (span * 0.5 = 50) applied it at setUp.
        self.assertAlmostEqual(self.doc.getObject('Block').Width.Value, 50.0)

    def test_rebinding_a_target_unbinds_the_previous_parameter(self):
        self.ok('PARAM.REGISTER', name='Width override', value=Quantity(30.0, 'mm'))
        result = self.ok('PARAM.BIND.PROPERTY', parameter='width_override', object='Block', property='Width')
        self.assertTrue(any("that binding is removed" in w for w in result.warnings), result.warnings)
        drivers = [p.export_name for p in registry_of(self.regions).parameters.values()
                   if p.binding.object_name == 'Block' and p.binding.target == 'Width']
        self.assertEqual(drivers, ['width_override'])
        self.ok('PARAM.REGENERATE', values={'span': 200.0, 'width_override': 35.0})
        self.assertAlmostEqual(self.doc.getObject('Block').Width.Value, 35.0)


if __name__ == '__main__':
    unittest.main()
