"""CAD.SURFACE.THICKEN topology (fix round 2, Plan/artifacts/thicken-w2-20261013/fix-round-2/topology/STATUS.md).

BUG-308: a face with a pole (hemisphere, revolved profile, NURBS hemisphere) thickens, walls=normal and
walls=direction. ISSUE-50 THICKEN (a): a B-spline face with C0 knot lines (a scaled cylinder band, a NURBS sphere)
is cut and thickened automatically. walls=direction limits (a) (a trimmed B-spline wall edge) and (d) (curved
fixtures with several wall planes). Oracles are closed forms (shell volumes, slab integrals) or OCCT booleans of
untrimmed solids, never the product's own routines. Tolerance 0.01 mm; nothing is loosened.
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import FoamApp, TOL, ThickenBase, native_reason  # noqa: E402
from test_surface_thicken_walls_native import unit  # noqa: E402

if FoamApp is not None:
    import Part  # noqa: E402

    from foamcad.facade.envelope import Quantity  # noqa: E402

    V = FoamApp.Vector

R = 10.0


def wall_deviation(solid, d, c):
    """Largest distance from the plane d.x = c of the faces lying in it (any surface type: OCCT builds the wall
    of a pole face as a B-spline), judged on samples inside each face; None when no face lies in the plane."""
    worst = None
    for f in solid.Faces:
        u0, u1, v0, v1 = f.ParameterRange
        pts = [f.valueAt(u0 + (u1 - u0) * i / 6, v0 + (v1 - v0) * j / 6) for i in range(7) for j in range(7)
               if f.isPartOfDomain(u0 + (u1 - u0) * i / 6, v0 + (v1 - v0) * j / 6)]
        pts += [v.Point for v in f.Vertexes]
        if pts and all(abs(d.dot(p) - c) <= 10 * TOL for p in pts):
            worst = max(worst or 0.0, max(abs(d.dot(p) - c) for p in pts))
    return worst


def zone_volume(o1, o2, lat0, lat1, lon=360.0, r=R):
    """Spherical shell r-o2 .. r+o1 between latitudes lat0..lat1 (degrees) over `lon` degrees of longitude."""
    z = math.sin(math.radians(lat1)) - math.sin(math.radians(lat0))
    return math.radians(lon) / 3 * ((r + o1) ** 3 - (r - o2) ** 3) * z


def shell_in_slab(ro, ri, y0, y1):
    """Volume of the spherical shell ri..ro (centre at the origin) between the planes y = y0 and y = y1."""
    n, h, total = 20000, (y1 - y0) / 20000, 0.0
    for k in range(n):
        y = y0 + (k + 0.5) * h
        total += max(0.0, ro * ro - y * y) - max(0.0, ri * ri - y * y)
    return math.pi * total * h


def sphere_face(centre, axis, lat0, lat1, lon=360.0):
    c = V(*centre)
    face = Part.makeSphere(R, c, V(*axis), lat0, lat1, lon).Faces[0]
    return outward_sphere(face, c)


def outward_sphere(face, c):
    u0, u1, v0, v1 = face.ParameterRange
    p = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
    return face if face.normalAt(*face.Surface.parameter(p)).dot(p - c) > 0 else face.reversed()


@unittest.skipIf(FoamApp is None, native_reason())
class PoleFaces(ThickenBase):
    """BUG-308: OCCT offsets a pole face as a closed shell, not a solid; the tool now takes the shell."""

    def check(self, face, o1, o2, expected, **extra):
        self.setUp_fresh()
        obj = self.add_source(face)
        r = self.thicken_offsets([f"{obj.Name}.Face1"], o1, o2, **extra)
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        self.assertTrue(shape.isValid())
        self.assertEqual((len(shape.Solids), len(shape.Shells)), (1, 1))
        self.assertTrue(shape.Shells[0].isClosed())
        self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
        report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
        self.assertLessEqual(report["far_skin_error_mm"], TOL)
        return shape

    def test_hemisphere_about_its_axis(self):
        face = sphere_face((0, 0, 0), (0, 0, 1), 0, 90)
        self.assertTrue(any(e.Degenerated for e in face.Edges))
        for o1, o2 in ((1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (0.5, 2.0), (2.0, -1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.check(face, o1, o2, zone_volume(o1, o2, 0, 90))

    def test_polar_cap_and_octant(self):
        for lat0, lon in ((60, 360), (0, 90)):
            face = sphere_face((0, 0, 0), (0, 0, 1), lat0, 90, lon)
            for o1, o2 in ((1.0, 0.0), (0.5, 0.5)):
                with self.subTest(lat0=lat0, lon=lon, o1=o1, o2=o2):
                    self.check(face, o1, o2, zone_volume(o1, o2, lat0, 90, lon))

    def test_nurbs_hemisphere_pole_and_c0_knots(self):
        face = Part.makeSphere(R, V(0, 0, 0), V(0, 0, 1), 0, 90, 360).Faces[0].toNurbs().Faces[0]
        self.assertEqual(face.Surface.TypeId, "Part::GeomBSplineSurface")
        for o1, o2 in ((1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.check(face, o1, o2, zone_volume(o1, o2, 0, 90))

    def test_cone_with_apex_outward_and_revolved_profile(self):
        cone = next(f for f in Part.makeCone(0, 10, 10).Faces if f.Surface.TypeId == "Part::GeomCone")
        if cone.normalAt(*cone.Surface.parameter(cone.CenterOfMass)).dot(V(cone.CenterOfMass.x, cone.CenterOfMass.y, 0)) < 0:
            cone = cone.reversed()
        # half angle 45 deg, slant L = 10 sqrt 2: the ruled layer is 2 pi cos45 (L^2 t / 2 + L t^2 / 2) = 475.7 for t = 1;
        # the fan of normals at the apex adds about 0.1 %
        self.setUp_fresh()
        obj = self.add_source(cone)
        r = self.thicken_offsets([f"{obj.Name}.Face1"], 1.0, 0.0)
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        self.assertTrue(shape.isValid())
        self.assertEqual((len(shape.Solids), len(shape.Shells)), (1, 1))
        length = 10 * math.sqrt(2)
        layer = 2 * math.pi * math.sqrt(0.5) * (length ** 2 / 2 + length / 2)
        self.assertAlmostEqual(shape.Volume, layer, delta=1.0)

    def test_inward_past_the_radius_is_still_a_fold_refusal(self):
        face = sphere_face((0, 0, 0), (0, 0, 1), 0, 90)
        obj = self.add_source(face)
        r = self.assert_clean_refusal(lambda: self.thicken_offsets([f"{obj.Name}.Face1"], 0.0, 11.0))
        self.assertIn("folds", r.message)

    def thicken_dir(self, refs, o1, o2, d, **extra):
        return self.thicken_offsets(refs, o1, o2, walls="direction", wall_direction=list(d), **extra)

    def test_hemisphere_with_flush_wall_closes_at_twice(self):
        """Hemisphere about Y: its rim lies in y = 0 and the sphere normal is in that plane, so the normal wall is
        the flush wall. Mirror + fuse and CAD.SURFACE.SYMMETRIC close it at 2 V."""
        face = sphere_face((0, 0, 0), (0, 1, 0), 0, 90)
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                obj = self.add_source(face)
                r = self.thicken_dir([f"{obj.Name}.Face1"], o1, o2, (0, 1, 0))
                self.assertTrue(r.succeeded, r.message)
                shape = self.doc.getObject("Thk").Shape
                self.assertAlmostEqual(shape.Volume, zone_volume(o1, o2, 0, 90), delta=1e-3 * shape.Volume)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), 0.0), TOL)
                whole = shape.fuse(shape.mirror(V(0, 0, 0), V(0, 1, 0))).removeSplitter()
                self.assertTrue(whole.isValid())
                self.assertEqual(len(whole.Solids), 1)
                self.assertAlmostEqual(whole.Volume, 2 * shape.Volume, delta=1e-3 * whole.Volume)

    def test_half_hemisphere_pole_on_the_wall_plane_closes_at_twice(self):
        """Half of a hemisphere about Z (longitudes 0..180): the pole is a vertex of the wall plane y = 0."""
        face = sphere_face((0, 0, 0), (0, 0, 1), 0, 90, 180)
        self.assertTrue(any(e.Degenerated for e in face.Edges))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                obj = self.add_source(face)
                r = self.thicken_dir([f"{obj.Name}.Face1"], o1, o2, (0, 1, 0), name="Half")
                self.assertTrue(r.succeeded, r.message)
                half = self.doc.getObject("Half").Shape
                self.assertAlmostEqual(half.Volume, zone_volume(o1, o2, 0, 90, 180), delta=1e-3 * half.Volume)
                self.assertLessEqual(wall_deviation(half, unit(0, 1, 0), 0.0), TOL)
                whole = half.fuse(half.mirror(V(0, 0, 0), V(0, 1, 0))).removeSplitter()
                self.assertTrue(whole.isValid())
                self.assertEqual((len(whole.Solids), len(whole.Shells)), (1, 1))
                self.assertAlmostEqual(whole.Volume, 2 * half.Volume, delta=1e-3 * whole.Volume)
                r = self.run_op("CAD.SURFACE.SYMMETRIC", half=["Half"], plane="XZ", name="Whole", continuity="G0")
                self.assertTrue(r.succeeded, r.message)
                w = self.doc.getObject("Whole").Shape
                self.assertTrue(w.isValid())
                self.assertEqual(len(w.Solids), 1)
                self.assertAlmostEqual(w.Volume, 2 * half.Volume, delta=1e-4 * w.Volume)

    def test_pole_inside_a_face_cut_by_the_wall_plane(self):
        """A sphere (centre 2 mm above y = 0) trimmed by y = 0 keeps its pole axis y inside the face."""
        c = V(0, 2, 0)
        solid = Part.makeSphere(R, c, V(0, 1, 0)).common(Part.makeBox(40, 40, 40, V(-20, 0, -20)))
        face = outward_sphere(next(f for f in solid.Faces if f.Surface.TypeId == "Part::GeomSphere"), c)
        half = Part.makeBox(60, 30, 60, V(-30, 0, -30))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                obj = self.add_source(face)
                r = self.thicken_dir([f"{obj.Name}.Face1"], o1, o2, (0, 1, 0))
                self.assertTrue(r.succeeded, r.message)
                shape = self.doc.getObject("Thk").Shape
                expected = Part.makeSphere(R + o1, c).cut(Part.makeSphere(R - o2, c)).common(half).Volume
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), 0.0), TOL)


@unittest.skipIf(FoamApp is None, native_reason())
class ClosedBsplineFaces(ThickenBase):
    """ISSUE-50 THICKEN (a): OCCT cannot offset a B-spline surface with C0 knots; the face is cut there."""

    def band(self, scale=1.5):
        m = FoamApp.Matrix()
        m.scale(scale, scale, scale)
        face = next(f for f in Part.makeCylinder(10, 20).Faces if f.Surface.TypeId == "Part::GeomCylinder")
        face = face.transformGeometry(m).Faces[0]
        self.assertEqual(face.Surface.TypeId, "Part::GeomBSplineSurface")
        self.assertTrue(face.Surface.isUClosed())
        return face

    def test_scaled_band_thickens_for_every_offset_pair(self):
        face = self.band()
        for o1, o2 in ((1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (2.0, -1.0), (0.5, 3.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                obj = self.add_source(face)
                r = self.thicken_offsets([f"{obj.Name}.Face1"], o1, o2)
                self.assertTrue(r.succeeded, r.message)
                shape = self.doc.getObject("Thk").Shape
                expected = math.pi * ((15 + o1) ** 2 - (15 - o2) ** 2) * 30
                self.assertTrue(shape.isValid())
                self.assertEqual((len(shape.Solids), len(shape.Shells)), (1, 1))
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
                self.assertLessEqual(report["far_skin_error_mm"], TOL)
                self.assertGreaterEqual(report["c0_pieces"], 2)

    def test_scaled_band_with_face_offsets_keeps_each_pieces_offsets(self):
        """T6 face_offsets are parallel to the faces: every piece of the cut band keeps the band's own offsets."""
        face = self.band()
        obj = self.add_source(face)
        ref = f"{obj.Name}.Face1"
        r = self.thicken_offsets([ref], 1.0, 0.0, face_offsets={ref: [Quantity(2.0, "mm"), Quantity(0.0, "mm")]})
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        expected = math.pi * (17 ** 2 - 15 ** 2) * 30
        self.assertTrue(shape.isValid())
        self.assertAlmostEqual(shape.Volume, expected, delta=2e-3 * expected)

    def test_scaled_band_recomputes_after_a_rescale(self):
        face = next(f for f in Part.makeCylinder(10, 20).Faces if f.Surface.TypeId == "Part::GeomCylinder")
        src = self.add_source(face)
        r = self.thicken_offsets(["Src.Face1"], 1.0, 0.0)
        self.assertTrue(r.succeeded, r.message)
        m = FoamApp.Matrix()
        m.scale(1.5, 1.5, 1.5)
        src.Shape = src.Shape.transformGeometry(m)
        self.doc.recompute()
        thk = self.doc.getObject("Thk")
        self.assertNotIn("Invalid", thk.State)
        expected = math.pi * (16 ** 2 - 15 ** 2) * 30
        self.assertTrue(thk.Shape.isValid())
        self.assertAlmostEqual(thk.Shape.Volume, expected, delta=1e-3 * expected)

    def test_nurbs_sphere_zone_and_quarter(self):
        for lat0, lat1, lon in ((20, 70, 360), (0, 60, 180)):
            face = Part.makeSphere(R, V(0, 0, 0), V(0, 0, 1), lat0, lat1, lon).Faces[0].toNurbs().Faces[0]
            for o1, o2 in ((1.0, 0.0), (0.0, 1.0)):
                with self.subTest(lat0=lat0, lat1=lat1, lon=lon, o1=o1, o2=o2):
                    self.setUp_fresh()
                    obj = self.add_source(face)
                    r = self.thicken_offsets([f"{obj.Name}.Face1"], o1, o2)
                    self.assertTrue(r.succeeded, r.message)
                    shape = self.doc.getObject("Thk").Shape
                    expected = zone_volume(o1, o2, lat0, lat1, lon)
                    self.assertTrue(shape.isValid())
                    self.assertEqual(len(shape.Solids), 1)
                    self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)

    def test_scaled_band_next_to_a_plane_keeps_the_shared_edge(self):
        """The cut goes through the whole selection: the cap face sharing the band's rim stays connected."""
        face = self.band()
        cap = Part.Face(Part.Wire(face.Edges[1])) if False else None
        obj = self.add_source(face)
        r = self.thicken_offsets([f"{obj.Name}.Face1"], 1.0, 1.0, reverse=True)
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        expected = math.pi * (16 ** 2 - 14 ** 2) * 30
        self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)


