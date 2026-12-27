"""CAD.SURFACE.THICKEN T4: walls=direction (Plan/artifacts/thicken-w2-20261013/t4-walls/DESIGN.md).

Oracles are independent of the product code: closed-form areas (plane, L), an OCCT tube-and-half-space
construction for the cylinder / B-spline patches, the flush plane itself for the walls, and a mirror +
fuse for the half-model closure. Tolerance 0.01 mm everywhere; nothing is loosened.
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import (FoamApp, OP, TOL, ThickenBase, native_reason)  # noqa: E402
from _native import native_foamcad  # noqa: E402,F401

if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402,F401

    V = FoamApp.Vector


def unit(*a):
    v = V(*a)
    v.normalize()
    return v


def wall_deviation(solid, d, c):
    """Largest distance from plane d.x = c of the planar faces lying wholly within 10 tolerances of it."""
    devs = []
    for f in solid.Faces:
        pts = [v.Point for v in f.Vertexes]
        # (BUG-5220: a ring end of the tube is a plane too, and its corners can all lie on d.x = c: not a wall)
        if f.Surface.TypeId == "Part::GeomPlane" and f.Surface.Axis.cross(d).Length < 1e-6 \
                and all(abs(d.dot(p) - c) <= 10 * TOL for p in pts):
            devs += [abs(d.dot(p) - c) for p in pts]
            devs += [abs(d.dot(p) - c) for p in (f.valueAt(*uv) for uv in [
                (f.ParameterRange[0] + (f.ParameterRange[1] - f.ParameterRange[0]) * i / 4,
                 f.ParameterRange[2] + (f.ParameterRange[3] - f.ParameterRange[2]) * j / 4)
                for i in range(5) for j in range(5)] if f.isPartOfDomain(*uv))]
    return max(devs) if devs else None


def reach_beyond(solid, d, c, sigma):
    return max(-sigma * (d.dot(v.Point) - c) for v in solid.Vertexes)


def sphere_face(centre, axis, lat0, lat1, trim_y=None):
    """Sphere R10 face with its normal pointing out of the centre: a zone lat0..lat1 about `axis`
    (degrees), or, with `trim_y`, the part of the whole sphere above the plane y = trim_y."""
    c = V(*centre)
    if trim_y is None:
        face = Part.makeSphere(10, c, V(*axis), lat0, lat1, 360).Faces[0]
    else:
        solid = Part.makeSphere(10, c).common(Part.makeBox(40, 40, 40, V(-20, trim_y, -20)))
        face = next(f for f in solid.Faces if f.Surface.TypeId == "Part::GeomSphere")
    u0, u1, v0, v1 = face.ParameterRange
    p = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
    return face if face.normalAt(*face.Surface.parameter(p)).dot(p - c) > 0 else face.reversed()


def shell_between(centre, ro, ri):
    return Part.makeSphere(ro, V(*centre)).cut(Part.makeSphere(ri, V(*centre)))


def cylinder_patch(R, L, alpha_deg):
    """Cylinder (axis X) patch u in [-alpha, +alpha]; the chord plane's normal is the radial at u = 0."""
    cyl = Part.Cylinder()
    cyl.Radius, cyl.Axis, cyl.Center = R, V(1, 0, 0), V(0, 0, 0)
    a = math.radians(alpha_deg)
    face = cyl.toShape(-a, a, 0, L)
    d = unit(*cyl.value(0, 0))
    return face, d, R * math.cos(a)


