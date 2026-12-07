"""CAD.SURFACE.THICKEN: one regression test per T0 defect (Plan/artifacts/thicken-test-20261013/DEFECTS.md).

NEW-n of that report is BUG-(277 + n). Each test reproduces the defect on a small fixture and judges it
with the oracles of test_surface_thicken_native (nothing is loosened):

  BUG-278  no vertex blend at a convex corner: the corner octants are missing from the volume
  BUG-279  flat multi-face cases (L, V, box corner, open box) refused by the tool's own far-skin check
  BUG-281  an inward offset past a radius of curvature is committed, not refused (cone, B-spline)
  BUG-282  that commit raises the source's tolerances in place, and undo does not restore them
  BUG-283  a solid (or all the faces of one) is accepted as the source
  BUG-284  a body plus one of its faces silently drops the body
  BUG-285  duplicate face references are refused as non-manifold
  BUG-286  a thickness below the modelling tolerance is accepted
  BUG-287  the reported volume of a thickened face with a long closed B-spline boundary is wrong
  BUG-289  recompute fails after the source geometry is rescaled
  BUG-290  every commit computes the thicken twice

BUG-280 (mixed orientation) is in test_surface_thicken_native, BUG-288 (airliner skin) is T3 and is
judged on the real model by Plan/artifacts/thicken-t2-20261013/geometry.
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_surface_thicken_native as base  # noqa: E402
from test_surface_thicken_native import (FoamApp, Fx, ThickenBase, fx_L, fx_bspline,  # noqa: E402
                                         native_reason, oriented_normal, steiner_volume)

if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402

    V = FoamApp.Vector

PI = math.pi


# ------------------------------------------------------------------ fixtures with closed-form volumes


def _clip(poly, a, b):
    def inside(p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= -1e-12

    def cross(p, r):
        x1, y1, x2, y2 = p[0], p[1], r[0], r[1]
        x3, y3, x4, y4 = a[0], a[1], b[0], b[1]
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

    out = []
    for i, cur in enumerate(poly):
        prev = poly[i - 1]
        if inside(cur):
            if not inside(prev):
                out.append(cross(prev, cur))
            out.append(cur)
        elif inside(prev):
            out.append(cross(prev, cur))
    return out


def _area(poly):
    return abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(poly, poly[1:] + poly[:1]))) / 2


def _ccw(poly):
    s = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(poly, poly[1:] + poly[:1]))
    return poly if s > 0 else poly[::-1]


def _overlap(p1, p2):
    out, p2 = _ccw(p1), _ccw(p2)
    for a, b in zip(p2, p2[1:] + p2[:1]):
        if not out:
            return 0.0
        out = _clip(out, a, b)
    return _area(out) if len(out) > 2 else 0.0


def fx_V(beta=120.0, w1=20.0, w2=15.0, L=10.0):
    """Two strips meeting at interior angle `beta`; the face normals point into the wedge (concave side)."""
    b = math.radians(beta)
    wire = Part.makePolygon([V(w2 * math.cos(b), 0, w2 * math.sin(b)), V(0, 0, 0), V(w1, 0, 0)])
    bisector = V(math.cos(b / 2), 0, math.sin(b / 2))
    faces = []
    for f in wire.extrude(V(0, L, 0)).Faces:
        into = oriented_normal(f, f.CenterOfMass).dot(bisector) > 0
        faces.append(f if into else f.reversed())

    def concave(o):   # area swept on the wedge side: two strips minus their overlap
        e2, nB = (math.cos(b), math.sin(b)), (math.sin(b), -math.cos(b))
        A = [(0, 0), (w1, 0), (w1, o), (0, o)]
        B = [(0, 0), (e2[0] * w2, e2[1] * w2), (e2[0] * w2 + nB[0] * o, e2[1] * w2 + nB[1] * o), (nB[0] * o, nB[1] * o)]
        return (w1 + w2) * o - _overlap(A, B)

    def convex(o):    # two strips plus the sector of angle pi - beta
        return (w1 + w2) * o + (PI - b) / 2 * o * o

    def side(x):
        return concave(x) if x >= 0 else -convex(-x)

    return Fx("two_face_V_concave", Part.Compound(faces), lambda o1, o2: (side(o1) - side(-o2)) * L, True, bent=True)


def fx_corner(a=10.0):
    """Three faces of a cube corner at the origin, normals away from the cube (convex side = o1)."""
    box = Part.makeBox(a, a, a)
    centre = V(a / 2, a / 2, a / 2)
    faces = [f if oriented_normal(f, f.CenterOfMass).dot(f.CenterOfMass - centre) > 0 else f.reversed()
             for f in box.Faces if min(abs(f.CenterOfMass.x), abs(f.CenterOfMass.y), abs(f.CenterOfMass.z)) < 1e-9]

    def out(o):
        return 3 * a * a * o + 3 * PI / 4 * o * o * a + PI / 6 * o ** 3

    def inn(o):
        m = min(o, a)
        return 3 * a * a * o - 3 * m * m * a + m ** 3

    def side(x):
        return out(x) if x >= 0 else -inn(-x)

    return Fx("box_corner_3face", Part.Compound(faces), lambda o1, o2: side(o1) - side(-o2), True, bent=True)


def fx_open_box(a=20.0, b=16.0, c=12.0):
    """Five faces of a box without its top, normals outward."""
    box = Part.makeBox(a, b, c)
    centre = V(a / 2, b / 2, c / 2)
    faces = [f if oriented_normal(f, f.CenterOfMass).dot(f.CenterOfMass - centre) > 0 else f.reversed()
             for f in box.Faces if f.CenterOfMass.z < c - 1e-9]

    def out(o):
        return o * (a * b + 2 * a * c + 2 * b * c) + PI / 4 * o * o * (2 * a + 2 * b + 4 * c) + 4 * PI / 6 * o ** 3

    def inn(o):
        return a * b * c - max(a - 2 * o, 0) * max(b - 2 * o, 0) * max(c - o, 0)

    def side(x):
        return out(x) if x >= 0 else -inn(-x)

    return Fx("open_box_5face", Part.Compound(faces), lambda o1, o2: side(o1) - side(-o2), True, bent=True)


def fx_cone():
    solid = Part.makeCone(10, 4, 15, V(0, 0, 0), V(0, 0, 1), 120)
    face = [f for f in solid.Faces if f.Surface.TypeId == "Part::GeomCone"][0]
    if not base._outward(face, lambda p: V(0, 0, p.z)):
        face = face.reversed()
    return Fx("cone", face, None, False)


def fx_band(R=10.0, h=20.0):
    """The lateral face of a closed cylinder, normal outward."""
    face = [f for f in Part.makeCylinder(R, h).Faces if f.Surface.TypeId == "Part::GeomCylinder"][0]
    if not base._outward(face, lambda p: V(0, 0, p.z)):
        face = face.reversed()
    return Fx("cylinder_band_closed", face, lambda o1, o2: PI * ((R + o1) ** 2 - (R - o2) ** 2) * h, False)


def fx_ruled():
    a = Part.LineSegment(V(0, 0, 0), V(20, 0, 0)).toShape()
    b = Part.LineSegment(V(0, 20, 5), V(20, 20, -5)).toShape()
    face = Part.makeRuledSurface(a, b).Faces[0]
    return Fx("ruled_twisted", face, lambda o1, o2: steiner_volume(face, o1, o2), False)


def min_radius(face, n=12):
    best = None
    u0, u1, v0, v1 = face.ParameterRange
    for i in range(n):
        for j in range(n):
            u, v = u0 + (u1 - u0) * (i + .5) / n, v0 + (v1 - v0) * (j + .5) / n
            try:
                k = max(abs(c) for c in face.curvatureAt(u, v))
            except Exception:  # noqa: BLE001
                continue
            if k > 1e-9 and (best is None or 1 / k < best):
                best = 1 / k
    return best


def max_tolerance(shape):
    return max([e.Tolerance for e in shape.Edges] + [v.Tolerance for v in shape.Vertexes]
               + [f.Tolerance for f in shape.Faces])


def closed_spline_plane(n, a, b, e):
    """A planar face bounded by ONE closed periodic B-spline (a superellipse through n points), like the
    rear plane of the Porsche model whose reported volume was 9 % high (BUG-287)."""
    pts = []
    for k in range(n):
        th = 2 * PI * k / n
        c, s = math.cos(th), math.sin(th)
        pts.append(V(a * math.copysign(abs(c) ** (2 / e), c), b * math.copysign(abs(s) ** (2 / e), s), 0))
    curve = Part.BSplineCurve()
    curve.interpolate(pts, PeriodicFlag=True)
    return Part.Face(Part.Wire([curve.toShape()]))


# ------------------------------------------------------------------ the tests


@unittest.skipIf(FoamApp is None, native_reason())
class DefectTests(ThickenBase):
    def refs_of(self, name="Src"):
        return ["%s.Face%d" % (name, i + 1) for i in range(len(self.doc.getObject(name).Shape.Faces))]

    def test_bug278_convex_corner_octants_are_in_the_volume(self):
        """Open box 20x16x12, normal t=1: 4 corner octants of pi/6 mm3 each (2.094 mm3 in all) were missing."""
        for side, t in (("normal", 1.0), ("normal", 0.5), ("symmetric", 2.0)):
            with self.subTest(fixture="open_box", side=side, t=t):
                self.setUp_fresh()
                self.check_case(fx_open_box(), side, t, undo=False, probe_centroid=False)
        for side, t in (("symmetric", 5.0), ("normal", 1.0), ("normal", 5.0)):
            with self.subTest(fixture="box_corner", side=side, t=t):
                self.setUp_fresh()
                self.check_case(fx_corner(), side, t, undo=False, probe_centroid=False)

    def test_bug279_flat_multi_face_cases_are_not_refused(self):
        """L, V 120, box corner and open box at the thicknesses the T0 matrix refused erratically."""
        cases = [(fx_L, "reverse", 1.0), (fx_L, "reverse", 0.5), (fx_L, "symmetric", 1.0),
                 (fx_V, "normal", 1.0), (fx_V, "reverse", 0.1), (fx_V, "symmetric", 0.1), (fx_V, "symmetric", 1.0),
                 (fx_corner, "normal", 1.0), (fx_corner, "normal", 5.0),
                 (fx_open_box, "reverse", 1.0), (fx_open_box, "normal", 1.0)]
        for make, side, t in cases:
            fx = make()
            with self.subTest(fixture=fx.name, side=side, t=t):
                self.setUp_fresh()
                # no centroid probe on the closed-in fixtures: it projects onto one face's normal
                self.check_case(fx, side, t, undo=False, probe_centroid=fx.name.startswith("two_face"))

    def test_bug279_the_result_does_not_depend_on_the_tolerance(self):
        """The far-skin refusal used to be the same at every tolerance (1e-4, 0.01, 0.1): all must commit."""
        for tol in (1e-4, 0.01, 0.1):
            with self.subTest(tolerance=tol):
                self.setUp_fresh()
                fx = fx_L()
                self.add_source(fx.shape)
                r = self.thicken(["Src.Face1", "Src.Face2"], 1.0, "reverse", tolerance=Quantity(tol, "mm"))
                self.assertTrue(r.succeeded, r.message)
                self.assertAlmostEqual(self.doc.getObject(r.created[0].identifier).Shape.Volume,
                                       fx.expected(0.0, 1.0), delta=1e-3 * fx.expected(0.0, 1.0))

    def test_bug281_offset_past_a_radius_is_refused(self):
        cone = fx_cone()
        rcone = min_radius(cone.shape)
        self.assertAlmostEqual(rcone, 4.58, delta=0.05)
        self.add_source(cone.shape)
        for label, call in (
                ("legacy reverse 5", lambda: self.thicken(["Src.Face1"], 5.0, "reverse")),
                ("legacy reverse 1.05 rmin", lambda: self.thicken(["Src.Face1"], 1.05 * rcone, "reverse")),
                ("legacy symmetric 2.2 rmin", lambda: self.thicken(["Src.Face1"], 2.2 * rcone, "symmetric")),
                ("offsets (0, 5)", lambda: self.thicken_offsets(["Src.Face1"], 0.0, 5.0, False)),
                ("offsets (5, 0) reversed", lambda: self.thicken_offsets(["Src.Face1"], 5.0, 0.0, True)),
                ("offsets (-0.5, 5)", lambda: self.thicken_offsets(["Src.Face1"], -0.5, 5.0, False))):
            with self.subTest(case=label):
                r = self.assert_clean_refusal(call)
                self.assertRegex(r.message, r"(?i)radius|fold|curvature")
        spline = fx_bspline()
        rb = min_radius(spline.shape)
        self.setUp_fresh()
        self.add_source(spline.shape)
        for factor in (1.2, 2.0):
            with self.subTest(case="bspline reverse %.1f rmin" % factor):
                self.assert_clean_refusal(lambda: self.thicken(["Src.Face1"], factor * rb, "reverse"))
        # controls: well inside the radius it still commits, and a convex cylinder was always refused
        self.setUp_fresh()
        self.add_source(fx_cone().shape)
        ok = self.thicken(["Src.Face1"], 1.0, "reverse")
        self.assertTrue(ok.succeeded, ok.message)
        self.setUp_fresh()
        self.add_source(base.fx_cylinder(False).shape)
        self.assert_clean_refusal(lambda: self.thicken(["Src.Face1"], 11.0, "reverse"))

    def test_bug282_a_thicken_never_changes_its_source(self):
        """The folded cone call used to raise the source's edge/vertex tolerance from 1e-7 to 1.3 mm, and
        undo kept it: every later thicken of that face then failed ("the fuse lost 11.9 %")."""
        src = self.add_source(fx_cone().shape)
        tol0, hash0 = max_tolerance(src.Shape), src.Shape.hashCode()
        self.assertLess(tol0, 1e-5)

        def unchanged(where):
            self.assertEqual(max_tolerance(src.Shape), tol0, where + ": source tolerance changed")
            self.assertEqual(src.Shape.hashCode(), hash0, where + ": source shape replaced")

        folded = self.thicken(["Src.Face1"], 5.0, "reverse", name="Fold")   # refused once BUG-281 is fixed
        unchanged("folded call (committed: %s)" % folded.succeeded)
        if folded.succeeded:
            self.assertTrue(self.run_op("DOC.HISTORY.UNDO").succeeded)
            unchanged("after undoing the folded call")
        ok = self.thicken(["Src.Face1"], 1.0, "symmetric", name="Sym")
        self.assertTrue(ok.succeeded, "a later thicken of the same face: " + ok.message)
        unchanged("valid thicken")
        self.assertTrue(self.run_op("DOC.HISTORY.UNDO").succeeded)
        unchanged("after undoing the valid thicken")
        again = self.thicken(["Src.Face1"], 1.0, "symmetric", name="Sym2")
        self.assertTrue(again.succeeded, again.message)

    def test_bug282_a_refusal_leaves_the_source_alone(self):
        """Every refusal path: the source keeps tolerance and shape."""
        src = self.add_source(fx_cone().shape)
        tol0, hash0 = max_tolerance(src.Shape), src.Shape.hashCode()
        for t, side in ((5.0, "reverse"), (12.0, "symmetric"), (50.0, "reverse")):
            self.thicken(["Src.Face1"], t, side, name="X")
            if self.doc.getObject("X") is not None:
                self.run_op("DOC.HISTORY.UNDO")
            self.assertEqual(max_tolerance(src.Shape), tol0, "t=%g %s" % (t, side))
            self.assertEqual(src.Shape.hashCode(), hash0)

    def test_bug283_solids_are_refused_as_sources(self):
        box = self.doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(10, 10, 10)
        self.doc.recompute()
        every_face = ["Box.Face%d" % i for i in range(1, 7)]
        for label, refs in (("the solid object", ["Box"]), ("all six faces", every_face)):
            with self.subTest(source=label):
                for call in (lambda: self.thicken(refs, 1.0, "normal"),
                             lambda: self.thicken_offsets(refs, 1.0, 0.0, False)):
                    r = self.assert_clean_refusal(call)
                    self.assertRegex(r.message, r"(?i)solid|shell|closed")

    def test_bug284_a_body_plus_one_of_its_faces_is_not_silently_narrowed(self):
        """["Src", "Src.Face1"] gave Face1's thickening (150 mm3) instead of the whole L (357.85 mm3)."""
        fx = fx_L()
        self.add_source(fx.shape)
        before = self.names()
        r = self.thicken(["Src", "Src.Face1"], 1.0, "normal")
        whole = fx.expected(1.0, 0.0)
        if r.succeeded:
            vol = self.doc.getObject(r.created[0].identifier).Shape.Volume
            self.assertAlmostEqual(vol, whole, delta=1e-3 * whole, msg="the body must not be dropped (got %.6g)" % vol)
        else:
            self.assertEqual(self.names(), before)
            self.assertRegex(r.message, r"(?i)both|ambig|whole|body|object")
        # the order of the picks does not matter
        self.setUp_fresh()
        self.add_source(fx.shape)
        r2 = self.thicken(["Src.Face1", "Src"], 1.0, "normal")
        self.assertEqual(r2.succeeded, r.succeeded, (r.message, r2.message))
        if r2.succeeded:
            self.assertAlmostEqual(self.doc.getObject(r2.created[0].identifier).Shape.Volume, whole, delta=1e-3 * whole)

    def test_bug285_duplicate_face_references(self):
        """["Src.Face1", "Src.Face1", "Src.Face2"] was refused as 'an edge is shared by 3 faces'."""
        fx = fx_L()
        self.add_source(fx.shape)
        r = self.thicken(["Src.Face1", "Src.Face1", "Src.Face2"], 1.0, "normal")
        if r.succeeded:
            vol = self.doc.getObject(r.created[0].identifier).Shape.Volume
            self.assertAlmostEqual(vol, fx.expected(1.0, 0.0), delta=1e-3 * fx.expected(1.0, 0.0))
            rep = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
            self.assertEqual(rep["faces"], 2)
        else:
            self.assertRegex(r.message, r"(?i)duplicate|twice|repeated")
            self.assertNotRegex(r.message, r"(?i)non-manifold")
        many = self.thicken(["Src.Face1"] * 50 + ["Src.Face2"], 1.0, "normal", name="Many")
        self.assertEqual(many.succeeded, r.succeeded, many.message)

    def test_bug286_thickness_below_the_tolerance_is_refused(self):
        """t = 0.001 on a B-spline gave 2.698 mm3 against 2.542 (6 % high) with the default 0.01 mm tolerance."""
        spline = fx_bspline()
        self.add_source(spline.shape)
        for t in (0.001, 0.005, 0.01):
            with self.subTest(t=t):
                self.assert_clean_refusal(lambda: self.thicken(["Src.Face1"], t, "normal"), code="INVALID_INPUT")
        with self.subTest(case="tolerance 1e-4 admits 0.001"):
            r = self.thicken(["Src.Face1"], 0.001, "normal", tolerance=Quantity(1e-4, "mm"), name="Fine")
            if r.succeeded:
                # the reported (adaptive) volume: Shape.Volume of a 0.001 mm thin B-spline skin is itself 6 % off (BUG-133)
                vol = [x.payload for x in r.artifacts if x.kind == "thicken_report"][0]["volume_mm3"]
                self.assertLessEqual(abs(vol - spline.expected(0.001, 0.0)) / spline.expected(0.001, 0.0), 0.01)
        with self.subTest(case="ten times the tolerance is accurate"):
            self.setUp_fresh()
            self.check_case(fx_bspline(), "normal", 0.1, undo=False)

    def test_bug287_volume_of_a_face_with_a_long_closed_spline_boundary(self):
        """The Porsche rear plane (one closed B-spline edge, 2.5 m): Volume was 9 % high against A*t, while the
        tessellated volume agreed. Superellipse planes with the same kind of boundary reproduce 3-23 %."""
        for n, a, b, e in ((40, 500.0, 300.0, 4.0), (100, 900.0, 250.0, 6.0)):
            with self.subTest(points=n):
                self.setUp_fresh()
                face = closed_spline_plane(n, a, b, e)
                self.assertEqual(len(face.Edges), 1)
                self.add_source(face)
                r = self.thicken(["Src.Face1"], 1.0, "normal")
                self.assertTrue(r.succeeded, r.message)
                shape = self.doc.getObject(r.created[0].identifier).Shape
                expected = face.Area * 1.0
                report = [x.payload for x in r.artifacts if x.kind == "thicken_report"][0]
                self.assertLessEqual(abs(report["volume_mm3"] - expected) / expected, 1e-3,
                                     "reported volume %.6g vs A*t %.6g" % (report["volume_mm3"], expected))
                self.assertLessEqual(abs(shape.Volume - expected) / expected, 1e-3,
                                     "Shape.Volume %.6g vs A*t %.6g" % (shape.Volume, expected))

    def test_bug289_recompute_after_the_source_is_rescaled(self):
        """A Normal t=1 thicken must follow its source when the source is scaled by 1.5 (same face count)."""
        m = FoamApp.Matrix()
        m.scale(1.5, 1.5, 1.5)
        # (fixture, label, how the scaled source is made): transformGeometry turns a cylinder into a
        # B-spline surface closed on itself, which OCCT cannot offset (a limit, below); transformShape
        # keeps it a cylinder.
        def scale_in_place(sh):
            sh = sh.copy()
            sh.transformShape(m)
            return sh

        for make, label, scale in ((fx_ruled, "ruled", lambda sh: sh.transformGeometry(m)),
                                   (fx_band, "closed band", scale_in_place)):
            fx = make()
            with self.subTest(fixture=label):
                self.setUp_fresh()
                src = self.add_source(fx.shape)
                r = self.thicken(["Src.Face1"], 1.0, "normal")
                self.assertTrue(r.succeeded, r.message)
                src.Shape = scale(src.Shape)
                self.doc.recompute()
                thk = self.doc.getObject(r.created[0].identifier)
                self.assertNotIn("Invalid", thk.State, "%s: %s" % (thk.State, getattr(thk, "getStatusString", lambda: "")()))
                face = src.Shape.Faces[0]
                shape = thk.Shape
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids), 1)
                if label == "ruled":
                    expected = steiner_volume(face, 1.0, 0.0)
                else:
                    expected = fx_band(15.0, 30.0).expected(1.0, 0.0)
                self.assertLessEqual(abs(shape.Volume - expected) / expected, 1e-2,
                                     "stale solid? volume %.6g vs %.6g" % (shape.Volume, expected))
        with self.subTest(fixture="closed B-spline band (cut along its C0 knots, fix round 2)"):
            self.setUp_fresh()
            src = self.add_source(fx_band().shape)
            r = self.thicken(["Src.Face1"], 1.0, "normal")
            self.assertTrue(r.succeeded, r.message)
            src.Shape = src.Shape.transformGeometry(m)
            self.doc.recompute()
            thk = self.doc.getObject(r.created[0].identifier)
            # was the ISSUE-50 (a) refusal; the band is now cut along its C0 knot lines and thickened again
            self.assertNotIn("Invalid", thk.State, "%s: %s" % (thk.State, getattr(thk, "getStatusString", lambda: "")()))
            expected = fx_band(15.0, 30.0).expected(1.0, 0.0)
            self.assertTrue(thk.Shape.isValid())
            self.assertLessEqual(abs(thk.Shape.Volume - expected) / expected, 1e-3)

    def test_bug290_one_computation_per_commit(self):
        """The handler ran thicken() and the FeaturePython execute() ran it again on recompute."""
        from foamcad.cad import surface_utils as su
        names = [n for n, f in vars(su).items() if n.startswith("thicken") and callable(f)
                 and not isinstance(f, type) and not n.endswith("options")]
        self.assertTrue(names, "no thicken function found in surface_utils")
        calls, depth, originals = [], [0], {n: getattr(su, n) for n in names}

        def wrap(name, fn):
            def counted(*a, **k):
                if depth[0] == 0:
                    calls.append(name)
                depth[0] += 1
                try:
                    return fn(*a, **k)
                finally:
                    depth[0] -= 1
            return counted

        for n in names:
            setattr(su, n, wrap(n, originals[n]))
        try:
            fx = fx_L()
            self.add_source(fx.shape)
            refs = ["Src.Face1", "Src.Face2"]
            for label, call in (("legacy", lambda: self.thicken(refs, 1.0, "normal", name="A")),
                                ("offsets", lambda: self.thicken_offsets(refs, 1.0, 0.5, False, name="B"))):
                del calls[:]
                r = call()
                self.assertTrue(r.succeeded, r.message)
                self.assertEqual(len(calls), 1, "%s commit computed the thicken %d times %s (timings %s)"
                                 % (label, len(calls), calls, r.timings))
            del calls[:]
            obj = self.doc.getObject("A")
            obj.touch()
            self.doc.recompute()
            self.assertLessEqual(len(calls), 1, "one recompute must compute at most once")
        finally:
            for n, f in originals.items():
                setattr(su, n, f)


if __name__ == "__main__":
    unittest.main()