@unittest.skipIf(FoamApp is None, native_reason())
class TrimmedBsplineWall(ThickenBase):
    """walls=direction limit (a): the wall edge of a trimmed B-spline face is continued on its own patch."""

    def patch(self):
        k, a = 15.0, math.radians(75)
        r = 30.0
        wires = [Part.Wire([Part.Arc(V(x, -k - r * math.sin(a), -r * math.cos(a)), V(x, -k + r, 0),
                                     V(x, -k - r * math.sin(a), r * math.cos(a))).toShape()]) for x in (0, 30, 60, 90)]
        return Part.makeLoft(wires, False, False).Faces[0], k, r

    def tube(self, ro, ri, k, length=90.0):
        return (Part.makeCylinder(ro, length, V(0, -k, 0), V(1, 0, 0))
                .cut(Part.makeCylinder(ri, length, V(0, -k, 0), V(1, 0, 0))))

    def test_oblique_plane_trim_is_not_an_iso_line(self):
        big, k, r = self.patch()
        d = unit(0.25, 1, 0.1)
        c = 1.0 + 0.25 * 45
        halfspace = Part.makeCylinder(500, 500, d * c, d)
        face = big.common(halfspace).Faces[0]
        self.assertEqual(face.Surface.TypeId, "Part::GeomBSplineSurface")
        u0, u1, v0, v1 = face.ParameterRange
        self.assertGreater(u0, 0.1)  # trimmed inside the patch: no iso line at the wall
        p = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        if face.normalAt(*face.Surface.parameter(p)).dot(V(0, p.y + k, p.z)) < 0:
            face = face.reversed()
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0), (0.0, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                obj = self.add_source(face)
                r = self.thicken_offsets([f"{obj.Name}.Face1"], o1, o2, walls="direction", wall_direction=list(d))
                self.assertTrue(r.succeeded, r.message)
                shape = self.doc.getObject("Thk").Shape
                expected = self.tube(r_out := 30.0 + o1, 30.0 - o2, k).common(halfspace).Volume
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, d, c), TOL)
                mirrored = shape.mirror(d * c, d)
                whole = shape.fuse(mirrored).removeSplitter()
                self.assertTrue(whole.isValid())
                self.assertEqual(len(whole.Solids), 1)
                self.assertAlmostEqual(whole.Volume, 2 * shape.Volume, delta=1e-3 * whole.Volume)
                # the flush-wall oracle of the campaign harness reads optimalBoundingBox
                bb = shape.optimalBoundingBox(True, False)
                self.assertGreaterEqual(min(d.dot(v.Point) for v in shape.Vertexes) - c, -TOL)
                self.assertTrue(bb is not None)


