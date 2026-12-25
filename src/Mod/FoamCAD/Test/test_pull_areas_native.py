# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4736: a Pull that joins or cuts uses up only the picked area; the sketch's other areas stay shown."""
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from foamcad.cad.handlers import register_all
    from foamcad.capability import CapabilityRegistry
    from foamcad.direct.handlers import register_all as register_direct
    from foamcad.facade import Actor, Command, Facade, Quantity, Source
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable


def rectangle(sketch, x0, y0, x1, y1):
    pts = [FoamApp.Vector(*p, 0) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    for a, b in zip(pts, pts[1:] + pts[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))


class PullAreas(unittest.TestCase):
    """A 10 x 10 x 10 box; a sketch on its bottom plane with areas of 40 (against the box), 50 and 60 mm2."""

    def setUp(self):
        self.doc = FoamApp.newDocument('PullAreas')
        self.doc.UndoMode = 1
        self.model = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
        register_all(self.model)
        register_direct(self.model)
        self.runop('CAD.PRIMITIVE.CREATE', kind='box', name='Box',
                   **{key: Quantity(10.0, 'mm') for key in ('length', 'width', 'height')})
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
        rectangle(self.sketch, 10, 0, 14, 10)
        rectangle(self.sketch, 30, 0, 35, 10)
        rectangle(self.sketch, 50, 0, 56, 10)
        self.doc.recompute()
        self.runop('CAD.SKETCH.REGION.SYNC', source='Sketch')
        self.surface = self.doc.Sketch_Surface

    def tearDown(self):
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)

    def runop(self, operation, **params):
        result = self.model.execute(Command(operation, Actor.USER, Source.GUI, self.model.head, uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return result

    def pull(self, obj, area, distance=5, **params):
        face = next(i for i, f in enumerate(obj.Shape.Faces, 1) if abs(f.Area - area) < 1e-6)
        result = self.runop('DIRECT.PULL.PLANAR', base=obj.Name, faces=[face],
                            distance=Quantity(float(distance), 'mm'), **params)
        return self.doc.getObject(result.created[-1].identifier)

    def shown(self, doc=None):
        """Areas of the shown surfaces."""
        return sorted(round(f.Area, 6) for o in (doc or self.doc).Objects
                      if o.isDerivedFrom('Part::Feature') and not o.isDerivedFrom('Part::Part2DObject')
                      and o.Visibility and not o.Shape.Solids for f in o.Shape.Faces)

    def left(self):
        return next(o for o in self.doc.Objects if hasattr(o, 'UsedAreas') and o.Visibility)

    def test_a_join_keeps_the_other_areas_until_all_are_used(self):
        solid = self.pull(self.surface, 40)
        self.assertAlmostEqual(solid.Shape.Volume, 1200)
        self.assertEqual(self.shown(), [50, 60])
        self.pull(self.left(), 50, result_policy='new_body')
        self.assertEqual(self.shown(), [50, 60])  # a New body keeps its area, as before
        rest = self.left()
        self.pull(rest, 60, result_policy='new_body')
        self.assertEqual(len(rest.Shape.Faces), 2)

    def test_undo_and_redo(self):
        self.pull(self.surface, 40)
        self.doc.undo()
        self.assertEqual(self.shown(), [40, 50, 60])
        self.doc.redo()
        self.assertEqual(self.shown(), [50, 60])

    def test_a_cut_keeps_the_other_areas(self):
        rectangle(self.sketch, 2, 2, 5, 5)
        self.doc.recompute()
        self.runop('CAD.SKETCH.REGION.SYNC', source='Sketch')
        solid = self.pull(self.surface, 9, result_policy='cut', target_body='Box')
        self.assertAlmostEqual(solid.Shape.Volume, 955)
        self.assertEqual(self.shown(), [40, 50, 60])

    def test_a_single_area_is_used_up_as_before(self):
        plate = self.doc.addObject('Part::Feature', 'Plate')
        plate.Shape = Part.makePlane(4, 10, FoamApp.Vector(-4, 0, 0))
        self.doc.recompute()
        before = len(self.doc.Objects)
        self.pull(plate, 40)
        self.assertEqual(len(self.doc.Objects), before + 1)
        self.assertFalse(plate.Visibility)

    def test_the_areas_left_follow_the_sketch(self):
        solid = self.pull(self.surface, 40)
        rectangle(self.sketch, 70, 0, 77, 10)  # a new area
        self.doc.recompute()
        self.assertEqual(self.shown(), [50, 60, 70])
        self.assertAlmostEqual(solid.Shape.Volume, 1200)
        sync = self.runop('CAD.SKETCH.REGION.SYNC', source='Sketch')
        named = [a.payload.get('result') for a in sync.artifacts if a.kind == 'sketch_region_sync']
        if named:  # the shown areas are what the GUI selects, not the hidden surface
            self.assertEqual(named, [self.left().Name])
        self.assertEqual(self.shown(), [50, 60, 70])

    def test_save_and_reopen(self):
        self.pull(self.surface, 40)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'areas.foamcad')
            self.doc.saveAs(path)
            FoamApp.closeDocument(self.doc.Name)
            doc = FoamApp.openDocument(path)
            doc.recompute()
            self.assertEqual(self.shown(doc), [50, 60])
            self.assertTrue(all(o.isValid() for o in doc.Objects))
            FoamApp.closeDocument(doc.Name)


if __name__ == '__main__':
    unittest.main()
