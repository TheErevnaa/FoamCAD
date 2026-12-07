# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SURFACE.MATCH chain and curvature scale (B4 / SF-8).

Tolerances (declared first): seam classes are SM-30's (G0 0.01 mm, G1 0.5 deg, G2 section 12.1).
The curvature scale is measured independently of SM-30 as the ratio of the target's normal
curvature across the seam to the reference's, at 39 interior stations; it must lie within
0.05 of the requested scale (reference curvature is about -0.02 /mm, never near zero).

- chain: a reference of two faces cut from one smooth surface (junction mid-seam); one
  target seam matched against both, G1 and G2, through the facade; a reference face that
  does not run along the seam is refused by name;
- curvature_scale 0.5 at G2: G0 and G1 hold, the seam curvature is half the reference's;
  scale 1.0 gives the plain G2 match;
- the feature keeps both options, saves and reopens, and one undo removes it.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("B4_USE_SRC") == "1":  # develop against src/ instead of the build copy
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if os.environ.get("B4_USE_SRC") == "1":
    sys.path.remove(str(HERE))
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
MATCH = "CAD.SURFACE.MATCH"
G0_MM, G1_DEG = 0.01, 0.5
SCALE_TOL = 0.05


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
    if os.environ.get("B4_ONLY") == "1":  # development only: other agents' half-written ops would block register_all
        from foamcad.cad.handlers import _all_handlers  # noqa: PLC0415

        handlers = _all_handlers()
        for op in (MATCH, "CAD.SURFACE.CONTINUITY"):
            facade.register(op, handlers[op])
    else:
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
    return 8 * math.sin(x / 40.0) * math.cos(y / 50.0) + 0.002 * x * y - 0.01 * y * y


def patch(x0, x1, y0, y1, bump=None, n=5):
    poles = [[V(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1),
                height(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1)))
              for j in range(n)] for i in range(n)]
    if bump:
        bump(poles)
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], [0, 0.5, 1], [0, 0.5, 1], False, False, 3, 3)
    return s


def reference_chain():
    """One smooth surface (x 0..120, y -40..0) cut at x = 60 into two faces in one object."""
    s = patch(0, 120, -40, 0)
    return Part.Compound([s.toShape(0.0, 0.5, 0.0, 1.0).Faces[0], s.toShape(0.5, 1.0, 0.0, 1.0).Faces[0]]), s


def kinked_target():
    """x 0..120, y 0..40: G0 with the reference along y = 0 (same boundary poles), bent by the row next to it."""
    def kink(p):
        for i in range(1, 4):
            p[i][1] += V(0, 0, 2.0 + 0.5 * i)

    return patch(0, 120, 0, 40, bump=kink)


class Chained:
    """The reference faces seen as one: for the independent measures."""

    def __init__(self, faces):
        self.faces, self.Surface = faces, faces[0].Surface

    def distToShape(self, shape):
        return min((f.distToShape(shape) for f in self.faces), key=lambda r: r[0])


def seam_edge(face):
    return min(face.Edges, key=lambda e: abs(e.valueAt(e.FirstParameter).y) + abs(e.valueAt(e.LastParameter).y))


def curvature_along(surface, p, d):
    u, v = surface.parameter(p)
    kmax, kmin = surface.curvature(u, v, "Max"), surface.curvature(u, v, "Min")
    dmax, _ = surface.curvatureDirections(u, v)
    dmax.normalize()
    c = d.dot(dmax)
    return kmax * c * c + kmin * (1 - c * c), surface.normal(u, v)