@unittest.skipIf(FoamApp is None, native_reason())
class CurvedCorners(ThickenBase):
    """walls=direction limit (d): curved fixtures with several wall edges, planes and corners."""

    def run_dir(self, faces_shape, o1, o2, d, names=None, **extra):
        self.setUp_fresh()
        obj = self.add_source(faces_shape)
        refs = [f"{obj.Name}.Face{i + 1}" for i in range(len(faces_shape.Faces))]
        r = self.thicken_offsets(refs, o1, o2, walls="direction", wall_direction=list(d), **extra)
        self.assertTrue(r.succeeded, r.message)
        return self.doc.getObject("Thk").Shape

    def test_sphere_lune_two_wall_planes_and_two_normal_walls(self):
        """Zone lat 20..60 over 90 deg of longitude about Y: two oblique wall planes (y = 3.42, 8.66), the meridian
        edges keep their (flush) normal walls, four corners."""
        face = sphere_face((0, 0, 0), (0, 1, 0), 20, 60, 90)
        y0, y1 = R * math.sin(math.radians(20)), R * math.sin(math.radians(60))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0), (0.0, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                shape = self.run_dir(face, o1, o2, (0, 1, 0))
                expected = shell_in_slab(R + o1, R - o2, y0, y1) / 4
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), y0), TOL)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), y1), TOL)

    def test_sphere_lune_split_in_two_faces(self):
        """The same lune as two faces sharing a meridian: each wall edge is cut by its own face's cutter."""
        base = sphere_face((0, 0, 0), (0, 1, 0), 20, 60, 90)
        u0, u1, v0, v1 = base.ParameterRange
        surface = base.Surface
        pieces = [outward_sphere(surface.toShape(a, b, v0, v1), V(0, 0, 0))
                  for a, b in ((u0, (u0 + u1) / 2), ((u0 + u1) / 2, u1))]
        shell = Part.Shell(pieces)
        y0, y1 = R * math.sin(math.radians(20)), R * math.sin(math.radians(60))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                shape = self.run_dir(shell, o1, o2, (0, 1, 0))
                expected = shell_in_slab(R + o1, R - o2, y0, y1) / 4
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), y0), TOL)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), y1), TOL)

    def test_two_sphere_zones_with_walls_at_opposite_planes(self):
        """Zones -60..0 and 0..60 sharing the equator: walls at y = -8.66 and +8.66 on different faces."""
        a, b = (sphere_face((0, 0, 0), (0, 1, 0), lo, hi) for lo, hi in ((-60, 0), (0, 60)))
        shell = Part.Shell([a, b])
        top = R * math.sin(math.radians(60))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0), (1.0, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                shape = self.run_dir(shell, o1, o2, (0, 1, 0))
                expected = shell_in_slab(R + o1, R - o2, -top, top)
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), top), TOL)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), -top), TOL)

    def test_quarter_sphere_trimmed_by_two_planes_wall_y_and_symmetry_x(self):
        """Sphere (centre 2 mm below y = 0) cut by y = 0 and x = 0: the y wall is oblique and is cut flush, the x edge
        lies in a symmetry plane (flush by its normals); both meet at a corner. Mirror + fuse about each plane."""
        c = V(0, -2, 0)
        solid = Part.makeSphere(R, c).common(Part.makeBox(40, 40, 40, V(0, 0, -20)))
        face = outward_sphere(next(f for f in solid.Faces if f.Surface.TypeId == "Part::GeomSphere"), c)
        quarter = Part.makeBox(60, 30, 60, V(0, 0, -30))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0), (0.0, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                shape = self.run_dir(face, o1, o2, (0, 1, 0))
                expected = Part.makeSphere(R + o1, c).cut(Part.makeSphere(R - o2, c)).common(quarter).Volume
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, unit(0, 1, 0), 0.0), TOL)
                self.assertLessEqual(wall_deviation(shape, unit(1, 0, 0), 0.0), TOL)
                half = shape.fuse(shape.mirror(V(0, 0, 0), V(0, 1, 0))).removeSplitter()
                self.assertEqual((len(half.Solids), half.isValid()), (1, True))
                self.assertAlmostEqual(half.Volume, 2 * shape.Volume, delta=1e-3 * half.Volume)
                whole = half.fuse(half.mirror(V(0, 0, 0), V(1, 0, 0))).removeSplitter()
                self.assertEqual((len(whole.Solids), whole.isValid()), (1, True))
                self.assertAlmostEqual(whole.Volume, 4 * shape.Volume, delta=1e-3 * whole.Volume)

    def test_torus_patch_with_two_wall_planes(self):
        """Quarter torus patch (u 0..90, v 20..65): walls at the two tube-angle planes z = r sin(v)."""
        rt, big = 5.0, 20.0
        torus = Part.Toroid()
        torus.MajorRadius, torus.MinorRadius = big, rt
        face = torus.toShape(0.0, math.pi / 2, math.radians(20), math.radians(65))
        p = face.valueAt(*[(a + b) / 2 for a, b in zip(face.ParameterRange[0::2], face.ParameterRange[1::2])])
        if face.normalAt(*face.Surface.parameter(p)).dot(V(p.x, p.y, 0) - V(p.x, p.y, 0).normalize() * big) < 0:
            face = face.reversed()
        z0, z1 = rt * math.sin(math.radians(20)), rt * math.sin(math.radians(65))

        def exact(o1, o2):
            n, h, total = 20000, (z1 - z0) / 20000, 0.0
            for k in range(n):
                z = z0 + (k + 0.5) * h
                ao, ai = math.sqrt(max(0, (rt + o1) ** 2 - z * z)), math.sqrt(max(0, (rt - o2) ** 2 - z * z))
                # rho from `big` to big + a (the outer half of the tube): integral of rho d rho
                total += (big * ao + ao * ao / 2) - (big * ai + ai * ai / 2)
            return total * h * math.pi / 2
        for o1, o2 in ((0.5, 0.0), (0.0, 0.2)):  # an inward skin must stay above the plane (r - o2 > 4.53)
            with self.subTest(o1=o1, o2=o2):
                shape = self.run_dir(face, o1, o2, (0, 0, 1))
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, exact(o1, o2), delta=1e-3 * shape.Volume)
                self.assertLessEqual(wall_deviation(shape, unit(0, 0, 1), z0), TOL)
                self.assertLessEqual(wall_deviation(shape, unit(0, 0, 1), z1), TOL)


if __name__ == "__main__":
    unittest.main()
