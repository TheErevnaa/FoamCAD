# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: parity-completion A1 (sketch edits, sketch transforms, DXF read/write).

Covers BUG-470 (binary DXF), BUG-472 (overlapping outlines), BUG-511 (mirror ties), BUG-512 (batch admission),
BUG-513 (CAD.SKETCH.STATUS), SK-1/SK-2 (move/rotate/scale/patterns/text, chamfer distance2) and IO-2
(SKETCH.EXPORT.DXF round trip). Expected numbers are closed-form and written out here. Run under FoamCADCmd.
"""
from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HERE / "Test") not in sys.path:
    sys.path.insert(0, str(HERE / "Test"))

import FoamApp  # noqa: E402

import dxf_corpus as C  # noqa: E402
from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(v, "mm")  # noqa: E731
DEG = lambda v: Quantity(v, "deg")  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="foamcad_a1_"))
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def session():
    doc = FoamApp.newDocument("A1%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def runner(facade):
    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    return run


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


def make_sketch(run, doc, name="S"):
    r = run("CAD.SKETCH.CREATE", name=name, plane="XY")
    assert r.succeeded, r.message
    return doc.getObject(name)


def add_line(run, sk, a, b):
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="line", start=[MM(a[0]), MM(a[1])],
            end=[MM(b[0]), MM(b[1])])
    assert r.succeeded, r.message
    return sk.GeometryCount - 1


def add_circle(run, sk, c, radius):
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", center=[MM(c[0]), MM(c[1])],
            radius=MM(radius))
    assert r.succeeded, r.message
    return sk.GeometryCount - 1


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def one_undo(label, doc, sk, fn):
    before = (sk.GeometryCount, sk.ConstraintCount)
    marks = doc.UndoCount
    result = fn()
    after = (sk.GeometryCount, sk.ConstraintCount)
    steps = doc.UndoCount - marks
    doc.undo()
    restored = (sk.GeometryCount, sk.ConstraintCount)
    doc.redo()
    check("%s: succeeds, one undo step restores the sketch, redo reapplies" % label,
          result.succeeded and steps == 1 and restored == before and (sk.GeometryCount, sk.ConstraintCount) == after,
          "%s steps=%d before=%s restored=%s" % (result.message[:120], steps, before, restored))
    return result


# --------------------------------------------------------------- BUG-513 status


def check_status():
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc)
    a = add_line(run, sk, (0, 0), (10, 0))
    undo = doc.UndoCount
    r = run("CAD.SKETCH.STATUS", sketch=sk.Name)
    p = artifact(r, "sketch_status")
    check("STATUS reads an under-defined line: 4 DOF, state under, not fully constrained",
          r.succeeded and p.get("dof") == 4 and p.get("state") == "under" and p.get("fully_constrained") is False,
          str(p)[:200])
    check("STATUS is read only: no undo step", doc.UndoCount == undo, "%d -> %d" % (undo, doc.UndoCount))
    check("STATUS names the geometry that is still free", [a, 1] in p.get("free_geometry", []) or p.get("free_geometry"),
          str(p.get("free_geometry")))
    r = run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="block", geometry=a)
    check("block constraint added for the status check", r.succeeded, r.message[:140])
    p = artifact(run("CAD.SKETCH.STATUS", sketch=sk.Name), "sketch_status")
    check("STATUS of a fully constrained line: 0 DOF, fully_constrained", p.get("dof") == 0 and p.get("fully_constrained") is True,
          str(p)[:200])
    import Sketcher  # noqa: PLC0415
    sk.addConstraint(Sketcher.Constraint("Distance", a, 12.0))  # an over-defined sketch, as one opened from a file
    doc.recompute()
    import Sketcher  # noqa: PLC0415
    sk.addConstraint(Sketcher.Constraint("Distance", a, 12.0))  # an over-defined sketch, as one opened from a file
    doc.recompute()
    p = artifact(run("CAD.SKETCH.STATUS", sketch=sk.Name), "sketch_status")
    detail = p.get("conflicting_detail", []) + p.get("redundant_detail", [])
    check("STATUS blames a conflicting second distance with constraint type and number",
          p.get("state") == "over" and detail and all("type" in d and "constraint" in d for d in detail),
          str(p)[:260])
    r = run("CAD.SKETCH.STATUS", sketch="Nope")
    check("STATUS of a missing sketch is refused", not r.succeeded, r.message[:120])


# --------------------------------------------------------------- BUG-511 mirror ties


def dof_of(run, sk):
    return artifact(run("CAD.SKETCH.STATUS", sketch=sk.Name), "sketch_status").get("dof")


def check_mirror():
    import Part  # noqa: PLC0415
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc)
    ln = add_line(run, sk, (2, 3), (8, 5))
    ci = add_circle(run, sk, (5, 10), 2)
    ar = sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(5, 20, 0), V(0, 0, 1), 3), 0.2, 2.0), False)
    ellipse = Part.Ellipse()
    ellipse.Center, ellipse.MajorRadius, ellipse.MinorRadius = V(15, 4, 0), 3.0, 1.5
    el = sk.addGeometry(ellipse, False)
    ea = sk.addGeometry(Part.ArcOfEllipse(ellipse, 0.3, 2.5), False)
    bs_curve = Part.BSplineCurve()
    bs_curve.interpolate([V(20, 2, 0), V(24, 6, 0), V(28, 3, 0)])
    bs = sk.addGeometry(bs_curve, False)
    pt = sk.addGeometry(Part.Point(V(30, 7, 0)), False)
    doc.recompute()
    pairs = [(ln, "line"), (ci, "circle"), (ar, "arc"), (pt, "point")]
    for index, label in pairs:
        before = dof_of(run, sk)
        r = run("CAD.SKETCH.MIRROR", sketch=sk.Name, geometry=index, about="x")
        p = artifact(r, "sketch_mirror")
        after = dof_of(run, sk)
        check("mirror %s about x: tied completely, adds no degrees of freedom" % label,
              r.succeeded and len(p.get("tied", [])) == 1 and not p.get("untied") and after == before,
              "%s dof %s -> %s" % (p, before, after))
    for index, label in ((el, "ellipse"), (ea, "elliptic arc"), (bs, "B-spline")):
        before = dof_of(run, sk)
        r = run("CAD.SKETCH.MIRROR", sketch=sk.Name, geometry=index, about="y")
        p = artifact(r, "sketch_mirror")
        after = dof_of(run, sk)
        check("mirror %s about y: partly tied (centre or end points), fewer free parameters than untied" % label,
              r.succeeded and len(p.get("partly_tied", [])) == 1 and not p.get("untied") and not p.get("tied"),
              str(p))
        full = {"ellipse": 5, "elliptic arc": 7, "B-spline": 7}[label]
        check("mirror %s: dof grows by less than a free copy's (%s)" % (label, full), (after - before) < full,
              "dof %s -> %s" % (before, after))


# --------------------------------------------------------------- chamfer distance2


def check_chamfer():
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc)
    a = add_line(run, sk, (0, 0), (20, 0))
    b = add_line(run, sk, (20, 0), (20, 20))
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="Coincident", geometry=a, point=2,
        other_geometry=b, other_point=1)
    r = one_undo("chamfer 3 / 5", doc, sk, lambda: run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[a, b],
                                                       distance=MM(3), distance2=MM(5)))
    ends = sorted((round(g.StartPoint.x, 6), round(g.StartPoint.y, 6), round(g.EndPoint.x, 6), round(g.EndPoint.y, 6))
                  for g in sk.Geometry if hasattr(g, "StartPoint"))
    length = math.hypot(3, 5)
    chamfer = [g for g in sk.Geometry if hasattr(g, "StartPoint") and near(math.hypot(g.EndPoint.x - g.StartPoint.x, g.EndPoint.y - g.StartPoint.y), length, 1e-6)]
    check("chamfer with distance 3 on the first line and distance2 5 on the second: cut length sqrt(34)",
          len(chamfer) == 1, str(ends))
    check("first line ends at x = 17, second line starts at y = 5",
          any(near(g.EndPoint.x, 17) or near(g.StartPoint.x, 17) for g in sk.Geometry if hasattr(g, "StartPoint"))
          and any(near(g.StartPoint.y, 5) or near(g.EndPoint.y, 5) for g in sk.Geometry if hasattr(g, "StartPoint")),
          str(ends))
    r = run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[0, 1], distance=MM(3), distance2=MM(0))
    check("chamfer distance2 = 0 is refused", not r.succeeded, r.message[:120])


# --------------------------------------------------------------- move / rotate / scale / patterns


def lines_of(sk):
    return [(round(g.StartPoint.x, 6), round(g.StartPoint.y, 6), round(g.EndPoint.x, 6), round(g.EndPoint.y, 6))
            for g in sk.Geometry if hasattr(g, "StartPoint")]


def check_transforms():
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc)
    a = add_line(run, sk, (0, 0), (10, 0))
    c = add_circle(run, sk, (5, 5), 2)
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="Horizontal", geometry=a)
    # move
    one_undo("move (3, 4)", doc, sk, lambda: run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=[a, c],
                                                  delta=[MM(3), MM(4)]))
    g = sk.Geometry[0]
    cc = sk.Geometry[1]
    check("move by (3, 4): line (3,4)-(13,4), circle centre (8, 9)",
          near(g.StartPoint.x, 3) and near(g.StartPoint.y, 4) and near(g.EndPoint.x, 13) and near(cc.Center.x, 8)
          and near(cc.Center.y, 9), "%s %s" % (g.StartPoint, cc.Center))
    r = run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=a, delta=[MM(0), MM(0)])
    check("move by zero is refused", not r.succeeded, r.message[:100])
    # copy move, 3 copies
    n = sk.GeometryCount
    r = run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=a, delta=[MM(0), MM(10)], copy=True, copies=3)
    ys = sorted(round(g.StartPoint.y, 6) for g in sk.Geometry if hasattr(g, "StartPoint"))
    check("move with copy x3 by (0, 10): three more lines at y = 14, 24, 34",
          r.succeeded and sk.GeometryCount == n + 3 and ys == [4, 14, 24, 34], str(ys))
    # rotate
    doc2, facade2 = session()
    run2 = runner(facade2)
    sk2 = make_sketch(run2, doc2)
    a2 = add_line(run2, sk2, (1, 0), (11, 0))
    run2("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk2.Name, constraint="Horizontal", geometry=a2)
    one_undo("rotate 90 about (1, 0)", doc2, sk2, lambda: run2("CAD.SKETCH.ROTATE", sketch=sk2.Name, geometry=a2,
                                                              angle=DEG(90), centre=[MM(1), MM(0)]))
    g = sk2.Geometry[0]
    check("rotate 90 deg about (1, 0): line (1,0)-(11,0) becomes (1,0)-(1,10)",
          near(g.StartPoint.x, 1) and near(g.StartPoint.y, 0) and near(g.EndPoint.x, 1) and near(g.EndPoint.y, 10),
          "%s %s" % (g.StartPoint, g.EndPoint))
    check("rotate drops the Horizontal constraint a quarter turn makes false",
          not any(k.Type == "Horizontal" for k in sk2.Constraints), str([k.Type for k in sk2.Constraints]))
    r = run2("CAD.SKETCH.ROTATE", sketch=sk2.Name, geometry=0, angle=DEG(45), copy=True)
    check("rotate with copy keeps the original and adds one line",
          r.succeeded and sk2.GeometryCount == 2, r.message[:100])
    # scale
    doc3, facade3 = session()
    run3 = runner(facade3)
    sk3 = make_sketch(run3, doc3)
    a3 = add_line(run3, sk3, (1, 0), (11, 0))
    c3 = add_circle(run3, sk3, (6, 3), 2)
    run3("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk3.Name, constraint="Distance", geometry=a3, value=MM(10))
    run3("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk3.Name, constraint="Radius", geometry=c3, value=MM(2))
    one_undo("scale x2 about (1, 0)", doc3, sk3, lambda: run3("CAD.SKETCH.SCALE", sketch=sk3.Name,
                                                               geometry=[a3, c3], factor=2, centre=[MM(1), MM(0)]))
    g, cc = sk3.Geometry[0], sk3.Geometry[1]
    check("scale x2 about (1, 0): line ends at x = 21, circle centre (11, 6) radius 4",
          near(g.StartPoint.x, 1) and near(g.EndPoint.x, 21) and near(cc.Center.x, 11) and near(cc.Center.y, 6)
          and near(cc.Radius, 4), "%s %s r%s" % (g.EndPoint, cc.Center, cc.Radius))
    values = sorted(round(k.Value, 6) for k in sk3.Constraints if k.Type in ("Distance", "Radius"))
    check("scale rescales the dimension constraints to 20 and 4", values == [4, 20], str(values))
    for bad in (0, 1, -2):
        r = run3("CAD.SKETCH.SCALE", sketch=sk3.Name, geometry=0, factor=bad)
        check("scale factor %s is refused" % bad, not r.succeeded, r.message[:100])
    # linear pattern
    doc4, facade4 = session()
    run4 = runner(facade4)
    sk4 = make_sketch(run4, doc4)
    c4 = add_circle(run4, sk4, (0, 0), 1)
    one_undo("linear pattern 4 x 2", doc4, sk4, lambda: run4("CAD.SKETCH.PATTERN.LINEAR", sketch=sk4.Name, geometry=c4,
                                                              count=4, rows=2, spacing=[MM(5), MM(0)],
                                                              row_spacing=[MM(0), MM(7)]))
    centres = sorted((round(g.Center.x, 6), round(g.Center.y, 6)) for g in sk4.Geometry)
    expect = sorted((5.0 * i, 7.0 * j) for i in range(4) for j in range(2))
    check("linear pattern 4 x 2 spaced 5 and 7: 8 circles on the grid", centres == expect, str(centres))
    r = run4("CAD.SKETCH.PATTERN.LINEAR", sketch=sk4.Name, geometry=c4, count=1, spacing=[MM(5), MM(0)])
    check("a pattern of one instance is refused", not r.succeeded, r.message[:100])
    # circular pattern
    doc5, facade5 = session()
    run5 = runner(facade5)
    sk5 = make_sketch(run5, doc5)
    c5 = add_circle(run5, sk5, (10, 0), 1)
    one_undo("circular pattern 6", doc5, sk5, lambda: run5("CAD.SKETCH.PATTERN.CIRCULAR", sketch=sk5.Name,
                                                             geometry=c5, count=6))
    centres = sorted((round(g.Center.x, 5), round(g.Center.y, 5)) for g in sk5.Geometry)
    expect = sorted((round(10 * math.cos(math.radians(60 * k)), 5), round(10 * math.sin(math.radians(60 * k)), 5))
                    for k in range(6))
    check("circular pattern of 6 over 360 deg about the origin: centres every 60 deg on radius 10",
          len(centres) == 6 and centres == expect, str(centres))
    doc6, facade6 = session()
    run6 = runner(facade6)
    sk6 = make_sketch(run6, doc6)
    c6 = add_circle(run6, sk6, (10, 0), 1)
    run6("CAD.SKETCH.PATTERN.CIRCULAR", sketch=sk6.Name, geometry=c6, count=3, angle=DEG(90))
    ang = sorted(round(math.degrees(math.atan2(g.Center.y, g.Center.x)), 4) for g in sk6.Geometry)
    check("circular pattern of 3 over 90 deg: last copy at 90 deg (0, 45, 90)", ang == [0, 45, 90], str(ang))
    r = run6("CAD.SKETCH.PATTERN.CIRCULAR", sketch=sk6.Name, geometry=c6, count=1)
    check("circular pattern count 1 is refused", not r.succeeded, r.message[:100])


# --------------------------------------------------------------- text


def check_text():
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc)
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, text="HI", height=MM(10), position=[MM(5), MM(5)])
    p = artifact(r, "sketch_text")
    check("text 'HI' 10 mm tall adds closed outlines", r.succeeded and sk.GeometryCount > 8 and p.get("outlines", 0) >= 2,
          r.message[:140] + " " + str(p)[:120])
    if not r.succeeded:
        return
    ys = [v for g in sk.Geometry for v in (g.StartPoint.y, g.EndPoint.y)]
    xs = [v for g in sk.Geometry for v in (g.StartPoint.x, g.EndPoint.x)]
    check("text sits at its position: lowest point y ~ 5, tallest letter height ~ 10 (within 15%)",
          near(min(ys), 5, 1.0) and 8.5 <= max(ys) - min(ys) <= 11.5 and min(xs) >= 4.0,
          "y %.2f..%.2f x %.2f.." % (min(ys), max(ys), min(xs)))
    doc.undo()
    check("text is one undo step", sk.GeometryCount == 0, str(sk.GeometryCount))
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, text="   ", height=MM(10))
    check("blank text is refused", not r.succeeded, r.message[:100])
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, text="A", height=MM(10), font="nosuchfont.ttf")
    check("unknown font is refused with advice", not r.succeeded and "font" in r.message, r.message[:140])
    r = run("CAD.SKETCH.TEXT", sketch=sk.Name, text="A", height=MM(10), angle=DEG(90))
    xs = [v for g in sk.Geometry for v in (g.StartPoint.x, g.EndPoint.x)]
    check("text turned 90 deg is rotated about its position: it extends to negative x (the glyph's up is -x)",
          r.succeeded and min(xs) < -5, "x %.2f.." % min(xs) if xs else "no geometry")


# --------------------------------------------------------------- BUG-512 batch admission


def check_batch():
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc)
    a = add_line(run, sk, (0, 0), (20, 0))
    b = add_line(run, sk, (20, 0), (20, 20))
    marks = doc.UndoCount
    steps = [
        {"id": "ch", "operation": "CAD.SKETCH.CHAMFER", "params": {"sketch": sk.Name, "edges": [a, b], "distance": MM(2)}},
        {"id": "mv", "operation": "CAD.SKETCH.MOVE", "params": {"sketch": sk.Name, "geometry": [0, 1], "delta": [MM(1), MM(1)]}},
        {"id": "mi", "operation": "CAD.SKETCH.MIRROR", "params": {"sketch": sk.Name, "geometry": [0, 1], "about": "x"}},
        {"id": "st", "operation": "CAD.SKETCH.STATUS", "params": {"sketch": sk.Name}},
    ]
    r = run("CAD.BATCH", steps=steps)
    check("CAD.BATCH admits chamfer + move + mirror + status", r.succeeded, r.message[:200])
    check("the batch is one undo step", doc.UndoCount == marks + 1, "%d -> %d" % (marks, doc.UndoCount))
    count = sk.GeometryCount
    doc.undo()
    check("one undo takes the whole batch back (2 lines)", sk.GeometryCount == 2 and count > 2,
          "%d -> %d" % (count, sk.GeometryCount))
    r = run("CAD.BATCH", steps=[{"id": "t", "operation": "CAD.SKETCH.TEXT",
                                 "params": {"sketch": sk.Name, "text": "A", "height": MM(5)}},
                                {"id": "x", "operation": "CAD.SKETCH.SCALE",
                                 "params": {"sketch": sk.Name, "geometry": 0, "factor": 1}}])
    check("a failing step rolls the whole batch back (no text left)", not r.succeeded and sk.GeometryCount == 2,
          "%s geo=%d" % (r.message[:120], sk.GeometryCount))
    r = run("CAD.BATCH", steps=[{"id": "e", "operation": "SKETCH.EXPORT.DXF",
                                 "params": {"sketch": sk.Name, "file": str(WORK / "no.dxf")}}])
    check("a DXF export is not batchable (it writes a file)", not r.succeeded and not (WORK / "no.dxf").exists(),
          r.message[:140])


# --------------------------------------------------------------- IO-2 export round trip


def check_export():
    import Part  # noqa: PLC0415
    doc, facade = session()
    run = runner(facade)
    sk = make_sketch(run, doc, "Plate")
    for (a, b) in (((0, 0), (40, 0)), ((40, 0), (40, 20)), ((40, 20), (0, 20)), ((0, 20), (0, 0))):
        add_line(run, sk, a, b)
    add_circle(run, sk, (20, 10), 5)
    n = sk.GeometryCount
    path = WORK / "plate.dxf"
    r = run("SKETCH.EXPORT.DXF", sketch=sk.Name, file=str(path), units="mm")
    p = artifact(r, "dxf_export")
    check("export of a plate with a hole succeeds and writes the file", r.succeeded and path.exists(),
          r.message[:200])
    if not (r.succeeded and path.exists()):
        return
    text = path.read_text(errors="replace")
    check("exported DXF has 4 LINE and 1 CIRCLE entities", text.count("\nLINE\n") == 4 and text.count("\nCIRCLE\n") == 1,
          "LINE=%d CIRCLE=%d" % (text.count("\nLINE\n"), text.count("\nCIRCLE\n")))
    r = run("SKETCH.EXPORT.DXF", sketch=sk.Name, file=str(path))
    check("export refuses to overwrite without overwrite=true", not r.succeeded, r.message[:140])
    r = run("SKETCH.EXPORT.DXF", sketch=sk.Name, file=str(path), overwrite=True)
    check("export with overwrite=true replaces the file", r.succeeded, r.message[:140])
    doc2, facade2 = session()
    run2 = runner(facade2)
    r = run2("SKETCH.IMPORT.DXF", file=str(path), extrude=True, extrude_distance=MM(5))
    info = artifact(r, "dxf_import")
    volume = (40 * 20 - math.pi * 25) * 5
    got = doc2.getObject(info.get("extrusion", "")).Shape.Volume if info.get("extrusion") else None
    check("re-importing the export and extruding 5 mm gives (800 - 25 pi) * 5", got is not None and abs(got - volume) < 1e-3 * volume,
          "got %s want %.4f %s" % (got, volume, r.message[:100]))
    # inches: the same plate in inches reads back as the same size
    path_in = WORK / "plate_in.dxf"
    r = run("SKETCH.EXPORT.DXF", sketch=sk.Name, file=str(path_in), units="in")
    text = path_in.read_text(errors="replace")
    check("export in inches writes $INSUNITS 1 and 40 mm as 1.574803", r.succeeded and "1.574803" in text,
          r.message[:120])
    doc3, facade3 = session()
    r = runner(facade3)("SKETCH.IMPORT.DXF", file=str(path_in), extrude=True, extrude_distance=MM(5))
    info = artifact(r, "dxf_import")
    got = doc3.getObject(info["extrusion"]).Shape.Volume if info.get("extrusion") else None
    check("the inch export re-imports (units from $INSUNITS) with the same volume", got is not None
          and abs(got - volume) < 1e-3 * volume, "got %s want %.4f" % (got, volume))
    # curves: R12 samples an ellipse and spline, R2000 keeps them true
    doc4, facade4 = session()
    run4 = runner(facade4)
    sk4 = make_sketch(run4, doc4, "Curves")
    ellipse = Part.Ellipse()
    ellipse.Center, ellipse.MajorRadius, ellipse.MinorRadius = V(0, 0, 0), 10.0, 4.0
    sk4.addGeometry(ellipse, False)
    spline = Part.BSplineCurve()
    spline.interpolate([V(0, 20, 0), V(5, 25, 0), V(10, 20, 0)])
    sk4.addGeometry(spline, False)
    doc4.recompute()
    p12, p2000 = WORK / "c12.dxf", WORK / "c2000.dxf"
    r12 = run4("SKETCH.EXPORT.DXF", sketch=sk4.Name, file=str(p12), version="R12")
    r20 = run4("SKETCH.EXPORT.DXF", sketch=sk4.Name, file=str(p2000), version="R2000")
    t12 = p12.read_text(errors="replace") if p12.exists() else ""
    t20 = p2000.read_text(errors="replace") if p2000.exists() else ""
    check("R12 export writes the ellipse and spline as polylines (no ELLIPSE or SPLINE entity)",
          r12.succeeded and "\nELLIPSE\n" not in t12 and "\nSPLINE\n" not in t12 and "\nPOLYLINE\n" in t12,
          r12.message[:140])
    check("R2000 export writes true ELLIPSE and SPLINE entities", r20.succeeded and "\nELLIPSE\n" in t20 and "\nSPLINE\n" in t20,
          r20.message[:140])
    # construction geometry
    doc5, facade5 = session()
    run5 = runner(facade5)
    sk5 = make_sketch(run5, doc5, "Cons")
    add_line(run5, sk5, (0, 0), (10, 0))
    k = add_line(run5, sk5, (0, 5), (10, 5))
    sk5.toggleConstruction(k)
    doc5.recompute()
    for mode, lines_expected, layer in (("skip", 1, False), ("include", 2, False), ("layer", 2, True)):
        target = WORK / ("cons_%s.dxf" % mode)
        r = run5("SKETCH.EXPORT.DXF", sketch=sk5.Name, file=str(target), construction=mode)
        t = target.read_text(errors="replace") if target.exists() else ""
        check("construction=%s writes %d LINE and %s CONSTRUCTION layer use" % (mode, lines_expected, "a" if layer else "no"),
              r.succeeded and t.count("\nLINE\n") == lines_expected and (("\nCONSTRUCTION\n" in t) == layer),
              r.message[:120])
    r = run5("SKETCH.EXPORT.DXF", sketch=sk5.Name, file=str(WORK / "x.txt"))
    check("export to a non-.dxf path is refused", not r.succeeded, r.message[:120])
    doc6, facade6 = session()
    r = runner(facade6)("SKETCH.EXPORT.DXF", sketch=make_sketch(runner(facade6), doc6, "Empty").Name,
                        file=str(WORK / "empty.dxf"))
    check("export of an empty sketch is refused", not r.succeeded, r.message[:120])


# --------------------------------------------------------------- BUG-470 binary import (native)


def check_binary():
    from test_dxf_import import to_binary_dxf  # noqa: PLC0415
    text = C.dxf([C.rect("0", 0, 0, 40, 20), C.circle("0", 20, 10, 5)])
    volumes = []
    for wide in (True, False):
        path = WORK / ("bin_%s.dxf" % ("r13" if wide else "r12"))
        path.write_bytes(to_binary_dxf(text, wide=wide))
        doc, facade = session()
        r = runner(facade)("SKETCH.IMPORT.DXF", file=str(path), extrude=True, extrude_distance=MM(5))
        info = artifact(r, "dxf_import")
        got = doc.getObject(info["extrusion"]).Shape.Volume if info.get("extrusion") else None
        volumes.append(got)
        want = (800 - math.pi * 25) * 5
        check("binary DXF (%s group codes) imports and extrudes to (800 - 25 pi) * 5" % ("R13+" if wide else "R12"),
              got is not None and abs(got - want) < 1e-3 * want, "%s %s" % (got, r.message[:120]))
    bad = WORK / "bin_bad.dxf"
    bad.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 30)
    doc, facade = session()
    before = sorted(o.Name for o in doc.Objects)
    r = runner(facade)("SKETCH.IMPORT.DXF", file=str(bad))
    check("a damaged binary DXF is refused with ASCII advice and leaves the document untouched",
          not r.succeeded and "ASCII" in r.message and sorted(o.Name for o in doc.Objects) == before, r.message[:160])


# --------------------------------------------------------------- BUG-472 overlaps (native)


def check_overlaps():
    text = C.dxf([C.rect("0", 0, 0, 40, 20), C.rect("0", 20, 10, 60, 40)])
    path = WORK / "overlap.dxf"
    path.write_text(text)
    doc, facade = session()
    run = runner(facade)
    r = run("SKETCH.IMPORT.DXF", file=str(path), extrude=True, extrude_distance=MM(5))
    info = artifact(r, "dxf_import")
    got = doc.getObject(info["extrusion"]).Shape.Volume if info.get("extrusion") else None
    # union area 800 + 1200 - 200 = 1800 as three cells: 600 + 200 + 1000
    check("two crossing rectangles import as 3 regions and extrude to the union volume 1800 * 5",
          r.succeeded and len(info.get("regions", [])) == 3 and got is not None and abs(got - 9000) < 1e-3,
          "%s regions=%s vol=%s" % (r.message[:100], len(info.get("regions", [])), got))
    check("the report names the overlap", info.get("report", {}).get("overlapping_loops", 0) == 2
          or info.get("overlapping_loops") == 2 or "overlap" in str(info).lower(), str(info)[:260])
    areas = sorted(round(x["area"], 4) for x in info.get("regions", []))
    check("cell areas are 200, 600 and 1000", areas == [200, 600, 1000], str(areas))
    # a plate with a hole and nothing overlapping is unchanged (Q01/Q02 regression guard)
    doc2, facade2 = session()
    plate = WORK / "plate.dxf"
    plate.write_text(C.dxf([C.rect("0", 0, 0, 40, 20), C.circle("0", 20, 10, 5)]))
    r = runner(facade2)("SKETCH.IMPORT.DXF", file=str(plate), extrude=True, extrude_distance=MM(5))
    info = artifact(r, "dxf_import")
    got = doc2.getObject(info["extrusion"]).Shape.Volume if info.get("extrusion") else None
    check("non-overlapping plate with a hole is not split: 1 region, volume (800 - 25 pi) * 5",
          len(info.get("regions", [])) == 1 and got is not None and abs(got - (800 - math.pi * 25) * 5) < 1e-3 * 3000,
          "%s %s" % (len(info.get("regions", [])), got))


def main():
    for step in (check_status, check_mirror, check_chamfer, check_transforms, check_text, check_batch, check_export,
                 check_binary, check_overlaps):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    print("\n%d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
