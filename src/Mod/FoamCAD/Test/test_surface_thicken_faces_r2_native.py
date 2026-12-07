"""CAD.SURFACE.THICKEN fix round 2, per-face offsets and results
(Plan/artifacts/thicken-w2-20261013/fix-round-2/faces-result/STATUS.md).

BUG-310  a skin of 24+ faces with a few changed faces is the uniform solid corrected locally (method
         "uniform_and_local"), exact against the analytic volume, with the changed faces' own skins.
T6 (a)   a convex corner whose faces reach different distances is built (spherical cells meeting in planar
         bisector walls): analytic box-corner volume, plus a membership oracle independent of the tool.
T6 (c)   face_offsets with the legacy thickness, and with walls=direction.
BUG-317  the 45-face airliner skin with three faces at their own offsets is thickened (it was refused with
         the raw OCCT text "StdFail_NotDone").
T5 (d)   add / cut into a PartDesign::Body stays one parametric Part feature, one undo step.
T5 (e)   add / cut with the thickened airliner skin as the tool.
"""
import itertools
import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_surface_thicken_native as base  # noqa: E402
from test_surface_thicken_native import FoamApp, OP, TOL, ThickenBase, native_reason  # noqa: E402

if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.cad import surface_utils as su  # noqa: E402
    from foamcad.cad.thicken_robust import reliable_volume  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402

    V = FoamApp.Vector

_AIRLINER_REL = Path("Plan") / "artifacts" / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd"
# beside src/Mod/FoamCAD/Test the Plan tree is five levels up; from build/release/Mod/FoamCAD/Test it is one more
AIRLINER = next((root / _AIRLINER_REL for root in list(Path(__file__).resolve().parents) + [Path("N:/FoamCAD")]
                 if (root / _AIRLINER_REL).is_file()), Path(__file__).resolve().parents[5] / _AIRLINER_REL)
HAVE_AIRLINER = AIRLINER.is_file()


# ------------------------------------------------------------------ fixtures and the independent oracle


def outward_corner(w=20.0):
    """The three faces of a w-cube meeting at the origin, normals out of the cube, ordered x, y, z."""
    faces = [f for f in Part.makeBox(w, w, w).Faces
             if f.BoundBox.XMin == 0.0 and f.BoundBox.YMin == 0.0 and f.BoundBox.ZMin == 0.0]
    centre = V(w / 2, w / 2, w / 2)
    faces = [f if su._normal(f, f.CenterOfMass).dot(f.CenterOfMass - centre) > 0 else f.reversed() for f in faces]
    return sorted(faces, key=lambda f: max(range(3), key=lambda i: abs(su._normal(f, f.CenterOfMass)[i])))


def corner_volume(b, w=20.0):
    """Slabs w*w*b_i, a quarter-cylinder half-wedge w*pi/4*b_i^2 per face (each face owns half of two wedges), and the
    corner: face k owns the Voronoi cell of its normal, a sixth of an octant sphere of radius b_k (pi/18 b_k^3)."""
    return w * w * sum(b) + w * math.pi / 4 * sum(x * x for x in b) + math.pi / 18 * sum(x ** 3 for x in b)


def pyramid():
    """Four triangles of a square pyramid (apex 10 above a 20 x 20 base), normals pointing out, one apex vertex."""
    apex = V(0, 0, 10)
    ring = [V(10, 10, 0), V(-10, 10, 0), V(-10, -10, 0), V(10, -10, 0)]
    faces = []
    for i in range(4):
        f = Part.Face(Part.makePolygon([apex, ring[i], ring[(i + 1) % 4], apex]))
        out = su._normal(f, f.CenterOfMass).dot(f.CenterOfMass - V(0, 0, 5)) > 0
        faces.append(f if out else f.reversed())
    shell = Part.Shell(faces)
    shell.sewShape()
    faces, _ = su.unify_orientation(list(shell.Faces))
    return faces


