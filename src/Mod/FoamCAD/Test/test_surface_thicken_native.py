"""CAD.SURFACE.THICKEN fast core (Lane A of Plan/SURFACE-THICKEN-PARITY-PLAN-20261013, section 6).

Every committed case is judged by oracles computed independently of the product's thicken code:
valid single closed solid, Steiner (prismoid) volume (flat 0.1 %, curved 1 %), far skin within the
0.01 mm tolerance, side by probes and centroid, source kept, undo restoring the object list. Every
refusal must be typed, leave the document and the revision head unchanged and raise nothing.

BUG-280: a strip of four faces with two reversed must give one solid on the first face's side for
Normal and Reverse, and report ``flipped_faces == 2``.

The T2 offsets matrix and the legacy/offset equivalence are in test_surface_thicken_offsets_native;
one regression test per T0 defect (BUG-278..290) is in test_surface_thicken_defects_native. Both reuse
the fixtures and oracles of this module. The Moebius band is built from real modelling operations.
"""
import math
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if FoamApp is not None:
    import Part  # noqa: E402
    import numpy as np  # noqa: E402
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector

OP = "CAD.SURFACE.THICKEN"
TOL = 0.01
FLAT_REL, CURVED_REL = 1e-3, 1e-2
SIDES = ("normal", "reverse", "symmetric")


# ------------------------------------------------------------------ geometry helpers


def offsets(side, t):
    """(o1, o2): o1 along the face's oriented normal, o2 against it."""
    return {"normal": (t, 0.0), "reverse": (0.0, t), "symmetric": (t / 2, t / 2)}[side]


def oriented_normal(face, p):
    u, v = face.Surface.parameter(p)
    n = face.Surface.normal(u, v)
    return n if face.Orientation == "Forward" else n * -1


def unified(faces):
    """Faces of a flat strip turned to agree with the first (what the tool must do: BUG-280)."""
    ref = oriented_normal(faces[0], faces[0].CenterOfMass)
    return [f if oriented_normal(f, f.CenterOfMass).dot(ref) > 0 else f.reversed() for f in faces]


def samples(face, n=5):
    u0, u1, v0, v1 = face.ParameterRange
    out = []
    for i in range(n):
        for j in range(n):
            u, v = u0 + (u1 - u0) * (i + .5) / n, v0 + (v1 - v0) * (j + .5) / n
            if face.isPartOfDomain(u, v):
                out.append(face.Surface.value(u, v))
    return out


def _spans(surface, axis, lo, hi):
    cuts = [lo, hi]
    try:
        knots = surface.getUKnots() if axis == 0 else surface.getVKnots()
        cuts += [k for k in knots if lo < k < hi]
    except Exception:  # noqa: BLE001 - analytic surfaces have no knots
        pass
    cuts = sorted(set(cuts))
    return list(zip(cuts, cuts[1:]))


def steiner_volume(face, o1, o2, n=16):
    """Volume of the normal slab s in [-o2, o1] of an untrimmed face: exact in s, Gauss in (u, v)."""
    surf = face.Surface
    sigma = 1.0 if face.Orientation == "Forward" else -1.0
    u0, u1, v0, v1 = face.ParameterRange
    x, w = np.polynomial.legendre.leggauss(n)
    gauss = list(zip(x.tolist(), w.tolist()))
    vol = 0.0
    for a, b in _spans(surf, 0, u0, u1):
        for c, d in _spans(surf, 1, v0, v1):
            for xu, wu in gauss:
                u = (a + b) / 2 + (b - a) / 2 * xu
                for xv, wv in gauss:
                    v = (c + d) / 2 + (d - c) / 2 * xv
                    Su, Sv = surf.getDN(u, v, 1, 0), surf.getDN(u, v, 0, 1)
                    Suu, Suv, Svv = surf.getDN(u, v, 2, 0), surf.getDN(u, v, 1, 1), surf.getDN(u, v, 0, 2)
                    W = Su.cross(Sv)
                    wl = W.Length
                    nn = W * (1.0 / wl)
                    Wu = Suu.cross(Sv) + Su.cross(Suv)
                    Wv = Suv.cross(Sv) + Su.cross(Svv)
                    Nu = (Wu - nn * nn.dot(Wu)) * (sigma / wl)
                    Nv = (Wv - nn * nn.dot(Wv)) * (sigma / wl)
                    N = nn * sigma

                    def J(s):
                        return sigma * (Su + Nu * s).cross(Sv + Nv * s).dot(N)

                    j0, j1, jm = J(0.0), J(1.0), J(-1.0)
                    bb, cc = (j1 - jm) / 2, (j1 + jm) / 2 - j0
                    weight = wu * wv * (b - a) / 2 * (d - c) / 2
                    vol += weight * (j0 * (o1 + o2) + bb * (o1 ** 2 - o2 ** 2) / 2 + cc * (o1 ** 3 + o2 ** 3) / 3)
    return vol


