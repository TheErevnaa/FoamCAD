"""BUG-013: a Draft pattern takes the name it was given, in the session's document."""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Not a bare `import FoamApp`: see _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.cad.handlers import register_all


@unittest.skipIf(FoamApp is None, native_reason())
class NativePatternNameTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('PatternNameTest')
        self.doc.UndoMode = 1
        tool = self.doc.addObject('Part::Cylinder', 'BoltTool')
        tool.Radius, tool.Height = 6, 15
        tool.Placement.Base = FoamApp.Vector(70, 0, 0)
        self.doc.recompute()
        # Another document is active, as when an MCP session edits a background document.
        self.other = FoamApp.newDocument('PatternNameOther')
        FoamApp.setActiveDocument(self.other.Name)
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        FoamApp.closeDocument(self.other.Name)

    def execute(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def test_a_circular_pattern_is_found_by_its_name(self):
        result = self.execute('CAD.PATTERN.CIRCULAR', base='BoltTool', count=8,
                              angle=Quantity(360, 'deg'), axis='Z', name='BoltPattern')
        self.assertTrue(result.succeeded, result.message)
        pattern = self.doc.getObject('BoltPattern')
        self.assertIsNotNone(pattern, [o.Name for o in self.doc.Objects])
        self.assertEqual(self.other.Objects, [])
        self.assertAlmostEqual(pattern.Shape.Volume, 8 * self.doc.BoltTool.Shape.Volume, places=3)

    def test_a_linear_pattern_is_found_by_its_name(self):
        result = self.execute('CAD.PATTERN.LINEAR', base='BoltTool', count=3,
                              spacing=Quantity(20, 'mm'), axis='X', name='Row')
        self.assertTrue(result.succeeded, result.message)
        row = self.doc.getObject('Row')
        self.assertIsNotNone(row, [o.Name for o in self.doc.Objects])
        self.assertEqual(self.other.Objects, [])
        self.assertAlmostEqual(row.Shape.Volume, 3 * self.doc.BoltTool.Shape.Volume, places=3)


if __name__ == '__main__':
    unittest.main()