def in_cone(u, normals):
    """True when the unit vector u is a non-negative combination of some of the normals."""
    import numpy as np  # noqa: PLC0415
    target = np.array([u.x, u.y, u.z])
    for m in (1, 2, 3):
        for sub in itertools.combinations(normals, m):
            a, *_ = np.linalg.lstsq(np.array([[n[c] for n in sub] for c in range(3)]), target, rcond=None)
            if (a >= -1e-9).all() and np.linalg.norm(np.array([[n[c] for n in sub] for c in range(3)]) @ a - target) < 1e-7:
                return True
    return False


def expected_inside(faces, offsets, source, p):
    """(inside?, margin) of the point p by the definition of the solid, or None on the source: p is in the solid
    iff its distance to the source lies within the reach of the face whose normal is angularly nearest to
    p - q (q the nearest source point, the faces incident to q)."""
    from foamcad.cad.thicken_faces import side_reach  # noqa: PLC0415
    d, sols, info = source.distToShape(Part.Vertex(p))
    if d < 1e-9:
        return None
    q = sols[0][0]
    kind, index = info[0][0], info[0][1]
    u = p - q
    u.normalize()
    if kind == "Face":
        ids = [k for k, f in enumerate(faces) if f.isSame(source.Faces[index])]
    elif kind == "Edge":
        ids = [k for k, f in enumerate(faces) if any(source.Edges[index].isSame(e) for e in f.Edges)]
    else:
        ids = [k for k, f in enumerate(faces) if any(source.Vertexes[index].isSame(v) for v in f.Vertexes)]
    if kind != "Face" and not any(in_cone(u, [su._normal(faces[k], q) * sgn for k in ids]) for sgn in (1, -1)):
        return False, 1.0
    best, bk, bs = -9, None, 1
    for k in ids:
        n = su._normal(faces[k], q)
        for s in (1, -1):
            if s * u.dot(n) > best:
                best, bk, bs = s * u.dot(n), k, s
    a, b = side_reach(*offsets[bk], bs)
    return a <= d <= b, min(abs(d - a), abs(d - b)) if a > 0 else abs(d - b)


def oracle_mismatches(solid, faces, offsets, box, n, seed=1, margin=0.03):
    """(points judged, [mismatches]) of `solid` against the definition, on n random points of `box`."""
    import random  # noqa: PLC0415
    source = Part.Compound(faces)
    rnd = random.Random(seed)
    bad, used = [], 0
    for _ in range(n):
        p = V(rnd.uniform(box.XMin, box.XMax), rnd.uniform(box.YMin, box.YMax), rnd.uniform(box.ZMin, box.ZMax))
        r = expected_inside(faces, offsets, source, p)
        if r is None or r[1] < margin:
            continue
        used += 1
        if solid.isInside(p, 1e-7, False) != r[0]:
            bad.append((round(p.x, 3), round(p.y, 3), round(p.z, 3), r[0]))
    return used, bad


def cylinder_grid(nu, nv, sectors=20, radius=100.0, height=10.0):
    """nu x nv patches of a radius-100 cylinder (sector angle 2 pi / sectors, each height / nv tall), sewn, normals out."""
    cyl = Part.Cylinder()
    cyl.Radius = radius
    th = 2 * math.pi / sectors
    patches = [cyl.toShape(a * th, (a + 1) * th, height * b / nv, height * (b + 1) / nv)
               for a in range(nu) for b in range(nv)]
    comp = Part.Compound(patches)
    comp.sewShape()
    faces = list(comp.Faces)
    faces, _ = su.unify_orientation(faces)
    if su._normal(faces[0], faces[0].CenterOfMass).dot(V(faces[0].CenterOfMass.x, faces[0].CenterOfMass.y, 0)) < 0:
        faces = [f.reversed() for f in faces]
    return faces, 2 * math.pi / sectors * (height / nv) / 2


