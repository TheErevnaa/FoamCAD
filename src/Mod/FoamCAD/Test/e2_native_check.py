# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: parity-completion wave E2 (sketch, 3D sketch, style spline, drafting).

BUG-800 text edit, BUG-801 CAD.SKETCH.RECTANGLE, BUG-802 R2000 exact curves, BUG-803 parametric pattern,
BUG-950 3D sketch constraints, BUG-951 linked match, BUG-952 exact comb at knots, BUG-990/991 DRAFT trim /
extend, stretch, split, bezier, label, shapestring, path and point arrays, BUG-992 hatch patterns and the
bridge's carried constraints. Expected numbers are closed-form and written out here. Run under FoamCADCmd.
``E2_ROOT`` puts another copy of the module first on the path (the before-the-change baseline).
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(os.environ.get("E2_ROOT") or Path(__file__).resolve().parents[1])
if os.environ.get("E2_ROOT"):  # FoamCAD has already imported the build copy: drop it so E2_ROOT's is used
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
if str(HERE) in sys.path:
    sys.path.remove(str(HERE))
sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(v, "mm")  # noqa: E731
pt = lambda *c: [MM(v) for v in c]  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="foamcad_e2_"))
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def session():
    doc = FoamApp.newDocument("E2%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    return doc, run


def art(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


def sketch(run, doc, name="S"):
    r = run("CAD.SKETCH.CREATE", name=name, plane="XY")
    assert r.succeeded, r.message
    return doc.getObject(name)


def dof(run, sk):
    return art(run("CAD.SKETCH.STATUS", sketch=sk.Name), "sketch_status").get("dof")


def corners(sk, ids):
    return sorted((round(sk.Geometry[i].StartPoint.x, 6) + 0.0, round(sk.Geometry[i].StartPoint.y, 6) + 0.0)
                  for i in ids)


def guarded(label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - one section's crash is one failure, the rest still run
        import traceback

        traceback.print_exc()
        check("%s section ran" % label, False, repr(exc)[:200])


# ------------------------------------------------------------ BUG-801 rectangle


def rectangle_checks():
    doc, run = session()
    sk = sketch(run, doc)
    cases = (("corner", [pt(0, 0), pt(10, 5)], [(0, 0), (0, 5), (10, 0), (10, 5)], 4),
             ("centre", [pt(0, 0), pt(10, 5)], [(-10, -5), (-10, 5), (10, -5), (10, 5)], 4),
             ("three_point", [pt(0, 0), pt(8, 6), pt(5, 10)], [(-3, 4), (0, 0), (5, 10), (8, 6)], 5),
             ("centre_three_point", [pt(0, 0), pt(6, 8), pt(-8, 6)], [(-8, 6), (-6, -8), (6, 8), (8, -6)], 5))
    for mode, points, want, free in cases:
        before = dof(run, sk)
        undo = doc.UndoCount
        r = run("CAD.SKETCH.RECTANGLE", sketch=sk.Name, mode=mode, points=points)
        p = art(r, "sketch_rectangle")
        got = corners(sk, p.get("lines", [])) if r.succeeded else []
        check("rectangle %s: corners %s" % (mode, want), r.succeeded and got == [tuple(map(float, c)) for c in want],
              r.message[:160] + " " + str(got))
        after = dof(run, sk)
        check("rectangle %s: stays a rectangle with %d degrees of freedom (%s -> %s), one undo step"
              % (mode, free, before, after),
              r.succeeded and before is not None and after is not None and after - before == free
              and doc.UndoCount - undo == 1)
    check("rectangle: a centre mode holds its construction centre point",
          any(g.TypeId == "Part::GeomPoint" and sk.getConstruction(i) for i, g in enumerate(sk.Geometry)))
    r = run("CAD.SKETCH.RECTANGLE", sketch=sk.Name, mode="three_point", points=[pt(0, 0), pt(8, 6), pt(16, 12)])
    check("rectangle: a third point on the first side is refused", not r.succeeded and "width" in r.message,
          r.message[:120])
    # the turned rectangle keeps its shape when one corner is dragged by a dimension
    sk2 = sketch(run, doc, "T")
    r = run("CAD.SKETCH.RECTANGLE", sketch=sk2.Name, mode="three_point", points=[pt(0, 0), pt(8, 6), pt(5, 10)])
    lines = art(r, "sketch_rectangle").get("lines", [0, 1, 2, 3])

    def outline():  # BUG-4139: every corner and side length, so a failure shows the state each solve left
        sides = [sk2.Geometry[i] for i in lines]
        return "corners %s sides %s" % ([(round(g.StartPoint.x, 9), round(g.StartPoint.y, 9)) for g in sides],
                                        ["%.3g" % (g.EndPoint - g.StartPoint).Length for g in sides])
    before = outline()
    sk2.addConstraint(Sketcher.Constraint("Distance", lines[0], 20.0))  # SketchObjectPy.addConstraint solves here
    solved = outline()
    doc.recompute()
    a, b, c = (sk2.Geometry[i] for i in lines[:3])
    d0, d1 = b.EndPoint - b.StartPoint, a.EndPoint - a.StartPoint
    side, cosine = d1.Length, abs(d0.dot(d1)) / (d0.Length * d1.Length)
    check("rectangle: dimensioning a side of the turned rectangle to 20 (%.6f) keeps the right angle (cos %.2g)"
          % (side, cosine), cosine < 1e-9 and abs(side - 20.0) < 1e-6,
          "before: %s; after addConstraint: %s; after recompute: %s, state %s"
          % (before, solved, outline(), list(sk2.State)))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ BUG-800 text edit


def text_checks():
    doc, run = session()
    sk = sketch(run, doc)
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, text="HI", height=MM(10), position=pt(5, 5))
    first = sk.GeometryCount
    check("text: HI added, recorded as text 1", r.succeeded and art(r, "sketch_text").get("group") == 1, r.message[:120])
    keep = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="line", start=pt(0, -5), end=pt(40, -5))
    before = (sk.GeometryCount, doc.UndoCount)
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, edit=1, text="HII")
    p = art(r, "sketch_text")
    xs = [v for g in sk.Geometry if g.TypeId != "Part::GeomPoint" for v in (g.StartPoint.x, g.EndPoint.x)]
    ys = [v for g in sk.Geometry for v in (g.StartPoint.y, g.EndPoint.y) if v > -1]
    check("text: edit 1 -> 'HII' rewrites it in place (more outlines, same position and height)",
          r.succeeded and p.get("edited") and sk.GeometryCount > before[0] and abs(min(ys) - 5) < 1.0
          and 8.5 <= max(ys) - min(ys) <= 11.5, r.message[:120] + " " + str(p)[:120])
    check("text: the unrelated line is kept", keep.succeeded and any(
        abs(g.StartPoint.y + 5) < 1e-9 and abs(g.EndPoint.x - 40) < 1e-9 for g in sk.Geometry
        if g.TypeId == "Part::GeomLineSegment"))
    check("text: the edit is one undo step", doc.UndoCount - before[1] == 1)
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, edit=1, height=MM(20))
    ys = [v for g in sk.Geometry for v in (g.StartPoint.y, g.EndPoint.y) if v > -1]
    check("text: edit 1 height 20 keeps the string, grows the letters (%.2f)" % (max(ys) - min(ys)),
          r.succeeded and 17 <= max(ys) - min(ys) <= 23 and xs)
    groups = __import__("foamcad.cad.sketch_transform", fromlist=["text_groups"]).text_groups(sk)
    check("text: the sketch records the string and settings", len(groups) == 1 and groups[0]["text"] == "HII"
          and abs(groups[0]["height"] - 20) < 1e-9, str(groups)[:160])
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, edit=2, text="X")
    check("text: editing a text that does not exist is refused", not r.succeeded and "1..1" in r.message, r.message[:120])
    del first
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ BUG-803 parametric pattern