class Fx:
    """shape (a Part::Feature shape), expected(o1, o2) -> volume, flat flag, extra notes."""

    def __init__(self, name, shape, expected, flat, bent=False):
        self.name, self.shape, self.expected, self.flat = name, shape, expected, flat
        self.bent = bent   # faces meet at edges: the centroid is not simply (o1 - o2) / 2


def fx_plane():
    return Fx("plane", Part.makePlane(20, 10), lambda o1, o2: 200.0 * (o1 + o2), True)


def _outward(face, axis_point):
    p = face.Surface.value((face.ParameterRange[0] + face.ParameterRange[1]) / 2,
                           (face.ParameterRange[2] + face.ParameterRange[3]) / 2)
    return oriented_normal(face, p).dot(p - axis_point(p)) > 0


def fx_cylinder(concave):
    R, h, ang = 10.0, 20.0, 90.0
    solid = Part.makeCylinder(R, h, V(0, 0, 0), V(0, 0, 1), ang)
    face = [f for f in solid.Faces if f.Surface.TypeId == "Part::GeomCylinder"][0]
    if _outward(face, lambda p: V(0, 0, p.z)) == concave:
        face = face.reversed()
    th = math.radians(ang)

    def expected(o1, o2):  # Pappus sector; the inward side is o1 when the normal points in
        out, inn = (o2, o1) if concave else (o1, o2)
        return th / 2 * ((R + out) ** 2 - (R - inn) ** 2) * h
    return Fx("cylinder_concave" if concave else "cylinder_convex", face, expected, False)


def fx_bspline():
    poles = [[V(10 * i, 10 * j, (6.0 if (i, j) in ((2, 2), (2, 3), (3, 2), (3, 3)) else 0.0)
               + 1.5 * math.sin(i + 0.5 * j)) for j in range(6)] for i in range(6)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 1, 4], [4, 1, 1, 4], [0, 1 / 3, 2 / 3, 1], [0, 1 / 3, 2 / 3, 1],
                               False, False, 3, 3)
    face = s.toShape()
    return Fx("bspline_bump", face, lambda o1, o2: steiner_volume(face, o1, o2), False)


def fx_L():
    """20x10 and 15x10 strips at 90 degrees; the Normal side is the convex one."""
    w1, w2, L = 20.0, 15.0, 10.0
    wire = Part.makePolygon([V(0, 0, w2), V(0, 0, 0), V(w1, 0, 0)])
    faces = []
    for f in wire.extrude(V(0, L, 0)).Faces:
        into = oriented_normal(f, f.CenterOfMass).dot(V(1, 0, 1)) > 0
        faces.append(f.reversed() if into else f)   # normals away from the wedge between the strips

    def convex(o):
        return (w1 + w2) * o + math.pi / 4 * o * o

    def concave(o):   # the two slabs overlap in an o x o square
        return (w1 + w2) * o - o * o

    def side(x):      # signed distance from the source along the convex-side normal -> swept area
        return convex(x) if x >= 0 else -concave(-x)

    def expected(o1, o2):   # the slab s in [-o2, o1]; negative offsets give a detached slab
        return (side(o1) - side(-o2)) * L
    return Fx("two_face_L_convex", Part.Compound(faces), expected, True, bent=True)


def fx_strip_mixed():
    """Flat 40x10 strip of four 10x10 faces, faces 2 and 4 reversed. Face 1's normal is +Z."""
    shell = Part.makePolygon([V(10 * i, 0, 0) for i in range(5)]).extrude(V(0, 10, 0))
    faces = sorted(shell.Faces, key=lambda f: f.CenterOfMass.x)
    up = [f if oriented_normal(f, f.CenterOfMass).z > 0 else f.reversed() for f in faces]
    return Fx("strip_4face_2reversed", Part.Compound([up[0], up[1].reversed(), up[2], up[3].reversed()]),
              lambda o1, o2: 400.0 * (o1 + o2), True)