def open_airliner():
    """(open fuselage faces) from the benchmark model: the tube without its planar tail cap."""
    tmp = Path(tempfile.mkdtemp(prefix="thk_r2_"))
    doc = FoamApp.openDocument(str(shutil.copy(AIRLINER, tmp / AIRLINER.name)))
    try:
        fus = doc.getObject("Fuselage").Shape.copy()
    finally:
        FoamApp.closeDocument(doc.Name)
    cap = next(i for i, f in enumerate(fus.Faces) if f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(0, 0).x < -0.999)
    return [f for i, f in enumerate(fus.Faces) if i != cap]


# ------------------------------------------------------------------ kernel tests


@unittest.skipIf(FoamApp is None, native_reason())
class ConvexCornerUnequalReaches(unittest.TestCase):
    """T6 (a): a vertex ring of faces with different reaches is built (it was refused)."""

    def test_box_corner_matches_the_analytic_volume(self):
        faces = outward_corner()
        for b in ((1, 1, 1), (1, 2, 3), (3, 1, 2), (2, 2, 0.5), (1, 1, 4)):
            with self.subTest(reach=b):
                solid, report = su.thicken(faces, 1.0, 0.0, TOL, False, face_offsets=[(x, 0.0) for x in b])
                want = corner_volume(b)
                self.assertTrue(solid.isValid())
                self.assertEqual(len(solid.Solids), 1)
                self.assertLessEqual(abs(solid.Volume - want) / want, 1e-6, "%.6f vs %.6f" % (solid.Volume, want))
                self.assertLessEqual(report["far_skin_error_mm"], TOL)

    def test_pyramid_apex_agrees_with_the_membership_definition(self):
        faces = pyramid()
        for reach, inner in (((1, 2, 3, 4), 0.0), ((2, 0.5, 2, 0.5), 0.25)):
            with self.subTest(reach=reach, inner=inner):
                offsets = [(r, -inner) for r in reach]  # material from `inner` to `r` along the normal
                solid, _ = su.thicken(faces, 1.0, 0.0, TOL, False, face_offsets=offsets)
                used, bad = oracle_mismatches(solid.Solids[0], faces, offsets, solid.BoundBox, 500)
                self.assertGreater(used, 400)
                self.assertEqual(bad, [])

    def test_the_oracle_does_see_a_wrong_corner(self):
        """Negative control: the uniform solid is not the unequal one, and the oracle says so."""
        faces = pyramid()
        offsets = [(3.0, 0.0), (1.0, 0.0), (1.0, 0.0), (1.0, 0.0)]
        wrong, _ = su.thicken(faces, 1.0, 0.0, TOL, False)
        used, bad = oracle_mismatches(wrong.Solids[0], faces, offsets, wrong.BoundBox, 500)
        self.assertGreater(len(bad), 5, "%d points judged" % used)


@unittest.skipIf(FoamApp is None, native_reason())
class DroppedLocalRoute(unittest.TestCase):
    """A skin that qualifies for the local route but whose uniform thicken fails (its 30 s budget under machine load) falls
    to the slab route; the report and any refusal say so instead of leaving a slow slab run unexplained."""

    def setUp(self):
        self.old = su._thicken

        def failing(*a, **k):
            raise su.SurfaceUtilityError("the 30 s time limit was hit (test)")
        self.failing = failing

    def tearDown(self):
        su._thicken = self.old

    def offsets(self):
        o = [(1.0, 0.0)] * 30
        o[7] = (2.0, 0.0)
        return o

    def test_report_names_why_the_local_route_was_dropped(self):
        faces, _ = cylinder_grid(6, 5)
        from foamcad.cad import thicken_faces as tf  # noqa: PLC0415
        shared = su.check_faces(faces)
        calls = {"n": 0}
        real = su._thicken

        def once(*a, **k):
            calls["n"] += 1
            raise su.SurfaceUtilityError("the 30 s time limit was hit (test)")
        su._thicken = once
        solid, report = tf.thicken_per_face(faces, shared, self.offsets(), TOL)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(report["method"], "slabs_and_steps")
        self.assertIn("time limit", report["local_route_dropped"])
        self.assertTrue(solid.isValid())
        su._thicken = real

    def test_a_refusal_after_the_drop_carries_the_reason(self):
        faces, _ = cylinder_grid(6, 5)
        from foamcad.cad import thicken_faces as tf  # noqa: PLC0415
        shared = su.check_faces(faces)
        su._thicken = self.failing
        real_fuse = tf._fuse

        def broken(*a, **k):
            raise su.SurfaceUtilityError("no slab (test)")
        tf._fuse = broken
        try:
            with self.assertRaises(su.SurfaceUtilityError) as cm:
                tf.thicken_per_face(faces, shared, self.offsets(), TOL)
        finally:
            tf._fuse = real_fuse
        self.assertIn("no slab (test)", str(cm.exception))
        self.assertIn("uniform thicken of the whole skin", str(cm.exception))


