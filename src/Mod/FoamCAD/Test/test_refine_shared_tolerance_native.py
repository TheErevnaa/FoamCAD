"""BUG-092: refine must not write tolerances into shapes it shares with other objects.

FoamCAD's refine rebuilt merged faces from the input's own edges and ran ShapeFix
on them, raising vertex tolerances in place on TShapes shared with the boolean's
operands and every upstream feature. A rolled-back boolean left the model poisoned:
later booleans on untouched objects returned nothing. Refine now works on a copy,
so its result shares no topology with its input.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()


def _shared_vertices(a, b):
    return sum(1 for v in a.Vertexes for w in b.Vertexes if v.isPartner(w))


@unittest.skipIf(FoamApp is None, native_reason())
class NativeRefineSharedToleranceTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('RefineSharedTolerance')

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def boxes(self):
        a = self.doc.addObject('Part::Box', 'A')
        b = self.doc.addObject('Part::Box', 'B')
        b.Placement.Base = FoamApp.Vector(5, 0, 0)   # coplanar faces: refine has work to do
        self.doc.recompute()
        return a, b

    def test_remove_splitter_result_shares_no_topology(self):
        a, b = self.boxes()
        raw = a.Shape.fuse(b.Shape)
        self.assertGreater(_shared_vertices(raw, a.Shape), 0)   # the boolean itself shares
        refined = raw.removeSplitter()
        self.assertEqual(len(refined.Faces), 6)
        self.assertEqual(_shared_vertices(refined, raw), 0)
        self.assertEqual(_shared_vertices(refined, a.Shape), 0)

    def test_refined_boolean_feature_leaves_operands_untouched(self):
        a, b = self.boxes()
        before = [v.Tolerance for v in a.Shape.Vertexes]
        fuse = self.doc.addObject('Part::Fuse', 'F')
        fuse.Base, fuse.Tool, fuse.Refine = a, b, True
        self.doc.recompute()
        self.assertTrue(fuse.Shape.isValid())
        self.assertEqual(len(fuse.Shape.Faces), 6)
        self.assertEqual(_shared_vertices(fuse.Shape, a.Shape), 0)
        self.assertEqual([v.Tolerance for v in a.Shape.Vertexes], before)

    def test_refine_keeps_element_names(self):
        a, b = self.boxes()
        fuse = self.doc.addObject('Part::Fuse', 'F')
        fuse.Base, fuse.Tool, fuse.Refine = a, b, True
        self.doc.recompute()
        self.assertTrue(fuse.Shape.ElementMapSize > 0)


if __name__ == '__main__':
    unittest.main()
