# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-C (BUG-2765 Sketcher half, BUG-2844): the typed ops of the stock Sketcher tools, headless.

Each op runs through the facade on a real Sketcher sketch, and the result is checked against closed-form
expectations written out here (corner coordinates, radii, degrees of freedom of the stock tool's shape,
placements of the Reorient dialog), not read back from the handler. Refusals are checked to be refusals
with a reason.

Run: python Distribution/run_checks.py --filter sketch_native_p24_check --no-units --no-native
  or FoamCADCmd on this file (it runs at import; FoamCADCmd does not fire __main__).
"""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
DEG = lambda v: Quantity(float(v), "deg")  # noqa: E731
P = lambda x, y: [MM(x), MM(y)]  # noqa: E731
results = []


def check(label, condition, detail=""):
    results.append({"label": label, "ok": bool(condition), "detail": str(detail)})
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("SketchNativeP24")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)
register_direct(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def payload(result, kind):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[-1] if found else {}


def new_sketch(name, **kw):
    result = run("CAD.SKETCH.CREATE", name=name, **(kw or {"plane": "XY"}))
    assert result.succeeded, result.message
    return doc.getObject(name)


def line(sk, a, b):
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="line", start=P(*a), end=P(*b))
    assert r.succeeded, r.message
    return sk.GeometryCount - 1


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def at(point, x, y, tol=1e-6):
    return near(point.x, x, tol) and near(point.y, y, tol)


def status(sk):
    from foamcad.cad.sketch_edit import sketch_status  # noqa: PLC0415

    doc.recompute()
    return sketch_status(sk)


def clean(st):
    return not st["conflicting"] and not st["redundant"] and not st["malformed"]


def case(name):
    def wrap(fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - a crash in one case is that case's failure
            import traceback  # noqa: PLC0415

            check(f"{name}: ran", False, f"{type(exc).__name__}: {exc} | "
                  + " / ".join(traceback.format_exc().strip().splitlines()[-6:]))
        return fn
    return wrap


@case("point")
def _point():
    sk = new_sketch("PointSk")
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="point", center=P(3, 4))
    check("point: GEOMETRY.CREATE geometry=point commits", r.succeeded, r.message)
    g = sk.Geometry[-1] if sk.GeometryCount else None
    check("point: a sketch point at (3, 4)", r.succeeded and type(g).__name__ == "Point"
          and near(g.X, 3) and near(g.Y, 4), g)
    check("point: 2 degrees of freedom", r.succeeded and status(sk)["dof"] == 2, status(sk))


@case("polyline_three_point")
def _polyline():
    sk = new_sketch("PolylineSk")
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(10, 0), P(10, 5)], closed=True)
    check("polyline: closed through 3 corners commits", r.succeeded, r.message)
    if r.succeeded:
        g = sk.Geometry
        check("polyline: 3 lines, end to end, back to the start",
              len(g) == 3 and at(g[0].StartPoint, 0, 0) and at(g[1].StartPoint, 10, 0) and at(g[2].EndPoint, 0, 0))
        st = status(sk)
        check("polyline: joints Coincident (freedom 6: 3 corners), solver clean", st["dof"] == 6 and clean(st), st)
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(0, 0), P(3, 3)])
    check("polyline: two coincident points refused", not r.succeeded and "coincide" in r.message, r.message)
    # BUG-3144: arc segments, as the stock Polyline's arc mode draws them.
    sk = new_sketch("PolyArcSk")
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(10, 0), P(10, 10), P(0, 10)],
            segments=["line", "tangent_arc", {"through": P(5, 12)}])
    check("polyline arcs: line, tangent arc, three-point arc commit", r.succeeded, r.message)
    if r.succeeded:
        g = sk.Geometry
        kinds = [type(x).__name__ for x in g]
        arc = g[1] if len(g) > 1 else None
        check("polyline arcs: tangent arc from (10,0) to (10,10) is the half circle r5 about (10,5)",
              kinds == ["LineSegment", "ArcOfCircle", "ArcOfCircle"] and near(arc.Radius, 5)
              and at(arc.Center, 10, 5), kinds)
        three = g[2] if len(g) > 2 else None
        gap = min((three.value(three.FirstParameter + k * (three.LastParameter - three.FirstParameter) / 400)
                   - FoamApp.Vector(5, 12, 0)).Length for k in range(401)) if three is not None else None
        check("polyline arcs: the third arc passes through (5,12)", gap is not None and gap < 0.05, gap)
        names = [c.Type for c in sk.Constraints]
        check("polyline arcs: a Tangent joint before the tangent arc, a Coincident joint before the 3-point arc",
              names == ["Tangent", "Coincident"], names)
        st = status(sk)
        check("polyline arcs: solver clean, the arc stays tangent (dof 14 - 3 - 2 = 9)",
              clean(st) and st["dof"] == 9, st)
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(10, 0)], segments=["tangent_arc"])
    check("polyline arcs: a first segment as tangent arc refused", not r.succeeded and "before" in r.message,
          r.message)
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(10, 0), P(20, 0)],
            segments=["line", "tangent_arc"])
    check("polyline arcs: a tangent arc straight ahead refused", not r.succeeded and "straight" in r.message,
          r.message)
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(10, 0)], segments=["line", "line"])
    check("polyline arcs: segments count must match", not r.succeeded and "one entry per segment" in r.message,
          r.message)
    sk = new_sketch("PolyArcClosed")
    r = run("CAD.SKETCH.POLYLINE", sketch=sk.Name, points=[P(0, 0), P(10, 0), P(10, 10)], closed=True,
            segments=["line", "line", {"through": P(2, 8)}])
    check("polyline arcs: closed, the closing segment a 3-point arc", r.succeeded and
          [type(x).__name__ for x in sk.Geometry] == ["LineSegment", "LineSegment", "ArcOfCircle"]
          and clean(status(sk)), r.message)
    sk = new_sketch("ThreePointSk")
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", through=[P(5, 0), P(0, 5), P(-5, 0)])
    g = sk.Geometry[-1] if r.succeeded else None
    check("3-point circle: circle r5 round the origin", r.succeeded and type(g).__name__ == "Circle"
          and near(g.Radius, 5) and at(g.Center, 0, 0), r.message)
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="arc", through=[P(5, 0), P(0, -5), P(-5, 0)])
    g = sk.Geometry[-1] if r.succeeded else None
    mid = g.value((g.FirstParameter + g.LastParameter) / 2) if g is not None else None
    check("3-point arc: from (5,0) through (0,-5) to (-5,0), counter-clockwise as stored",
          r.succeeded and near(g.Radius, 5) and at(mid, 0, -5)
          and sorted([(round(g.StartPoint.x, 6), round(g.StartPoint.y, 6)),
                      (round(g.EndPoint.x, 6), round(g.EndPoint.y, 6))]) == [(-5, 0), (5, 0)], (r.message, mid))
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", through=[P(0, 0), P(1, 1), P(2, 2)])
    check("3-point circle: points on one line refused", not r.succeeded and "one line" in r.message, r.message)


@case("slot")
def _slot():
    sk = new_sketch("SlotSk")
    r = run("CAD.SKETCH.SLOT", sketch=sk.Name, points=[P(0, 0), P(10, 0)], radius=MM(2))
    check("slot: commits", r.succeeded, r.message)
    if not r.succeeded:
        return
    g = sk.Geometry
    arcs, lines = g[0:2], g[2:4]
    check("slot: two arcs of radius 2 round (0,0) and (10,0)",
          all(type(a).__name__ == "ArcOfCircle" and near(a.Radius, 2) for a in arcs)
          and at(arcs[0].Center, 0, 0) and at(arcs[1].Center, 10, 0))
    ends = sorted((round(p.x, 6), round(p.y, 6)) for ln in lines for p in (ln.StartPoint, ln.EndPoint))
    check("slot: lines along y = +-2 from x 0 to 10", ends == [(0, -2), (0, 2), (10, -2), (10, 2)], ends)
    st = status(sk)
    check("slot: stock shape freedom 5 (2 centres + radius), solver clean", st["dof"] == 5 and clean(st), st)
    sk2 = new_sketch("SlotTurned")
    r = run("CAD.SKETCH.SLOT", sketch=sk2.Name, points=[P(1, 1), P(1 + 6 * math.cos(0.5), 1 + 6 * math.sin(0.5))],
            radius=MM(1.5), construction=True)
    st = status(sk2)
    check("slot: turned and construction commits, freedom 5", r.succeeded and st["dof"] == 5 and clean(st)
          and all(sk2.getConstruction(i) for i in range(4)), (r.message, st))
    r = run("CAD.SKETCH.SLOT", sketch=sk.Name, points=[P(0, 0), P(0, 0)], radius=MM(2))
    check("slot: coincident centres refused with a reason", not r.succeeded and "length" in r.message, r.message)


@case("arc_slot")
def _arc_slot():
    sk = new_sketch("ArcSlotRound")
    r = run("CAD.SKETCH.ARC_SLOT", sketch=sk.Name, center=P(0, 0), radius=MM(10), start_angle=DEG(0),
            end_angle=DEG(90), width=MM(4))
    check("arc slot round: commits", r.succeeded, r.message)
    if r.succeeded:
        g = sk.Geometry
        check("arc slot round: outer r12, end caps r2 at (10,0) and (0,10), inner r8",
              near(g[0].Radius, 12) and near(g[1].Radius, 2) and at(g[1].Center, 10, 0)
              and near(g[2].Radius, 2) and at(g[2].Center, 0, 10) and near(g[3].Radius, 8),
              [(type(x).__name__, getattr(x, "Radius", None)) for x in g])
        st = status(sk)
        check("arc slot round: freedom 6 (centre, radius, width, 2 angles), solver clean",
              st["dof"] == 6 and clean(st), st)
    sk = new_sketch("ArcSlotFlat")
    r = run("CAD.SKETCH.ARC_SLOT", sketch=sk.Name, center=P(5, 5), radius=MM(10), start_angle=DEG(30),
            end_angle=DEG(150), width=MM(4), ends="flat")
    check("arc slot flat: commits", r.succeeded, r.message)
    if r.succeeded:
        g = sk.Geometry
        kinds = [type(x).__name__ for x in g]
        st = status(sk)
        check("arc slot flat: arc r12, two radial lines, arc r8; freedom 6, solver clean",
              kinds == ["ArcOfCircle", "LineSegment", "LineSegment", "ArcOfCircle"] and near(g[0].Radius, 12)
              and near(g[3].Radius, 8) and near(g[1].length(), 4) and st["dof"] == 6 and clean(st), (kinds, st))
    r = run("CAD.SKETCH.ARC_SLOT", sketch=sk.Name, center=P(0, 0), radius=MM(2), start_angle=DEG(0),
            end_angle=DEG(90), width=MM(6))
    check("arc slot: width over twice the radius refused", not r.succeeded and "twice" in r.message, r.message)


@case("polygon")
def _polygon():
    sk = new_sketch("PolySk")
    r = run("CAD.SKETCH.POLYGON", sketch=sk.Name, sides=6, center=P(0, 0), corner=P(10, 0))
    check("polygon: commits", r.succeeded, r.message)
    if not r.succeeded:
        return
    g = sk.Geometry
    want = [(10 * math.cos(math.pi / 3 * i), 10 * math.sin(math.pi / 3 * i)) for i in range(6)]
    check("polygon: 6 sides through the 60 deg corners of radius 10",
          all(at(g[i].StartPoint, *want[i]) and at(g[i].EndPoint, *want[(i + 1) % 6]) for i in range(6)))
    check("polygon: construction circle r10, sides normal",
          type(g[6]).__name__ == "Circle" and near(g[6].Radius, 10) and sk.getConstruction(6)
          and not any(sk.getConstruction(i) for i in range(6)))
    st = status(sk)
    check("polygon: freedom 4 (centre, radius, turn), solver clean", st["dof"] == 4 and clean(st), st)
    r = run("CAD.SKETCH.POLYGON", sketch=sk.Name, sides=2, center=P(0, 0), corner=P(10, 0))
    check("polygon: 2 sides refused", not r.succeeded, r.message)


@case("oblong")
def _oblong():
    sk = new_sketch("OblongSk")
    r = run("CAD.SKETCH.RECTANGLE", sketch=sk.Name, points=[P(0, 0), P(20, 10)], corner_radius=MM(2))
    check("oblong: RECTANGLE corner_radius commits", r.succeeded, r.message)
    if r.succeeded:
        g = sk.Geometry
        check("oblong: 4 shortened sides then 4 quarter arcs r2",
              [type(x).__name__ for x in g[:8]] == ["LineSegment"] * 4 + ["ArcOfCircle"] * 4
              and at(g[0].StartPoint, 2, 0) and at(g[0].EndPoint, 18, 0)
              and all(near(a.Radius, 2) for a in g[4:8]))
        corners = [(round(p.X, 6), round(p.Y, 6)) for i, p in enumerate(g[8:], 8) if sk.getConstruction(i)]
        check("oblong: construction points at the two picked corners, as the stock Oblong adds them",
              len(g) == 10 and corners == [(0, 0), (20, 10)]
              and sum(c.Type == "PointOnObject" for c in sk.Constraints) == 4, (corners, len(g)))
        centres = sorted((round(a.Center.x, 6), round(a.Center.y, 6)) for a in g[4:8])
        check("oblong: arc centres inset by the radius", centres == [(2, 2), (2, 8), (18, 2), (18, 8)], centres)
        st = status(sk)
        check("oblong: freedom 5 (x, y, width, height, radius), solver clean", st["dof"] == 5 and clean(st), st)
    sk = new_sketch("OblongTurned")
    r = run("CAD.SKETCH.RECTANGLE", sketch=sk.Name, mode="centre_three_point",
            points=[P(0, 0), P(8, 3), P(-2, 6)], corner_radius=MM(1))
    st = status(sk) if r.succeeded else {}
    check("oblong: turned centre mode commits, freedom 6 (adds the turn), solver clean",
          r.succeeded and st["dof"] == 6 and clean(st), (r.message, st))
    r = run("CAD.SKETCH.RECTANGLE", sketch=sk.Name, points=[P(0, 0), P(20, 10)], corner_radius=MM(5))
    check("oblong: radius of half the shorter side refused", not r.succeeded and "half" in r.message, r.message)


@case("split")
def _split():
    sk = new_sketch("SplitSk")
    line(sk, (0, 0), (10, 0))
    r = run("CAD.SKETCH.SPLIT", sketch=sk.Name, geometry=0, point=P(4, 0))
    ends = sorted((round(p.x, 6), round(p.y, 6)) for g in sk.Geometry for p in (g.StartPoint, g.EndPoint))
    check("split: a line cut at x=4 into two lines", r.succeeded and sk.GeometryCount == 2
          and ends == [(0, 0), (4, 0), (4, 0), (10, 0)], (r.message, ends))
    r = run("CAD.SKETCH.SPLIT", sketch=sk.Name, geometry=5, point=P(4, 0))
    check("split: a geometry index out of range refused", not r.succeeded, r.message)


@case("join")
def _join():
    sk = new_sketch("JoinSk")
    line(sk, (0, 0), (5, 0))
    line(sk, (5, 0), (10, 5))
    r = run("CAD.SKETCH.JOIN", sketch=sk.Name, geometry=[0, 1])
    g = sk.Geometry
    # the joined B-spline comes first; the Sketcher adds its pole circles and knot points as internal geometry
    ok = (r.succeeded and type(g[0]).__name__ == "BSplineCurve"
          and not any(type(x).__name__ == "LineSegment" for x in g))
    ends = sorted([(round(g[0].StartPoint.x, 6), round(g[0].StartPoint.y, 6)),
                   (round(g[0].EndPoint.x, 6), round(g[0].EndPoint.y, 6))]) if ok else None
    check("join: two lines become one B-spline from (0,0) to (10,5)", ok and ends == [(0, 0), (10, 5)],
          (r.message, ends))
    check("join: auto continuity is g0 without a Tangent constraint",
          payload(r, "sketch_join").get("continuity") == "g0", payload(r, "sketch_join"))
    r = run("CAD.SKETCH.JOIN", sketch=sk.Name, geometry=[0, 0])
    check("join: the same curve twice refused", not r.succeeded, r.message)


@case("carbon_copy")
def _carbon():
    src = new_sketch("CopySource")
    line(src, (0, 0), (7, 0))
    line(src, (7, 0), (7, 3))
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=src.Name, constraint="coincident", geometry=0, point=2,
        other_geometry=1, other_point=1)
    dst = new_sketch("CopyTarget")
    r = run("CAD.SKETCH.CARBON_COPY", sketch=dst.Name, source=src.Name)
    check("carbon copy: the source's 2 lines and its constraint arrive", r.succeeded and dst.GeometryCount == 2
          and dst.ConstraintCount == src.ConstraintCount and not dst.getConstruction(0),
          (r.message, dst.GeometryCount, dst.ConstraintCount))
    dst2 = new_sketch("CopyTarget2")
    r = run("CAD.SKETCH.CARBON_COPY", sketch=dst2.Name, source=src.Name, construction=True)
    check("carbon copy: construction=true copies as construction", r.succeeded and dst2.GeometryCount == 2
          and all(dst2.getConstruction(i) for i in range(2)), r.message)
    side = new_sketch("CopySide", plane="XZ")
    r = run("CAD.SKETCH.CARBON_COPY", sketch=side.Name, source=src.Name)
    check("carbon copy: a source on a crossing plane refused, as the stock tool does without Ctrl+Alt",
          not r.succeeded and "parallel" in r.message and side.GeometryCount == 0, r.message)
    r = run("CAD.SKETCH.CARBON_COPY", sketch=side.Name, source=src.Name, unaligned=True)
    check("carbon copy: unaligned=true copies across planes (the stock Ctrl+Alt)",
          r.succeeded and side.GeometryCount == 2, r.message)


@case("construction")
def _construction():
    sk = new_sketch("ConsSk")
    line(sk, (0, 0), (5, 0))
    line(sk, (0, 1), (5, 1))
    r = run("CAD.SKETCH.CONSTRUCTION", sketch=sk.Name, geometry=[0, 1])
    check("construction: toggle makes both construction", r.succeeded and sk.getConstruction(0)
          and sk.getConstruction(1), r.message)
    r = run("CAD.SKETCH.CONSTRUCTION", sketch=sk.Name, geometry=0)
    check("construction: toggling one again makes it normal", r.succeeded and not sk.getConstruction(0)
          and sk.getConstruction(1), r.message)
    r = run("CAD.SKETCH.CONSTRUCTION", sketch=sk.Name, geometry=[0, 1], construction=False)
    check("construction: construction=false sets both normal", r.succeeded and not sk.getConstruction(0)
          and not sk.getConstruction(1), r.message)


@case("driving")
def _driving():
    sk = new_sketch("DriveSk")
    line(sk, (0, 0), (5, 0))
    r = run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="distance", geometry=0, value=MM(5))
    assert r.succeeded, r.message
    number = sk.ConstraintCount - 1
    r = run("CAD.SKETCH.CONSTRAINT.DRIVING", sketch=sk.Name, constraint=number)
    check("driving: toggle makes the dimension reference", r.succeeded and not sk.Constraints[number].Driving,
          r.message)
    r = run("CAD.SKETCH.CONSTRAINT.DRIVING", sketch=sk.Name, constraint=number, driving=True)
    check("driving: driving=true makes it driving again", r.succeeded and sk.Constraints[number].Driving,
          r.message)
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="horizontal", geometry=0)
    r = run("CAD.SKETCH.CONSTRAINT.DRIVING", sketch=sk.Name, constraint=sk.ConstraintCount - 1, driving=False)
    check("driving: a Horizontal constraint cannot be made reference (refused)", not r.succeeded, r.message)


@case("merge")
def _merge():
    a = new_sketch("MergeA")
    line(a, (0, 0), (4, 0))
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=a.Name, constraint="horizontal", geometry=0)
    b = new_sketch("MergeB")
    line(b, (0, 5), (0, 9))
    line(b, (0, 9), (3, 9))
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=b.Name, constraint="vertical", geometry=0)
    run("CAD.SKETCH.CONSTRAINT.ADD", sketch=b.Name, constraint="coincident", geometry=0, point=2,
        other_geometry=1, other_point=1)
    run("CAD.SKETCH.CONSTRUCTION", sketch=b.Name, geometry=1, construction=True)
    r = run("CAD.SKETCH.MERGE", sketches=[a.Name, b.Name], name="Merged")
    m = doc.getObject("Merged")
    check("merge: a new sketch with 3 geometries and 3 constraints", r.succeeded and m is not None
          and m.GeometryCount == 3 and m.ConstraintCount == 3, r.message)
    if m is not None:
        types_ = {(c.Type, c.First, c.Second) for c in m.Constraints}
        check("merge: MergeB's constraints point at the shifted geometry 1 and 2",
              ("Vertical", 1, -2000) in types_ and any(t[0] == "Coincident" and {t[1], t[2]} == {1, 2}
                                                       for t in types_), types_)
        check("merge: construction flags kept, sources kept", m.getConstruction(2) and not m.getConstruction(1)
              and doc.getObject("MergeA") is not None and doc.getObject("MergeB") is not None)
    r = run("CAD.SKETCH.MERGE", sketches=[a.Name])
    check("merge: one sketch refused", not r.succeeded, r.message)


@case("mirror_sketch")
def _mirror():
    src = new_sketch("MirrorSrc")
    line(src, (1, 2), (3, 4))
    for about, want in (("x_axis", [(1, -2), (3, -4)]), ("y_axis", [(-1, 2), (-3, 4)]),
                        ("origin", [(-1, -2), (-3, -4)])):
        r = run("CAD.SKETCH.MIRROR_SKETCH", sketch=src.Name, about=about, name=f"Mir_{about}")
        m = doc.getObject(f"Mir_{about}")
        got = sorted((round(p.x, 6), round(p.y, 6)) for g in (m.Geometry if m else []) for p in (g.StartPoint,
                                                                                                   g.EndPoint))
        check(f"mirror sketch {about}: a new sketch with the mirrored line", r.succeeded and m is not None
              and m.GeometryCount == 1 and got == sorted(want), (r.message, got))
    check("mirror sketch: the source is kept unchanged", src.GeometryCount == 1 and at(src.Geometry[0].StartPoint, 1, 2))


@case("reorient")
def _reorient():
    sk = new_sketch("ReoSk")
    for plane, reverse, offset, quat, base in (("XZ", False, 5, (1, 0, 0, 1), (0, 5, 0)),
                                               ("YZ", True, 2, (-1, 1, 1, -1), (2, 0, 0)),
                                               ("XY", True, 0, (1, 0, 0, 0), (0, 0, 0))):
        r = run("CAD.SKETCH.REORIENT", sketch=sk.Name, plane=plane, reverse=reverse, offset=MM(offset))
        want = FoamApp.Rotation(*quat)
        pl = sk.Placement
        check(f"reorient {plane} reverse={reverse} offset={offset}: the Reorient dialog's placement",
              r.succeeded and pl.Rotation.isSame(want, 1e-9) and (pl.Base - V(*base)).Length < 1e-9,
              (r.message, pl))


@case("attach")
def _attach():
    r = run("CAD.PRIMITIVE.CREATE", kind="box", name="AttBox", length=MM(10), width=MM(10), height=MM(10))
    assert r.succeeded, r.message
    sk = new_sketch("AttSk")
    r = run("CAD.SKETCH.ATTACH", sketch=sk.Name, support=["AttBox.Face6"])
    check("attach: to the box top face, the suggested mode is FlatFace", r.succeeded and sk.MapMode == "FlatFace"
          and near(sk.Placement.Base.z, 10, 1e-6), (r.message, sk.MapMode, sk.Placement))
    r = run("CAD.SKETCH.ATTACH", sketch=sk.Name, support=["AttBox.Face6"], mode="NormalToEdge")
    check("attach: a mode that does not fit a face refused, naming the modes that fit",
          not r.succeeded and "FlatFace" in r.message and sk.MapMode == "FlatFace", r.message)
    r = run("CAD.SKETCH.ATTACH", sketch=sk.Name)
    check("attach: no support detaches", r.succeeded and sk.MapMode == "Deactivated" and not sk.AttachmentSupport,
          r.message)


@case("chamfer_angle")
def _chamfer():
    for angle, d2 in ((45, 2.0), (30, 2 * math.sin(math.radians(30)) / math.sin(math.radians(120)))):
        sk = new_sketch(f"Cham{angle}")
        line(sk, (0, 0), (10, 0))
        line(sk, (0, 0), (0, 10))
        run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="coincident", geometry=0, point=1,
            other_geometry=1, other_point=1)
        r = run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[0, 1], distance=MM(2), angle=DEG(angle))
        new = sk.Geometry[-1] if r.succeeded else None
        ends = sorted([(round(new.StartPoint.x, 6), round(new.StartPoint.y, 6)),
                       (round(new.EndPoint.x, 6), round(new.EndPoint.y, 6))]) if new else None
        check(f"chamfer distance 2 and angle {angle}: cut at (2,0) and (0,{d2:.4f})",
              r.succeeded and ends == sorted([(2.0, 0.0), (0.0, round(d2, 6))]), (r.message, ends))
    sk = new_sketch("ChamBad")
    line(sk, (0, 0), (10, 0))
    line(sk, (0, 0), (0, 10))
    r = run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[0, 1], distance=MM(2), angle=DEG(95))
    check("chamfer: an angle the 90 deg corner cannot take refused", not r.succeeded and "angle" in r.message,
          r.message)
    r = run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[0, 1], distance=MM(2), angle=DEG(30), distance2=MM(1))
    check("chamfer: angle with distance2 refused", not r.succeeded, r.message)
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="point", center=P(5, 5))
    r = run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[0, 2], distance=MM(2), angle=DEG(30))
    check("chamfer: angle with a point instead of a line refused with a reason",
          not r.succeeded and "not a line" in r.message, r.message)


failed = [r for r in results if not r["ok"]]
print(f"sketch_native_p24_check: {len(results) - len(failed)} pass / {len(failed)} fail", flush=True)
out = os.environ.get("P24_CHECK_EVIDENCE")
if out:
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "sketch_native_p24_check.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
FoamApp.closeDocument(doc.Name)
if failed:
    raise RuntimeError("; ".join(r["label"] for r in failed))