def mobius():
    """A real Moebius band: 6 ruled patches around a twisted loop, sewn so the rungs are shared.

    The last patch joins the last rung to the first one with its ends swapped (the half twist).
    The sewn shell has 6 shared rungs and one boundary loop of 12 edges (a cylinder band would
    have two loops), which `test_mobius_fixture_is_one_sided` checks.
    """
    n, R, w = 6, 20.0, 4.0

    def P(k, s):
        th = 2 * math.pi * k / n
        return V((R + s * math.cos(th / 2)) * math.cos(th), (R + s * math.cos(th / 2)) * math.sin(th),
                 s * math.sin(th / 2))
    rungs = [Part.LineSegment(P(k, -w), P(k, w)).toShape() for k in range(n)]
    closing = Part.LineSegment(P(n, -w), P(n, w)).toShape()   # geometrically rung 0, ends swapped
    faces = [Part.makeRuledSurface(rungs[k], rungs[k + 1] if k + 1 < n else closing).Faces[0] for k in range(n)]
    band = Part.Compound(faces)
    band.sewShape()
    return band


# ------------------------------------------------------------------ oracles


def far_skin(solid, faces, o1, o2, tol, n=5):
    """Both skins (s = o1 and s = -o2 along the oriented normal) lie |s| from the source."""
    src = Part.Compound(faces)
    bnd = Part.Compound(solid.Faces)
    worst, checked = 0.0, 0
    skins = [s for s in (o1, -o2) if s != 0]
    for f in faces:
        for p in samples(f, n):
            nrm = oriented_normal(f, p)
            for s in skins:
                qp = p + nrm * s
                if src.distToShape(Part.Vertex(qp))[0] < abs(s) * (1 - 1e-9) - 1e-9:
                    continue   # another source face is nearer: no far skin expected here
                worst = max(worst, bnd.distToShape(Part.Vertex(qp))[0])
                checked += 1
    omax = max(abs(o1), abs(o2))
    excess = max((src.distToShape(Part.Vertex(p))[0] - omax for f in solid.Faces for p in samples(f, 5)),
                 default=0.0)
    return worst, excess, checked


def _inside(solid, point):
    """isInside, confirmed by the distance to the solid and then by a boolean with a small ball when it says no: on freeform solids isInside is
    unreliable at isolated points (a ray through a seam), while a point inside a solid is at distance 0."""
    if solid.isInside(point, 1e-7, True):
        return True
    if solid.distToShape(Part.Vertex(point))[0] < 1e-7:
        return True
    # last resort, deterministic: a small ball around the point lies mostly inside the solid
    ball = Part.makeSphere(0.05, point)
    return solid.common(ball).Volume > 0.5 * ball.Volume


def side_probes(solid, faces, o1, o2):
    """The slab s in [-o2, o1]: points inside it are inside the solid, points beyond either skin or
    in the gap between a detached slab and the source are outside."""
    src = Part.Compound(faces)
    lo, hi = -o2, o1
    width = hi - lo
    delta = min(0.5 * width, 1.0)
    reach = 2 * max(abs(o1), abs(o2)) + delta + 1e-6
    inside_s = [lo + 0.25 * width, lo + 0.75 * width]
    outside_s = [lo - delta, hi + delta]
    if lo > 0:
        outside_s.append(lo / 2)
    if hi < 0:
        outside_s.append(hi / 2)
    bad, tested = [], 0
    for f in faces:
        edges = Part.Compound(f.Edges)
        for p in samples(f, 4):
            nrm = oriented_normal(f, p)
            for s, expect_in in [(s, True) for s in inside_s] + [(s, False) for s in outside_s]:
                if not expect_in and edges.distToShape(Part.Vertex(p))[0] < reach:
                    continue
                qp = p + nrm * s
                if src.distToShape(Part.Vertex(qp))[0] < abs(s) * (1 - 1e-6):
                    continue   # another source face is nearer than this face's offset
                tested += 1
                if _inside(solid, qp) != expect_in:
                    bad.append(("missing" if expect_in else "unexpected", [round(c, 3) for c in qp]))
    return bad, tested


def centroid_projection(solid, faces, ref_face):
    """Signed distance of the solid's centroid from the source centroid along `ref_face`'s normal."""
    area = sum(f.Area for f in faces)
    centre = V()
    for f in faces:
        centre += f.CenterOfMass * (f.Area / area)
    n = oriented_normal(ref_face, ref_face.CenterOfMass)
    return (solid.CenterOfMass - centre).dot(n)


