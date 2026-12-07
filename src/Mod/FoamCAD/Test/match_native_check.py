"""Headless native check: CAD.SURFACE.MATCH continuity matching (SM-27).

Fixtures follow the SM-27a spike (Plan/artifacts/surface-modeling-20261001/sm27a):

- a 2x2 grid of bicubic patches A-D on one height function, kinked so every seam
  starts at G0 only; B is re-knotted so its seam knots differ from A's;
- a fairing whose boundary lies on a fuselage (a cylinder and a lofted
  B-spline) along a curve, leaving at 25 deg; the seam is inside the fuselage
  face.

Every match is re-checked independently of SM-30: 41 points along the matched
seam give the gap to the reference, the angle between the normals (G1) and the
normal curvature across the seam on both faces (G2, Euler's formula from each
surface's principal curvatures). The far side must not move, the target object
must be unchanged, and locked sides must keep their poles. The seam targets on a dense 711-pole reference agree
with Surface.parameter() and stay fast (BUG-166). A target whose seam edge lies
on the reference but 0.15 mm inside its edge is pulled onto the edge (BUG-168). The four-patch grid
is matched seam by seam through the facade and sewn. Refusals (an unreachable
lock, a lock conflict at a corner, a deformation limit, a side too far away, a
rational, periodic or trimmed target, bad options) leave the revision and the
document unchanged. The feature is parametric, survives save/reopen, and one
undo removes it. A ruled fairing leaving a fuselage near its normal, matched G2
then G1 to a wing, must not fold next to the seam (BUG-188).
A G1 match across a 7.5 deg tangent break bends only the rows next to the seam;
the far half of the patch does not move (BUG-199).
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
MATCH = "CAD.SURFACE.MATCH"
G0_MM, G1_DEG, G2_ABS, G2_REL = 0.01, 0.5, 1e-5, 0.01


def mm(v):
    return Quantity(float(v), "mm")


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def report_of(result):
    found = [a.payload for a in result.artifacts if a.kind == "match_report"]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


# ------------------------------------------------------------------ fixtures


def height(x, y):
    return 8 * math.sin(x / 40.0) * math.cos(y / 50.0) + 0.002 * x * y


def patch(x0, x1, y0, y1, nu=5, nv=5, knots_v=None, bump=None):
    poles = [[V(x0 + (x1 - x0) * i / (nu - 1), y0 + (y1 - y0) * j / (nv - 1),
                height(x0 + (x1 - x0) * i / (nu - 1), y0 + (y1 - y0) * j / (nv - 1)))
              for j in range(nv)] for i in range(nu)]
    if bump:
        bump(poles)
    kv, mv = knots_v or ([0, 0.5, 1], [4, 1, 4])
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 4], mv, [0, 0.5, 1], kv, False, False, 3, 3)
    return s


def four_patch():
    """Exact G0 on every seam (shared boundary poles), kinked by interior poles only."""
    def kink_b(p):
        for j in range(1, len(p[0]) - 1):
            p[1][j] += V(0, 0, 2.5)

    def kink_c(p):
        for i in range(1, len(p) - 1):
            p[i][1] += V(0, 0, -2.0)

    def kink_d(p):
        for i in range(1, len(p) - 1):
            p[i][1] += V(0, 0, 1.5)
        for j in range(2, len(p[0]) - 1):
            p[1][j] += V(0, 0, -1.5)

    return (patch(0, 60, 0, 40),
            patch(60, 120, 0, 40, nv=6, knots_v=([0, 1 / 3.0, 2 / 3.0, 1], [4, 1, 1, 4]), bump=kink_b),
            patch(0, 60, 40, 80, bump=kink_c),
            patch(60, 120, 40, 80, bump=kink_d))


def fuselage(kind):
    if kind == "cylinder":
        return Part.makeCylinder(50, 200, V(-20, 0, 0), V(1, 0, 0)).Faces[0]
    circles = [Part.Circle(V(x, 0, 0), V(1, 0, 0), r).toShape() for x, r in ((-20, 50), (60, 47), (180, 40))]
    return Part.makeLoft(circles, False, False).Faces[0]


def fairing(fus, alpha_deg=25.0):
    """Boundary poles on the fuselage along theta(x); rows leave at alpha off the tangent plane."""
    poles = []
    for i in range(7):
        x = 10 + 120 * i / 6.0
        theta = 0.5 + 0.35 * ((x - 70) / 60.0) ** 2
        probe = V(x, 200 * math.cos(theta), 200 * math.sin(theta))
        p0 = fus.Surface.value(*fus.Surface.parameter(fus.distToShape(Part.Vertex(probe))[1][0][0]))
        n = fus.normalAt(*fus.Surface.parameter(p0))
        t = V(0, -math.sin(theta), math.cos(theta))
        t = t - n * t.dot(n)
        t.normalize()
        out = n if n.dot(V(0, math.cos(theta), math.sin(theta))) > 0 else n * -1
        a = math.radians(alpha_deg)
        d = t * math.cos(a) + out * math.sin(a)
        poles.append([p0 + d * (9.0 * j) + V(0, 0, 0.6 * j * j) for j in range(5)])
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 1, 1, 4], [4, 1, 4], [0, 0.25, 0.5, 0.75, 1], [0, 0.5, 1],
                               False, False, 3, 3)
    return s


# ------------------------------------------------------------------ independent measures


def seam_edge(face, reference):
    return min(face.Edges, key=lambda e: max(reference.distToShape(Part.Vertex(e.valueAt(
        e.FirstParameter + (e.LastParameter - e.FirstParameter) * k / 4.0)))[0] for k in range(5)))


def normal_curvature(surface, p, d):
    """Normal curvature of `surface` at p along unit tangent d, signed against its normal."""
    u, v = surface.parameter(p)
    kmax, kmin = surface.curvature(u, v, "Max"), surface.curvature(u, v, "Min")
    dmax, _ = surface.curvatureDirections(u, v)
    dmax.normalize()
    c = d.dot(dmax)
    return kmax * c * c + kmin * (1 - c * c), surface.normal(u, v), max(abs(kmax), abs(kmin))


def independent(face, reference, order, n=41):
    """(max gap, max normal angle deg, max G2 ratio to the allowance) along the seam."""
    edge = seam_edge(face, reference)
    gap = ang = ratio = 0.0
    for k in range(n):
        t = edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / (n - 1)
        p = edge.valueAt(t)
        gap = max(gap, reference.distToShape(Part.Vertex(p))[0])
        u, v = face.Surface.parameter(p)
        nt = face.Surface.normal(u, v)
        q = reference.Surface.value(*reference.Surface.parameter(p))
        nr = reference.Surface.normal(*reference.Surface.parameter(q))
        ang = max(ang, math.degrees(math.acos(min(1.0, abs(nt.dot(nr))))))
        if order == 2 and 0 < k < n - 1:
            d = nt.cross(edge.tangentAt(t))
            d.normalize()
            kt, nt2, st = normal_curvature(face.Surface, p, d)
            kr, nr2, sr = normal_curvature(reference.Surface, q, d)
            if nt2.dot(nr2) < 0:
                kr = -kr
            # section 12.1 allowance: absolute + relative * the larger principal curvature
            ratio = max(ratio, abs(kt - kr) / (G2_ABS + G2_REL * max(st, sr)))
    return gap, ang, ratio


def independent_ok(measured, order):
    gap, ang, ratio = measured
    return gap <= G0_MM and (order < 1 or ang <= G1_DEG) and (order < 2 or ratio <= 1.0)


def poles_of(obj):
    return [[tuple(p) for p in row] for row in obj.Shape.Faces[0].Surface.getPoles()]


def side_shift(before, after, side, n=40):
    u0, u1, v0, v1 = before.bounds()
    worst = 0.0
    for i in range(n + 1):
        f = i / n
        u, v = ((u0 + (u1 - u0) * f, v0 if side == "v0" else v1) if side[0] == "v"
                else (u0 if side == "u0" else u1, v0 + (v1 - v0) * f))
        worst = max(worst, (after.value(u, v) - before.value(u, v)).Length)
    return worst


# ------------------------------------------------------------------ checks


def single_seam_checks():
    a, b, c, d = four_patch()
    for order, cont in ((1, "G1"), (2, "G2")):
        doc, graph, run = session("Match%s" % cont)
        try:
            ref = feature(doc, "A", a.toShape())
            for name, surf, side, far in (("C", c, "auto", "v1"), ("B", b, "u0", "u1")):
                src = feature(doc, name, surf.toShape())
                doc.recompute()
                before = poles_of(src)
                params = dict(name="M" + name, target=name, reference="A", continuity=cont)
                if side != "auto":
                    params["side"] = side
                r = run(MATCH, **params)
                o, rep = made(doc, r), report_of(r)
                if o is None:
                    check("%s->A %s: %s" % (name, cont, r.message), False)
                    continue
                meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], order)
                check("%s->A %s%s: side %s, SM-30 %s (before %s), rounds %d, poles along the seam %d; "
                      "independent gap %.2g mm, angle %.3g deg, G2 ratio %.3g"
                      % (name, cont, " re-knotted" if name == "B" else "", rep["side"], rep["after"]["achieved"],
                         rep["before"]["achieved"], len(rep["rounds"]), rep["rounds"][-1]["poles_along_seam"],
                         *meas),
                      rep["side"] == ("v0" if name == "C" else "u0") and rep["after"]["achieved"] in (cont, "G2")
                      and independent_ok(meas, order) and not rep["interior_seam"])
                shift = side_shift(surf, o.Shape.Faces[0].Surface, far)
                check("%s->A %s: far side %s kept (shift %.2g mm, reported %.2g), target object unchanged, "
                      "deformation %.3f mm" % (name, cont, far, shift, rep["far_side_shift_mm"],
                                               rep["max_deformation_mm"]),
                      shift < 1e-9 and rep["far_side_shift_mm"] < 1e-9 and poles_of(src) == before
                      and 0 < rep["max_deformation_mm"] < 5 and o.Achieved == rep["after"]["achieved"])
        finally:
            FoamApp.closeDocument(doc.Name)


def fairing_checks():
    for kind in ("cylinder", "loft"):
        for order, cont in ((1, "G1"), (2, "G2")):
            doc, graph, run = session("Fairing%s%s" % (kind, cont))
            try:
                fus = fuselage(kind)
                surf = fairing(fus)
                ref = feature(doc, "Fuselage", fus)
                feature(doc, "Fairing", surf.toShape())
                doc.recompute()
                r = run(MATCH, name="Matched", target="Fairing", reference="Fuselage", continuity=cont)
                o, rep = made(doc, r), report_of(r)
                if o is None:
                    check("fairing on %s %s: %s" % (kind, cont, r.message), False)
                    continue
                meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], order)
                check("fairing on %s %s (interior seam): before %s (%.3g deg), after %s, rounds %d; independent "
                      "gap %.2g mm, angle %.3g deg, G2 ratio %.3g; far side shift %.2g, deformation %.2f mm"
                      % (kind, cont, rep["before"]["achieved"], rep["before"]["max_angle_deg"],
                         rep["after"]["achieved"], len(rep["rounds"]), *meas, rep["far_side_shift_mm"],
                         rep["max_deformation_mm"]),
                      rep["interior_seam"] and rep["side"] == "v0" and rep["before"]["g1"] == "fail"
                      and independent_ok(meas, order) and rep["far_side_shift_mm"] < 1e-9 and o.isValid())
            finally:
                FoamApp.closeDocument(doc.Name)


def grid_checks():
    """B->A, C->A, D->C, then D->B with D's C side locked; every seam re-checked, then sewn."""
    a, b, c, d = four_patch()
    for order, cont in ((1, "G1"), (2, "G2")):
        doc, graph, run = session("Grid%s" % cont)
        try:
            for name, surf in zip("ABCD", (a, b, c, d)):
                feature(doc, name, surf.toShape())
            doc.recompute()
            steps = [run(MATCH, name="B2", target="B", reference="A", continuity=cont, side="u0"),
                     run(MATCH, name="C2", target="C", reference="A", continuity=cont, side="v0"),
                     run(MATCH, name="D1", target="D", reference="C2", continuity=cont, side="u0")]
            steps.append(run(MATCH, name="D2", target="D1", reference="B2", continuity=cont, side="v0",
                             locks=["u0"]))
            ok = all(s.succeeded for s in steps)
            check("grid %s: four matches through the facade (%s)"
                  % (cont, "; ".join(s.message or "ok" for s in steps)), ok)
            if not ok:
                continue
            f = {n: doc.getObject(n).Shape.Faces[0] for n in ("A", "B2", "C2", "D1", "D2")}
            seams = {"B|A": ("B2", "A"), "C|A": ("C2", "A"), "D|C": ("D2", "C2"), "D|B": ("D2", "B2")}
            results = {k: independent(f[t], f[r], order) for k, (t, r) in seams.items()}
            check("grid %s: every seam independently %s: %s" % (cont, cont, "; ".join(
                "%s gap %.2g angle %.3g G2 %.3g" % (k, *m) for k, m in results.items())),
                all(independent_ok(m, order) for m in results.values()))
            kept = side_shift(f["D1"].Surface, f["D2"].Surface, "u0")
            conflict = report_of(steps[3])["lock_conflict_mm"]
            check("grid %s: the D|C side locked by D->B keeps its poles (shift %.2g mm; lock conflict %.3g mm)"
                  % (cont, kept, conflict), kept < 1e-9 and conflict < 0.2)
            sewn = Part.Compound([f[n] for n in ("A", "B2", "C2", "D2")]).copy()
            sewn.sewShape(0.01)
            free = sum(1 for e in sewn.Edges if len(sewn.ancestorsOfType(e, Part.Face)) == 1)
            check("grid %s: the four faces sew at 0.01 mm into %d shell(s), %d free edges (the outline), valid %s"
                  % (cont, len(sewn.Shells), free, sewn.isValid()),
                  len(sewn.Shells) == 1 and free == 8 and sewn.isValid())
        finally:
            FoamApp.closeDocument(doc.Name)