def pattern_checks():
    doc, run = session()
    sk = sketch(run, doc)
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", center=pt(0, 0), radius=MM(1))
    seed = sk.GeometryCount - 1
    sk.addConstraint(Sketcher.Constraint("DistanceX", seed, 3, 0.0))
    sk.addConstraint(Sketcher.Constraint("DistanceY", seed, 3, 0.0))
    sk.addConstraint(Sketcher.Constraint("Radius", seed, 1.0))
    doc.recompute()
    r = run("CAD.SKETCH.PATTERN.LINEAR", sketch=sk.Name, geometry=seed, count=3, rows=2, spacing=pt(5, 0),
            row_spacing=pt(0, 4), parametric=True)
    p = art(r, "sketch_pattern_linear")
    centres = sorted((round(g.Center.x, 6), round(g.Center.y, 6)) for g in sk.Geometry if g.TypeId == "Part::GeomCircle")
    check("pattern: parametric 3 x 2 lands on the grid 5 x 4", r.succeeded and centres == sorted(
        (5.0 * i, 4.0 * j) for i in range(3) for j in range(2)), r.message[:140] + " " + str(centres))
    check("pattern: construction spacing lines are made", len(p.get("spacing_lines", [])) >= 2, str(p.get("spacing_lines")))
    lines = p.get("spacing_lines", [])
    horizontal = [i for i in lines if abs(sk.Geometry[i].StartPoint.y - sk.Geometry[i].EndPoint.y) < 1e-9]
    if horizontal:
        # the native array dimensions its first spacing line (Distance 5): change it to 7
        index = [j for j, c in enumerate(sk.Constraints) if c.Type == "Distance" and c.First == horizontal[0]]
        check("pattern: the first spacing line carries the driving spacing dimension (%s)" % index, len(index) == 1)
        sk.setDatum(index[0], 7.0)
        doc.recompute()
    xs = sorted({round(g.Center.x, 6) for g in sk.Geometry if g.TypeId == "Part::GeomCircle"})
    check("pattern: dimensioning the first spacing line to 7 moves every copy (columns %s)" % xs, xs == [0.0, 7.0, 14.0])
    r = run("CAD.SKETCH.PATTERN.LINEAR", sketch=sk.Name, geometry=seed, count=2, rows=2, spacing=pt(5, 0),
            row_spacing=pt(0, -4), parametric=True)
    check("pattern: a parametric row step to the right of the columns is refused", not r.succeeded
          and "quarter turn left" in r.message, r.message[:120])
    r = run("CAD.SKETCH.PATTERN.LINEAR", sketch=sk.Name, geometry=seed, count=2, spacing=pt(5, 0), clone=True)
    check("pattern: clone without parametric is refused", not r.succeeded and "parametric" in r.message, r.message[:120])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ BUG-802 DXF R2000 exact curves


