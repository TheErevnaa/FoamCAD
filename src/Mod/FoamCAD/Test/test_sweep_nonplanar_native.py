# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-62: CAD.SWEEP and DIRECT.PULL.SWEEP take non-planar profiles.

The profile is the curved face of a 40-degree cylinder sector (radius 20,
axis Y). Swept straight along its centre normal, the solid is exactly that
face extruded, so its volume is known; along a bent path, points beyond the
straight run must be inside it.
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_sweep_nonplanar_native`
        raise unittest.SkipTest(native_reason())
else:

    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # Purge only a foamcad imported from elsewhere (e.g. build/release under
    # FoamCADCmd). Purging this tree's own copy mid-collection left modules
    # loaded earlier holding the old classes while later imports got new ones
    # (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for _name in tuple(sys.modules):
            if _name == 'foamcad' or _name.startswith('foamcad.'):
                del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector
    RUN = 30.0


def sector():
    return Part.makeCylinder(20, 10, V(0, 0, 0), V(0, 1, 0), 40)


def curved(shape):
    return next(i for i, f in enumerate(shape.Faces, 1) if f.Surface.TypeId == "Part::GeomCylinder")


class NonPlanarSweepTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("Sm62" + uuid4().hex[:6])
        self.addCleanup(lambda: FoamApp.closeDocument(self.doc.Name))
        self.doc.UndoMode = 1
        self.sector = self.doc.addObject("Part::Feature", "Sector")
        self.sector.Shape = sector()
        self.index = curved(self.sector.Shape)
        face = self.sector.Shape.Faces[self.index - 1]
        self.face = face
        self.centre = face.CenterOfMass
        self.normal = face.normalAt(*face.Surface.parameter(self.centre))
        self.side = self.normal.cross(V(0, 1, 0)).normalize()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)
        register_families(self.facade)

    def run_op(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def path(self, name, bent):
        c, n = self.centre, self.normal
        end = c + n * RUN
        edges = [Part.LineSegment(c, end).toShape()]
        if bent:
            edges.append(Part.Arc(end, end + n * 8 + self.side * 3, end + n * 12 + self.side * 12).toShape())
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = Part.Wire(edges)
        self.doc.recompute()
        return obj

    def straight_volume(self):
        return self.face.extrude(self.normal * RUN).Volume

    def test_cad_sweep_of_a_curved_face_is_capped_by_the_face(self):
        profile = self.doc.addObject("Part::Feature", "Profile")
        profile.Shape = self.face.copy()
        self.path("Line", False)
        for mode in ("corrected", "frenet"):
            result = self.run_op("CAD.SWEEP", profile="Profile", path="Line", mode=mode, name="Swept_" + mode)
            self.assertTrue(result.succeeded, result.message)
            obj = self.doc.getObject("Swept_" + mode)
            self.assertEqual(obj.TypeId, "Part::FeaturePython")
            shape = obj.Shape
            self.assertTrue(shape.isValid())
            self.assertEqual(len(shape.Solids), 1)
            self.assertAlmostEqual(shape.Volume, self.straight_volume(), delta=1e-6 * shape.Volume)
            # Where it is, not only how big: the sweep starts at the face itself.
            want = self.face.extrude(self.normal * RUN).BoundBox
            for got, ref in zip((shape.BoundBox.XMin, shape.BoundBox.ZMin, shape.BoundBox.XMax,
                                 shape.BoundBox.ZMax), (want.XMin, want.ZMin, want.XMax, want.ZMax)):
                self.assertAlmostEqual(got, ref, delta=1e-6)

    def test_cad_sweep_of_a_bare_curved_wire_fills_its_caps_and_follows_the_path(self):
        profile = self.doc.addObject("Part::Feature", "Rim")
        profile.Shape = self.face.OuterWire.copy()
        path = self.path("Bend", True)
        result = self.run_op("CAD.SWEEP", profile="Rim", path="Bend", name="Tube")
        self.assertTrue(result.succeeded, result.message)
        shape = self.doc.getObject("Tube").Shape
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        tip = path.Shape.Edges[-1].valueAt(path.Shape.Edges[-1].LastParameter)
        before = path.Shape.Edges[-1].valueAt(sum(path.Shape.Edges[-1].ParameterRange) / 2)
        self.assertTrue(shape.isInside(before, 1e-6, True))
        self.assertLess(shape.distToShape(Part.Vertex(tip))[0], 1e-6)
        # The path is a parametric input: bending it the other way rebuilds the sweep.
        end = self.centre + self.normal * RUN
        far = end + self.normal * 12 - self.side * 12
        path.Shape = Part.Wire([Part.LineSegment(self.centre, end).toShape(),
                                Part.Arc(end, end + self.normal * 8 - self.side * 3, far).toShape()])
        self.doc.recompute()
        rebuilt = self.doc.getObject("Tube").Shape
        self.assertTrue(rebuilt.isValid())
        self.assertLess(rebuilt.distToShape(Part.Vertex(far))[0], 1e-6)
        self.assertGreater(rebuilt.distToShape(Part.Vertex(tip))[0], 1.0)
        # A surface sweep of the same wire stays a stock Part::Sweep.
        result = self.run_op("CAD.SWEEP", profile="Rim", path="Bend", solid=False, name="Skin")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.doc.getObject("Skin").TypeId, "Part::Sweep")

    def test_scale_law_on_a_curved_profile_caps_with_filled_faces(self):
        profile = self.doc.addObject("Part::Feature", "Profile")
        profile.Shape = self.face.copy()
        self.path("Line", False)
        result = self.run_op("CAD.SWEEP", profile="Profile", path="Line", scale=0.5, name="Taper")
        self.assertTrue(result.succeeded, result.message)
        shape = self.doc.getObject("Taper").Shape
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        full = self.straight_volume()
        self.assertTrue(0.2 * full < shape.Volume < 0.8 * full, shape.Volume)

    def test_a_bare_closed_edge_profile_takes_laws_and_caps(self):
        # BUG-179: CAD.CURVE.CREATE gives a closed curve as one Edge, not a Wire.
        circle = self.doc.addObject("Part::Feature", "Circle")
        circle.Shape = Part.makeCircle(3, self.centre, self.normal)
        self.path("Line", False)
        result = self.run_op("CAD.SWEEP", profile="Circle", path="Line", scale=0.5, name="Cone")
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(self.doc.getObject("Cone").Shape.isValid())
        rim = self.doc.addObject("Part::Feature", "Rim")
        loop = Part.BSplineCurve()
        loop.interpolate(self.face.OuterWire.discretize(24)[:-1], PeriodicFlag=True)
        rim.Shape = loop.toShape()
        self.assertIsNone(rim.Shape.findPlane())
        result = self.run_op("CAD.SWEEP", profile="Rim", path="Line", name="Tube")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(len(self.doc.getObject("Tube").Shape.Solids), 1)

    def test_direct_pull_sweep_of_a_curved_face_joins_and_cuts(self):
        self.path("Bend", True)
        base_volume = self.sector.Shape.Volume
        result = self.run_op("DIRECT.PULL.SWEEP", base="Sector", faces=[self.index], path="Bend", name="Pulled")
        self.assertTrue(result.succeeded, result.message)
        pulled = self.doc.getObject("Pulled").Shape
        self.assertTrue(pulled.isValid())
        self.assertEqual(len(pulled.Solids), 1)
        self.assertGreater(pulled.Volume, base_volume + 0.5 * self.straight_volume())
        self.assertTrue(pulled.isInside(self.centre + self.normal * (RUN / 2), 1e-6, True))

    def test_direct_pull_sweep_cut_into_the_body(self):
        line = self.doc.addObject("Part::Feature", "Inward")
        line.Shape = Part.Wire([Part.LineSegment(self.centre, self.centre - self.normal * 4).toShape()])
        self.doc.recompute()
        base_volume = self.sector.Shape.Volume
        result = self.run_op("DIRECT.PULL.SWEEP", base="Sector", faces=[self.index], path="Inward", cut=True,
                             name="Recessed")
        self.assertTrue(result.succeeded, result.message)
        cut = self.doc.getObject("Recessed").Shape
        self.assertTrue(cut.isValid())
        # The straight sweep overhangs the sector's converging sides; only what
        # it shares with the body comes out.
        removed = self.sector.Shape.common(self.face.extrude(self.normal * -4)).Volume
        self.assertGreater(removed, 0.1 * base_volume)
        self.assertAlmostEqual(cut.Volume, base_volume - removed, delta=1e-5 * base_volume)

    def test_a_curved_face_with_a_hole_is_refused(self):
        holed = sector().cut(Part.makeCylinder(2, 40, self.centre - self.normal * 20, self.normal))
        profile = self.doc.addObject("Part::Feature", "Holed")
        profile.Shape = next(f for f in holed.Faces if f.Surface.TypeId == "Part::GeomCylinder"
                             and len(f.Wires) == 2)
        self.path("Line", False)
        names = {o.Name for o in self.doc.Objects}
        result = self.run_op("CAD.SWEEP", profile="Holed", path="Line", name="Bad")
        self.assertFalse(result.succeeded)
        self.assertIn("without holes", result.message)
        self.assertEqual({o.Name for o in self.doc.Objects}, names)


if __name__ == "__main__":
    unittest.main()
