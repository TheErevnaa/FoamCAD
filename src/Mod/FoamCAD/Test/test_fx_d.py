# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round lane d: Pull of an edge (BUG-5134, BUG-5136), Thicken through the face (BUG-5150), sizes at their
floor (BUG-5153)."""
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
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402
    from _module_stubs import ModuleStubs  # noqa: E402

    _STUBS = ModuleStubs({'FoamGui': types.ModuleType('FoamGui')})
    with _STUBS:
        from Gui import commands, commands_surface, manipulator, surface_params  # noqa: E402

    V = FoamApp.Vector


class LaneDTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("FXD" + uuid4().hex[:6])
        self.addCleanup(lambda: FoamApp.closeDocument(self.doc.Name))
        self.doc.UndoMode = 1
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)
        register_families(self.facade)

    def run_op(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def feature(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def test_an_open_edge_starts_with_surface(self):
        sheet = Part.makePlane(60, 40)
        self.assertTrue(commands.pull_open_edge(sheet, [1]))
        self.assertFalse(commands.pull_open_edge(Part.makeBox(10, 10, 10), [1]))
        cylinder = Part.makeCylinder(5, 10)  # its seam has one face too, and is not an open edge
        self.assertFalse(commands.pull_open_edge(cylinder, range(1, len(cylinder.Edges) + 1)))
        self.assertEqual(commands.pull_default_mode(False, True, [], False, True), "Surface")
        self.assertEqual(commands.pull_default_mode(False, True, []), "Edge round")

    def test_a_surface_follows_its_direction_reference(self):
        self.feature("Line", Part.makeLine(V(0, 0, 0), V(30, 0, 0)))
        ref = self.feature("Ref", Part.makeLine(V(50, 0, 0), V(50, 30, 40)))
        op, params = commands.curve_pull_request(
            self.doc.getObject("Line"), [1],
            {"distance": Quantity(20, "mm"), "symmetric": False, "name": "Wall", "direction_flip": False}, "Ref.Edge1")
        result = self.run_op(op, **params)
        self.assertTrue(result.succeeded, result.message)
        wall = self.doc.getObject("Wall")
        self.assertAlmostEqual(wall.Shape.BoundBox.YMax, 12.0, places=6)
        self.assertAlmostEqual(wall.Shape.BoundBox.ZMax, 16.0, places=6)
        ref.Shape = Part.makeLine(V(50, 0, 0), V(50, -30, 40))
        self.doc.recompute()
        self.assertAlmostEqual(wall.Shape.BoundBox.YMin, -12.0, places=6)
        self.assertAlmostEqual(wall.Shape.Area, 600.0, places=6)

    def test_reverse_and_a_negative_distance_with_a_reference(self):
        self.feature("Line", Part.makeLine(V(0, 0, 0), V(30, 0, 0)))
        self.feature("Ref", Part.makeLine(V(50, 0, 0), V(50, 0, 10)))
        line = self.doc.getObject("Line")
        for name, distance, flip, low in (("A", -10, False, -10.0), ("B", 10, True, -10.0), ("C", -10, True, 0.0)):
            op, params = commands.curve_pull_request(
                line, [1], {"distance": Quantity(distance, "mm"), "symmetric": False, "name": name,
                            "direction_flip": flip}, "Ref.Edge1")
            self.assertTrue(self.run_op(op, **params).succeeded, name)
            self.assertAlmostEqual(self.doc.getObject(name).Shape.BoundBox.ZMin, low, places=6, msg=name)

    def test_a_curved_reference_is_refused(self):
        self.feature("Line", Part.makeLine(V(0, 0, 0), V(30, 0, 0)))
        self.feature("Round", Part.makeCircle(5))
        result = self.run_op("CAD.SURFACE.PROFILE", profile="Line", direction="Round.Edge1", length=Quantity(5, "mm"))
        self.assertFalse(result.succeeded)
        self.assertIn("straight", result.message)

    def test_offsets_below_zero_thicken_the_other_side(self):
        values = {"offset1": Quantity(-5.5, "mm"), "offset2": Quantity(0, "mm"), "reverse": False,
                  "tolerance": Quantity(0.01, "mm")}
        payload = surface_params.thicken([("A", "Face6", None)], values)
        self.assertEqual((payload["offset1"].value, payload["offset2"].value, payload["reverse"]), (5.5, 0.0, True))
        self.feature("A", Part.makeBox(60, 40, 20))
        result = self.run_op("CAD.SURFACE.THICKEN", **payload)
        self.assertTrue(result.succeeded, result.message)

    def test_an_edit_takes_offsets_below_zero_and_grows_first(self):
        def changes(first, second):
            tool = commands_surface.SurfaceThicken.__new__(commands_surface.SurfaceThicken)
            tool.edit = types.SimpleNamespace(Offset1=5.0)
            typed = {"offset1": first, "offset2": second, "tolerance": 0.01}
            tool._mm, tool.stored = typed.get, lambda: (5.0, 0.0, False, 0.01)
            tool.walls_changes, tool.face_offset_changes, tool.face_overrides = (lambda v: []), (lambda o: []), (lambda: {})
            return [(prop, getattr(value, "value", value)) for prop, value in tool.edit_changes({"reverse": False})]
        self.assertEqual(changes(-5.0, 0.0), [("Reverse", True)])
        self.assertEqual(changes(-7.0, 0.0), [("Offset1", 7.0), ("Reverse", True)])
        self.assertEqual(changes(0.0, 5.0), [("Offset2", 5.0), ("Offset1", 0.0)])

    def test_a_size_at_its_floor(self):
        size = types.SimpleNamespace(kind="length", minimum=0.0001)
        self.assertTrue(manipulator.at_floor(size, 0.0001))
        self.assertFalse(manipulator.at_floor(size, 0.01))
        self.assertFalse(manipulator.at_floor(types.SimpleNamespace(kind="length", minimum=-1e6), -1e6))
        self.assertFalse(manipulator.at_floor(types.SimpleNamespace(kind="angle", minimum=0.001), 0.001))


if __name__ == "__main__":
    unittest.main()