def dxf_checks():
    doc, run = session()
    sk = sketch(run, doc, "Curves")
    periodic = Part.BSplineCurve()
    periodic.interpolate([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0)], PeriodicFlag=True)
    sk.addGeometry(periodic, False)
    parabola = Part.Parabola()
    parabola.Focal = 2.0
    sk.addGeometry(Part.ArcOfParabola(parabola, -3.0, 3.0), False)
    ellipse = Part.Ellipse(V(30, 0, 0), 8.0, 3.0)
    arc = Part.ArcOfEllipse(ellipse, 0.0, 2.0)
    arc.reverse() if hasattr(arc, "reverse") else None
    sk.addGeometry(arc, False)
    doc.recompute()
    length = sum(e.Length for e in sk.Shape.Edges)
    path = WORK / "exact.dxf"
    r = run("SKETCH.EXPORT.DXF", sketch=sk.Name, file=str(path), version="R2000")
    text = path.read_text(errors="replace") if path.exists() else ""
    entities = [line.strip() for line in text.splitlines()]
    splines, polys = entities.count("SPLINE"), entities.count("LWPOLYLINE") + entities.count("POLYLINE")
    check("dxf R2000: the periodic spline and the parabola arc are SPLINE entities, no polyline (%d SPLINE, %d poly)"
          % (splines, polys), r.succeeded and splines >= 2 and polys == 0, r.message[:140])
    doc2, run2 = session()
    r2 = run2("SKETCH.IMPORT.DXF", file=str(path))
    doc2.recompute()
    print("dxf import:", r2.message[:200], [(o.Name, o.TypeId, getattr(o, "GeometryCount", None),
                                             [g.TypeId for g in getattr(o, "Geometry", [])])
                                            for o in doc2.Objects][:8], art(r2, "dxf_import"))
    back = sum(g.toShape().Length for o in doc2.Objects for g in getattr(o, "Geometry", []))
    check("dxf R2000: the re-import has the same total curve length (%.6f vs %.6f)" % (back, length),
          r2.succeeded and abs(back - length) < 1e-4 * length, r2.message[:140])
    FoamApp.closeDocument(doc.Name)
    FoamApp.closeDocument(doc2.Name)


