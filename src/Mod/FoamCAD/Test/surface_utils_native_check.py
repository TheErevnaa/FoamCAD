"""Headless native check: CAD.SURFACE.EXTEND / TRIM / OFFSET / THICKEN (SM-25).

Fixtures follow the SM-25a spike (Plan/artifacts/surface-modeling-20261001/sm25a):

- EXTEND across every side of a plate, a cylinder face, a bicubic patch, a
  two-span B-spline and a holed plate: the original face is unchanged
  (deviation sampled), the extension is the asked length, holes are kept;
- TRIM by a plane, a solid and a projected curve: keep, discard, split;
- OFFSET and THICKEN on single faces (analytic volumes), on an L shell, a
  curved shell (both sides) and a tangent (G1) shell, symmetric included;
  every far skin is checked at the thickness by independent sampling;
- refusals (non-iso edge, periodic overlap, past a radius of curvature,
  non-manifold, disconnected, tool that does not cut, bad pick) leave the
  revision and the document unchanged;
- features are parametric (source edit recomputes), survive save/reopen, and
  one undo removes a result.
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
EXTEND, TRIM, OFFSET, THICKEN = ("CAD.SURFACE.EXTEND", "CAD.SURFACE.TRIM", "CAD.SURFACE.OFFSET",
                                 "CAD.SURFACE.THICKEN")


def mm(v):
    return Quantity(float(v), "mm")


def pt(x, y, z):
    return [mm(x), mm(y), mm(z)]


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


def report_of(result, kind):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


# ------------------------------------------------------------------ fixtures


def bspline_patch():
    poles = [[V(15 * i, 40 * j / 3, 4 * math.sin(i + 0.7 * j) + 0.6 * i * j) for j in range(4)] for i in range(4)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 4], [4, 4], [0, 1], [0, 1], False, False, 3, 3)
    return s.toShape()


def two_span_patch():
    poles = [[V(10 * i, 10 * j, 3 * math.sin(0.9 * i) * math.cos(0.6 * j)) for j in range(5)] for i in range(6)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 1, 4], [4, 1, 4], [0, 0.3, 0.7, 1], [0, 0.5, 1], False, False, 3, 3)
    return s.toShape()


def rational_patch():
    poles = [[V(12 * i, 12 * j, 2 * math.cos(0.8 * i + 0.5 * j)) for j in range(3)] for i in range(3)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [3, 3], [3, 3], [0, 1], [0, 1], False, False, 2, 2,
                               [[1, 1.4, 1], [0.8, 1.2, 1], [1, 1, 1.3]])
    return s.toShape()


def cylinder_face():
    solid = Part.makeCylinder(20, 40, V(0, 0, 0), V(0, 0, 1), 90)
    return [f for f in solid.Faces if f.Surface.__class__.__name__ == "Cylinder"][0]


def holed_plate():
    return Part.makePlane(40, 30).cut(Part.makeCylinder(5, 10, V(20, 15, -5))).Faces[0]


def holed_bspline():
    face = bspline_patch().Faces[0]
    return face.cut(Part.makeCylinder(4, 60, V(22, 20, -30))).Faces[0]


def sewn(faces):
    c = Part.Compound(faces)
    c.sewShape()
    sh = c.Shells[0]
    sh.fix(1e-7, 1e-7, 1e-7)
    return sh


def l_shell():
    a = Part.makePlane(40, 30)
    b = Part.makePlane(40, 20, V(0, 30, 0), V(0, -1, 0))
    return sewn([a.Faces[0], b.Faces[0]])


def curved_shell():
    a = bspline_patch()
    e = [x for x in a.Edges if abs(x.valueAt(x.FirstParameter).y - 40) < 1e-6
         and abs(x.valueAt(x.LastParameter).y - 40) < 1e-6][0]
    side = Part.makeRuledSurface(e, e.copy().translated(V(0, 0, 25)))
    return sewn([a.Faces[0], side.Faces[0]])


def tangent_shell():
    """A plate running tangentially into a quarter cylinder (G1 seam)."""
    plate = Part.makePlane(30, 40, V(-30, 0, 0))
    s = math.sqrt(0.5)
    arc = Part.Arc(V(0, 0, 0), V(20 * s, 0, 20 - 20 * s), V(20, 0, 20)).toShape()
    quarter = arc.extrude(V(0, 40, 0))
    return sewn([plate.Faces[0], quarter.Faces[0]])


def far_error(result, source, t):
    """Independent: max |dist(source) - t| over sampled points of far faces."""
    worst, far = 0.0, 0
    for f in result.Faces:
        u0, u1, v0, v1 = f.ParameterRange
        pts = [f.valueAt(u0 + (u1 - u0) * (i + .5) / 5, v0 + (v1 - v0) * (j + .5) / 5)
               for i in range(5) for j in range(5)]
        pts = [p for p in pts if f.isInside(p, 1e-6, True)]
        d = [source.distToShape(Part.Vertex(p))[0] for p in pts]
        if d and min(d) > t / 2:
            far += 1
            worst = max(worst, max(abs(x - t) for x in d))
    return far, worst


def original_deviation(result, face):
    u0, u1, v0, v1 = face.ParameterRange
    pts = [face.valueAt(u0 + (u1 - u0) * i / 6, v0 + (v1 - v0) * j / 6) for i in range(7) for j in range(7)]
    pts = [p for p in pts if face.isInside(p, 1e-6, True)]
    return max(result.distToShape(Part.Vertex(p))[0] for p in pts)


# ------------------------------------------------------------------ EXTEND


def extend_checks():
    doc, graph, run = session("SurfExtend")
    try:
        for name, build in (("Plate", lambda: Part.makePlane(40, 30).Faces[0]), ("Cyl", cylinder_face),
                            ("Patch", lambda: bspline_patch().Faces[0]), ("TwoSpan", lambda: two_span_patch().Faces[0]),
                            ("Rational", lambda: rational_patch().Faces[0]), ("Holed", holed_plate),
                            ("HoledPatch", holed_bspline)):
            src = feature(doc, name, build())
            doc.recompute()
            face = src.Shape.Faces[0]
            for i, e in enumerate(src.Shape.Edges, 1):
                if e.Length < 1e-9 or not any(e.isSame(x) for x in face.OuterWire.Edges):
                    continue
                r = run(EXTEND, name="%sX%d" % (name, i), edge="%s.Edge%d" % (name, i), length=mm(7))
                o, rep = made(doc, r), report_of(r, "extend_report")
                if o is None:
                    check("extend %s.Edge%d: %s" % (name, i, r.message), False)
                    continue
                dev = original_deviation(o.Shape, face)
                ok = (o.Shape.isValid() and dev < 1e-6 and o.Shape.Area > face.Area
                      and abs(rep.get("width_mid_mm", 0) - 7) < 1e-3
                      and rep.get("continuation_deviation_mm", 1) < 1e-6
                      and len(o.Shape.Faces[0].Wires) == len(face.Wires))
                check("extend %s.Edge%d by 7 mm: %s %s, original dev %.2g mm, continuation dev %.2g, "
                      "width mid %.4f (%.4f-%.4f), holes %d"
                      % (name, i, rep.get("method"), rep.get("surface"), dev,
                         rep.get("continuation_deviation_mm", -1), rep.get("width_mid_mm", -1),
                         rep.get("width_min_mm", -1), rep.get("width_max_mm", -1), rep.get("holes_kept", -1)), ok)
        plate = doc.getObject("PlateX1")
        area = plate.Shape.Area
        plate.Length = 12
        doc.recompute()
        check("Length 7 -> 12 recomputes (area %.1f -> %.1f)" % (area, plate.Shape.Area),
              "Invalid" not in plate.State and abs(plate.Shape.Area - area - 5 * 30) < 1e-6
              or abs(plate.Shape.Area - area - 5 * 40) < 1e-6)
        path = os.path.join(tempfile.mkdtemp(), "extend.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o = doc.getObject("PatchX1")
        area = o.Shape.Area
        o.touch()
        doc.recompute()
        check("reopened: extend recomputes to the same area (%.6f)" % o.Shape.Area,
              abs(o.Shape.Area - area) < 1e-6 and o.Edge[0].Name == "Patch")
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ TRIM


def trim_checks():
    doc, graph, run = session("SurfTrim")
    try:
        feature(doc, "Holed", holed_plate())
        feature(doc, "Cut", Part.Plane(V(23, 15, 0), V(1, 0.2, 0)).toShape(-200, 200, -200, 200))
        feature(doc, "Rod", Part.makeCylinder(4, 200, V(8, 8, -100)))
        feature(doc, "Ring", Part.makeCircle(4, V(32, 8, 50)))
        feature(doc, "Patch", bspline_patch())
        doc.recompute()
        area = doc.getObject("Holed").Shape.Area
        r = run(TRIM, name="Split", target="Holed", tool="Cut")
        o, rep = made(doc, r), report_of(r, "trim_report")
        check("split by a plane: %s pieces, area ratio %s (%s)" % (rep.get("pieces"), rep.get("area_ratio"), r.message or "ok"),
              o is not None and rep.get("pieces") == 2 and abs(o.Shape.Area - area) < 1e-6)
        r = run(TRIM, name="Keep", target="Holed", tool="Cut", keep=[pt(2, 2, 0)])
        o = made(doc, r)
        check("keep the side of a picked point: 1 face, area < original (%s)" % (r.message or "ok"),
              o is not None and len(o.Shape.Faces) == 1 and o.Shape.Area < area
              and o.Shape.distToShape(Part.Vertex(V(2, 2, 0)))[0] < 1e-9)
        r = run(TRIM, name="Hole2", target="Holed", tool="Rod", discard=[pt(8, 8, 0)])
        o = made(doc, r)
        check("discard inside a solid tool: area loses pi r^2 (%s)" % (r.message or "ok"),
              o is not None and abs(area - o.Shape.Area - math.pi * 16) < 1e-3)
        on = doc.getObject("Patch").Shape.distToShape(Part.Vertex(V(32, 8, 0)))[1][0][0]
        r = run(TRIM, name="Proj", target="Patch", tool="Ring", direction=[0, 0, -1], keep=[pt(on.x, on.y, on.z)])
        o, rep = made(doc, r), report_of(r, "trim_report")
        check("projected curve on a B-spline, keep inside: %s dev %.2g (%s)"
              % (rep.get("cutter"), rep.get("surface_deviation_mm", -1), r.message or "ok"),
              o is not None and len(o.Shape.Faces) == 1 and rep.get("surface_deviation_mm", 1) < 1e-6
              and o.Shape.Faces[0].Surface.__class__.__name__ == "BSplineSurface")
        rod = doc.getObject("Rod")
        rod.Placement.Base = V(2, 2, 0)
        doc.recompute()
        o = doc.getObject("Hole2")
        check("moving the rod 2,2 mm recomputes the trim: the hole follows (centre %.3f mm clear)"
              % o.Shape.distToShape(Part.Vertex(V(10, 10, 0)))[0],
              "Invalid" not in o.State and abs(o.Shape.distToShape(Part.Vertex(V(10, 10, 0)))[0] - 4) < 1e-6
              and abs(area - o.Shape.Area - math.pi * 16) < 1e-3)
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ OFFSET / THICKEN


def thick_checks():
    doc, graph, run = session("SurfThick")
    try:
        for name, build in (("Plate", lambda: Part.makePlane(40, 30)), ("Cyl", cylinder_face),
                            ("Patch", bspline_patch), ("Holed", holed_plate), ("L", l_shell),
                            ("Curved", curved_shell), ("Tangent", tangent_shell)):
            feature(doc, name, build())
        doc.recompute()
        expected = {("Plate", "normal"): 3600.0, ("Cyl", "normal"): math.pi * (23 ** 2 - 20 ** 2) / 4 * 40,
                    ("Cyl", "reverse"): math.pi * (20 ** 2 - 17 ** 2) / 4 * 40,
                    ("L", "normal"): 6000 + math.pi * 9 / 4 * 20, ("L", "reverse"): 5820.0,
                    ("Tangent", "normal"): 3600 + math.pi * (20 ** 2 - 17 ** 2) / 4 * 40,
                    ("Tangent", "reverse"): 3600 + math.pi * (23 ** 2 - 20 ** 2) / 4 * 40}
        for name in ("Plate", "Cyl", "Patch", "Holed", "L", "Curved", "Tangent"):
            source = doc.getObject(name).Shape
            for side in ("normal", "reverse", "symmetric"):
                r = run(THICKEN, name="%sT%s" % (name, side[0]), source=name, thickness=mm(3), side=side)
                o, rep = made(doc, r), report_of(r, "thicken_report")
                if o is None:
                    check("thicken %s %s: %s" % (name, side, r.message), False)
                    continue
                t = 1.5 if side == "symmetric" else 3.0
                far, err = far_error(o.Shape, source, t)
                vol = expected.get((name, side))
                ok = (o.Shape.isValid() and len(o.Shape.Solids) == 1 and err <= 0.01 and far >= 1
                      and (vol is None or abs(o.Shape.Volume - vol) < 1e-3 * vol))
                check("thicken %s %s 3 mm: 1 solid, V %.2f%s, wedges %s, fuzzy %s, far faces %d err %.2g"
                      % (name, side, o.Shape.Volume, "" if vol is None else " (exact %.2f)" % vol,
                         rep.get("wedges"), rep.get("fuzzy"), far, err), ok)
            for d in (3, -3):
                r = run(OFFSET, name="%sO%d" % (name, d + 3), source=name, distance=mm(d))
                o, rep = made(doc, r), report_of(r, "offset_report")
                if o is None:
                    check("offset %s %+d: %s" % (name, d, r.message), False)
                    continue
                _, err = far_error(o.Shape, source, 3.0)
                check("offset %s %+d mm: %s, %d faces, independent err %.2g"
                      % (name, d, rep.get("method"), len(o.Shape.Faces), err),
                      o.Shape.isValid() and err <= 0.01)
        t = doc.getObject("LTn")
        vol = t.Shape.Volume
        t.Offset1 = 5
        doc.recompute()
        far, err = far_error(t.Shape, doc.getObject("L").Shape, 5.0)
        check("Offset1 3 -> 5 recomputes the L (V %.1f -> %.1f, far err %.2g)" % (vol, t.Shape.Volume, err),
              "Invalid" not in t.State and t.Shape.Volume > vol and err <= 0.01)
        path = os.path.join(tempfile.mkdtemp(), "thicken.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o, off = doc.getObject("CurvedTr"), doc.getObject("CurvedO0")
        vol = o.Shape.Volume
        o.touch()
        off.touch()
        doc.recompute()
        check("reopened: thicken recomputes to the same volume (%.6f), offset method %s"
              % (o.Shape.Volume, off.Method),
              abs(o.Shape.Volume - vol) < 1e-6 and o.Reverse and "Invalid" not in off.State)
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ refusals and undo


def refusal_checks():
    doc, graph, run = session("SurfRefuse")
    try:
        feature(doc, "Cyl", cylinder_face())
        feature(doc, "Full", Part.makeCylinder(10, 20).Faces[0])
        feature(doc, "Trimmed", Part.makePlane(40, 30).cut(Part.makeCylinder(8, 10, V(0, 0, -5))))
        feature(doc, "Holed", holed_plate())
        tee = [Part.makePlane(20, 20).Faces[0], Part.makePlane(20, 20, V(0, 0, 0), V(0, -1, 0)).Faces[0],
               Part.makePlane(20, 20, V(0, -20, 0)).Faces[0]]
        feature(doc, "Tee", Part.Compound(tee[0].generalFuse(tee[1:])[0].Faces))
        feature(doc, "Apart", Part.Compound([Part.makePlane(10, 10).Faces[0],
                                             Part.makePlane(10, 10, V(50, 0, 0)).Faces[0]]))
        feature(doc, "Far", Part.makeCylinder(2, 10, V(200, 0, 0)))
        feature(doc, "Cut", Part.Plane(V(23, 15, 0), V(1, 0.2, 0)).toShape(-200, 200, -200, 200))
        doc.recompute()
        trimmed = doc.getObject("Trimmed").Shape
        arc = [i for i, e in enumerate(trimmed.Edges, 1) if e.Curve.__class__.__name__ == "Circle"][0]
        line = [i for i, e in enumerate(trimmed.Edges, 1) if e.Curve.__class__.__name__ == "Line"
                and abs(e.BoundBox.YMax - 30) < 1e-6][0]
        hole = [i for i, e in enumerate(doc.getObject("Holed").Shape.Edges, 1)
                if e.Curve.__class__.__name__ == "Circle"][0]
        seam = [i for i, e in enumerate(doc.getObject("Full").Shape.Edges, 1)
                if e.Curve.__class__.__name__ == "Line"][0]
        cyl_line = [i for i, e in enumerate(doc.getObject("Cyl").Shape.Edges, 1)
                if e.Curve.__class__.__name__ == "Line"][0]
        cases = [
            ("non-iso (arc) edge", EXTEND, dict(edge="Trimmed.Edge%d" % arc, length=mm(5)), "iso line"),
            ("trimmed outer boundary", EXTEND, dict(edge="Trimmed.Edge%d" % line, length=mm(5)), "trimmed"),
            ("hole edge", EXTEND, dict(edge="Holed.Edge%d" % hole, length=mm(5)), "hole"),
            ("periodic overlap", EXTEND, dict(edge="Cyl.Edge%d" % cyl_line, length=mm(200)), "overlaps"),
            ("closed periodic face", EXTEND, dict(edge="Full.Edge%d" % seam, length=mm(5)), "seam"),
            ("length bare number", EXTEND, dict(edge="Cyl.Edge1", length=5), "Quantity"),
            ("offset past radius", OFFSET, dict(source="Cyl", distance=mm(-25)), "radius of curvature"),
            ("thicken past radius", THICKEN, dict(source="Cyl", thickness=mm(25), side="reverse"),
             "radius of curvature"),
            ("disconnected faces", THICKEN, dict(source="Apart", thickness=mm(2)), "separate pieces"),
            ("bad side", THICKEN, dict(source="Cyl", thickness=mm(2), side="both"), "side"),
            ("zero offset", OFFSET, dict(source="Cyl", distance=mm(0)), "zero"),
            ("tool does not cut", TRIM, dict(target="Holed", tool="Far"), "does not cut"),
            ("pick off the target", TRIM, dict(target="Holed", tool="Cut", keep=[pt(5, 5, 9)]), "from the target"),
            ("discard everything", TRIM, dict(target="Holed", tool="Cut", discard=[pt(2, 2, 0), pt(38, 28, 0)]),
             "every piece"),
            ("tool is the target", TRIM, dict(target="Holed", tool="Holed"), "different object"),
            ("not a face ref", OFFSET, dict(source="Cyl.Edge1", distance=mm(2)), "not a face"),
        ]
        for label, op, params, needle in cases:
            before, n = graph.head, len(doc.Objects)
            r = run(op, **params)
            check("refuses %s: %s" % (label, (r.message or "")[:160]),
                  not r.succeeded and needle in (r.message or "") and graph.head == before and len(doc.Objects) == n)
        before, n = graph.head, len(doc.Objects)
        r = run(THICKEN, source="Tee", thickness=mm(2))
        check("refuses a non-manifold edge: %s" % (r.message or "")[:160],
              not r.succeeded and "non-manifold" in (r.message or "") and graph.head == before
              and len(doc.Objects) == n)
    finally:
        FoamApp.closeDocument(doc.Name)


def undo_check():
    doc, graph, run = session("SurfUndo")
    try:
        feature(doc, "Plate", Part.makePlane(40, 30))
        doc.recompute()
        for op, params in ((THICKEN, dict(source="Plate", thickness=mm(2))),
                           (EXTEND, dict(edge="Plate.Edge1", length=mm(5)))):
            n = len(doc.Objects)
            r = run(op, name="Undone", **params)
            doc.undo()
            check("one undo removes %s (%s)" % (op, r.message or "ok"),
                  r.succeeded and len(doc.Objects) == n and doc.getObject("Undone") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    extend_checks()
    trim_checks()
    thick_checks()
    refusal_checks()
    undo_check()
    print("SURFACE_UTILS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
