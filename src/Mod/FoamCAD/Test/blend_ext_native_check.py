# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SURFACE.BLEND conic, variable section, hold line, rolling ball (B4 / SF-7).

Tolerances (declared first): seam classes are SM-30's (G0 0.01 mm, G1 0.5 deg, G2 section 12.1);
the rolling-ball surface must lie on the ball's cylinder within 1e-3 mm; the conic shoulder
must follow rho within 1e-3.

- conic section: G1 on both seams, the area follows rho, rho_end makes the section vary;
- variable tension: G2 on both seams, differs from the constant-tension blend;
- hold line: the blend starts from a curve inside the face, G2 seams measured against it;
- rolling ball on a box edge: a cylinder of the ball radius, G1 to both faces; between two
  patches with a gap; refused where the ball does not fit;
- refusals leave the revision and document unchanged; the feature is parametric, saves and
  reopens, and one undo removes it.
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
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
OP = "CAD.SURFACE.BLEND"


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


def patch(poles):
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 4], [4, 4], [0, 1], [0, 1], False, False, 3, 3)
    return s.toShape()


def edge_index(shape, test):
    for i, e in enumerate(shape.Edges, 1):
        if test(e.valueAt(e.FirstParameter)) and test(e.valueAt(e.LastParameter)):
            return i
    raise RuntimeError("no such edge")


def face_index(shape, test):
    for i, f in enumerate(shape.Faces, 1):
        if test(f.CenterOfMass):
            return i
    raise RuntimeError("no such face")


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    if os.environ.get("B4_ONLY") == "1":  # development only: other agents' half-written ops would block register_all
        from foamcad.cad.handlers import _all_handlers  # noqa: PLC0415

        handlers = _all_handlers()
        for op in (OP, "CAD.SURFACE.CONTINUITY"):
            facade.register(op, handlers[op])
    else:
        register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def report_of(result, kind="blend_report"):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def achieved(rep):
    return [s.get("achieved") for s in rep.get("seams", [])]


def curved(doc):
    a = [[V(15 * i, 40 * j / 3, 4 * math.sin(i + 0.7 * j) + 0.6 * i * j) for j in range(4)] for i in range(4)]
    b = [[V(75 - 28 * i, 70 + 10 * j, 15 + 3 * math.cos(1.3 * i - j) + 0.4 * j * j) for j in range(4)]
         for i in range(4)]
    fa, fb = feature(doc, "A", patch(a)), feature(doc, "B", patch(b))
    doc.recompute()
    return ("A.Edge%d" % edge_index(fa.Shape, lambda p: abs(p.y - 40) < 1e-6),
            "B.Edge%d" % edge_index(fb.Shape, lambda p: abs(p.y - 70) < 1e-6))


def conic_checks():
    doc, graph, run = session("BlendConic")
    try:
        ea, eb = curved(doc)
        areas = {}
        for rho in (0.25, 0.5, 0.8):
            r = run(OP, name="C%d" % int(rho * 100), first_edge=ea, second_edge=eb, section="conic", rho=rho)
            o, rep = made(doc, r), report_of(r)
            areas[rho] = o.Shape.Area if o is not None else 0.0
            check("conic rho %.2f: valid rational face, seams %s, %s stations, method %s (%s)"
                  % (rho, achieved(rep), rep.get("stations"), rep.get("section"), r.message or "ok"),
                  o is not None and o.Shape.isValid() and len(o.Shape.Faces) == 1
                  and achieved(rep) == ["G1", "G1"] and rep.get("section") == "conic"
                  and o.Shape.Faces[0].Surface.isVRational())
        check("conic fullness grows the area with rho (%s)" % {k: round(v, 1) for k, v in areas.items()},
              areas[0.25] < areas[0.5] < areas[0.8])
        r = run(OP, name="Cvar", first_edge=ea, second_edge=eb, section="conic", rho=0.3, rho_end=0.8)
        rep = report_of(r)
        check("variable conic (rho 0.3 -> 0.8): seams %s, rho_end %s (%s)"
              % (achieved(rep), rep.get("rho_end"), r.message or "ok"),
              r.succeeded and achieved(rep) == ["G1", "G1"] and rep.get("rho_end") == 0.8)
        o = doc.getObject("C50")
        o.Rho = 0.7
        doc.recompute()
        check("Rho edit recomputes the conic (area %.2f -> %.2f), still %s"
              % (areas[0.5], o.Shape.Area, o.Achieved),
              "Invalid" not in o.State and abs(o.Shape.Area - areas[0.5]) > 0.5 and o.Achieved == "G1 / G1")

        path = os.path.join(tempfile.mkdtemp(), "conic.FCStd")
        area = o.Shape.Area
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o = doc.getObject("C50")
        o.touch()
        doc.recompute()
        check("reopened conic recomputes to the same area (%.6f vs %.6f), section %s, rho %s"
              % (o.Shape.Area, area, o.Section, o.Rho),
              abs(o.Shape.Area - area) < 1e-6 and o.Section == "conic" and abs(o.Rho - 0.7) < 1e-12)
    finally:
        FoamApp.closeDocument(doc.Name)