# ------------------------------------------------------------ BUG-950 3D sketch constraints


def sketch3d_checks():
    doc, run = session()
    box = doc.addObject("Part::Box", "Box")
    box.Length = box.Width = box.Height = 20
    doc.recompute()
    r = run("CAD.SKETCH3D.CREATE", name="K", elements=[
        {"kind": "polyline", "points": [pt(0, 0, 30), pt(10, 1, 30), pt(10, 9, 33)]},
        {"kind": "line", "points": [{"vertex": "Box.Vertex2"}, pt(5, 5, 50)]}])
    check("3d sketch: made", r.succeeded, r.message[:120])
    k = doc.getObject("K")

    def ends(e):
        edge = k.Shape.Edges[e - 1]
        return edge.Vertexes[0].Point, edge.Vertexes[-1].Point

    r = run("CAD.SKETCH3D.EDIT", target="K", action="constrain", constraint={"kind": "length", "a": [1, 1], "value": MM(20)})
    a, b = ends(1)
    check("3d sketch: length 20 on segment 1 (%.9f)" % (b - a).Length, r.succeeded and abs((b - a).Length - 20) < 1e-6,
          r.message[:140])
    r = run("CAD.SKETCH3D.EDIT", target="K", action="constrain", constraint={"kind": "axis", "a": [1, 2], "axis": "z"})
    a, b = ends(2)
    check("3d sketch: segment 2 along z (dx %.2g, dy %.2g)" % (b.x - a.x, b.y - a.y),
          r.succeeded and abs(b.x - a.x) < 1e-6 and abs(b.y - a.y) < 1e-6, r.message[:140])
    a, b = ends(1)
    check("3d sketch: the length still holds after the axis constraint (%.9f)" % (b - a).Length, abs((b - a).Length - 20) < 1e-6)
    solver = art(r, "sketch3d").get("solver", {})
    check("3d sketch: the result reports the constraints and the degrees of freedom (%s)" % solver,
          len(solver.get("constraints") or ()) == 2 and isinstance(solver.get("dof"), int))
    r = run("CAD.SKETCH3D.EDIT", target="K", action="constrain",
            constraint={"kind": "coincident", "a": [1, 1], "b": [2, 1]})
    a, _ = ends(1)
    vertex = box.Shape.Vertexes[1].Point
    check("3d sketch: coincident pulls the free start onto the snapped box vertex (%.2g mm)" % (a - vertex).Length,
          r.succeeded and (a - vertex).Length < 1e-6, r.message[:140])
    box.Placement.Base = V(3, 4, 0)
    doc.recompute()
    a, b = ends(1)
    vertex = box.Shape.Vertexes[1].Point
    check("3d sketch: moving the box re-solves: the start follows (%.2g mm) and the length holds (%.9f)"
          % ((a - vertex).Length, (b - a).Length), (a - vertex).Length < 1e-6 and abs((b - a).Length - 20) < 1e-6)
    r = run("CAD.SKETCH3D.EDIT", target="K", action="constrain",
            constraint={"kind": "length", "a": [1, 1], "value": MM(5)})
    a, b = ends(1)
    check("3d sketch: a second, conflicting length on segment 1 is refused and the sketch is unchanged (%.6f)"
          % (b - a).Length, not r.succeeded and abs((b - a).Length - 20) < 1e-6, r.message[:140])
    r = run("CAD.SKETCH3D.EDIT", target="K", action="unconstrain", constraint=2)
    check("3d sketch: unconstrain 2 leaves 2 constraints", r.succeeded
          and len(art(r, "sketch3d").get("solver", {}).get("constraints") or ()) == 2, r.message[:140])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ BUG-951/952 style spline


