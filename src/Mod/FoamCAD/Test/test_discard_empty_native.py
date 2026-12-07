"""Canceling a drawing may remove only an empty, unreferenced sketch."""
import sys
import unittest
from pathlib import Path
from uuid import uuid4
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
from foamcad.facade import Facade, Command, Actor, Source
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.cad.handlers import register_all


@unittest.skipIf(FoamApp is None, native_reason())
class NativeDiscardEmptyTests(unittest.TestCase):
    def setUp(self):
        import Sketcher
        self.doc = FoamApp.newDocument('DiscardEmptyTest')
        self.doc.UndoMode = 1
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Draft')
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def discard(self, name='Draft'):
        return self.facade.execute(Command('CAD.SKETCH.DISCARD_EMPTY', Actor.USER,
            Source.GUI, self.facade.head, uuid4().hex, {'object': name}))

    def test_empty_discard_records_deletion_and_native_undo_restores(self):
        result = self.discard()
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([item.identifier for item in result.deleted], ['Draft'])
        self.assertIsNone(self.doc.getObject('Draft'))
        self.assertEqual(len(self.facade.journal), 1)
        self.doc.undo()
        restored = self.doc.getObject('Draft')
        self.assertIsNotNone(restored)
        self.assertEqual(restored.GeometryCount, 0)

    def test_geometry_is_never_discarded(self):
        import Part
        self.sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0),
                                                 FoamApp.Vector(10, 0, 0)), False)
        self.doc.recompute()
        head = self.facade.head
        result = self.discard()
        self.assertFalse(result.succeeded)
        self.assertEqual(self.facade.head, head)
        self.assertEqual(self.doc.getObject('Draft').GeometryCount, 1)

    def test_constraints_are_never_discarded(self):
        import Part
        import Sketcher
        self.sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0),
                                                 FoamApp.Vector(10, 0, 0)), True)
        self.sketch.addConstraint(Sketcher.Constraint('Horizontal', 0))
        self.doc.recompute()
        result = self.discard()
        self.assertFalse(result.succeeded)
        self.assertEqual(self.doc.getObject('Draft').ConstraintCount, 1)

    def test_empty_sketch_with_dependency_is_preserved(self):
        link = self.doc.addObject('App::FeaturePython', 'Consumer')
        link.addProperty('App::PropertyLink', 'Source')
        link.Source = self.sketch
        result = self.discard()
        self.assertFalse(result.succeeded)
        self.assertEqual(link.Source, self.doc.getObject('Draft'))

    def test_non_sketch_object_is_preserved(self):
        box = self.doc.addObject('Part::Box', 'Box')
        self.doc.recompute()
        volume = box.Shape.Volume
        result = self.discard('Box')
        self.assertFalse(result.succeeded)
        self.assertAlmostEqual(box.Shape.Volume, volume)


if __name__ == '__main__':
    unittest.main()