def outward(face, axis_point=None):
    axis_point = V(0, 0, 0) if axis_point is None else axis_point
    p = face.valueAt(*[(a + b) / 2 for a, b in zip(face.ParameterRange[0::2], face.ParameterRange[1::2])])
    return face.normalAt(*face.Surface.parameter(p)).dot(V(0, p.y - axis_point.y, p.z - axis_point.z)) > 0


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenWallsDirection(ThickenBase):
    def ref(self, face, name="Skin"):
        obj = self.add_source(face, name)
        return obj, [f"{obj.Name}.Face1"]

    def thicken_dir(self, refs, o1, o2, direction, **extra):
        return self.thicken_offsets(refs, o1, o2, walls="direction", wall_direction=list(direction), **extra)

    def solid_of(self, result):
        self.assertTrue(result.succeeded, result.message)
        obj = self.doc.getObject("Thk")
        return obj, obj.Shape

    # ------------------------------------------------------------ geometry

    def test_plane_tilted_direction_volume_and_flush(self):
        _, refs = self.ref(Part.makePlane(100, 50))
        d = unit(0, 1, 1)
        obj, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, d))
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        self.assertAlmostEqual(shape.Volume, 100 * 50 * 5.0, delta=100 * 50 * 5.0 * 1e-3)
        for c, sigma in ((0.0, 1.0), (50 / math.sqrt(2), -1.0)):
            self.assertLessEqual(wall_deviation(shape, d, c), TOL)
            self.assertLessEqual(reach_beyond(shape, d, c, sigma), TOL)
        self.assertEqual(obj.Walls, "direction")

    def test_small_plate_whose_overhang_cuts_away_sample_points(self):
        """20 x 10 plate, 3 / 2 skins, wall planes 45 deg: the 3 mm overhang is a third of the plate."""
        _, refs = self.ref(Part.makePlane(20, 10))
        d = unit(0, 1, 1)
        _, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, d))
        self.assertTrue(shape.isValid())
        self.assertAlmostEqual(shape.Volume, 20 * 10 * 5.0, delta=20 * 10 * 5.0 * 1e-3)
        for c, sigma in ((0.0, 1.0), (10 / math.sqrt(2), -1.0)):
            self.assertLessEqual(wall_deviation(shape, d, c), TOL)

    def test_half_cylinder_symmetry_plane_then_mirror_closes(self):
        R, L = 30.0, 100.0
        face, d, k = cylinder_patch(R, L, 90.0)
        _, refs = self.ref(face)
        _, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, d))
        ro, ri = (R + 3, R - 2) if outward(face) else (R + 2, R - 3)
        self.assertAlmostEqual(shape.Volume, math.pi / 2 * (ro * ro - ri * ri) * L, delta=1e-3 * shape.Volume)
        self.assertLessEqual(wall_deviation(shape, d, 0.0), TOL)
        whole = shape.fuse(shape.mirror(V(0, 0, 0), d)).removeSplitter()
        self.assertTrue(whole.isValid())
        self.assertEqual((len(whole.Solids), len(whole.Shells)), (1, 1))
        self.assertAlmostEqual(whole.Volume, math.pi * (ro * ro - ri * ri) * L, delta=1e-3 * whole.Volume)

    def test_oblique_half_loft_mirror_fuse_closes_via_facade(self):
        """Half skin leaving XZ obliquely: walls=direction Y, CAD.MIRROR + CAD.BOOLEAN.FUSE -> one closed solid."""
        def section(x, lift=0.0):
            return [[Quantity(c, "mm") for c in p] for p in (
                (x, 0, 8 + lift), (x, 4, 10 + lift), (x, 8, lift), (x, 4, -10 + lift), (x, 0, -8 + lift))]
        for name, x, lift in (("A", 0, 0), ("B", 20, 2), ("C", 40, 0)):
            r = self.run_op("CAD.CURVE.CREATE", kind="spline", name=name, poles=section(x, lift), degree=3)
            self.assertTrue(r.succeeded, r.message)
        r = self.run_op("CAD.LOFT", sections=["A", "B", "C"], solid=False, name="Patch")
        self.assertTrue(r.succeeded, r.message)
        r = self.thicken_offsets(["Patch.Face1"], 1.0, 0.5, walls="direction", wall_direction="Y", name="Half")
        self.assertTrue(r.succeeded, r.message)
        half = self.doc.getObject("Half").Shape
        self.assertTrue(half.isValid())
        flush = [f for f in half.Faces if f.Surface.TypeId == "Part::GeomPlane"
                 and all(abs(v.Point.y) <= TOL for v in f.Vertexes)]
        self.assertEqual(len(flush), 2)  # BoundBox is loose on B-splines, so check the wall faces
        r = self.run_op("CAD.MIRROR", base="Half", plane="XZ", name="Mir")
        self.assertTrue(r.succeeded, r.message)
        r = self.run_op("CAD.BOOLEAN.FUSE", base="Half", tools=["Mir"], name="Whole")
        self.assertTrue(r.succeeded, r.message)
        whole = self.doc.getObject("Whole").Shape
        self.assertTrue(whole.isValid())
        self.assertEqual((len(whole.Solids), len(whole.Shells)), (1, 1))
        self.assertTrue(whole.Shells[0].isClosed())
        self.assertAlmostEqual(whole.Volume, 2 * half.Volume, delta=1e-3 * whole.Volume)

    def test_cylinder_patch_surface_leaves_plane_at_60_degrees(self):
        R, L = 30.0, 100.0
        face, d, k = cylinder_patch(R, L, 60.0)
        _, refs = self.ref(face)
        _, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, d))
        ro, ri = (R + 3, R - 2) if outward(face) else (R + 2, R - 3)
        tube = Part.makeCylinder(ro, L, V(0, 0, 0), V(1, 0, 0)).cut(Part.makeCylinder(ri, L, V(0, 0, 0), V(1, 0, 0)))
        expected = tube.common(Part.makeCylinder(1000, 1000, d * k, d)).Volume
        self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
        self.assertLessEqual(wall_deviation(shape, d, k), TOL)
        self.assertLessEqual(reach_beyond(shape, d, k, 1.0), TOL)

    def test_bspline_loft_patch(self):
        R, k, L = 30.0, 15.0, 90.0
        w = math.sqrt(R * R - k * k)
        wires = [Part.Wire([Part.Arc(V(x, 0, -w), V(x, R - k, 0), V(x, 0, w)).toShape()]) for x in (0, 30, 60, 90)]
        face = Part.makeLoft(wires, False, False).Faces[0]
        self.assertEqual(face.Surface.TypeId, "Part::GeomBSplineSurface")
        _, refs = self.ref(face)
        _, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, (0, 1, 0)))
        out = outward(face, V(0, -k, 0))
        ro, ri = (R + 3, R - 2) if out else (R + 2, R - 3)
        tube = (Part.makeCylinder(ro, L, V(0, -k, 0), V(1, 0, 0))
                .cut(Part.makeCylinder(ri, L, V(0, -k, 0), V(1, 0, 0))))
        expected = tube.common(Part.makeBox(L, 100, 100, V(0, 0, -50))).Volume
        self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
        self.assertLessEqual(wall_deviation(shape, V(0, 1, 0), 0.0), TOL)

    def test_two_face_L_each_edge_cut_in_its_own_plane(self):
        box = Part.makeBox(100, 50, 40)
        bottom = next(f for f in box.Faces if abs(f.CenterOfMass.z) < 1e-9)
        front = next(f for f in box.Faces if abs(f.CenterOfMass.y) < 1e-9)
        obj = self.add_source(Part.Compound([bottom, front]), "L")
        d = unit(0, 1, 1)
        _, shape = self.solid_of(self.thicken_dir([f"{obj.Name}.Face1", f"{obj.Name}.Face2"], 3.0, 2.0, d))

        def area(poly):
            return abs(sum(poly[i][0] * poly[(i + 1) % 4][1] - poly[(i + 1) % 4][0] * poly[i][1]
                           for i in range(4))) / 2
        # box faces face outward: First Offset 3 is the convex side (b), Second Offset 2 the corner side (a)
        a, b = 2.0, 3.0
        if shape.BoundBox.ZMin > -2.5:  # first face normal came out the other way
            a, b = b, a
        p1 = [(0, -b), (50 + b, -b), (50 - a, a), (0, a)]
        p2 = [(-b, 0), (a, 0), (a, 40 - a), (-b, 40 + b)]
        expected = 100 * (area(p1) + area(p2) - a * a + math.pi * b * b / 4)
        self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
        self.assertLessEqual(wall_deviation(shape, d, 50 / math.sqrt(2)), TOL)
        self.assertLessEqual(wall_deviation(shape, d, 40 / math.sqrt(2)), TOL)

    def test_other_free_edges_keep_normal_walls(self):
        _, refs = self.ref(Part.makePlane(100, 50))
        _, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, unit(0, 1, 1)))
        bb = shape.BoundBox  # x ends are normal walls: x stays 0..100
        self.assertAlmostEqual(bb.XMin, 0.0, delta=1e-6)
        self.assertAlmostEqual(bb.XMax, 100.0, delta=1e-6)

    def test_walls_normal_is_today(self):
        _, refs = self.ref(Part.makePlane(100, 50))
        _, shape = self.solid_of(self.thicken_offsets(refs, 3.0, 2.0, walls="normal"))
        self.assertAlmostEqual(shape.Volume, 100 * 50 * 5.0, delta=100 * 50 * 5.0 * 1e-3)

    # ------------------------------------------------------------ refusals (typed, document unchanged)

    def test_refusals(self):
        _, refs = self.ref(Part.makePlane(100, 50))
        cases = {
            "direction without wall_direction": dict(walls="direction"),
            "wall_direction with walls=normal": dict(walls="normal", wall_direction=[0, 1, 0]),
            "wall_direction without walls": dict(wall_direction=[0, 1, 0]),
            "unknown walls": dict(walls="perpendicular", wall_direction=[0, 1, 0]),
            "zero direction": dict(walls="direction", wall_direction=[0, 0, 0]),
            "parallel to the surface normal": dict(walls="direction", wall_direction=[0, 0, 1]),
            "within 15 degrees of the normal": dict(walls="direction", wall_direction=[0, math.sin(math.radians(10)),
                                                                                         math.cos(math.radians(10))]),
            "no boundary edge in a plane perpendicular to it": dict(walls="direction", wall_direction=[1, 1, 0]),
        }
        for label, extra in cases.items():
            with self.subTest(label):
                self.assert_clean_refusal(lambda extra=extra: self.thicken_offsets(refs, 3.0, 2.0, **extra))

    def test_refusal_message_names_the_remedy(self):
        _, refs = self.ref(Part.makePlane(100, 50))
        r = self.thicken_offsets(refs, 3.0, 2.0, walls="direction", wall_direction=[0, 0, 1])
        self.assertFalse(r.succeeded)
        self.assertIn("walls=normal", r.message)

    # ------------------------------------------------------------ fix round: NEW-W2-6..9, 12

    def test_no_flush_edge_refusal_is_typed_and_names_edges_and_direction(self):
        """NEW-W2-6: walls=direction that would change nothing is a user error: INVALID_INPUT, with the free
        edges and the direction in the message."""
        from foamcad.facade.params import INVALID_INPUT  # noqa: PLC0415
        _, refs = self.ref(Part.makePlane(100, 50))
        r = self.assert_clean_refusal(lambda: self.thicken_dir(refs, 3.0, 2.0, (1, 1, 0)), code=INVALID_INPUT)
        self.assertIn("0.7071, 0.7071, 0", r.message)
        self.assertEqual(r.message.count("selected face 1 edge"), 4)  # all four free edges named
        self.assertIn("walls=normal", r.message)

    def test_halfcap_trimmed_by_the_wall_plane_extends_and_closes(self):
        """NEW-W2-7: a sphere trimmed by the plane y = 0 (centre below it), walls=direction Y."""
        face = sphere_face((0, -2, 0), None, 0, 0, trim_y=0.0)
        half_space = Part.makeBox(60, 30, 60, V(-30, 0, -30))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0), (1.0, 1.0), (0.0, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                _, refs = self.ref(face)
                _, shape = self.solid_of(self.thicken_dir(refs, o1, o2, (0, 1, 0)))
                expected = shell_between((0, -2, 0), 10 + o1, 10 - o2).common(half_space).Volume
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, V(0, 1, 0), 0.0), TOL)
                self.assertLessEqual(reach_beyond(shape, V(0, 1, 0), 0.0, 1.0), TOL)
                whole = shape.fuse(shape.mirror(V(0, 0, 0), V(0, 1, 0))).removeSplitter()
                self.assertTrue(whole.isValid())
                self.assertEqual(len(whole.Solids), 1)
                self.assertAlmostEqual(whole.Volume, 2 * shape.Volume, delta=1e-3 * whole.Volume)

    def test_sphere_zone_inward_offset_reaches_both_wall_planes(self):
        """NEW-W2-8: zone lat 0..60 about Y, an inward skin falls short of the lat-60 plane by the curvature."""
        face = sphere_face((0, 0, 0), (0, 1, 0), 0, 60)
        top = 10 * math.sin(math.radians(60))
        slab = Part.makeBox(60, top, 60, V(-30, 0, -30))
        for o1, o2 in ((0.5, 1.0), (1.0, 1.0), (0.0, 1.0), (1.0, 0.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                _, refs = self.ref(face)
                _, shape = self.solid_of(self.thicken_dir(refs, o1, o2, (0, 1, 0)))
                expected = shell_between((0, 0, 0), 10 + o1, 10 - o2).common(slab).Volume
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)
                self.assertLessEqual(wall_deviation(shape, V(0, 1, 0), top), TOL)
                whole = shape.fuse(shape.mirror(V(0, 0, 0), V(0, 1, 0))).removeSplitter()
                self.assertEqual((len(whole.Solids), whole.isValid()), (1, True))
                self.assertAlmostEqual(whole.Volume, 2 * shape.Volume, delta=1e-3 * whole.Volume)

    def test_plate_far_from_the_origin_is_cut_at_its_planes(self):
        """The wall cutter is a disc about the foot of the origin's perpendicular; a model 1000 mm out missed it."""
        d = unit(0, 1, 1)
        _, refs = self.ref(Part.makePlane(100, 50, V(1000, 0, 0)))
        _, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, d))
        self.assertAlmostEqual(shape.Volume, 100 * 50 * 5.0, delta=100 * 50 * 5.0 * 1e-3)
        for c in (0.0, 50 / math.sqrt(2)):
            self.assertLessEqual(wall_deviation(shape, d, c), TOL)

    def test_pole_face_thickens_with_a_flush_wall(self):
        """NEW-W2-9 / BUG-308: a hemisphere about Y (a degenerate pole edge) thickens; no raw 'undefined curve type'.
        Volume and mirror closure are in test_surface_thicken_topology_native."""
        _, refs = self.ref(sphere_face((0, 0, 0), (0, 1, 0), 0, 90))
        for o1, o2 in ((1.0, 0.0), (0.5, 1.0)):
            with self.subTest(o1=o1, o2=o2):
                self.setUp_fresh()
                _, refs = self.ref(sphere_face((0, 0, 0), (0, 1, 0), 0, 90))
                _, shape = self.solid_of(self.thicken_dir(refs, o1, o2, (0, 1, 0)))
                expected = 2 * math.pi / 3 * ((10 + o1) ** 3 - (10 - o2) ** 3)
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                self.assertAlmostEqual(shape.Volume, expected, delta=1e-3 * expected)

    def symmetric_of(self, half, plane, **extra):
        return self.run_op("CAD.SURFACE.SYMMETRIC", half=half, plane=plane, name="Whole", **extra)

    def assert_whole_is_twice(self, half_obj, whole_obj):
        half, whole = half_obj.Shape, whole_obj.Shape
        self.assertTrue(whole.isValid())
        self.assertEqual((len(whole.Solids), len(whole.Shells)), (1, 1))
        self.assertTrue(whole.Shells[0].isClosed())
        self.assertAlmostEqual(whole.Volume, 2 * half.Volume, delta=1e-4 * whole.Volume)

    def test_symmetric_closes_a_thicken_half_model(self):
        """NEW-W2-12: CAD.SURFACE.SYMMETRIC accepts the Thicken half (flush wall dropped, mirror sewn): one valid
        closed solid of twice the half volume, as a parametric feature."""
        face, d, _ = cylinder_patch(30.0, 100.0, 90.0)
        plane = {0: "YZ", 1: "XZ", 2: "XY"}[max(range(3), key=lambda k: abs((d.x, d.y, d.z)[k]))]
        _, refs = self.ref(face)
        r = self.thicken_dir(refs, 3.0, 2.0, d, name="Half")
        self.assertTrue(r.succeeded, r.message)
        half_obj = self.doc.getObject("Half")
        r = self.symmetric_of(["Half"], plane, continuity="G2")
        self.assertTrue(r.succeeded, r.message)
        whole = self.doc.getObject("Whole")
        self.assert_whole_is_twice(half_obj, whole)
        before = whole.Shape.Volume
        whole.touch()
        self.doc.recompute()
        self.assertAlmostEqual(whole.Shape.Volume, before, delta=1e-6 * before)

    def test_symmetric_thicken_half_oblique_loft_g0_and_honest_refusal_above(self):
        """The oblique half leaves its plane at an angle: G0 closes it (a crease), G1 is refused with the crease
        measured and the document untouched; the half given as its faces (wall left out) closes too."""
        def section(x, lift=0.0):
            return [[Quantity(c, "mm") for c in p] for p in (
                (x, 0, 8 + lift), (x, 4, 10 + lift), (x, 8, lift), (x, 4, -10 + lift), (x, 0, -8 + lift))]
        for name, x, lift in (("A", 0, 0), ("B", 20, 2), ("C", 40, 0)):
            self.assertTrue(self.run_op("CAD.CURVE.CREATE", kind="spline", name=name, poles=section(x, lift),
                                        degree=3).succeeded)
        self.assertTrue(self.run_op("CAD.LOFT", sections=["A", "B", "C"], solid=False, name="Patch").succeeded)
        r = self.thicken_offsets(["Patch.Face1"], 1.0, 0.5, walls="direction", wall_direction="Y", name="Half")
        self.assertTrue(r.succeeded, r.message)
        half_obj = self.doc.getObject("Half")
        r = self.assert_clean_refusal(lambda: self.symmetric_of(["Half"], "XZ", continuity="G1"))
        self.assertIn("G1", r.message)
        self.assertIn("stays as it is", r.message)
        r = self.symmetric_of(["Half"], "XZ", continuity="G0")
        self.assertTrue(r.succeeded, r.message)
        self.assert_whole_is_twice(half_obj, self.doc.getObject("Whole"))
        wall = {i for i, f in enumerate(half_obj.Shape.Faces) if f.Surface.TypeId == "Part::GeomPlane"
                and all(abs(v.Point.y) < 1e-6 for v in f.Vertexes)}
        keep = [f"Half.Face{i + 1}" for i in range(len(half_obj.Shape.Faces)) if i not in wall]
        self.doc.removeObject("Whole")
        self.doc.recompute()
        r = self.symmetric_of(keep, "XZ", continuity="G0", solid=True)
        self.assertTrue(r.succeeded, r.message)
        self.assert_whole_is_twice(half_obj, self.doc.getObject("Whole"))

    # ------------------------------------------------------------ feature round trip

    def test_feature_recomputes_and_edits(self):
        _, refs = self.ref(Part.makePlane(100, 50))
        obj, shape = self.solid_of(self.thicken_dir(refs, 3.0, 2.0, unit(0, 1, 1)))
        before = shape.Volume
        obj.touch()
        self.doc.recompute()
        self.assertAlmostEqual(obj.Shape.Volume, before, delta=1e-6)
        self.assertAlmostEqual(obj.WallDirection.y, math.sqrt(0.5), places=9)
        r = self.run_op("CAD.FEATURE.SET", object=obj.Name, property="Walls", value="normal")
        self.assertTrue(r.succeeded, r.message)


@unittest.skipIf(FoamApp is None, native_reason())
class WallsOptions(unittest.TestCase):
    """surface_utils.thicken_options: the walls / wall_direction rules."""

    def test_parse(self):
        from foamcad.cad import surface_utils as su  # noqa: PLC0415
        base = {"offset1": Quantity(2.0, "mm")}
        opts = su.thicken_options({**base, "walls": "Direction", "wall_direction": "Y"})
        self.assertEqual((opts["walls"], opts["wall_direction"]), ("direction", (0.0, 1.0, 0.0)))
        opts = su.thicken_options({**base, "walls": "direction", "wall_direction": [0, 3, 4]})
        self.assertEqual(opts["wall_direction"], (0.0, 0.6, 0.8))
        self.assertEqual(su.thicken_options(base)["walls"], "normal")
        self.assertIsNone(su.thicken_options({**base, "walls": None, "wall_direction": None})["wall_direction"])


if __name__ == "__main__":
    unittest.main()
