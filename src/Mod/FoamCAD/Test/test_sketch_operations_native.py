"""Native FoamCAD coverage for the bounded editable Sketcher API."""

import math
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
Part = __import__("Part") if FoamApp is not None else None
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    for name in tuple(sys.modules):
        if name == "foamcad" or name.startswith("foamcad."):
            del sys.modules[name]

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class NativeSketchOperationTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("SketchOperationNative")
        self.doc_name = self.doc.Name
        self.doc.UndoMode = 1
        self.facade = Facade(
            document=self.doc,
            graph=RevisionGraph(),
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
        )
        register_all(self.facade)
        created = self.execute_command("CAD.SKETCH.CREATE", plane="XY", name="Profile")
        self.sketch = self.doc.getObject(created.created[0].identifier)

    def tearDown(self):
        try:
            if FoamApp.getDocument(self.doc_name) is not None:
                FoamApp.closeDocument(self.doc_name)
        except (NameError, ReferenceError):
            pass

    def execute_command(self, operation, **params):
        result = self.facade.execute(
            Command(operation, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params)
        )
        return result

    @staticmethod
    def index_of(result):
        # BUG-3345: an ellipse or spline brings its internal geometry (appended after it), so later curves are
        # addressed by the index the op reports, not by position
        return next(a.payload for a in result.artifacts if a.kind == "sketch_geometry")["geometry_index"]

    def test_native_line_circle_arc_geometry(self):
        for params in (
            dict(geometry="line", start=[Quantity(0, "mm"), Quantity(0, "mm")], end=[Quantity(20, "mm"), Quantity(0, "mm")]),
            dict(geometry="circle", center=[Quantity(10, "mm"), Quantity(5, "mm")], radius=Quantity(3, "mm")),
            dict(geometry="arc", center=[Quantity(0, "mm"), Quantity(0, "mm")], radius=Quantity(8, "mm"), start_angle=Quantity(0, "deg"), end_angle=Quantity(90, "deg")),
        ):
            result = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", **params)
            self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.sketch.GeometryCount, 3)
        self.assertEqual(len(self.sketch.Geometry), 3)

    def test_bspline_interpolates_its_points(self):
        # The propeller's airfoil sections need smooth B-splines (spec 14.1); lines
        # and arcs forced 33 biarc strips per blade surface.
        pts = [(10 * math.cos(a), 5 * math.sin(a)) for a in (i * math.pi / 8 for i in range(9))]
        mm = lambda p: [Quantity(p[0], "mm"), Quantity(p[1], "mm")]
        result = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="bspline",
                                      points=[mm(p) for p in pts])
        self.assertTrue(result.succeeded, result.message)
        curve = self.sketch.Geometry[0]
        self.assertEqual(curve.TypeId, "Part::GeomBSplineCurve")
        self.assertFalse(curve.isPeriodic())
        for p in pts:
            self.assertLess(curve.toShape().distToShape(Part.Vertex(FoamApp.Vector(p[0], p[1], 0)))[0], 1e-6)
        closed = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="bspline",
                                      points=[mm((30 + 4 * math.cos(a), 4 * math.sin(a)))
                                              for a in (i * math.pi / 4 for i in range(8))], closed=True)
        self.assertTrue(closed.succeeded, closed.message)
        self.assertTrue(self.sketch.Geometry[self.index_of(closed)].isPeriodic())
        self.assertTrue(self.sketch.Shape.Wires[-1].isClosed())
        count = self.sketch.GeometryCount
        few = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="bspline",
                                   points=[mm((0, 0))])
        self.assertFalse(few.succeeded)
        self.assertEqual(self.sketch.GeometryCount, count)

    def test_ellipse_arc_of_ellipse_and_bspline_poles(self):
        # ISSUE-31: elliptic fuselage frames and control-point splines, no biarc chains.
        mm = lambda x, y: [Quantity(x, "mm"), Quantity(y, "mm")]
        ellipse = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="ellipse",
                                       center=mm(5, 2), major_radius=Quantity(30, "mm"),
                                       minor_radius=Quantity(20, "mm"), angle=Quantity(90, "deg"))
        self.assertTrue(ellipse.succeeded, ellipse.message)
        curve = self.sketch.Geometry[0]
        self.assertEqual(curve.TypeId, "Part::GeomEllipse")
        self.assertAlmostEqual(curve.MajorRadius, 30.0, places=6)
        self.assertAlmostEqual(curve.MinorRadius, 20.0, places=6)
        self.assertLess((curve.Center - FoamApp.Vector(5, 2, 0)).Length, 1e-9)
        # angle=90 deg puts the major axis on +Y: (5, 32) is on the curve.
        self.assertLess(curve.toShape().distToShape(Part.Vertex(FoamApp.Vector(5, 32, 0)))[0], 1e-6)
        arc = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="arc_of_ellipse",
                                   center=mm(0, 0), major_radius=Quantity(10, "mm"), minor_radius=Quantity(4, "mm"),
                                   start_angle=Quantity(0, "deg"), end_angle=Quantity(180, "deg"))
        self.assertTrue(arc.succeeded, arc.message)
        self.assertEqual(self.sketch.Geometry[self.index_of(arc)].TypeId, "Part::GeomArcOfEllipse")
        ends = self.sketch.Geometry[self.index_of(arc)].toShape().Vertexes
        self.assertEqual(sorted(round(v.Point.x, 6) for v in ends), [-10.0, 10.0])
        poles = [mm(0, 0), mm(10, 10), mm(20, -10), mm(30, 0)]
        spline = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="bspline",
                                      poles=poles, degree=3)
        self.assertTrue(spline.succeeded, spline.message)
        curve = self.sketch.Geometry[self.index_of(spline)]
        self.assertEqual(curve.TypeId, "Part::GeomBSplineCurve")
        self.assertEqual(curve.Degree, 3)
        self.assertEqual([(p.x, p.y) for p in curve.getPoles()], [(0, 0), (10, 10), (20, -10), (30, 0)])
        closed = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="bspline",
                                      poles=[mm(50, 0), mm(60, 10), mm(70, 0), mm(60, -10)], closed=True, degree=2)
        self.assertTrue(closed.succeeded, closed.message)
        self.assertTrue(self.sketch.Geometry[self.index_of(closed)].isPeriodic())
        self.assertEqual(self.sketch.Geometry[self.index_of(closed)].Degree, 2)
        count = self.sketch.GeometryCount
        for bad in (dict(geometry="ellipse", center=mm(0, 0), major_radius=Quantity(2, "mm"),
                         minor_radius=Quantity(5, "mm")),
                    dict(geometry="bspline", poles=poles, points=poles),
                    dict(geometry="bspline", points=poles, degree=2)):
            refused = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", **bad)
            self.assertFalse(refused.succeeded, bad)
        self.assertEqual(self.sketch.GeometryCount, count)
        self.doc.recompute()
        self.assertTrue(self.sketch.isValid())

    def test_ellipse_units_orientation_constraints_and_persistence(self):
        # SM-11: an inch major radius, a 30 deg turn on an XZ sketch, its
        # dimensions driven through the axis lines, and a save and reopen.
        created = self.execute_command("CAD.SKETCH.CREATE", plane="XZ", name="Frame")
        sketch = self.doc.getObject(created.created[0].identifier)
        mm = lambda x, y: [Quantity(x, "mm"), Quantity(y, "mm")]
        result = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch.Name, geometry="ellipse",
                                      center=mm(10, 5), major_radius=Quantity(1, "in"),
                                      minor_radius=Quantity(10, "mm"), angle=Quantity(30, "deg"))
        self.assertTrue(result.succeeded, result.message)
        curve = sketch.Geometry[0]
        self.assertAlmostEqual(curve.MajorRadius, 25.4, places=6)
        turn = math.radians(30)
        self.assertLess((curve.XAxis - FoamApp.Vector(math.cos(turn), math.sin(turn), 0)).Length, 1e-9)
        # The XZ sketch puts its local Y on global Z, so the 3D edge stands up.
        tip = sketch.Placement.multVec(curve.Center + curve.XAxis * 25.4)
        self.assertLess(sketch.Shape.Edges[0].distToShape(Part.Vertex(tip))[0], 1e-6)
        self.assertAlmostEqual(tip.y, 0.0, places=6)
        arc = self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch.Name, geometry="arc_of_ellipse",
                                   center=mm(100, 0), major_radius=Quantity(20, "mm"),
                                   minor_radius=Quantity(10, "mm"), angle=Quantity(90, "deg"),
                                   start_angle=Quantity(0, "rad"), end_angle=Quantity(math.pi / 2, "rad"))
        self.assertTrue(arc.succeeded, arc.message)
        second = self.index_of(arc)
        ends = sorted((round(v.Point.x, 6), round(v.Point.y, 6)) for v in sketch.Geometry[second].toShape().Vertexes)
        self.assertEqual(ends, [(90.0, 0.0), (100.0, 20.0)])
        count = sketch.GeometryCount

        for kind in ("radius", "diameter"):
            refused = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint=kind,
                                           geometry=0, value=Quantity(30, "mm"))
            self.assertFalse(refused.succeeded)
            self.assertIn("major_radius or minor_radius", refused.message)
        refused = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint="major_radius",
                                       geometry=0, value=Quantity(0, "mm"))
        self.assertFalse(refused.succeeded)
        self.assertEqual(sketch.GeometryCount, count, "a refused edit leaves no axis lines behind")
        axis_lines = {}
        for kind, index, value in (("major_radius", 0, 30), ("minor_radius", 0, 12), ("major_radius", second, 25)):
            result = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint=kind,
                                          geometry=index, value=Quantity(value, "mm"), name=f"{kind}_{index}")
            self.assertTrue(result.succeeded, result.message)
            axis_lines[kind, index] = result.artifacts[0].payload["axis_line"]
            if (kind, index) == ("major_radius", 0):
                # The radii leave the turn free; an angle on the major axis line holds it.
                held = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint="angle",
                                            geometry=axis_lines[kind, index], value=Quantity(30, "deg"))
                self.assertTrue(held.succeeded, held.message)
        self.assertNotEqual(axis_lines["major_radius", 0], axis_lines["minor_radius", 0])
        self.assertAlmostEqual(sketch.Geometry[0].MajorRadius, 30.0, places=6)
        self.assertAlmostEqual(sketch.Geometry[0].MinorRadius, 12.0, places=6)
        self.assertAlmostEqual(sketch.Geometry[second].MajorRadius, 25.0, places=6)
        self.assertEqual(sketch.GeometryCount, count, "the axis lines exposed with the curves are the ones dimensioned")
        # Held at 30 deg; the axis line may run either way, which is the same ellipse.
        self.assertAlmostEqual(abs(sketch.Geometry[0].XAxis.dot(FoamApp.Vector(math.cos(turn), math.sin(turn), 0))),
                               1.0, places=9)
        self.assertEqual(len(sketch.Shape.Edges), 2, "the axis lines are construction geometry")
        pinned = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint="distance_x",
                                      geometry=0, point=3, value=Quantity(15, "mm"))
        self.assertTrue(pinned.succeeded, pinned.message)
        self.assertAlmostEqual(sketch.Geometry[0].Center.x, 15.0, places=6)
        refused = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint="major_radius",
                                       geometry=0, value=Quantity(40, "mm"))
        self.assertFalse(refused.succeeded, "a second major radius over-constrains the ellipse")
        self.assertAlmostEqual(sketch.Geometry[0].MajorRadius, 30.0, places=6)

        names = {c.Name for c in sketch.Constraints if c.Name}
        sketch_name = sketch.Name
        path = Path(tempfile.mkdtemp()) / "ellipse.FCStd"
        self.doc.saveAs(str(path))
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(str(path))
        self.doc_name = self.doc.Name
        sketch = self.doc.getObject(sketch_name)
        sketch.touch()
        self.doc.recompute()
        self.assertTrue(sketch.isValid())
        self.assertEqual([sketch.Geometry[i].TypeId for i in (0, second)],
                         ["Part::GeomEllipse", "Part::GeomArcOfEllipse"])
        self.assertAlmostEqual(sketch.Geometry[0].MajorRadius, 30.0, places=6)
        self.assertAlmostEqual(sketch.Geometry[0].MinorRadius, 12.0, places=6)
        self.assertEqual({c.Name for c in sketch.Constraints if c.Name}, names)
        sketch.setDatum("major_radius_0", 70.0)  # the axis line is the diameter
        self.doc.recompute()
        self.assertAlmostEqual(sketch.Geometry[0].MajorRadius, 35.0, places=6)

    def test_geometry_delete_removes_indices_and_their_constraints(self):
        for end in (10, 20, 30):
            self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="line",
                                 start=[Quantity(0, "mm"), Quantity(end, "mm")],
                                 end=[Quantity(end, "mm"), Quantity(end, "mm")])
        self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="horizontal", geometry=1)
        result = self.execute_command("CAD.SKETCH.GEOMETRY.DELETE", sketch="Profile", geometry=[0, 1])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.sketch.GeometryCount, 1)
        self.assertEqual(self.sketch.ConstraintCount, 0)
        self.assertAlmostEqual(self.sketch.Geometry[0].EndPoint.x, 30.0, places=6)
        bad = self.execute_command("CAD.SKETCH.GEOMETRY.DELETE", sketch="Profile", geometry=5)
        self.assertFalse(bad.succeeded)
        self.assertEqual(self.sketch.GeometryCount, 1)

    def test_geometry_replace_swaps_a_profile_in_one_step(self):
        # BUG-081: a loft section cannot be emptied then refilled, the facade
        # refuses the broken dependent in between; replace swaps it atomically.
        mm = lambda x, y: [Quantity(x, "mm"), Quantity(y, "mm")]
        corners = [(0, 0), (10, 0), (10, 10), (0, 10)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="line",
                                 start=mm(*a), end=mm(*b))
        self.doc.recompute()
        pad = self.doc.addObject("Part::Extrusion", "Block")
        pad.Base, pad.Dir, pad.Solid = self.sketch, FoamApp.Vector(0, 0, 5), True
        self.doc.recompute()
        result = self.execute_command(
            "CAD.SKETCH.GEOMETRY.REPLACE", sketch="Profile", geometry=[0, 1, 2, 3],
            items=[dict(geometry="bspline", points=[mm(0, 0), mm(5, 4), mm(10, 0)]),
                   dict(geometry="line", start=mm(10, 0), end=mm(0, 0))])
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([g.TypeId for g in self.sketch.Geometry], ["Part::GeomBSplineCurve", "Part::GeomLineSegment"])
        self.assertTrue(pad.Shape.isValid())
        self.assertEqual(len(pad.Shape.Solids), 1)
        bad = self.execute_command("CAD.SKETCH.GEOMETRY.REPLACE", sketch="Profile", geometry=[0],
                                   items=[dict(geometry="bspline", points=[mm(0, 0)])])
        self.assertFalse(bad.succeeded)
        self.assertEqual(self.sketch.GeometryCount, 2)

    def test_geometry_replace_batch_rebuilds_a_loft_once(self):
        # BUG-083: replacing every loft section is one command, one rebuild,
        # one revision and one undo step, and a bad entry edits nothing.
        mm = lambda x, y: [Quantity(x, "mm"), Quantity(y, "mm")]
        square = [(0, 0), (10, 0), (10, 10), (0, 10)]
        names = ["Profile"]
        for z in (20, 40):
            created = self.execute_command("CAD.SKETCH.CREATE", plane="XY", name=f"Sec{z}",
                                           position=[Quantity(0, "mm"), Quantity(0, "mm"), Quantity(z, "mm")])
            names.append(created.created[0].identifier)
        for name in names:
            for a, b in zip(square, square[1:] + square[:1]):
                self.execute_command("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                                     start=mm(*a), end=mm(*b))
        loft = self.execute_command("CAD.LOFT", sections=names, solid=True, name="Wing")
        self.assertTrue(loft.succeeded, loft.message)
        loft = self.doc.getObject(loft.created[0].identifier)
        counts = {}

        class Observer:
            def slotRecomputedObject(self, obj):  # noqa: N802 - FoamCAD API
                counts[obj.Name] = counts.get(obj.Name, 0) + 1

        lens = [dict(geometry="bspline", points=[mm(0, 0), mm(5, 3), mm(10, 0)]),
                dict(geometry="line", start=mm(10, 0), end=mm(0, 0))]
        head = self.facade.head
        observer = Observer()
        FoamApp.addDocumentObserver(observer)
        try:
            result = self.execute_command(
                "CAD.SKETCH.GEOMETRY.REPLACE",
                replacements=[dict(sketch=name, geometry=[0, 1, 2, 3], items=lens) for name in names])
        finally:
            FoamApp.removeDocumentObserver(observer)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(counts.get(loft.Name), 1)
        self.assertEqual(self.facade._graph.get(self.facade.head).parent, head)  # one revision
        self.assertEqual(sorted(a.payload["sketch"] for a in result.artifacts
                                if a.kind == "sketch_geometry_replaced"), sorted(names))
        self.assertEqual(result.warnings, [])
        self.assertTrue(loft.Shape.isValid())
        self.assertEqual(len(loft.Shape.Faces), 4)  # two side faces + two caps
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([self.doc.getObject(n).GeometryCount for n in names], [4, 4, 4])

        for bad in ([dict(sketch=names[0], geometry=[0], items=lens), dict(sketch=names[1], geometry=[9], items=lens)],
                    [dict(sketch=names[0], geometry=[0], items=lens), dict(sketch=names[0], geometry=[1], items=lens)],
                    [dict(sketch=names[0], geometry=[0])]):
            refused = self.execute_command("CAD.SKETCH.GEOMETRY.REPLACE", replacements=bad)
            self.assertFalse(refused.succeeded)
            self.assertEqual([self.doc.getObject(n).GeometryCount for n in names], [4, 4, 4])
        both = self.execute_command("CAD.SKETCH.GEOMETRY.REPLACE", sketch=names[0], geometry=[0], items=lens,
                                    replacements=[dict(sketch=names[1], geometry=[0], items=lens)])
        self.assertFalse(both.succeeded)

        # One section alone leaves mixed topology, which the result names.
        mixed = self.execute_command("CAD.SKETCH.GEOMETRY.REPLACE", sketch=names[1],
                                     geometry=[0, 1, 2, 3], items=lens)
        self.assertTrue(mixed.succeeded, mixed.message)
        self.assertTrue(any("different edge counts" in w and loft.Name in w for w in mixed.warnings),
                        mixed.warnings)

    def test_held_rebuild_still_validates_facade_operations(self):
        # Hold Rebuild freezes recomputes; a facade op must still rebuild and check.
        self.doc.RecomputesFrozen = True
        try:
            result = self.execute_command(
                "CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="line",
                start=[Quantity(0, "mm"), Quantity(0, "mm")], end=[Quantity(20, "mm"), Quantity(0, "mm")])
            self.assertTrue(result.succeeded, result.message)
            self.assertEqual(len(self.sketch.Shape.Edges), 1)
            self.assertNotIn("Touched", self.sketch.State)
        finally:
            self.doc.RecomputesFrozen = False

    def test_equal_and_angle_use_native_constraint_units(self):
        for end in (10, 20):
            result = self.execute_command(
                "CAD.SKETCH.GEOMETRY.CREATE",
                sketch="Profile",
                geometry="line",
                start=[Quantity(0, "mm"), Quantity(0, "mm")],
                end=[Quantity(end, "mm"), Quantity(0, "mm")],
            )
            self.assertTrue(result.succeeded, result.message)
        equal = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="equal", geometry=0, other_geometry=1)
        self.assertTrue(equal.succeeded, equal.message)
        angle = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="angle", geometry=0, value=Quantity(45, "deg"))
        self.assertTrue(angle.succeeded, angle.message)
        self.assertEqual(self.sketch.ConstraintCount, 2)
        self.assertAlmostEqual(float(self.sketch.Constraints[1].Value), math.pi / 4, places=6)

    def test_distance_x_y_without_other_geometry_pin_a_circle_centre(self):
        created = self.execute_command(
            "CAD.SKETCH.GEOMETRY.CREATE", sketch="Profile", geometry="circle",
            center=[Quantity(10, "mm"), Quantity(5, "mm")], radius=Quantity(3, "mm"))
        self.assertTrue(created.succeeded, created.message)
        for kind, value in (("distance_x", 10), ("distance_y", 5)):
            result = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint=kind,
                                          geometry=0, point=3, value=Quantity(value, "mm"))
            self.assertTrue(result.succeeded, result.message)
        radius = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="radius",
                                      geometry=0, value=Quantity(3, "mm"), name="r")
        self.assertTrue(radius.succeeded, radius.message)
        self.sketch.setDatum("r", FoamApp.Units.Quantity("7 mm"))
        self.doc.recompute()
        circle = self.sketch.Geometry[0]
        self.assertAlmostEqual(circle.Radius, 7.0, places=6)
        self.assertAlmostEqual(circle.Center.x, 10.0, places=6)
        self.assertAlmostEqual(circle.Center.y, 5.0, places=6)

    def test_contradictory_constraint_rolls_back_native_edit(self):
        self.execute_command(
            "CAD.SKETCH.GEOMETRY.CREATE",
            sketch="Profile",
            geometry="line",
            start=[Quantity(0, "mm"), Quantity(0, "mm")],
            end=[Quantity(10, "mm"), Quantity(0, "mm")],
        )
        horizontal = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="horizontal", geometry=0)
        self.assertTrue(horizontal.succeeded, horizontal.message)
        head = self.facade.head
        contradictory = self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="vertical", geometry=0)
        self.assertFalse(contradictory.succeeded)
        self.assertEqual(self.facade.head, head)
        self.assertEqual(self.sketch.ConstraintCount, 1)

    def test_save_reopen_preserves_native_sketch_geometry_and_constraints(self):
        self.execute_command(
            "CAD.SKETCH.GEOMETRY.CREATE",
            sketch="Profile",
            geometry="circle",
            center=[Quantity(1, "cm"), Quantity(2, "cm")],
            radius=Quantity(4, "mm"),
        )
        self.execute_command("CAD.SKETCH.CONSTRAINT.ADD", sketch="Profile", constraint="radius", geometry=0, value=Quantity(4, "mm"))
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "sketch.FCStd")
            self.doc.saveAs(path)
            reopened = FoamApp.openDocument(path)
            try:
                restored = reopened.getObject("Profile")
                self.assertEqual(restored.GeometryCount, 1)
                self.assertEqual(restored.ConstraintCount, 1)
                self.assertAlmostEqual(float(restored.getDatum(0).Value), 4.0, places=6)
            finally:
                FoamApp.closeDocument(reopened.Name)


if __name__ == "__main__":
    unittest.main()