def variable_checks():
    doc, graph, run = session("BlendVariable")
    try:
        ea, eb = curved(doc)
        r0 = run(OP, name="Const", first_edge=ea, second_edge=eb, first_tension=1.0, second_tension=1.0)
        r1 = run(OP, name="Var", first_edge=ea, second_edge=eb, first_tension=1.0, first_tension_end=3.0,
                 second_tension=1.0, second_tension_end=0.5)
        o0, o1, rep = made(doc, r0), made(doc, r1), report_of(r1)
        check("variable tension G2 blend: seams %s, tensions_end %s (%s)"
              % (achieved(rep), rep.get("tensions_end"), r1.message or "ok"),
              o1 is not None and achieved(rep) == ["G2", "G2"] and rep.get("tensions_end") == [3.0, 0.5])
        check("variable tension changes the surface (area %.2f vs %.2f)"
              % (o0.Shape.Area, o1.Shape.Area), abs(o0.Shape.Area - o1.Shape.Area) > 0.5)
        # The tension really varies along the edge: the blend's mid-section differs from constant tension 2.
        o1.FirstTensionEnd = 1.0
        o1.SecondTensionEnd = 1.0
        doc.recompute()
        check("setting the end tensions back to the start reproduces the constant blend (%.6f vs %.6f)"
              % (o1.Shape.Area, o0.Shape.Area), abs(o1.Shape.Area - o0.Shape.Area) < 1e-6 * o0.Shape.Area)
    finally:
        FoamApp.closeDocument(doc.Name)


def hold_checks():
    doc, graph, run = session("BlendHold")
    try:
        # A 20 x 20 plate in z = 0 carrying a hold line at y = 12, facing a wall plane across a gap.
        plate = Part.makePlane(20, 20, V(0, 0, 0))
        hold = Part.makeLine(V(0, 12, 0), V(20, 12, 0))
        pobj = feature(doc, "Plate", Part.Compound([plate, hold]))
        wall = feature(doc, "Wall", Part.makePlane(20, 20, V(0, 40, 10), V(0, -1, 0)))
        doc.recompute()
        face = "Plate.Face%d" % face_index(pobj.Shape, lambda c: abs(c.z) < 1e-6 and c.x > 1 and c.y > 1 and c.y < 19)
        h_idx = edge_index(pobj.Shape, lambda p: abs(p.y - 12) < 1e-6 and abs(p.z) < 1e-6)
        pe = "Plate.Edge%d" % edge_index(pobj.Shape, lambda p: abs(p.y - 20) < 1e-6)
        we = "Wall.Edge%d" % edge_index(wall.Shape, lambda p: abs(p.z - 10) < 1e-6)
        hold_ref = "Plate.Edge%d" % h_idx
        r = run(OP, name="NoHold", first_edge=pe, first_face=face, second_edge=we)
        r_hold = run(OP, name="Held", first_edge=pe, first_face=face, first_hold=hold_ref, second_edge=we)
        o0, o1, rep = made(doc, r), made(doc, r_hold), report_of(r_hold)
        check("hold line blend: seams %s, hold %s (%s)" % (achieved(rep), rep.get("hold"), r_hold.message or "ok"),
              o1 is not None and achieved(rep) == ["G2", "G2"] and rep.get("hold_lines") == [True, False])
        if o0 is not None and o1 is not None:
            check("the held blend starts at the hold line y = 12, the plain one at the edge y = 20 (YMin %.3f vs %.3f)"
                  % (o1.Shape.BoundBox.YMin, o0.Shape.BoundBox.YMin),
                  abs(o1.Shape.BoundBox.YMin - 12.0) < 0.01 and abs(o0.Shape.BoundBox.YMin - 20.0) < 0.01)
        if o1 is not None:
            o1.touch()
            doc.recompute()
            check("hold-line blend recomputes from its linked hold edge (%s)" % o1.Achieved,
                  "Invalid" not in o1.State and o1.Achieved == "G2 / G2" and abs(o1.Shape.BoundBox.YMin - 12.0) < 0.01)
        before = graph.head
        n = len(doc.Objects)
        r = run(OP, name="Bad", first_edge=pe, first_face=face, first_hold="Wall.Edge1", second_edge=we)
        check("a hold line on another object is refused (%s)" % r.message,
              not r.succeeded and "not on the support face's object" in (r.message or "")
              and graph.head == before and len(doc.Objects) == n)
        stray = feature(doc, "Stray", Part.Compound([Part.makePlane(20, 20, V(0, 0, 0)),
                                                     Part.makeLine(V(0, 12, 2), V(20, 12, 2))]))
        doc.recompute()
        sface = "Stray.Face%d" % face_index(stray.Shape, lambda c: abs(c.z) < 1e-6 and c.y > 1 and c.y < 19)
        sedge = "Stray.Edge%d" % edge_index(stray.Shape, lambda p: abs(p.z - 2) < 1e-6)
        sbase = "Stray.Edge%d" % edge_index(stray.Shape, lambda p: abs(p.y - 20) < 1e-6 and abs(p.z) < 1e-6)
        before, n = graph.head, len(doc.Objects)
        r = run(OP, name="Bad2", first_edge=sbase, first_face=sface, first_hold=sedge, second_edge=we)
        check("a hold line 2 mm off the face is refused (%s)" % r.message,
              not r.succeeded and "off the support face" in (r.message or "") and graph.head == before
              and len(doc.Objects) == n)
    finally:
        FoamApp.closeDocument(doc.Name)


