# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A r2, BUG-2768 / BUG-3107: Edit Dimension's preview is the sketch solved at the typed value.

Edit Dimension (Gui/sketch_tools.show_dimension) asks the shared preview for CAD.SKETCH.CONSTRAINT.SET. Before the
fix geometry_preview answered CANCELLED "Preview is not available for this tool", so the card showed a sentence and
no geometry. Behavioural: a real sketch with a signed DistanceY of -35 mm, the preview for -50 mm returns PLANNED
with a geometry artifact of the sketch whose drawn line is 50 mm long, and the source sketch, its constraint and the
undo stack are unchanged. Native (FoamCADCmd: run_checks.py runs every test_*_native.py).
"""
import re
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _extent(inventor):
    """(x span, y span) of every point of the preview's Inventor text."""
    xs, ys = [], []
    for block in re.findall(r"point\s*\[([^\]]*)\]", inventor):
        for x, y, _z in re.findall(r"(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)", block):
            xs.append(float(x))
            ys.append(float(y))
    return (max(xs) - min(xs), max(ys) - min(ys)) if xs else None


@unittest.skipIf(FoamApp is None, native_reason())
class DimensionPreview(unittest.TestCase):
    def setUp(self):
        import Part
        import Sketcher
        from foamcad.capability import CapabilityRegistry
        from foamcad.cad.handlers import register_all
        from foamcad.facade import Facade
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        doc = FoamApp.newDocument("Bug2768Preview")
        doc.UndoMode = 1
        self.model = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
        register_all(self.model)
        sketch = doc.addObject("Sketcher::SketchObject", "SY")
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(5, 5, 0), FoamApp.Vector(5, -30, 0)))
        sketch.addConstraint(Sketcher.Constraint("DistanceY", 0, 1, 0, 2, -35.0))
        doc.recompute()
        self.sketch = sketch

    def tearDown(self):
        FoamApp.closeDocument(self.model.document.Name)

    def test_preview_draws_the_sketch_at_the_typed_value_and_changes_nothing(self):
        from foamcad.facade import Actor, Command, LifecycleState, Quantity, Source
        from foamcad.facade.preview import geometry_preview

        doc = self.model.document
        before = (self.model.head, doc.UndoCount, self.sketch.Constraints[0].Value,
                  round(self.sketch.Shape.Length, 6), tuple(o.Name for o in doc.Objects))
        result = geometry_preview(self.model, Command(
            "CAD.SKETCH.CONSTRAINT.SET", Actor.USER, Source.GUI, self.model.head, uuid4().hex,
            {"sketch": "SY", "constraint": 0, "value": Quantity(-50.0, "mm")}))
        self.assertIs(result.status, LifecycleState.PLANNED, result.message)
        drawn = [a.payload for a in result.artifacts
                 if a.kind == "geometry-preview" and a.payload.get("object") == "SY"]
        self.assertEqual(len(drawn), 1, [a.kind for a in result.artifacts])
        span = _extent(drawn[0]["inventor"])
        self.assertIsNotNone(span, "the preview of SY has no points")
        self.assertAlmostEqual(span[0], 0.0, places=3)
        self.assertAlmostEqual(span[1], 50.0, places=3)  # solved at the typed -50, not the current 35
        after = (self.model.head, doc.UndoCount, self.sketch.Constraints[0].Value,
                 round(self.sketch.Shape.Length, 6), tuple(o.Name for o in doc.Objects))
        self.assertEqual(after, before)

    def test_a_refused_value_is_reported_not_drawn(self):
        from foamcad.facade import Actor, Command, Quantity, Source
        from foamcad.facade.preview import geometry_preview

        result = geometry_preview(self.model, Command(
            "CAD.SKETCH.CONSTRAINT.SET", Actor.USER, Source.GUI, self.model.head, uuid4().hex,
            {"sketch": "SY", "constraint": 7, "value": Quantity(-50.0, "mm")}))
        self.assertFalse(result.succeeded)
        self.assertNotIn("not available", result.message)
        self.assertFalse([a for a in result.artifacts if a.kind == "geometry-preview"])
        self.assertEqual(self.sketch.Constraints[0].Value, -35.0)


if __name__ == "__main__":
    unittest.main()