@unittest.skipIf(FoamApp is None, native_reason())
class UniformPlusLocal(unittest.TestCase):
    """BUG-310: a skin of 24+ faces, most with the default pair, is the uniform solid corrected where faces differ."""

    def test_changed_and_reduced_faces_on_a_30_face_skin(self):
        faces, area_over_2 = cylinder_grid(6, 5)
        self.assertEqual(len(faces), 30)
        offsets = [(1.0, 0.0)] * 30
        offsets[0], offsets[1], offsets[2] = (1.5, 0.0), (0.5, 0.5), (1.0, 0.5)
        solid, report = su.thicken(faces, 1.0, 0.0, TOL, False, face_offsets=offsets)
        self.assertEqual(report["method"], "uniform_and_local")
        self.assertTrue(solid.isValid())
        self.assertEqual(len(solid.Solids), 1)
        radius = 100.0
        want = sum(area_over_2 * ((radius + a) ** 2 - (radius - b) ** 2) for a, b in offsets)
        self.assertLessEqual(abs(solid.Volume - want) / want, 1e-6, "%.6f vs %.6f" % (solid.Volume, want))
        self.assertLessEqual(report["far_skin_error_mm"], TOL)

    def test_one_changed_face_and_the_slab_route_below_the_threshold(self):
        """One changed face on the 30-face skin takes the local route; the 20-face skin takes the slabs; both are exact."""
        faces, area_over_2 = cylinder_grid(6, 5)
        offsets = [(1.0, 0.0)] * 30
        offsets[7] = (2.0, 0.0)
        local, rep_local = su.thicken(faces, 1.0, 0.0, TOL, False, face_offsets=offsets)
        self.assertEqual(rep_local["method"], "uniform_and_local")
        want = sum(area_over_2 * ((100.0 + a) ** 2 - (100.0 - b) ** 2) for a, b in offsets)
        self.assertLessEqual(abs(local.Volume - want) / want, 1e-6)
        # what the slab route gives on the 5 x 4 skin (20 faces, below the local threshold)
        small, area_small = cylinder_grid(5, 4)
        o_small = [(1.0, 0.0)] * 20
        o_small[7] = (2.0, 0.0)
        slab, rep_slab = su.thicken(small, 1.0, 0.0, TOL, False, face_offsets=o_small)
        self.assertNotEqual(rep_slab["method"], "uniform_and_local")
        want = sum(area_small * ((100.0 + a) ** 2 - (100.0 - b) ** 2) for a, b in o_small)
        self.assertLessEqual(abs(slab.Volume - want) / want, 1e-6)


