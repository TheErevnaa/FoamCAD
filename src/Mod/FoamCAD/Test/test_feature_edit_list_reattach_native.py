"""BUG-2269: CAD.FEATURE.EDIT re-attaches one member of a list link (Loft Sections, MultiFuse Shapes).

BUG-2279 and BUG-2270 share the loft/fuse fixture: document inspection marks a failed rebuild, and reports the
adaptive volume of a freeform fuse instead of the fixed-point `Shape.Volume`.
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
from foamcad.cad import register_all  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class NativeListReattachTests(unittest.TestCase):
    def setUp(self):
        import Part
        V = FoamApp.Vector
        self.doc = FoamApp.newDocument("ListReattach")
        self.doc.UndoMode = 1

        def section(name, z, a, b):
            obj = self.doc.addObject("Part::Feature", name)
            obj.Shape = Part.Wire(Part.Ellipse(V(0, 0, z), a, b).toShape())
            return obj

        self.s0, self.s1, self.s2 = section("S0", 0, 40, 20), section("S1", 100, 50, 25), section("S2", 200, 30, 15)
        self.alt = section("S1Wide", 100, 80, 40)
        self.loft = self.doc.addObject("Part::Loft", "Loft")
        self.loft.Sections = [self.s0, self.s1, self.s2]
        self.loft.Solid = True
        self.box = self.doc.addObject("Part::Box", "Box")
        self.box.Length, self.box.Width, self.box.Height = 30, 30, 30
        self.box2 = self.doc.addObject("Part::Box", "Box2")
        self.box2.Length, self.box2.Width, self.box2.Height = 60, 60, 60
        self.fuse = self.doc.addObject("Part::MultiFuse", "Fuse")
        self.fuse.Shapes = [self.loft, self.box]
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_loft_section_is_swapped_in_place(self):
        before = self.loft.Shape.Volume
        result = self.run_op("CAD.FEATURE.EDIT", object="Loft", reattach_property="Sections",
                             reattach_to="S1Wide", reattach_replace="S1")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([o.Name for o in self.loft.Sections], ["S0", "S1Wide", "S2"])
        self.assertGreater(self.loft.Shape.Volume, before * 1.5)
        self.assertEqual([o.Name for o in self.fuse.Shapes], ["Loft", "Box"], "the fuse and the rest are untouched")

    def test_fuse_operand_is_swapped_without_rebuilding_the_chain(self):
        result = self.run_op("CAD.FEATURE.EDIT", object="Fuse", reattach_property="Shapes",
                             reattach_to="Box2", reattach_replace="Box")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([o.Name for o in self.fuse.Shapes], ["Loft", "Box2"])
        self.assertTrue(self.fuse.Shape.isValid())

    def test_several_members_without_reattach_replace_is_refused_with_the_remedy(self):
        result = self.run_op("CAD.FEATURE.EDIT", object="Loft", reattach_property="Sections", reattach_to="S1Wide")
        self.assertFalse(result.succeeded)
        self.assertIn("reattach_replace", result.message)
        self.assertEqual([o.Name for o in self.loft.Sections], ["S0", "S1", "S2"])

    def test_inspect_volume_is_the_adaptive_one_on_freeform_faces(self):
        from foamcad.agent.inspection import inspect_document
        from foamcad.cad.volume import volume
        entry = next(e for e in inspect_document(self.doc)["objects"] if e["id"] == "Loft")
        precise = float(self.loft.Shape.copy().preciseVolume(1e-6)[0])
        self.assertLess(abs(entry["volume_mm3"] - precise) / precise, 1e-6)
        self.assertLess(abs(volume(self.loft.Shape) - precise) / precise, 1e-6)

    def test_inspect_marks_a_loft_that_cannot_rebuild(self):
        from foamcad.agent.inspection import inspect_document
        self.s1.Shape = self.s0.Shape.copy()  # two coincident sections: the loft cannot be built
        self.doc.recompute()
        entry = next(e for e in inspect_document(self.doc)["objects"] if e["id"] == "Loft")
        self.assertIn("Invalid", entry.get("state", []), entry)
        self.assertTrue(entry.get("shape_stale"), entry)


if __name__ == "__main__":
    unittest.main()