def measure(face, refs, n=41):
    """(max gap, max normal angle deg, list of (curvature ratio, reference curvature)) along the seam."""
    edge = seam_edge(face)
    chain = Chained(refs)
    gap = ang = 0.0
    ratios = []
    for k in range(n):
        t = edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / (n - 1)
        p = edge.valueAt(t)
        gap = max(gap, chain.distToShape(Part.Vertex(p))[0])
        u, v = face.Surface.parameter(p)
        nt = face.Surface.normal(u, v)
        q = chain.Surface.value(*chain.Surface.parameter(p))
        nr = chain.Surface.normal(*chain.Surface.parameter(q))
        ang = max(ang, math.degrees(math.acos(min(1.0, abs(nt.dot(nr))))))
        if 0 < k < n - 1:
            d = nt.cross(edge.tangentAt(t))
            d.normalize()
            kt, nt2 = curvature_along(face.Surface, p, d)
            kr, nr2 = curvature_along(chain.Surface, q, d)
            if nt2.dot(nr2) < 0:
                kr = -kr
            ratios.append((kt / kr, kr))
    return gap, ang, ratios


# ------------------------------------------------------------------ checks


def chain_checks():
    ref, _ = reference_chain()
    for cont in ("G1", "G2"):
        doc, graph, run = session("Chain" + cont)
        try:
            feature(doc, "Ref", ref)
            feature(doc, "Tgt", kinked_target().toShape())
            doc.recompute()
            r = run(MATCH, target="Tgt.Face1", reference=["Ref.Face1", "Ref.Face2"], continuity=cont)
            o, rep = made(doc, r), report_of(r)
            if o is None:
                check("chain %s: %s" % (cont, r.message), False)
                continue
            gap, ang, ratios = measure(o.Shape.Faces[0], ref.Faces)
            worst = max(abs(x - 1.0) for x, _ in ratios)
            check("chain %s over 2 reference faces: SM-30 %s, side %s, runs %s; independent gap %.2g mm, "
                  "angle %.3g deg%s" % (cont, rep["after"]["achieved"], rep["side"], len(rep.get("chain", [])), gap, ang,
                                         ", curvature ratio within %.3g of 1" % worst if cont == "G2" else ""),
                  rep["after"]["achieved"] in (cont, "G2") and rep["side"] == "v0" and len(rep.get("chain", [])) == 2
                  and gap <= G0_MM and ang <= G1_DEG and (cont == "G1" or worst < 0.1))
            check("chain %s: the report names each face and its share of the seam" % cont,
                  [c["reference"] for c in rep.get("chain", [])] == ["Ref.Face1", "Ref.Face2"]
                  and all(c["after"]["achieved"] in (cont, "G2") for c in rep.get("chain", [])))
            before = kinked_target().toShape().Faces[0]
            far = max((o.Shape.Faces[0].Surface.value(u, 1.0) - before.Surface.value(u, 1.0)).Length
                      for u in (0.0, 0.25, 0.5, 0.75, 1.0))
            check("chain %s: the far side did not move (%.2g mm)" % (cont, far), far < 1e-9)
        finally:
            FoamApp.closeDocument(doc.Name)


def chain_refusals():
    ref, _ = reference_chain()
    doc, graph, run = session("ChainRefuse")
    try:
        feature(doc, "Ref", ref)
        feature(doc, "Far", Part.makePlane(30, 30, V(400, 0, 0)))
        feature(doc, "Tgt", kinked_target().toShape())
        doc.recompute()
        objects = len(doc.Objects)
        cases = [
            (dict(reference=["Ref.Face1", "Ref.Face2", "Far.Face1"]), "Far.Face1 does not run along the seam"),
            (dict(reference=["Ref.Face1", "Ref.Face1"]), "twice"),
            (dict(reference=["Ref.Face1", "Ref.Face2"], continuity="G1", curvature_scale=0.5), "continuity G2"),
            (dict(reference=["Ref.Face1", "Ref.Face2"], curvature_scale=3), "curvature_scale must be from 0 to 2"),
        ]
        for extra, needle in cases:
            r = run(MATCH, target="Tgt.Face1", **{"continuity": "G2", **extra})
            check("refused (%s): %s" % (needle, r.message), (not r.succeeded) and needle in (r.message or ""))
        check("refusals left the document unchanged", len(doc.Objects) == objects)
    finally:
        FoamApp.closeDocument(doc.Name)