@unittest.skipIf(FoamApp is None or not HAVE_AIRLINER, "needs the airliner benchmark model")
class AirlinerFaceOffsets(unittest.TestCase):
    """BUG-317: three faces of the 45-face open fuselage skin at their own offsets (was the raw OCCT text)."""

    def test_three_faces_at_their_own_offsets(self):
        faces = open_airliner()
        self.assertEqual(len(faces), 45)
        over = {0: (2.0, 0.0), 21: (0.5, 0.5), 44: (1.5, 0.5)}
        offsets = [over.get(i, (1.0, 0.0)) for i in range(45)]
        solid, report = su.thicken(faces, 1.0, 0.0, TOL, False, face_offsets=offsets)
        self.assertEqual(report["method"], "uniform_and_local")
        self.assertTrue(solid.isValid())
        self.assertEqual(len(solid.Solids), 1)
        self.assertLessEqual(report["far_skin_error_mm"], TOL)
        uniform, _ = su.thicken(faces, 1.0, 0.0, TOL, False)
        self.assertGreater(solid.Volume, uniform.Volume * 1.05)  # three faces reach further than the default
        for k in (0, 21, 44):  # the changed faces, against the definition
            bb = faces[k].BoundBox
            box = FoamApp.BoundBox(bb.XMin - 3, bb.YMin - 3, bb.ZMin - 3, bb.XMax + 3, bb.YMax + 3, bb.ZMax + 3)
            used, bad = oracle_mismatches(solid.Solids[0], faces, offsets, box, 40, seed=k + 1)
            self.assertGreater(used, 25)
            self.assertEqual(bad, [], "face %d" % (k + 1))


@unittest.skipIf(FoamApp is None or not HAVE_AIRLINER, "needs the airliner benchmark model")
class SlabRouteRefusal(unittest.TestCase):
    """BUG-317 residue: where the slab route is used, a wedge OCCT cannot loft is a typed refusal naming the faces."""

    def test_wedge_failure_names_faces_and_edge_centre(self):
        from foamcad.cad import thicken_faces as tf  # noqa: PLC0415
        faces = open_airliner()
        over = {0: (2.0, 0.0), 21: (0.5, 0.5), 44: (1.5, 0.5)}
        offsets = [over.get(i, (1.0, 0.0)) for i in range(45)]
        old = tf.LOCAL_FROM
        tf.LOCAL_FROM = 10 ** 9  # force the slab route
        try:
            with self.assertRaises(su.SurfaceUtilityError) as cm:
                su.thicken(faces, 1.0, 0.0, TOL, False, face_offsets=offsets)
        finally:
            tf.LOCAL_FROM = old
        text = str(cm.exception)
        self.assertNotIn("StdFail_NotDone", text.split("wedge")[0])  # the cause may be quoted, never be the whole text
        self.assertRegex(text, r"wedge between face \d+ and face \d+")
        self.assertRegex(text, r"edge centre \(-?[\d.]+, -?[\d.]+, -?[\d.]+\)")


# ------------------------------------------------------------------ facade tests


def strip_of_two():
    """Two 50 x 50 faces side by side in z = 0 (normal +Z, sharing the edge x = 50), 100 x 50 together."""
    shell = Part.makePolygon([V(0, 0, 0), V(50, 0, 0), V(100, 0, 0)]).extrude(V(0, 50, 0))
    faces = sorted(shell.Faces, key=lambda f: f.CenterOfMass.x)
    return Part.Compound([f if su._normal(f, f.CenterOfMass).z > 0 else f.reversed() for f in faces])