# ------------------------------------------------------------------ the tests


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenBase(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("ThickenNative")
        self.doc.UndoMode = 1
        self.fac = Facade(graph=RevisionGraph(root_actor="user"), journal=OperationJournal(),
                          regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_families(self.fac)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def setUp_fresh(self):
        self.tearDown()
        self.setUp()

    def run_op(self, op, **params):
        return self.fac.execute(Command(op, Actor.USER, Source.API, self.fac.head, uuid4().hex, params))

    def names(self):
        return sorted(o.Name for o in self.doc.Objects)

    def add_source(self, shape, name="Src"):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def thicken(self, refs, t, side, **extra):
        params = {"name": "Thk", "source": list(refs), "thickness": Quantity(t, "mm"), "side": side}
        params.update(extra)
        return self.run_op(OP, **params)

    def thicken_offsets(self, refs, offset1, offset2=None, reverse=None, **extra):
        """T2 call. `offset2` / `reverse` of None are left out of the params (the defaults apply)."""
        params = {"name": "Thk", "source": list(refs), "offset1": Quantity(offset1, "mm")}
        if offset2 is not None:
            params["offset2"] = Quantity(offset2, "mm")
        if reverse is not None:
            params["reverse"] = reverse
        params.update(extra)
        return self.run_op(OP, **params)

    def assert_clean_refusal(self, call, code=None):
        before, head = self.names(), self.fac.head
        r = call()
        self.assertFalse(r.succeeded, "expected a refusal")
        self.assertIn(r.status.value, ("FAILED", "ROLLED_BACK", "REJECTED"))
        self.assertTrue(r.message)
        self.assertNotIn("Traceback", r.message)
        self.assertEqual(self.names(), before)
        self.assertEqual(self.fac.head, head)
        if code is not None:
            self.assertEqual(r.error_code, code, r.message)
        return r

    def check_case(self, fx, side, t, ref_index=0, order=None, flipped=None, probe_centroid=True,
                   spec=None, undo=True):
        """Thicken `fx` and judge all oracles. `order` lists the 0-based face picks (default: all, in order).

        `spec` = (offset1, offset2, reverse) uses the T2 parameters instead of `side` / `t`. The oracles
        work in the frame of the first picked face's own normal, so `reverse` swaps the two offsets.
        """
        src = self.add_source(fx.shape)
        all_faces = list(src.Shape.Faces)
        order = list(order) if order is not None else list(range(len(all_faces)))
        faces = [all_faces[i] for i in order]
        if fx.name.startswith("strip"):
            faces = unified(faces)   # the oracles measure along one normal; the tool must agree with it
        refs = ["Src.Face%d" % (i + 1) for i in order]
        if spec is None:
            o1, o2 = offsets(side, t)
            label = "%s %s t=%g" % (fx.name, side, t)
        else:
            p1, p2, rev = spec
            o1, o2 = (p2, p1) if rev else (p1, p2)
            label = "%s offsets=(%g, %g) reverse=%s" % (fx.name, p1, p2, rev)
        before = self.names()
        r = self.thicken(refs, t, side) if spec is None else self.thicken_offsets(refs, spec[0], spec[1], spec[2])
        self.assertTrue(r.succeeded, "%s: refused: %s" % (label, r.message))
        obj = self.doc.getObject(r.created[0].identifier)
        shape = obj.Shape
        # 1 validity
        self.assertFalse(shape.isNull(), label)
        self.assertTrue(shape.isValid(), label + ": invalid")
        self.assertEqual(len(shape.Solids), 1, label + ": solid count")
        self.assertTrue(all(s.isClosed() for s in shape.Solids[0].Shells), label + ": open shell")
        self.assertGreater(shape.Volume, 0)
        # 2 volume
        expected = fx.expected(o1, o2)
        rel = FLAT_REL if fx.flat else CURVED_REL
        self.assertLessEqual(abs(shape.Volume - expected) / expected, rel,
                             "%s: volume %.6g vs %.6g" % (label, shape.Volume, expected))
        # 3 far skin
        worst, excess, checked = far_skin(shape.Solids[0], faces, o1, o2, TOL)
        self.assertGreater(checked, 0, label)
        self.assertLessEqual(worst, TOL, "%s: far skin %.4g mm off" % (label, worst))
        self.assertLessEqual(excess, TOL, "%s: boundary %.4g mm beyond the offset" % (label, excess))
        # 4 side: probes, then the centroid against the reference face's normal
        bad, tested = side_probes(shape.Solids[0], faces, o1, o2)
        self.assertGreater(tested, 0, label)
        self.assertFalse(bad, "%s: side probes %s" % (label, bad[:4]))
        if probe_centroid:
            proj = centroid_projection(shape.Solids[0], faces, faces[ref_index])
            if fx.flat and len(faces) == len(set(order)) and not fx.bent:
                self.assertAlmostEqual(proj, (o1 - o2) / 2, delta=TOL, msg=label + ": centroid side")
            elif abs(o1 - o2) < 1e-12:
                self.assertLess(abs(proj), max(o1, o2) / 2, label + ": symmetric solid not centred")
            else:
                self.assertGreater(proj * (o1 - o2), 0, label + ": centroid on the wrong side")
        # 5 source kept (only when the slab contains the source)
        if o1 >= 0 and o2 >= 0:
            for f in faces:
                for p in samples(f, 4):
                    self.assertTrue(shape.Solids[0].isInside(p, 1e-6, True), label + ": source not inside")
        # report
        report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
        if flipped is not None:
            self.assertEqual(report.get("flipped_faces", 0), flipped, label + ": flipped_faces")
        if spec is not None:
            self.assertAlmostEqual(report["offset1_mm"], spec[0], places=9, msg=label)
            self.assertAlmostEqual(report["offset2_mm"], spec[1], places=9, msg=label)
            self.assertEqual(bool(report["reverse"]), bool(spec[2]), label)
        if not undo:
            return report
        # 7 undo: one step restores the object list; redo brings the same solid back
        u = self.run_op("DOC.HISTORY.UNDO")
        self.assertTrue(u.succeeded, u.message)
        self.assertEqual(self.names(), before, label + ": undo")
        rr = self.run_op("DOC.HISTORY.REDO")
        self.assertTrue(rr.succeeded, rr.message)
        self.assertAlmostEqual(self.doc.getObject(obj.Name).Shape.Volume, shape.Volume, delta=1e-9 * shape.Volume)
        u2 = self.run_op("DOC.HISTORY.UNDO")
        self.assertTrue(u2.succeeded, u2.message)
        self.assertEqual(self.names(), before, label + ": second undo")
        return report


class ThickenSingleFaceTests(ThickenBase):
    def test_plane_all_sides(self):
        for side in SIDES:
            for t in (0.1, 2.0):
                with self.subTest(side=side, t=t):
                    self.setUp_fresh()
                    rep = self.check_case(fx_plane(), side, t, flipped=0)
                    self.assertEqual(rep["faces"], 1)

    def test_cylinder_convex_all_sides(self):
        for side in SIDES:
            with self.subTest(side=side):
                self.setUp_fresh()
                self.check_case(fx_cylinder(False), side, 1.0)

    def test_cylinder_concave_all_sides(self):
        for side in SIDES:
            with self.subTest(side=side):
                self.setUp_fresh()
                self.check_case(fx_cylinder(True), side, 1.0)

    def test_bspline_all_sides(self):
        for side in SIDES:
            with self.subTest(side=side):
                self.setUp_fresh()
                self.check_case(fx_bspline(), side, 1.0)

    def test_tolerance_option_reaches_the_report(self):
        src = self.add_source(Part.makePlane(20, 10))
        r = self.thicken(["Src.Face1"], 1.0, "normal", tolerance=Quantity(0.1, "mm"))
        self.assertTrue(r.succeeded, r.message)
        report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
        self.assertAlmostEqual(report["tolerance_mm"], 0.1)
        self.assertIsNotNone(src)


class ThickenMultiFaceTests(ThickenBase):
    def test_two_face_L_all_sides(self):
        # t=0.1 and t=5 on every side. The concave side at t=1 is the open far-skin refusal (NEW-2).
        for side in SIDES:
            for t in (0.1, 5.0):
                with self.subTest(side=side, t=t):
                    self.setUp_fresh()
                    self.check_case(fx_L(), side, t, flipped=0)

    def test_mixed_orientation_strip_all_sides(self):
        """BUG-280: one solid on the first face's side, two faces flipped."""
        for side in SIDES:
            with self.subTest(side=side):
                self.setUp_fresh()
                self.check_case(fx_strip_mixed(), side, 1.0, flipped=2)

    def test_mixed_orientation_strip_follows_the_first_picked_face(self):
        """Picking the reversed Face2 first makes its (downward) normal the reference."""
        for side in ("normal", "reverse"):
            with self.subTest(side=side):
                self.setUp_fresh()
                self.check_case(fx_strip_mixed(), side, 1.0, ref_index=0, order=[1, 0, 2, 3], flipped=2)

    def test_mixed_strip_first_face_is_up_so_normal_grows_up(self):
        src = self.add_source(fx_strip_mixed().shape)
        r = self.thicken(["Src.Face1", "Src.Face2", "Src.Face3", "Src.Face4"], 1.0, "normal")
        self.assertTrue(r.succeeded, r.message)
        z = self.doc.getObject(r.created[0].identifier).Shape.CenterOfMass.z
        self.assertAlmostEqual(z, 0.5, delta=TOL)
        self.assertIsNotNone(src)


class ThickenRefusalTests(ThickenBase):
    def test_disconnected_faces_refused(self):
        a = Part.makePlane(10, 10)
        b = Part.makePlane(10, 10, V(50, 0, 0))
        self.add_source(Part.Compound([a, b]))
        self.assert_clean_refusal(lambda: self.thicken(["Src.Face1", "Src.Face2"], 1.0, "normal"))

    def test_non_manifold_edge_refused(self):
        """Three faces on one edge: a book spine with three pages."""
        spine = Part.makePolygon([V(0, 0, 0), V(0, 10, 0)])
        pages = [spine.extrude(V(10 * c, 0, 10 * s)).Faces[0] for c, s in ((1, 0), (0, 1), (-1, 0))]
        sewn = Part.Compound(pages)
        sewn.sewShape()   # in place: the three pages now share the spine edge
        self.add_source(sewn)
        refs = ["Src.Face%d" % (i + 1) for i in range(len(self.doc.Src.Shape.Faces))]
        self.assertEqual(len(refs), 3)
        self.assert_clean_refusal(lambda: self.thicken(refs, 1.0, "normal"))

    def test_mobius_fixture_is_one_sided(self):
        """The fixture is a real Moebius band: 6 shared rungs, ONE boundary loop (a band has two)."""
        band = mobius()
        self.assertEqual(len(band.Faces), 6)
        owners = {}
        for f in band.Faces:
            for e in f.Edges:
                owners.setdefault(e.hashCode(), []).append(e)
        free = [es[0] for es in owners.values() if len(es) == 1]
        shared = [es for es in owners.values() if len(es) == 2]
        self.assertEqual(len(shared), 6, "rungs must be shared by two faces")
        self.assertEqual(len(free), 12)
        self.assertEqual(len(Part.sortEdges(free)), 1, "one boundary loop means a one-sided surface")

    def test_non_orientable_selection_refused(self):
        sewn = mobius()
        src = self.add_source(sewn)
        fingerprint = (src.Shape.Area, src.Shape.hashCode())
        refs = ["Src.Face%d" % (i + 1) for i in range(len(sewn.Faces))]
        for side in ("normal", "symmetric"):
            r = self.assert_clean_refusal(lambda: self.thicken(refs, 0.5, side))
            self.assertRegex(r.message, r"(?i)non-orientable|one side")
        r = self.assert_clean_refusal(lambda: self.thicken_offsets(refs, 0.5, 0.0, False))
        self.assertRegex(r.message, r"(?i)non-orientable|one side")
        self.assertEqual((src.Shape.Area, src.Shape.hashCode()), fingerprint, "source changed")

    def test_non_positive_thickness_refused(self):
        self.add_source(Part.makePlane(20, 10))
        for t in (0.0, -1.0):
            with self.subTest(t=t):
                self.assert_clean_refusal(lambda: self.thicken(["Src.Face1"], t, "normal"))

    def test_unknown_object_and_empty_list_refused(self):
        self.add_source(Part.makePlane(20, 10))
        self.assert_clean_refusal(lambda: self.thicken(["Nope.Face1"], 1.0, "normal"))
        self.assert_clean_refusal(lambda: self.thicken([], 1.0, "normal"))

    def test_edge_source_refused(self):
        self.add_source(Part.makePlane(20, 10))
        self.assert_clean_refusal(lambda: self.thicken(["Src.Edge1"], 1.0, "normal"))


if __name__ == "__main__":
    unittest.main()