def lock_checks():
    """A lock the match can honour: C already matched, interior poles bent, both sides locked."""
    a, b, c, d = four_patch()
    for order, cont in ((1, "G1"), (2, "G2")):
        doc, graph, run = session("Lock%s" % cont)
        try:
            ref = feature(doc, "A", a.toShape())
            feature(doc, "C", c.toShape())
            doc.recompute()
            good = made(doc, run(MATCH, name="Good", target="C", reference="A", continuity=cont))
            s = good.Shape.Faces[0].Surface.copy()
            poles = [list(r) for r in s.getPoles()]
            for i in range(order + 1, len(poles) - order - 1):
                for j in range(1, order + 1):
                    poles[i][j] += V(0, 0, 1.5)
            bent = Part.BSplineSurface()
            bent.buildFromPolesMultsKnots(poles, s.getUMultiplicities(), s.getVMultiplicities(), s.getUKnots(),
                                          s.getVKnots(), False, False, s.UDegree, s.VDegree)
            feature(doc, "Bent", bent.toShape())
            doc.recompute()
            r = run(MATCH, name="Relocked", target="Bent", reference="A", continuity=cont, locks=["u0", "u1"])
            o, rep = made(doc, r), report_of(r)
            if o is None:
                check("compatible lock %s: %s" % (cont, r.message), False)
                continue
            new = o.Shape.Faces[0].Surface
            cols = [max((new.getPole(i + 1, j + 1) - bent.getPole(i + 1, j + 1)).Length
                        for j in range(bent.NbVPoles)) for i in list(range(order + 1)) +
                    list(range(bent.NbUPoles - order - 1, bent.NbUPoles))] if new.NbUPoles == bent.NbUPoles else None
            meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], order)
            check("compatible lock %s: %s, locked columns move %s, side shift %s, conflict %.3g mm; independent "
                  "angle %.3g deg, G2 ratio %.3g" % (cont, rep["after"]["achieved"],
                                                    "n/a (refined)" if cols is None else "%.2g" % max(cols),
                                                    {k: round(v, 12) for k, v in rep["side_shift_mm"].items()},
                                                    rep["lock_conflict_mm"], meas[1], meas[2]),
                  independent_ok(meas, order) and max(rep["side_shift_mm"].values()) < 1e-9
                  and (cols is None or max(cols) < 1e-9))
        finally:
            FoamApp.closeDocument(doc.Name)