@unittest.skipIf(FoamApp is None, native_reason())
class FaceOffsetsWithOtherOptions(ThickenBase):
    def q(self, v):
        return Quantity(v, "mm")

    def test_legacy_thickness_gives_the_default_pair(self):
        """thickness 2 / side normal: the unlisted face is (2, 0); Face2 listed at (4, 0); 100 x 2 + 100 x 4 ... x 25."""
        self.add_source(strip_of_two())
        r = self.run_op(OP, name="Thk", source=["Src.Face1", "Src.Face2"], thickness=self.q(2), side="normal",
                        face_offsets={"Src.Face2": [self.q(4), self.q(0)]})
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        self.assertAlmostEqual(shape.Volume, 2500 * 2 + 2500 * 4, delta=15.0 * 1e-3 * 100)
        report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
        self.assertEqual(report["face_offsets_mm"], [[2.0, 0.0], [4.0, 0.0]])

    def test_legacy_symmetric_thickness_is_the_default_pair_of_the_unlisted(self):
        self.add_source(strip_of_two())
        r = self.run_op(OP, name="Thk", source=["Src.Face1", "Src.Face2"], thickness=self.q(2), side="symmetric",
                        face_offsets={"Src.Face2": [self.q(4), self.q(0)]})
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        self.assertAlmostEqual(shape.Volume, 2500 * 2 + 2500 * 4, delta=15.0)
        self.assertGreater(shape.BoundBox.ZMin, -1.0 - 1e-6)  # face 1 spans -1..1
        self.assertLess(shape.BoundBox.ZMin, -1.0 + 1e-6)

    def test_walls_direction_with_face_offsets(self):
        """A 100 x 50 plate in two faces, flush walls at the y = 0 and y = 50 edges (direction (0, 1, 1)); the faces
        have their own pairs, and each skin and each wall is where its face puts it."""
        self.add_source(strip_of_two())
        d = V(0, 1, 1)
        d.normalize()
        r = self.run_op(OP, name="Thk", source=["Src.Face1", "Src.Face2"], offset1=self.q(3), offset2=self.q(2),
                        walls="direction", wall_direction=[d.x, d.y, d.z],
                        face_offsets={"Src.Face2": [self.q(1), self.q(1)]})
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject("Thk").Shape
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        want = 2500 * 5 + 2500 * 2  # an oblique flush cut keeps the footprint, so volume = area x thickness
        self.assertLessEqual(abs(shape.Volume - want) / want, 1e-3, shape.Volume)
        for c in (0.0, 50 / math.sqrt(2)):  # both wall planes hold flush faces
            devs = [abs(d.dot(v.Point) - c) for f in shape.Faces if f.Surface.TypeId == "Part::GeomPlane"
                    and all(abs(d.dot(w.Point) - c) <= 10 * TOL for w in f.Vertexes) for v in f.Vertexes]
            self.assertTrue(devs)
            self.assertLessEqual(max(devs), TOL)
        # skins by probes: face 1 reaches +3 / -2, face 2 reaches +1 / -1 (mid-face, away from the walls)
        for x, up, down in ((25.0, 3.0, 2.0), (75.0, 1.0, 1.0)):
            for z, inside in ((up - 2 * TOL, True), (up + 2 * TOL, False), (-down + 2 * TOL, True), (-down - 2 * TOL, False)):
                self.assertEqual(shape.isInside(V(x, 25.0, z), 1e-7, True), inside, (x, z))
        report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
        self.assertEqual(report["walls"], "direction")
        self.assertLessEqual(report["far_skin_error_mm"], TOL)

    def test_walls_direction_face_offsets_feature_recomputes(self):
        self.add_source(strip_of_two())
        r = self.run_op(OP, name="Thk", source=["Src.Face1", "Src.Face2"], offset1=self.q(3), offset2=self.q(2),
                        walls="direction", wall_direction=[0, 1, 1], face_offsets={"Src.Face2": [self.q(1), self.q(1)]})
        self.assertTrue(r.succeeded, r.message)
        obj = self.doc.getObject("Thk")
        obj.Offset1 = 4.0
        self.doc.recompute()
        self.assertAlmostEqual(obj.Shape.Volume, 2500 * 6 + 2500 * 2, delta=2500 * 8 * 1e-3)


