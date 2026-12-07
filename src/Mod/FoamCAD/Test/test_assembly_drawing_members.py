"""BUG-2797: what an assembly view draws, and where a part inside a sub-assembly is. No FoamCAD loaded."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import types
import unittest
from unittest.mock import patch

from foamcad.drawing import assembly_handlers as AH


def box(x0, y0, z0, x1, y1, z1):
    return types.SimpleNamespace(XMin=x0, YMin=y0, ZMin=z0, XMax=x1, YMax=y1, ZMax=z1)


def shape(bound=None, edges=1):
    return types.SimpleNamespace(isNull=lambda: bound is None, Edges=[object()] * edges, BoundBox=bound)


class Obj:
    def __init__(self, name, type_id="App::Link", group=(), linked=None, shape_=None):
        self.Name, self.TypeId, self.Group, self.LinkedObject = name, type_id, list(group), linked
        if shape_ is not None:
            self.Shape = shape_

    def isDerivedFrom(self, kind):
        return kind == self.TypeId


ASM = "Assembly::AssemblyObject"


class DrawnMembers(unittest.TestCase):
    def setUp(self):
        stub = patch.object(AH, "hidden_names", return_value=set())
        stub.start()
        self.addCleanup(stub.stop)

    def test_an_empty_sub_assembly_is_left_out_and_a_filled_one_kept(self):
        part = Obj("LA", shape_=shape(box(0, 0, 0, 1, 1, 1)))
        empty = Obj("Sub", ASM)  # an empty assembly has no Shape attribute at all
        filled = Obj("Sub2", ASM, group=[part], shape_=shape(box(0, 0, 0, 1, 1, 1)))
        asm = Obj("Asm", ASM, group=[part, empty, filled])
        self.assertEqual([o.Name for o in AH.drawn_members(asm)], ["LA", "Sub2"])

    def test_a_member_without_edges_is_left_out(self):
        flat = Obj("Pt", "Part::Feature", shape_=shape(box(0, 0, 0, 0, 0, 0), edges=0))
        self.assertEqual(AH.drawn_members(Obj("Asm", ASM, group=[flat])), [])


class OccurrenceCentre(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def get_shape(top, subname):
            self.calls.append((top.Name, subname))
            return shape(box(100, 50, 0, 110, 60, 10))

        stub = patch_modules({"Part": types.SimpleNamespace(getShape=get_shape)})
        stub.start()
        self.addCleanup(stub.stop)
        self.part_a = Obj("PartA", "Part::Box")
        self.part_b = Obj("PartB", "Part::Box")

    def test_a_top_level_part_uses_its_own_shape(self):
        view = types.SimpleNamespace(Source=[Obj("LA", linked=self.part_a, shape_=shape(box(0, 0, 0, 2, 4, 6)))])
        self.assertEqual(AH._occurrence_centre(view, "PartA"), (1, 2, 3))

    def test_a_part_inside_a_sub_assembly_is_found_through_its_placement_chain(self):
        inner = Obj("LB", linked=self.part_b, shape_=shape(box(0, 50, 0, 10, 60, 10)))
        deeper = Obj("Sub3", ASM, group=[inner])
        sub = Obj("Sub2", ASM, group=[deeper], shape_=shape(box(100, 50, 0, 110, 60, 10)))
        view = types.SimpleNamespace(Source=[Obj("LA", linked=self.part_a, shape_=shape(box(0, 0, 0, 1, 1, 1))), sub])
        self.assertEqual(AH._occurrence_centre(view, "PartB"), (105, 55, 5))
        self.assertEqual(self.calls, [("Sub2", "Sub3.LB.")])

    def test_a_part_not_drawn_is_none(self):
        view = types.SimpleNamespace(Source=[Obj("Sub2", ASM, group=[], shape_=shape(box(0, 0, 0, 1, 1, 1)))])
        self.assertIsNone(AH._occurrence_centre(view, "PartB"))


if __name__ == "__main__":
    unittest.main()