def refusal_checks():
    a, b, c, d = four_patch()
    doc, graph, run = session("MatchRefuse")
    try:
        feature(doc, "A", a.toShape())
        feature(doc, "C", c.toShape())
        poles = [list(r) for r in c.getPoles()]
        poles[0][1] += V(0, 0, 3.0)  # a kink right at the u0 corner column
        tilt = Part.BSplineSurface()
        tilt.buildFromPolesMultsKnots(poles, c.getUMultiplicities(), c.getVMultiplicities(), c.getUKnots(),
                                      c.getVKnots(), False, False, 3, 3)
        feature(doc, "Tilt", tilt.toShape())
        far = c.copy()
        far.translate(V(0, 0, 5))
        feature(doc, "Far", far.toShape())
        fus = fuselage("cylinder")
        feature(doc, "Fuselage", fus)
        feature(doc, "Fairing", fairing(fus).toShape())
        feature(doc, "Quarter", Part.makeCylinder(20, 40, V(0, 0, 0), V(0, 0, 1), 90).Faces[0])
        ring = [[V(20 * math.cos(k * math.pi / 4), 20 * math.sin(k * math.pi / 4), z) for z in (0, 40)]
                for k in range(8)]
        pipe = Part.BSplineSurface()
        pipe.buildFromPolesMultsKnots(ring, [1] * 9, [2, 2], list(range(9)), [0, 1], True, False, 3, 1)
        feature(doc, "Pipe", pipe.toShape())
        holed = c.toShape().Faces[0].cut(Part.makeCylinder(5, 100, V(30, 60, -50)))
        feature(doc, "Holed", holed)
        feature(doc, "Box", Part.makeBox(10, 10, 10))
        doc.recompute()
        cases = [
            ("a lock that conflicts at the corner (C->A G1, both sides locked)",
             dict(target="C", reference="A", continuity="G1", locks=["u0", "u1"]), "locks conflict"),
            ("an incompatible lock (kinked corner column locked, G2)",
             dict(target="Tilt", reference="A", continuity="G2", locks=["u0"]), "not reached"),
            ("a deformation above max_deformation (fairing G2, 1 mm)",
             dict(target="Fairing", reference="Fuselage", continuity="G2", max_deformation=mm(1)),
             "above max_deformation"),
            ("a target 5 mm from the reference", dict(target="Far", reference="A"), "must start within"),
            ("a lock on the far side", dict(target="C", reference="A", side="v0", locks=["v1"]),
             "do not meet the seam side"),
            ("a rational target", dict(target="Quarter", reference="A"), "rational"),
            ("a periodic target", dict(target="Pipe", reference="A"), "periodic"),
            ("a trimmed target", dict(target="Holed", reference="A"), "trimmed"),
            ("the same face", dict(target="A", reference="A"), "same face"),
            ("a multi-face object without FaceN", dict(target="Box", reference="A"), "give 'Obj.FaceN'"),
            ("an edge reference", dict(target="C", reference="A.Edge1"), "not a face"),
            ("continuity G3", dict(target="C", reference="A", continuity="G3"), "continuity must be one of 'G0', 'G1', 'G2'"),
            ("unit-bare max_deformation", dict(target="C", reference="A", max_deformation=2.0), "Quantity"),
            ("a missing reference", dict(target="C"), "requires parameter(s) ['reference']"),
        ]
        for label, params, needle in cases:
            before, n = graph.head, len(doc.Objects)
            r = run(MATCH, **params)
            check("refuses %s: %s" % (label, (r.message or "")[:260]),
                  not r.succeeded and needle in (r.message or "") and graph.head == before and len(doc.Objects) == n)
    finally:
        FoamApp.closeDocument(doc.Name)


