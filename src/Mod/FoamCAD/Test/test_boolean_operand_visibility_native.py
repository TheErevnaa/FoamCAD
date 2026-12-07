"""ISSUE-31: booleans hide their operands; CAD.INTERFERENCE is the probe that does not.

The airliner benchmark used COMMON booleans as validation probes and found the
model parts hidden afterwards. That is the boolean contract, the same for stock
Part booleans (ViewProviderBoolean) and FoamCAD's CAD.BOOLEAN.* (the handler
hides the operands it consumes). A probe that must leave the model untouched is
CAD.INTERFERENCE: it reports the pairwise common volume and creates nothing.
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


@unittest.skipIf(FoamApp is None, native_reason())
class BooleanOperandVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('OperandVisibility')
        self.doc.UndoMode = 1
        for name, x in (('Wing', 0), ('Spar', 15)):
            box = self.doc.addObject('Part::Box', name)
            box.Length, box.Width, box.Height = 20, 10, 10
            box.Placement.Base = FoamApp.Vector(x, 0, 0)
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_interference_probe_leaves_the_model_shown_and_unchanged(self):
        names = {o.Name for o in self.doc.Objects}
        result = self.run_op('CAD.INTERFERENCE', {'targets': ['Wing', 'Spar']})
        self.assertTrue(result.succeeded, result.message)
        pair = result.artifacts[0].payload['pairs'][0]
        self.assertAlmostEqual(pair['common_volume_mm3'], 5 * 10 * 10, places=6)
        self.assertEqual({o.Name for o in self.doc.Objects}, names)
        self.assertTrue(self.doc.getObject('Wing').Visibility)
        self.assertTrue(self.doc.getObject('Spar').Visibility)

    def test_common_boolean_hides_its_operands_like_stock_part_booleans(self):
        result = self.run_op('CAD.BOOLEAN.COMMON', {'base': 'Wing', 'tool': 'Spar', 'name': 'Overlap'})
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.doc.getObject('Overlap').Shape.Volume, 500, places=6)
        self.assertFalse(self.doc.getObject('Wing').Visibility)
        self.assertFalse(self.doc.getObject('Spar').Visibility)


if __name__ == '__main__':
    unittest.main()