def style_checks():
    doc, run = session()
    arc = doc.addObject("Part::Circle", "Arc")
    arc.Radius, arc.Angle1, arc.Angle2 = 30.0, 0.0, 90.0
    doc.recompute()
    run("CAD.CURVE.CREATE", kind="spline", name="M", degree=3, poles=[pt(*p) for p in (
        (-2, 33, 0), (-12, 36, 0), (-22, 40, 0), (-32, 45, 0), (-42, 44, 0), (-52, 43, 0))])
    m = doc.getObject("M")
    r = run("CAD.CURVE.STYLE", target="M", action="match", end="start", edge="Arc.Edge1", continuity="G1", linked=True)
    check("style: linked G1 match", r.succeeded and "start" in art(r, "style_spline").get("links", {}), r.message[:140])
    arc.Radius = 40.0
    doc.recompute()
    c = m.Shape.Edges[0].Curve
    start = c.value(c.FirstParameter)
    angle = math.degrees(c.tangent(c.FirstParameter)[0].getAngle(V(-1, 0, 0)))
    check("style: the arc grows to R40 and the linked start follows (gap %.2g, angle %.4f deg)"
          % ((start - V(0, 40, 0)).Length, angle), (start - V(0, 40, 0)).Length < 1e-6 and angle < 0.05)
    r = run("CAD.CURVE.STYLE", target="M", action="unlink", end="start")
    check("style: unlink drops the link", r.succeeded and not art(r, "style_spline").get("links"), r.message[:140])
    arc.Radius = 30.0
    doc.recompute()
    c = m.Shape.Edges[0].Curve
    check("style: after unlink the spline no longer follows the arc", (c.value(c.FirstParameter) - V(0, 40, 0)).Length < 1e-6)
    # exact curvature at the knots
    run("CAD.CURVE.CREATE", kind="spline", name="K", degree=3, poles=[pt(*p) for p in (
        (0, 0, 0), (10, 0, 0), (20, 10, 0), (30, 10, 0), (40, 0, 0), (50, 0, 0))])
    r = run("CAD.CURVE.STYLE", target="K", action="end_tangent", end="start", length=MM(5))
    comb = art(r, "style_spline").get("comb", {})
    knots = comb.get("knots", [])
    curve = doc.getObject("K").Shape.Edges[0].Curve
    inner = curve.getKnots()[1:-1]
    exact = [abs(curve.curvature(u)) for u in inner]
    check("style: the comb reports each interior knot (%d of %d) with its exact curvature" % (len(knots), len(inner)),
          len(knots) == len(inner) and len(inner) > 0 and all(
              abs(k["curvature_after"] - e) < 1e-6 * max(1.0, e) or abs(k["curvature_before"] - e) < 1e-6 * max(1.0, e)
              for k, e in zip(knots, exact)), str(knots)[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ BUG-990/991/992 drafting


def drafting_checks():
    doc, run = session()

    def made(r, kind="draft_modify"):
        return [doc.getObject(n) for n in art(r, kind).get("objects", [])]

    line = made(run("DRAFT.DRAW", kind="line", points=[pt(0, 0), pt(10, 0)]), "draft_draw")[0]
    wall = made(run("DRAFT.DRAW", kind="line", points=[pt(15, -5), pt(15, 5)]), "draft_draw")[0]
    r = run("DRAFT.MODIFY", action="trim_extend", objects=[line.Name], boundary=wall.Name, end="end")
    check("draft: trim_extend carries the line end to the boundary x = 15 (%s)" % line.Shape.BoundBox.XMax,
          r.succeeded and abs(line.Shape.BoundBox.XMax - 15) < 1e-6, r.message[:140])
    r = run("DRAFT.MODIFY", action="trim_extend", objects=[line.Name], distance=MM(-3))
    check("draft: trim_extend by -3 shortens it to 12 (%s)" % line.Shape.Length, r.succeeded
          and abs(line.Shape.Length - 12) < 1e-6, r.message[:140])
    box = made(run("DRAFT.DRAW", kind="wire", closed=True,
                   points=[pt(0, 20), pt(10, 20), pt(10, 30), pt(0, 30)]), "draft_draw")[0]
    r = run("DRAFT.MODIFY", action="stretch", objects=[box.Name], region=[pt(5, 19), pt(11, 31)], delta=pt(5, 0))
    check("draft: stretch moves the right side 5 (width %s, height %s)" % (box.Shape.BoundBox.XLength,
                                                                        box.Shape.BoundBox.YLength),
          r.succeeded and abs(box.Shape.BoundBox.XLength - 15) < 1e-6 and abs(box.Shape.BoundBox.YLength - 10) < 1e-6,
          r.message[:140])
    open_wire = made(run("DRAFT.DRAW", kind="wire", points=[pt(0, 50), pt(10, 50), pt(10, 60)]), "draft_draw")[0]
    r = run("DRAFT.MODIFY", action="split", objects=[open_wire.Name], at=pt(10, 55))
    parts = sorted(round(o.Shape.Length, 6) for o in made(r) if o is not None)
    check("draft: split an open wire at (10, 55) -> 15 + 5 (%s)" % parts, r.succeeded and parts[-2:] == [5.0, 15.0]
          if len(parts) >= 2 else False, r.message[:140])
    loop = made(run("DRAFT.DRAW", kind="wire", closed=True,
                    points=[pt(30, 0), pt(40, 0), pt(40, 10), pt(30, 10)]), "draft_draw")[0]
    r = run("DRAFT.MODIFY", action="split", objects=[loop.Name], at=pt(35, 0))
    parts = sorted(round(o.Shape.Length, 6) for o in made(r) if o is not None)
    check("draft: split a closed wire opens it at (35, 0): an open 35 and the 5 mm piece (%s, closed %s)"
          % (parts, loop.Closed), r.succeeded and parts == [5.0, 35.0] and loop.Closed is False
          and not loop.Shape.Wires[0].isClosed(), r.message[:140])
    r = run("DRAFT.DRAW", kind="bezier", points=[pt(0, 80), pt(5, 90), pt(10, 80)])
    bez = made(r, "draft_draw")
    check("draft: bezier through 3 control points ends at them", r.succeeded and bez and (
        bez[0].Shape.Vertexes[0].Point - V(0, 80, 0)).Length < 1e-6 and (bez[0].Shape.Vertexes[-1].Point - V(10, 80, 0)).Length < 1e-6,
        r.message[:140])
    r = run("DRAFT.DRAW", kind="label", points=[pt(10, 0), pt(20, 10)], target=wall.Name)
    lab = made(r, "draft_draw")
    check("draft: label points at (10, 0) naming the wall", r.succeeded and lab and getattr(
        lab[0].Proxy, "Type", "") == "Label" and (lab[0].TargetPoint - V(10, 0, 0)).Length < 1e-9, r.message[:140])
    r = run("DRAFT.DRAW", kind="shapestring", points=[pt(0, 100)], text="HI", height=MM(10))
    ss = made(r, "draft_draw")
    check("draft: shapestring HI 10 mm makes faces at y >= 100 (%s faces)" % (len(ss[0].Shape.Faces) if ss else 0),
          r.succeeded and ss and len(ss[0].Shape.Faces) >= 2 and ss[0].Shape.BoundBox.YMin >= 100 - 1e-6, r.message[:140])
    dot = made(run("DRAFT.DRAW", kind="circle", points=[pt(0, 0)], radius=MM(1)), "draft_draw")[0]
    path = made(run("DRAFT.DRAW", kind="wire", points=[pt(0, 120), pt(30, 120)]), "draft_draw")[0]
    r = run("DRAFT.MODIFY", action="array_path", objects=[dot.Name], path=path.Name, count=4)
    arr = made(r)
    check("draft: path array of 4 along the wire", r.succeeded and arr and arr[-1].Count == 4
          and len(arr[-1].Shape.Edges) == 4, r.message[:140])
    cloud = made(run("DRAFT.DRAW", kind="wire", points=[pt(0, 140), pt(10, 140), pt(20, 145)]), "draft_draw")[0]
    r = run("DRAFT.MODIFY", action="array_point", objects=[dot.Name], point_object=cloud.Name)
    arr = made(r)
    check("draft: point array puts a copy on each of the 3 wire points (%s edges)" % (len(arr[-1].Shape.Edges) if arr else 0),
          r.succeeded and arr and len(arr[-1].Shape.Edges) == 3, r.message[:140])
    r = run("DRAFT.MODIFY", action="array_path", objects=[dot.Name])
    check("draft: a path array without a path is refused", not r.succeeded and "path" in r.message, r.message[:120])
    # BUG-992: every stock FCPAT pattern
    from foamcad.drawing.model_ext import HATCH_PATTERNS  # noqa: PLC0415

    square = made(run("DRAFT.DRAW", kind="rectangle", points=[pt(50, 0)], width=MM(10), height=MM(10)), "draft_draw")[0]
    good = [n for n in HATCH_PATTERNS if run("DRAFT.HATCH", object=square.Name, pattern=n).succeeded]
    check("draft: hatch offers all 8 FCPAT patterns and each succeeds (%s)" % good, len(good) == 8)
    # BUG-992: bridge carries polygon Equal and Draft dimensions
    poly = made(run("DRAFT.DRAW", kind="polygon", points=[pt(100, 0)], sides=6, radius=MM(10)), "draft_draw")[0]
    rect = made(run("DRAFT.DRAW", kind="rectangle", points=[pt(130, 0)], width=MM(20), height=MM(8)), "draft_draw")[0]
    dim = made(run("DRAFT.DRAW", kind="dimension", points=[pt(130, 0), pt(150, 0), pt(140, -5)]), "draft_draw")[0]
    r = run("DRAFT.SKETCH.BRIDGE", direction="to_sketch", objects=[poly.Name, rect.Name, dim.Name])
    p = art(r, "draft_bridge")
    sk = made(r, "draft_bridge")
    kinds = [c.Type for c in sk[0].Constraints] if sk else []
    check("draft: to_sketch holds the hexagon's sides Equal (%s) and turns the 20 mm dimension into a sketch "
          "dimension (%s, skipped %s)" % (p.get("equal"), p.get("dimensions"), p.get("skipped")),
          r.succeeded and p.get("equal") == 5 and p.get("dimensions") == 1 and kinds.count("Equal") >= 5
          and any(c.Type in ("Distance", "DistanceX") and abs(c.Value - 20) < 1e-6 for c in sk[0].Constraints),
          r.message[:140])
    # BUG-992: a Draft Circle keeps its radius and a Draft Rectangle its side lengths in the sketch
    circ = made(run("DRAFT.DRAW", kind="circle", points=[pt(200, 0)], radius=MM(7)), "draft_draw")[0]
    rect2 = made(run("DRAFT.DRAW", kind="rectangle", points=[pt(230, 0)], width=MM(25), height=MM(9)), "draft_draw")[0]
    r = run("DRAFT.SKETCH.BRIDGE", direction="to_sketch", objects=[circ.Name, rect2.Name])
    p = art(r, "draft_bridge")
    sk = made(r, "draft_bridge")
    cons = list(sk[0].Constraints) if sk else []
    check("draft: to_sketch keeps the circle's 7 mm Radius (%s) and the rectangle's 25 x 9 mm sides (%s)"
          % (p.get("radii"), p.get("sizes")),
          r.succeeded and p.get("radii") == 1 and p.get("sizes") == 2
          and any(c.Type == "Radius" and abs(c.Value - 7) < 1e-6 for c in cons)
          and any(c.Type == "DistanceX" and abs(abs(c.Value) - 25) < 1e-6 for c in cons)
          and any(c.Type == "DistanceY" and abs(abs(c.Value) - 9) < 1e-6 for c in cons), r.message[:140])
    FoamApp.closeDocument(doc.Name)


def main():
    print("E2 native check: module from %s" % HERE)
    for label, fn in (("rectangle", rectangle_checks), ("text", text_checks), ("pattern", pattern_checks),
                      ("dxf", dxf_checks), ("sketch3d", sketch3d_checks), ("style", style_checks),
                      ("drafting", drafting_checks)):
        guarded(label, fn)
    print("E2 NATIVE CHECK: %d passed, %d failed" % (passed, failed))


if __name__ in ("__main__", "e2_native_check"):
    main()