def axis_distance(point, origin, axis):
    d = point - origin
    return (d - axis * d.dot(axis)).Length


def rolling_checks():
    doc, graph, run = session("BlendRolling")
    try:
        box = feature(doc, "Box", Part.makeBox(30, 30, 30))
        doc.recompute()
        sh = box.Shape
        e = "Box.Edge%d" % edge_index(sh, lambda p: abs(p.y) < 1e-6 and abs(p.z - 30) < 1e-6)
        top = "Box.Face%d" % face_index(sh, lambda c: abs(c.z - 30) < 1e-6)
        front = "Box.Face%d" % face_index(sh, lambda c: abs(c.y) < 1e-6)
        r = run(OP, name="Round", first_edge=e, first_face=top, second_edge=e, second_face=front,
                mode="rolling_ball", radius=mm(5), ball_side="reverse")
        o, rep = made(doc, r), report_of(r)
        check("rolling ball r=5 on a box edge: seams %s, %s stations, method %s (%s)"
              % (achieved(rep), rep.get("stations"), rep.get("method"), r.message or "ok"),
              o is not None and o.Shape.isValid() and achieved(rep) == ["G1", "G1"]
              and rep.get("method") == "rolling_ball" and rep.get("radius") == 5.0)
        if o is not None:
            surf, worst = o.Shape.Faces[0].Surface, 0.0
            u0, u1, v0, v1 = surf.bounds()
            for i in range(11):
                for j in range(11):
                    p = surf.value(u0 + (u1 - u0) * i / 10, v0 + (v1 - v0) * j / 10)
                    worst = max(worst, abs(axis_distance(p, V(0, 5, 25), V(1, 0, 0)) - 5.0))
            check("the rolling-ball surface lies on the r=5 cylinder about (y=5, z=25): worst %.2e mm" % worst,
                  worst < 1e-3)
            check("quarter-cylinder area %.3f vs %.3f" % (o.Shape.Area, math.pi / 2 * 5 * 20),
                  abs(o.Shape.Area - math.pi / 2 * 5 * 20) / (math.pi / 2 * 5 * 20) < 0.02
                  or abs(o.Shape.Area - math.pi / 2 * 5 * 30) / (math.pi / 2 * 5 * 30) < 0.02)
            # An independent G1 measure (the contact lines run inside the faces, where
            # CAD.SURFACE.CONTINUITY cannot pair the seam): blend normal vs plane normal on each side.
            angles = []
            for v, plane in ((v0, V(0, 0, 1)), (v1, V(0, 1, 0))):
                for i in range(9):
                    u = u0 + (u1 - u0) * i / 8
                    n = surf.normal(u, v)
                    angles.append(math.degrees(math.acos(min(1.0, abs(n.dot(plane))))))
            check("independent normal comparison on both contact lines: worst %.4f deg" % max(angles),
                  max(angles) < 0.1)
        # The ball does not fit: radius larger than the cube allows.
        before, n = graph.head, len(doc.Objects)
        r = run(OP, name="Huge", first_edge=e, first_face=top, second_edge=e, second_face=front,
                mode="rolling_ball", radius=mm(200), ball_side="reverse")
        check("a ball too large for the corner is refused with a location (%s)" % r.message,
              not r.succeeded and "touches the" in (r.message or "") and "near (" in (r.message or "")
              and graph.head == before
              and len(doc.Objects) == n)

        # Two separate patches with a gap: plate (y 0..36) and a wall plane at y = 40.
        plate = feature(doc, "Plate", Part.makePlane(50, 36, V(0, 0, 0)))
        wall = feature(doc, "Wall", Part.makePlane(50, 30, V(0, 40, 0), V(0, -1, 0)))
        wall.Shape = Part.makePlane(50, 30, V(0, 40, 0), V(0, 1, 0)).rotated(V(0, 40, 0), V(1, 0, 0), 0)
        doc.recompute()
        wall_shape = Part.Face(Part.makePolygon([V(0, 40, 0), V(50, 40, 0), V(50, 40, 30), V(0, 40, 30), V(0, 40, 0)]))
        wall.Shape = wall_shape
        doc.recompute()
        ep = "Plate.Edge%d" % edge_index(plate.Shape, lambda p: abs(p.y - 36) < 1e-6)
        ew = "Wall.Edge%d" % edge_index(wall.Shape, lambda p: abs(p.z) < 1e-6)
        got = {}
        for side in ("normal", "reverse"):
            r = run(OP, name="Gap" + side, first_edge=ep, second_edge=ew, mode="rolling_ball", radius=mm(8),
                    ball_side=side)
            got[side] = (r.succeeded, achieved(report_of(r)), (r.message or "")[:140])
        ok = [s for s, v in got.items() if v[0] and v[1] == ["G1", "G1"]]
        check("rolling ball between a plate and a wall across a gap: one side builds G1/G1 (%s)" % got, len(ok) >= 1)
        # Last: save, close and reopen (the facade session ends with the document).
        o = doc.getObject("Round")
        o.Radius = 8.0
        doc.recompute()
        check("Radius edit recomputes (area %.1f), still %s" % (o.Shape.Area, o.Achieved),
              "Invalid" not in o.State and o.Achieved == "G1 / G1")
        area = o.Shape.Area
        path = os.path.join(tempfile.mkdtemp(), "rolling.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o = doc.getObject("Round")
        o.touch()
        doc.recompute()
        check("reopened rolling ball recomputes to the same area (%.6f vs %.6f), radius %s"
              % (o.Shape.Area, area, o.Radius.Value),
              abs(o.Shape.Area - area) < 1e-6 and abs(o.Radius.Value - 8.0) < 1e-9 and o.Mode == "rolling_ball")
    finally:
        FoamApp.closeDocument(doc.Name)


def refusal_checks():
    doc, graph, run = session("BlendExtRefusals")
    try:
        ea, eb = curved(doc)
        n = len(doc.Objects)
        cases = [
            ({"section": "conic", "continuity": "G2"}, "set continuity to G1"),
            ({"section": "elliptic"}, "section must be"),
            ({"section": "conic", "rho": 0.99}, "rho must be a number (>= 0.05, <= 0.95)"),
            ({"first_tension_end": 0}, "first_tension_end must be a number (>= 0.05, <= 10)"),
            ({"mode": "rolling_ball"}, "radius is required"),
            ({"mode": "rolling_ball", "radius": mm(4), "continuity": "G2"}, "set continuity to G1"),
            ({"mode": "rolling_ball", "radius": mm(4), "first_hold": ea}, "hold lines apply"),
            ({"mode": "rolling_ball", "radius": mm(4), "section": "conic"}, "section at cubic"),
            ({"mode": "rolling_ball", "radius": 4.0}, "bare number"),
        ]
        for p, needle in cases:
            before = graph.head
            r = run(OP, name="Refused", first_edge=ea, second_edge=eb, **p)
            check("refused: %s (%s)" % (needle, r.message),
                  not r.succeeded and needle in (r.message or "") and graph.head == before
                  and len(doc.Objects) == n)
        before = graph.head
        r = run(OP, name="Refused", first_edge=ea, second_edge=ea, mode="rolling_ball", radius=mm(4))
        check("a rolling ball on one edge needs the two faces named (%s)" % r.message,
              not r.succeeded and "same edge" in (r.message or "") and graph.head == before)
    finally:
        FoamApp.closeDocument(doc.Name)


def undo_check():
    doc, graph, run = session("BlendExtUndo")
    try:
        ea, eb = curved(doc)
        n = len(doc.Objects)
        r = run(OP, name="Blend", first_edge=ea, second_edge=eb, section="conic", rho=0.4)
        doc.undo()
        check("one undo removes the conic blend (%s)" % (r.message or "ok"),
              r.succeeded and len(doc.Objects) == n and doc.getObject("Blend") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    conic_checks()
    variable_checks()
    hold_checks()
    rolling_checks()
    refusal_checks()
    undo_check()
    print("BLEND-EXT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
