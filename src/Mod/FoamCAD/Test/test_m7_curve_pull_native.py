# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 O1: Pull on an open line, curve or sketch sweeps it into a surface (CAD.SURFACE.PROFILE, kind extrude).

The Pull card's request is built by ``Gui.commands.curve_pull_request`` and runs through the facade; a chain of
picked edges is one profile. ``pull_open_curve`` decides which picks take this route.
"""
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
    from _module_stubs import ModuleStubs  # noqa: E402

    _STUBS = ModuleStubs({'FoamGui': types.ModuleType('FoamGui')})
    with _STUBS:
        from Gui import commands  # noqa: E402

    V = FoamApp.Vector


def _polyline(points):
    return Part.Wire([Part.LineSegment(V(*a), V(*b)).toShape() for a, b in zip(points, points[1:])])


class CurvePullTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("M7O1" + uuid4().hex[:6])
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

    def test_which_picks_pull_into_a_surface(self):
        line = _polyline([(0, 0, 0), (30, 0, 0)])
        square = _polyline([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 0)])
        self.assertTrue(commands.pull_open_curve(line, [], False))  # a 3D line, picked whole
        self.assertTrue(commands.pull_open_curve(line, [1], True))  # an open sketch line
        self.assertFalse(commands.pull_open_curve(square, [2], True))  # a closed loop pulls its region
        both = Part.Compound([square, _polyline([(20, 0, 0), (40, 0, 0)])])
        self.assertTrue(commands.pull_open_curve(both, [5], True))  # the open line beside the loop
        self.assertFalse(commands.pull_open_curve(both, [], True))  # the whole sketch has a loop
        self.assertFalse(commands.pull_open_curve(Part.makeBox(10, 10, 10), [1], False))  # a solid's edge rounds

    def test_curve_normal_of_lines_and_planar_curves(self):
        """A straight line has no plane of its own: up Z (along X when it runs up Z); a planar curve its plane."""
        line = self.feature("Line", _polyline([(0, 6, 0), (30, 6, 0)]))
        self.assertEqual(tuple(commands.curve_pull_vector(line, line.Shape, "Curve normal")), (0, 0, 1))
        self.assertEqual(tuple(commands.curve_pull_vector(line, line.Shape, "Curve normal", True)), (0, 0, -1))
        self.assertEqual(tuple(commands.curve_pull_vector(line, line.Shape, "Y")), (0, 1, 0))
        post = self.feature("Post", _polyline([(0, 0, 0), (0, 0, 30)]))
        self.assertEqual(tuple(commands.curve_pull_vector(post, post.Shape, "Curve normal")), (1, 0, 0))
        arc = self.feature("Arc", Part.Arc(V(0, 0, 0), V(15, 10, 0), V(30, 0, 0)).toShape())
        n = commands.curve_pull_vector(arc, arc.Shape, "Curve normal")
        self.assertAlmostEqual(n.z, 1.0, places=6)
        wall = self.feature("Bend", _polyline([(0, 0, 0), (0, 10, 0), (0, 10, 10)]))
        n = commands.curve_pull_vector(wall, wall.Shape, "Curve normal")
        self.assertAlmostEqual(n.x, 1.0, places=6)

    def test_a_line_pulls_into_a_surface_of_the_distance(self):
        self.feature("Line", _polyline([(0, 0, 0), (30, 0, 0)]))
        obj = self.doc.getObject("Line")
        values = {"distance": Quantity(15, "mm"), "symmetric": False, "name": "Wall"}
        op, params = commands.curve_pull_request(obj, [], values, (0.0, 0.0, 1.0))
        self.assertEqual((op, params["profile"]), ("CAD.SURFACE.PROFILE", "Line"))
        result = self.run_op(op, **params)
        self.assertTrue(result.succeeded, result.message)
        shape = self.doc.getObject("Wall").Shape
        self.assertEqual(len(shape.Faces), 1)
        self.assertAlmostEqual(shape.Area, 450.0, places=6)
        self.assertAlmostEqual(shape.BoundBox.ZMax, 15.0, places=6)

    def test_both_sides_and_a_negative_distance(self):
        self.feature("Line", _polyline([(0, 0, 0), (30, 0, 0)]))
        obj = self.doc.getObject("Line")
        op, params = commands.curve_pull_request(
            obj, [], {"distance": Quantity(-10, "mm"), "symmetric": True, "name": "Both"}, (0.0, 1.0, 0.0))
        self.assertTrue(self.run_op(op, **params).succeeded)
        box = self.doc.getObject("Both").Shape.BoundBox
        self.assertAlmostEqual(box.YMin, -10.0, places=6)
        self.assertAlmostEqual(box.YMax, 10.0, places=6)
        op, params = commands.curve_pull_request(
            obj, [], {"distance": Quantity(-10, "mm"), "symmetric": False, "name": "Down"}, (0.0, 1.0, 0.0))
        self.assertTrue(self.run_op(op, **params).succeeded)
        box = self.doc.getObject("Down").Shape.BoundBox
        self.assertAlmostEqual(box.YMin, -10.0, places=6)
        self.assertAlmostEqual(box.YMax, 0.0, places=6)

    def test_separate_lines_of_one_object_pull_together(self):
        """An open sketch with two lines that do not meet, picked whole: one surface body of two faces."""
        cross = Part.Compound([_polyline([(-40, 10, 0), (60, 10, 0)]), _polyline([(40, -20, 0), (40, 40, 0)])])
        obj = self.feature("Cross", cross)
        op, params = commands.curve_pull_request(
            obj, [], {"distance": Quantity(10, "mm"), "symmetric": False, "name": "Two"}, (0.0, 0.0, 1.0))
        result = self.run_op(op, **params)
        self.assertTrue(result.succeeded, result.message)
        shape = self.doc.getObject("Two").Shape
        self.assertEqual(len(shape.Faces), 2)
        self.assertAlmostEqual(shape.Area, 1600.0, places=6)

    def test_a_picked_chain_of_edges_is_one_profile(self):
        obj = self.feature("Poly", _polyline([(0, 0, 0), (10, 0, 0), (10, 10, 0), (20, 10, 0)]))
        op, params = commands.curve_pull_request(
            obj, [1, 2], {"distance": Quantity(5, "mm"), "symmetric": False, "name": "Chain"}, (0.0, 0.0, 1.0))
        self.assertEqual(params["profile"], ["Poly.Edge1", "Poly.Edge2"])
        result = self.run_op(op, **params)
        self.assertTrue(result.succeeded, result.message)
        shape = self.doc.getObject("Chain").Shape
        self.assertEqual(len(shape.Faces), 2)
        self.assertAlmostEqual(shape.Area, 100.0, places=6)


if __name__ == "__main__":
    unittest.main()