def parametric_checks():
    a, b, c, d = four_patch()
    doc, graph, run = session("MatchParam")
    try:
        ref = feature(doc, "A", a.toShape())
        feature(doc, "C", c.toShape())
        doc.recompute()
        r = run(MATCH, name="Matched", target="C", reference="A", continuity="G2")
        o = made(doc, r)
        check("C->A G2 committed (%s)" % (r.message or "ok"), o is not None and o.Achieved == "G2")
        ref.Placement.Base = V(0, 0, 0.3)
        doc.recompute()
        meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], 2)
        check("reference moved 0.3 mm: the match recomputes onto it (gap %.2g, angle %.3g, G2 %.3g)" % meas,
              o.isValid() and independent_ok(meas, 2))
        ref.Placement.Base = V(0, 0, 5)
        doc.recompute()
        check("reference moved 5 mm: the seam is out of reach, the feature fails (%s)" % o.State, not o.isValid())
        ref.Placement.Base = V(0, 0, 0)
        doc.recompute()
        meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], 2)
        check("reference moved back: the feature recovers (%s)" % o.Achieved, o.isValid() and independent_ok(meas, 2))
        o.Continuity = "G1"
        doc.recompute()
        check("Continuity edited to G1 recomputes (%s)" % o.Achieved, o.isValid() and o.Achieved in ("G1", "G2"))
        o.MaxDeformation = 0.1
        doc.recompute()
        check("MaxDeformation edited to 0.1 mm refuses on recompute (%s)" % o.State, not o.isValid())
        o.MaxDeformation = 0
        o.Continuity = "G2"
        doc.recompute()
        path = os.path.join(tempfile.mkdtemp(), "match.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o = doc.getObject("Matched")
        o.touch()
        doc.recompute()
        meas = independent(o.Shape.Faces[0], doc.getObject("A").Shape.Faces[0], 2)
        check("reopened: re-matches to G2 (links %s/%s, side %s, G2 ratio %.3g)"
              % (o.Target[0].Name, o.Reference[0].Name, o.Side, meas[2]),
              o.isValid() and o.Achieved == "G2" and o.Target[0].Name == "C" and o.Reference[0].Name == "A"
              and o.Side == "v0" and independent_ok(meas, 2))
        check("the source C is kept unchanged", poles_of(doc.getObject("C")) == [[tuple(p) for p in row]
                                                                                  for row in c.getPoles()])
    finally:
        FoamApp.closeDocument(doc.Name)


def undo_check():
    a, b, c, d = four_patch()
    doc, graph, run = session("MatchUndo")
    try:
        feature(doc, "A", a.toShape())
        feature(doc, "C", c.toShape())
        doc.recompute()
        n = len(doc.Objects)
        r = run(MATCH, name="Undone", target="C", reference="A", continuity="G1")
        doc.undo()
        check("one undo removes %s (%s)" % (MATCH, r.message or "ok"),
              r.succeeded and len(doc.Objects) == n and doc.getObject("Undone") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def seam_target_checks():
    """BUG-166: the G0 targets on a long, dense reference.

    Projecting every fit station with Surface.parameter() costs time linear in
    the pole count, so a round was quadratic and a 179-pole seam ran for most
    of an hour. Warm-started Newton must give the same feet, quickly."""
    import time
    from foamcad.cad import match as M
    pts = [[FoamApp.Vector(i * 10, j * 5, 20 * math.sin(i * 0.3) + 10 * math.cos(j * 0.05)) for j in range(709)]
           for i in range(19)]
    ref = Part.BSplineSurface()
    ref.interpolate(pts)
    tb = Part.BSplineSurface()  # u along the reference's v, its v0 row 0.3 mm off the reference
    tb.interpolate([[pts[9 + k][j] + FoamApp.Vector(3.0, 0, 0.3 * math.sin(j / 70)) for k in range(3)]
                    for j in range(709)])
    params = M.station_params(tb.getUKnots())
    start = time.perf_counter()
    fast = M._seam_targets(tb, ref.toShape().Faces[0], params)
    took = time.perf_counter() - start
    # the original algorithm (parameter() then three tangent-plane steps, end
    # corrections blended), at the ends and every 25th station
    surf, v0 = ref, tb.getVKnots()[0]
    a0, a1, b0, b1 = ref.bounds()

    def foot(p):
        a, b = surf.parameter(p)
        for _ in range(3):
            su, sv, r = surf.getDN(a, b, 1, 0), surf.getDN(a, b, 0, 1), p - surf.value(a, b)
            g11, g12, g22 = su.dot(su), su.dot(sv), sv.dot(sv)
            det = g11 * g22 - g12 * g12
            ru, rv = r.dot(su), r.dot(sv)
            a, b = a + (g22 * ru - g12 * rv) / det, b + (g11 * rv - g12 * ru) / det
        return a, b

    def clamp(a, b):
        return min(max(a, a0), a1), min(max(b, b0), b1)

    first, last = foot(tb.value(params[0], v0)), foot(tb.value(params[-1], v0))
    d0 = [c - x for c, x in zip(clamp(*first), first)]
    d1 = [c - x for c, x in zip(clamp(*last), last)]
    worst = 0.0
    for k in list(range(0, len(params), 25)) + [len(params) - 1]:
        a, b = foot(tb.value(params[k], v0))
        f = (params[k] - params[0]) / (params[-1] - params[0])
        q = surf.value(*clamp(a + (1 - f) * d0[0] + f * d1[0], b + (1 - f) * d0[1] + f * d1[1]))
        worst = max(worst, (q - fast[k]).Length)
    print("seam targets: %d stations in %.2f s, worst difference to the parameter() route %.2e mm"
          % (len(params), took, worst), flush=True)
    check("seam targets on a 711-pole reference match the parameter() route (BUG-166)", worst < 1e-6)
    check("seam targets on a 711-pole reference in under 15 s (BUG-166)", took < 15)


def side_offplane(face, planes=(0.0, 60.0)):
    """Largest distance of the face's side edges (both ends on x = 0 or x = 60) from that plane."""
    worst = 0.0
    for e in face.Edges:
        a, b = e.Vertexes[0].Point.x, e.Vertexes[-1].Point.x
        for x0 in planes:
            if abs(a - x0) < 0.5 and abs(b - x0) < 0.5:
                worst = max([worst] + [abs(p.x - x0) for p in e.discretize(60)])
    return worst


def tangential_offset_checks():
    """BUG-168: the target's seam edge lies on the reference surface but 0.15 mm inside it.

    Two patches fitted apart (the SM-70 nose) leave their edges apart along the
    reference. A G0 target projected on the surface keeps that offset; SM-30
    and this check measure the gap to the reference's seam edge. The target's
    sides next to the seam are planar (x = 0, x = 60) and stay so (BUG-169).
    """
    a, _, _, _ = four_patch()

    def inset(p):
        for i in range(len(p)):
            x = p[i][0].x
            p[i][0] = V(x, 39.85, height(x, 39.85))

    c = patch(0, 60, 40, 80, bump=inset)
    for order, cont in ((1, "G1"), (2, "G2")):
        doc, graph, run = session("MatchInset%s" % cont)
        try:
            ref = feature(doc, "A", a.toShape())
            feature(doc, "C", c.toShape())
            doc.recompute()
            edges = Part.Compound(ref.Shape.Faces[0].Edges)
            start = seam_edge(doc.getObject("C").Shape.Faces[0], ref.Shape.Faces[0])
            before = max(edges.distToShape(Part.Vertex(start.valueAt(
                start.FirstParameter + (start.LastParameter - start.FirstParameter) * k / 40.0)))[0] for k in range(41))
            r = run(MATCH, name="MC", target="C", reference="A", continuity=cont)
            o, rep = made(doc, r), report_of(r)
            if o is None:
                check("inset C->A %s (BUG-168): %s" % (cont, r.message), False)
                continue
            face = o.Shape.Faces[0]
            edge = seam_edge(face, ref.Shape.Faces[0])
            gap = max(edges.distToShape(Part.Vertex(edge.valueAt(
                edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / 40.0)))[0] for k in range(41))
            meas = independent(face, ref.Shape.Faces[0], order)
            check("inset C->A %s (BUG-168): seam edge %.3g mm from A's edge before, %.2g after; SM-30 %s, rounds %d; "
                  "independent angle %.3g deg, G2 ratio %.3g" % (cont, before, gap, rep["after"]["achieved"],
                                                                len(rep["rounds"]), meas[1], meas[2]),
                  before > 0.1 and gap <= G0_MM and rep["after"]["achieved"] in (cont, "G2") and independent_ok(meas, order))
            off = side_offplane(face)
            check("inset C->A %s (BUG-169): the planar sides stay in x = 0 and x = 60 (%.2g mm off)" % (cont, off),
                  off <= 1e-6)
        finally:
            FoamApp.closeDocument(doc.Name)


def ruled_target_checks():
    """BUG-180: a target of degree 1 across the seam (a ruled loft) matched to G2."""
    a = patch(0, 60, 0, 40)
    ruled = Part.BSplineSurface()
    seam = [a.value(u / 4.0, 1.0) for u in range(5)]
    poles = [[p, p + V(0, 30, -6)] for p in seam]
    ruled.buildFromPolesMultsKnots(poles, [4, 1, 4], [2, 2], [0, 0.5, 1], [0, 1], False, False, 3, 1)
    for order, cont in ((1, "G1"), (2, "G2")):
        doc, graph, run = session("MatchRuled%s" % cont)
        try:
            ref = feature(doc, "A", a.toShape())
            feature(doc, "R", ruled.toShape())
            doc.recompute()
            r = run(MATCH, name="MR", target="R", reference="A", continuity=cont)
            o, rep = made(doc, r), report_of(r)
            meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], order) if o is not None else None
            check("ruled (degree-1) target -> A %s (BUG-180): %s" % (
                cont, r.message if o is None else "SM-30 %s; independent gap %.2g mm, angle %.3g deg, G2 ratio %.3g"
                % ((rep["after"]["achieved"],) + tuple(meas))),
                o is not None and rep["after"]["achieved"] in (cont, "G2") and independent_ok(meas, order))
        finally:
            FoamApp.closeDocument(doc.Name)
    # BUG-181: matching the far side next must keep the first seam's G2.
    b = patch(0, 60, 40, 80)
    b.translate(V(0, 30, -6))
    doc, graph, run = session("MatchRuledTwice")
    try:
        ref = feature(doc, "A", a.toShape())
        feature(doc, "B", b.toShape())
        feature(doc, "R", ruled.toShape())
        doc.recompute()
        run(MATCH, name="MR", target="R", reference="A", continuity="G2")
        r = run(MATCH, name="MR2", target="MR", reference="B", continuity="G1")
        o = made(doc, r)
        meas = independent(o.Shape.Faces[0], ref.Shape.Faces[0], 2) if o is not None else None
        check("ruled target G2 to A, then G1 to B keeps the A seam G2 (BUG-181): %s" % (
            r.message if o is None else "independent gap %.2g mm, angle %.3g deg, G2 ratio %.3g" % tuple(meas)),
            o is not None and independent_ok(meas, 2))
    finally:
        FoamApp.closeDocument(doc.Name)


