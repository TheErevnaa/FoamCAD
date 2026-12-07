# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4543: a Combine with a surface or sketch operand, and a Conical Pull on a surface body, refused with the
kernel's "Null shape"; BUG-4544: Intersect of bodies that do not overlap said "the result has no solids" where
Subtract says they do not overlap. Pure checks under CPython; the facade cases under the native runtime."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
from foamcad.cad import handlers as cad  # noqa: E402
from foamcad.facade.messages import leaks  # noqa: E402

KERNEL = ("Null shape", "StdFail", "Standard_", "BRep_API")


def _box(lo, hi):
    return SimpleNamespace(XMin=lo[0], YMin=lo[1], ZMin=lo[2], XMax=hi[0], YMax=hi[1], ZMax=hi[2])


def _body(label, lo=(0, 0, 0), hi=(10, 10, 10), solids=1, faces=6, edges=12):
    shape = SimpleNamespace(BoundBox=_box(lo, hi), Solids=[object()] * solids, Faces=[object()] * faces,
                            Edges=[object()] * edges, Volume=1000.0)
    return SimpleNamespace(Label=label, Name=label, Shape=shape)


class Pure(unittest.TestCase):
    def test_boxes_apart(self):
        a = _box((0, 0, 0), (10, 10, 10))
        self.assertTrue(cad.boxes_apart(a, _box((20, 0, 0), (30, 10, 10))))
        self.assertFalse(cad.boxes_apart(a, _box((5, 5, 5), (30, 10, 10))))
        self.assertFalse(cad.boxes_apart(a, _box((12, 0, 0), (30, 10, 10)), gap_mm=3.0))  # within the merge gap
        self.assertTrue(cad.boxes_apart(a, _box((0, 0, 14), (10, 10, 20)), gap_mm=3.0))

    def test_intersect_of_apart_bodies_uses_subtracts_words(self):
        text = cad.common_kept_nothing("DIRECT.COMBINE.INTERSECT", "Part::Common", _body("A"),
                                       [_body("B", (50, 0, 0), (60, 10, 10))])
        self.assertIn("B does not overlap A", text)
        self.assertIn("move the bodies so they overlap", text)
        self.assertFalse(leaks(text.split(": ", 1)[1]))
        self.assertIn("so they overlap", cad.common_no_overlap_text("CAD.BOOLEAN.COMMON", "A", ["B"]))

    def test_overlapping_or_other_ops_are_not_judged(self):
        self.assertEqual(cad.common_kept_nothing("DIRECT.COMBINE.INTERSECT", "Part::Common", _body("A"),
                                                 [_body("B", (5, 5, 5), (15, 15, 15))]), "")
        far = [_body("B", (50, 0, 0), (60, 10, 10))]
        self.assertEqual(cad.common_kept_nothing("DIRECT.COMBINE.MERGE", "Part::MultiFuse", _body("A"), far), "")
        self.assertEqual(cad.common_kept_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", _body("A"), far), "")
        surface = [_body("S", (50, 0, 0), (60, 10, 0), solids=0, faces=1)]
        self.assertEqual(cad.common_kept_nothing("DIRECT.COMBINE.INTERSECT", "Part::Common", _body("A"), surface), "")

    def test_non_solid_operand_is_named(self):
        text = cad.non_solid_operand_text("DIRECT.COMBINE.MERGE", [_body("A"), _body("S", solids=0, faces=1)])
        self.assertIn("S is a surface, not a solid", text)
        sketch = cad.non_solid_operand_text("DIRECT.COMBINE.MERGE", [_body("K", solids=0, faces=0, edges=4), _body("A")])
        self.assertIn("K is a sketch or wire, not a solid", sketch)
        self.assertEqual(cad.non_solid_operand_text("DIRECT.COMBINE.MERGE", [_body("A"), _body("B")]), "")
        for t in (text, sketch):
            self.assertFalse([k for k in KERNEL if k in t])

    def test_conical_pull_refuses_a_surface_body_in_words(self):
        src = (Path(__file__).resolve().parents[1] / "foamcad" / "direct" / "stack.py").read_text(encoding="utf-8")
        self.assertIn("Conical Pull tapers a ", src)  # the surface-body refusal, before the fuse


@unittest.skipIf(FoamApp is None, native_reason())
class Facade(unittest.TestCase):
    def setUp(self):
        import Part
        from foamcad.cad import register_all as register_cad
        from foamcad.capability import CapabilityRegistry
        from foamcad.direct import register_all as register_direct
        from foamcad.facade import Facade as F
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.semantic import RegionTable
        V = FoamApp.Vector
        self.doc = FoamApp.newDocument("Bug4543" + uuid4().hex[:6])
        self.doc.addObject("Part::Feature", "A").Shape = Part.makeBox(10, 10, 10)
        self.doc.addObject("Part::Feature", "B").Shape = Part.makeBox(10, 10, 10, V(50, 0, 0))
        self.doc.addObject("Part::Feature", "S").Shape = Part.makePlane(10, 10, V(100, 0, 0))
        self.doc.recompute()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = F(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=self.doc)
        register_cad(self.facade)
        register_direct(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def _refused(self, command_id, **params):
        from foamcad.facade import Actor, Command, Source
        result = self.facade.execute(Command(command_id, Actor.USER, Source.GUI, self.graph.head, uuid4().hex, params))
        self.assertFalse(result.succeeded, command_id)
        return result.message

    def test_intersect_apart_says_no_overlap(self):
        from foamcad.cad.units import Quantity
        for params in ({"base": "A", "tool": "B"}, {"base": "A", "tool": "B", "merge_gap": Quantity(3.0, "mm")}):
            text = self._refused("DIRECT.COMBINE.INTERSECT", **params)
            self.assertIn("does not overlap", text)
            self.assertIn("move the bodies so they overlap", text)
            self.assertNotIn("no solids", text)

    def test_merge_with_a_surface_names_it(self):
        for base, tool in (("S", "A"), ("A", "S")):
            text = self._refused("DIRECT.COMBINE.MERGE", base=base, tool=tool)
            self.assertFalse([k for k in KERNEL if k in text], text)
            self.assertIn("not a solid", text)

    def test_conical_pull_on_a_surface_body(self):
        from foamcad.cad.units import Quantity
        text = self._refused("DIRECT.PULL.CONICAL", base="S", faces=[1], distance=Quantity(3.0, "mm"),
                             taper=Quantity(7.0, "deg"))
        self.assertFalse([k for k in KERNEL if k in text], text)
        self.assertIn("surface body", text)


if __name__ == "__main__":
    unittest.main()
