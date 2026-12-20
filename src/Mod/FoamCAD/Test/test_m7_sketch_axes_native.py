# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B023-4: CAD.SKETCH.CONSTRAINT.ADD names the sketch axes (-1 horizontal, -2 vertical) for point_on_object
and the origin (-1, other_point 1) for coincident, as the GUI tools pick them."""
import sys
import types
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest`
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for _name in tuple(sys.modules):
            if _name == 'foamcad' or _name.startswith('foamcad.'):
                del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree is loaded
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402
    import Sketcher  # noqa: E402

    V = FoamApp.Vector


class SketchAxisConstraintTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("M7A15" + uuid4().hex[:6])
        self.addCleanup(lambda: FoamApp.closeDocument(self.doc.Name))
        self.doc.UndoMode = 1
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)
        register_families(self.facade)
        self.sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        self.sketch.addGeometry(Part.LineSegment(V(5, 3, 0), V(25, 9, 0)))
        self.doc.recompute()

    def add(self, **params):
        return self.facade.execute(Command("CAD.SKETCH.CONSTRAINT.ADD", Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, dict(sketch="Sketch", geometry=0, **params)))

    def test_end_of_a_line_onto_the_vertical_axis(self):
        result = self.add(constraint="point_on_object", point=2, other_geometry=-2)
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.sketch.Geometry[0].EndPoint.x, 0.0, places=6)
        result = self.add(constraint="point_on_object", point=1, other_geometry=-1)
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.sketch.Geometry[0].StartPoint.y, 0.0, places=6)

    def test_start_of_a_line_onto_the_origin(self):
        result = self.add(constraint="coincident", point=1, other_geometry=-1, other_point=1)
        self.assertTrue(result.succeeded, result.message)
        start = self.sketch.Geometry[0].StartPoint
        self.assertAlmostEqual(start.Length, 0.0, places=6)
        self.assertFalse(self.add(constraint="coincident", point=2, other_geometry=-1, other_point=2).succeeded)
        self.assertFalse(self.add(constraint="parallel", other_geometry=-2).succeeded)  # only these two kinds take axes


if __name__ == "__main__":
    unittest.main()
