# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5151, 5155, 5157, 5194, 5198, 5201, 5217, 5225 (fix round 1.1.8, lane f)."""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
from foamcad.facade import messages  # noqa: E402


class Wording(unittest.TestCase):
    def test_a_position_keeps_its_number(self):
        text = messages.user_text("1 face(s) lie on Y=20 mm (z = 3).")
        self.assertIn("Y=20 mm", text)


@unittest.skipIf(native_foamcad() is None, native_reason())
class Fixes(unittest.TestCase):
    def setUp(self):
        import FoamApp
        import Part
        from foamcad.cad.handlers import register_all
        from foamcad.direct.handlers import register_all as register_direct
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable
        self.App, self.Part = FoamApp, Part
        self.doc = FoamApp.newDocument("fxf")
        self.doc.UndoMode = 1
        self.addCleanup(FoamApp.closeDocument, self.doc.Name)
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)
        register_direct(self.facade)

    def box(self, name, size, at=(0, 0, 0)):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = self.Part.makeBox(*size, self.App.Vector(*at))
        return obj

    def run_op(self, op, **params):
        from foamcad.facade import Actor, Command, Source
        self.doc.recompute()
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def said(self, result):
        return " ".join([str(result.message), *map(str, result.warnings)])

    def test_only_reads(self):
        from foamcad.facade.preview import _only_reads
        plate = self.box("Plate", (10, 10, 2))
        array = self.doc.addObject("App::FeaturePython", "Array")
        array.addProperty("App::PropertyLinkSub", "AxisEdge")
        array.AxisEdge = (plate, ["Edge1"])
        self.assertTrue(_only_reads(array, plate))
        array.addProperty("App::PropertyLink", "Base")
        array.Base = plate
        self.assertFalse(_only_reads(array, plate))

    def test_a_group_and_its_member_are_the_same_body(self):
        from foamcad.facade import Quantity
        body = self.box("Block", (10, 10, 10))
        self.run_op("CAD.PATTERN.LINEAR", base=body.Name, count=2, spacing=Quantity(30.0, "mm"), axis="X")
        group = next(o for o in self.doc.Objects if o.TypeId == "App::DocumentObjectGroup")
        pattern = next(o for o in group.Group if o is not body)
        for op, other in (("DIRECT.COMBINE.SUBTRACT", {"tool": group.Name}),
                          ("DIRECT.COMBINE.MERGE", {"tools": [group.Name]})):
            result = self.run_op(op, base=pattern.Name, **other)
            self.assertIn("same body", self.said(result), op)

    def test_merge_apart_is_said(self):
        a, b = self.box("A", (10, 10, 10)), self.box("B", (10, 10, 10), (30, 0, 0))
        result = self.run_op("DIRECT.COMBINE.MERGE", base=a.Name, tools=[b.Name])
        self.assertIn("do not touch", self.said(result))

    def test_merge_touching_is_quiet(self):
        a, b = self.box("A", (10, 10, 10)), self.box("B", (10, 10, 10), (5, 0, 0))
        result = self.run_op("DIRECT.COMBINE.MERGE", base=a.Name, tools=[b.Name])
        self.assertNotIn("do not touch", self.said(result))

    def test_overlapping_circular_copies_are_said(self):
        body = self.box("Block", (40, 20, 10), (-20, -10, 0))
        from foamcad.facade import Quantity
        result = self.run_op("CAD.PATTERN.CIRCULAR", base=body.Name, count=4, angle=Quantity(360.0, "deg"), axis="Z")
        self.assertIn("overlap", self.said(result))
        far = self.box("Far", (5, 5, 5), (40, 0, 0))
        result = self.run_op("CAD.PATTERN.CIRCULAR", base=far.Name, count=4, angle=Quantity(360.0, "deg"), axis="Z", centre=[Quantity(0.0, "mm")] * 3)
        self.assertNotIn("overlap", self.said(result))

    def test_needle_area_is_not_pulled(self):
        from foamcad.facade import Quantity
        sheet = self.doc.addObject("Part::Feature", "Sheet")
        sheet.Shape = self.Part.makePlane(0.02, 0.02)
        result = self.run_op("DIRECT.PULL.PLANAR", base=sheet.Name, faces=[1], distance=Quantity(5.0, "mm"))
        self.assertIn("too small", self.said(result))


if __name__ == "__main__":
    unittest.main()