@unittest.skipIf(FoamApp is None, native_reason())
class ResultIntoBody(ThickenBase):
    """T5 (d): a PartDesign::Body is a valid add / cut target; the result is one Part feature, one undo step."""

    def body(self):
        import Sketcher  # noqa: PLC0415
        body = self.doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        sketch.AttachmentSupport = (body.Origin.OriginFeatures[3], [""])
        sketch.MapMode = "FlatFace"
        pts = [V(0, 0, 0), V(40, 0, 0), V(40, 40, 0), V(0, 40, 0)]
        for i in range(4):
            sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
        for i in range(4):
            sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        pad.Length = 20
        self.doc.recompute()
        self.add_source(Part.makePlane(20, 10, V(10, 10, 20), V(0, 0, 1)))
        return body, pad

    def run_result(self, result, o1, o2):
        return self.run_op(OP, name="Thk", source=["Src.Face1"], offset1=Quantity(o1, "mm"),
                           offset2=Quantity(o2, "mm"), result=result, target="Body")

    def test_add_and_cut_are_parametric_in_the_body_and_undo_in_one_step(self):
        body, pad = self.body()
        box = 40 * 40 * 20
        for result, o1, o2, delta in (("add", 2.0, 0.0, 200 * 2.0), ("cut", 0.0, 3.0, -200 * 3.0)):
            with self.subTest(result=result):
                before = self.names()
                r = self.run_result(result, o1, o2)
                self.assertTrue(r.succeeded, r.message)
                thk = self.doc.getObject("Thk")
                self.assertEqual(thk.TypeId, "Part::MultiFuse" if result == "add" else "Part::Cut")
                self.assertTrue(thk.Shape.isValid())
                self.assertAlmostEqual(thk.Shape.Volume, box + delta, delta=box * 1e-3)
                self.assertEqual([o.Name for o in body.Group], ["Sketch", "Pad"])  # the body itself is untouched
                self.assertEqual(sorted(set(self.names()) - set(before)), ["Thk", "Thk_Thicken"])
                pad.Length = 25  # the pad grows: the plate (z 20..22 or 17..20) is now inside the body
                self.doc.recompute()
                self.assertTrue(thk.Shape.isValid())
                self.assertAlmostEqual(thk.Shape.Volume, 40 * 40 * 25 - (600.0 if result == "cut" else 0.0),
                                       delta=40 * 40 * 25 * 1e-3)
                pad.Length = 20
                self.doc.recompute()
                u = self.run_op("DOC.HISTORY.UNDO")
                self.assertTrue(u.succeeded, u.message)
                self.assertEqual(self.names(), before)


@unittest.skipIf(FoamApp is None or not HAVE_AIRLINER, "needs the airliner benchmark model")
class ResultWithFreeformTool(ThickenBase):
    """T5 (e): the thickened airliner skin (offset B-spline surfaces) added to / cut from a box through the tube."""

    def test_add_and_cut_with_the_freeform_skin_as_the_tool(self):
        faces = open_airliner()
        skin = self.add_source(Part.Compound(faces), "Src")
        bb = skin.Shape.BoundBox
        cap = Part.makeBox(bb.XLength * 0.2, bb.YLength + 40, bb.ZLength * 0.5 + 30,
                           V(bb.XMin + bb.XLength * 0.4, bb.YMin - 20, bb.ZMin + bb.ZLength * 0.5))
        self.add_source(cap, "Tgt")
        refs = ["Src.Face%d" % (i + 1) for i in range(len(faces))]
        volumes = {}
        for result in ("add", "cut"):
            before = self.names()
            r = self.run_op(OP, name="Thk", source=refs, offset1=Quantity(1.0, "mm"), offset2=Quantity(0.0, "mm"),
                            result=result, target="Tgt")
            self.assertTrue(r.succeeded, r.message)
            shape = self.doc.getObject("Thk").Shape
            self.assertTrue(shape.isValid())
            volumes[result] = reliable_volume(shape)[0]  # Shape.Volume is 0.3 % off on offset B-splines (BUG-312)
            self.assertTrue(self.run_op("DOC.HISTORY.UNDO").succeeded)
            self.assertEqual(self.names(), before)
        # the skin inside the box is counted once by each: add = box + skin - inside, cut = box - inside
        inside_by_add = cap.Volume + self._skin_volume(faces) - volumes["add"]
        inside_by_cut = cap.Volume - volumes["cut"]
        self.assertGreater(inside_by_cut, 0.0)
        self.assertLessEqual(abs(inside_by_add - inside_by_cut) / inside_by_cut, 5e-3)

    @staticmethod
    def _skin_volume(faces):
        solid, _ = su.thicken(faces, 1.0, 0.0, TOL, False)
        return reliable_volume(solid)[0]  # the same measure as the results'(the report's is the parts' volume)


if __name__ == "__main__":
    unittest.main()