def scale_checks():
    ref, _ = reference_chain()
    for scale in (0.5, 1.0, 0.0):
        doc, graph, run = session("Scale%s" % scale)
        try:
            feature(doc, "Ref", ref)
            feature(doc, "Tgt", kinked_target().toShape())
            doc.recompute()
            r = run(MATCH, target="Tgt.Face1", reference=["Ref.Face1", "Ref.Face2"], continuity="G2",
                    curvature_scale=scale)
            o, rep = made(doc, r), report_of(r)
            if o is None:
                check("scale %g: %s" % (scale, r.message), False)
                continue
            gap, ang, ratios = measure(o.Shape.Faces[0], ref.Faces)
            worst = max(abs(x - scale) for x, _ in ratios)
            rr = rep.get("curvature_ratio") or {}
            check("curvature_scale %g: SM-30 %s, independent gap %.2g mm, angle %.3g deg, curvature ratio "
                  "%.3f..%.3f (worst deviation %.3g from the scale); reported min %s max %s"
                  % (scale, rep["after"]["achieved"], gap, ang, min(x for x, _ in ratios),
                     max(x for x, _ in ratios), worst, rr.get("min"), rr.get("max")),
                  gap <= G0_MM and ang <= G1_DEG and worst <= SCALE_TOL
                  and rep["after"]["g0"] == "pass" and rep["after"]["g1"] == "pass"
                  and rep.get("curvature_scale") == scale and rr and abs(rr["max"] - scale) <= SCALE_TOL + 1e-9
                  and (scale != 1.0 or rep["after"]["achieved"] == "G2"))
        finally:
            FoamApp.closeDocument(doc.Name)


def parametric_checks():
    ref, _ = reference_chain()
    doc, graph, run = session("MatchExtParam")
    try:
        feature(doc, "Ref", ref)
        feature(doc, "Tgt", kinked_target().toShape())
        doc.recompute()
        r = run(MATCH, target="Tgt.Face1", reference=["Ref.Face1", "Ref.Face2"], continuity="G2",
                curvature_scale=0.5)
        o = made(doc, r)
        check("feature created: %s" % r.message, o is not None)
        if o is None:
            return
        area, name = o.Shape.Area, o.Name
        check("feature keeps CurvatureScale 0.5 and 1 extra chain reference",
              abs(o.CurvatureScale - 0.5) < 1e-12 and len(o.ChainMore) == 1)
        path = os.path.join(tempfile.mkdtemp(), "m.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = None
        again = FoamApp.openDocument(path)
        try:
            m = again.getObject(name)
            m.touch()
            again.recompute()
            check("save, reopen, recompute: same area (%.6g vs %.6g), state %s"
                  % (m.Shape.Area, area, m.State), abs(m.Shape.Area - area) < 1e-6 * area and "Invalid" not in m.State
                  and abs(m.CurvatureScale - 0.5) < 1e-12)
        finally:
            FoamApp.closeDocument(again.Name)
    finally:
        if doc is not None:
            FoamApp.closeDocument(doc.Name)

    doc, graph, run = session("MatchExtUndo")
    try:
        feature(doc, "Ref", ref)
        feature(doc, "Tgt", kinked_target().toShape())
        doc.recompute()
        count = len(doc.Objects)
        r = run(MATCH, target="Tgt.Face1", reference=["Ref.Face1", "Ref.Face2"], continuity="G2")
        check("matched once", r.succeeded and len(doc.Objects) == count + 1)
        doc.undo()
        check("one undo removes the match", len(doc.Objects) == count)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    for step in (chain_checks, chain_refusals, scale_checks, parametric_checks):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - reported as a failure
            import traceback

            traceback.print_exc()
            check("%s raised %s" % (step.__name__, exc), False)
    print("MATCH-EXT: %d pass, %d fail" % (passed, failed), flush=True)


main()