def fold_checks():
    """BUG-188: a ruled fairing leaving a fuselage near its normal, matched G2 to the
    fuselage and then G1 to a wing (the Gate P2 wing-root fairing), must not fold
    next to the seam. Before the fix: curvature 10.8 /mm at v = 0.125."""
    def spline(points):
        c = Part.BSplineCurve()
        c.interpolate([V(*p) for p in points])
        return c.toShape()

    def arc(x):
        return [(x, 50 * math.cos(math.radians(a)), 50 * math.sin(math.radians(a)))
                for a in (-10 + 70 * k / 8.0 for k in range(9))]

    def chord(y):
        return [(30 + 140 * t, y, -30 + 6 * math.sin(math.pi * t)) for t in (k / 8.0 for k in range(9))]

    fy, fz = 50 * math.cos(math.radians(-10)), 50 * math.sin(math.radians(-10))
    fus = Part.makeLoft([spline(arc(30)), spline(arc(170))], False, False).Faces[0]
    wing = Part.makeLoft([spline(chord(90)), spline(chord(220))], False, False).Faces[0]
    ruled = Part.makeRuledSurface(Part.LineSegment(V(30, fy, fz), V(170, fy, fz)).toShape(),
                                  spline(chord(90))).Faces[0]
    doc, graph, run = session("MatchFold")
    try:
        fuse = feature(doc, "Fuse", fus)
        w = feature(doc, "Wing", wing)
        feature(doc, "Ruled", ruled)
        doc.recompute()
        r1 = run(MATCH, name="MatchedA", target="Ruled", reference="Fuse", continuity="G2")
        r2 = run(MATCH, name="Matched", target="MatchedA", reference="Wing", continuity="G1")
        o = made(doc, r2)
        if made(doc, r1) is None or o is None:
            check("fairing fold case builds (BUG-188): %s" % (r1.message if made(doc, r1) is None else r2.message),
                  False)
            return
        face = o.Shape.Faces[0]
        u0, u1, v0, v1 = face.ParameterRange
        kmax = 0.0
        for i in range(41):
            for j in range(41):
                k = face.curvatureAt(u0 + (u1 - u0) * i / 40.0, v0 + (v1 - v0) * j / 40.0)
                kmax = max(kmax, abs(k[0]), abs(k[1]))
        fuse_m = independent(face, fuse.Shape.Faces[0], 2)
        wing_m = independent(face, w.Shape.Faces[0], 1)
        check("ruled fairing G2 to the fuselage, G1 to the wing, does not fold (BUG-188): "
              "max curvature %.3g /mm (limit 1), fuselage G2 ratio %.3g, wing angle %.3g deg"
              % (kmax, fuse_m[2], wing_m[1]),
              kmax < 1.0 and independent_ok(fuse_m, 2) and independent_ok(wing_m, 1))
    finally:
        FoamApp.closeDocument(doc.Name)


def plate(y0, y1, slope, nv):
    """Bicubic plate x 0..100, y0..y1, z = slope * y, nv poles across."""
    poles = [[V(25.0 * i, y0 + (y1 - y0) * j / (nv - 1), slope * (y0 + (y1 - y0) * j / (nv - 1)))
              for j in range(nv)] for i in range(5)]
    inner = nv - 3
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 4], [4] + [1] * (inner - 1) + [4], [0, 0.5, 1],
                               [k / float(inner) for k in range(inner + 1)], False, False, 3, 3)
    return s


def drag_checks():
    """BUG-199: a G1 match across a 7.5 deg tangent break with the seam already on the
    reference bends the rows next to the seam only. Before the fix the taper carried the
    first row's tangent move across the whole patch, so the interior sank with it."""
    doc, graph, run = session("MatchDrag")
    try:
        target = plate(0.0, 200.0, 0.0, 21)
        feature(doc, "Ref", plate(-100.0, 0.0, math.tan(math.radians(7.5)), 8).toShape())
        feature(doc, "Plate", target.toShape())
        doc.recompute()
        r = run(MATCH, name="Bent", target="Plate", reference="Ref", continuity="G1")
        o = made(doc, r)
        if o is None:
            check("G1 match across a 7.5 deg break builds (BUG-199): %s" % r.message, False)
            return
        face = o.Shape.Faces[0]
        interior = max(abs(face.Surface.value(u, v).z - target.value(u, v).z)
                       for u in (k / 10.0 for k in range(11)) for v in (0.5 + k / 20.0 for k in range(11)))
        meas = independent(face, doc.getObject("Ref").Shape.Faces[0], 1)
        check("G1 across a 7.5 deg break moves only the rows by the seam (BUG-199): interior "
              "(far half) moved %.3g mm (limit 0.001), seam angle %.3g deg, deformation %.3f mm"
              % (interior, meas[1], report_of(r)["max_deformation_mm"]),
              interior <= 1e-3 and independent_ok(meas, 1))
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    ruled_target_checks()
    fold_checks()
    drag_checks()
    seam_target_checks()
    tangential_offset_checks()
    single_seam_checks()
    fairing_checks()
    grid_checks()
    lock_checks()
    refusal_checks()
    parametric_checks()
    undo_check()
    print("MATCH: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
