"""Headless native check: CAD.SURFACE.BLEND (SM-24).

- a G2 blend between two doubly curved patches whose edges differ in length
  and run opposite ways: the op reports G2 on both seams, and an independent
  CAD.SURFACE.CONTINUITY run on each seam agrees;
- G1 between a plate and a wall; G2 off a cylinder (curved support) to a
  plate; G2 between edges of two box solids (support faces named);
- tensions change the shape but not the seam classes;
- the feature is parametric (a tension edit, moving a support object),
  survives save/reopen, and one undo removes it;
- refusals leave the revision and document unchanged.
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
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
OP = "CAD.SURFACE.BLEND"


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


def independent(run, blend, face):
    c = report_of(run("CAD.SURFACE.CONTINUITY", first=blend + ".Face1", second=face),
                  "surface_continuity_report")
    return c.get("achieved"), (c.get("g1") or {}).get("max_angle_deg"), (c.get("g2") or {}).get(
        "max_ratio_to_allowed")


def curved_checks():
    doc, graph, run = session("BlendCurved")
    try:
        ea, eb = curved(doc)
        r = run(OP, name="Blend", first_edge=ea, second_edge=eb)
        o, rep = made(doc, r), report_of(r)
        check("G2 blend between curved patches: valid face, %s stations, reversed %s, seams %s (%s)"
              % (rep.get("stations"), rep.get("reversed"), achieved(rep), r.message or "ok"),
              o is not None and o.Shape.isValid() and len(o.Shape.Faces) == 1
              and achieved(rep) == ["G2", "G2"] and rep.get("reversed") is True)
        for face in ("A.Face1", "B.Face1"):
            got = independent(run, "Blend", face)
            check("independent CAD.SURFACE.CONTINUITY Blend/%s: %s (G1 %s deg, G2 ratio %s)"
                  % (face, *got), got[0] == "G2")

        area = o.Shape.Area
        o.FirstTension = 2.0
        doc.recompute()
        check("FirstTension 1 -> 2 recomputes (area %.1f -> %.1f), still %s"
              % (area, o.Shape.Area, o.Achieved),
              "Invalid" not in o.State and abs(o.Shape.Area - area) > 1 and o.Achieved == "G2 / G2")

        b = doc.getObject("B")
        b.Placement.Base = V(0, 5, 3)
        doc.recompute()
        got = independent(run, "Blend", "B.Face1")
        check("moving B 5 mm recomputes the blend onto it: %s (independent %s)" % (o.Achieved, got[0]),
              "Invalid" not in o.State and o.Achieved == "G2 / G2" and got[0] == "G2")

        path = os.path.join(tempfile.mkdtemp(), "blend.FCStd")
        area = o.Shape.Area
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o = doc.getObject("Blend")
        o.touch()
        doc.recompute()
        check("reopened: recomputes to the same area (%.6f vs %.6f)" % (o.Shape.Area, area),
              abs(o.Shape.Area - area) < 1e-6)
        check("reopened: links, continuity and tensions persisted",
              o.Continuity == "G2" and o.FirstTension == 2.0 and o.SecondTension == 1.0
              and o.FirstEdge[0].Name == "A" and o.SecondFace[1] == ["Face1"] and o.Reversed)
    finally:
        FoamApp.closeDocument(doc.Name)


def shape_checks():
    doc, graph, run = session("BlendShapes")
    try:
        plate = feature(doc, "Plate", Part.makePlane(50, 30, V(0, 0, 0)))
        wall = feature(doc, "Wall", Part.makePlane(50, 30, V(0, 45, 15), V(0, -1, 0)))
        doc.recompute()
        ep = "Plate.Edge%d" % edge_index(plate.Shape, lambda p: abs(p.y - 30) < 1e-6)
        ew = "Wall.Edge%d" % edge_index(wall.Shape, lambda p: abs(p.z - 15) < 1e-6)
        r = run(OP, name="G1Blend", first_edge=ep, second_edge=ew, continuity="G1")
        rep = report_of(r)
        check("G1 plate-to-wall: seams %s, G1 %s deg (%s)"
              % (achieved(rep), [s.get("max_angle_deg") for s in rep.get("seams", [])], r.message or "ok"),
              r.succeeded and all(a in ("G1", "G2") for a in achieved(rep)) and len(achieved(rep)) == 2)

        # Quarter cylinder along x (radius 10, the y < 0, z > 0 quadrant) to a
        # plate below and beside it.
        cyl = feature(doc, "Cyl", Part.makeCylinder(10, 40, V(0, 0, 0), V(1, 0, 0), 90))
        floor = feature(doc, "Floor", Part.makePlane(40, 20, V(0, -45, -10)))
        doc.recompute()
        lateral = face_index(cyl.Shape, lambda c: c.y < -1 and c.z > 1)
        ec = "Cyl.Edge%d" % edge_index(cyl.Shape, lambda p: abs(p.y + 10) < 1e-6 and abs(p.z) < 1e-6)
        ef = "Floor.Edge%d" % edge_index(floor.Shape, lambda p: abs(p.y + 25) < 1e-6)
        r = run(OP, name="CylBlend", first_edge=ec, first_face="Cyl.Face%d" % lateral, second_edge=ef)
        rep = report_of(r)
        check("G2 off a cylinder to a plate: seams %s, %s stations (%s)"
              % (achieved(rep), rep.get("stations"), r.message or "ok"),
              r.succeeded and achieved(rep) == ["G2", "G2"])
        got = independent(run, "CylBlend", "Cyl.Face%d" % lateral)
        check("independent continuity on the cylinder seam: %s (G2 ratio %s)" % (got[0], got[2]),
              got[0] == "G2")

        # Two box solids: blend the top-front edge of one to the front-top of the other.
        b1 = feature(doc, "Box1", Part.makeBox(30, 20, 10))
        b2 = feature(doc, "Box2", Part.makeBox(30, 20, 20, V(0, 35, 0)))
        doc.recompute()
        e1 = "Box1.Edge%d" % edge_index(b1.Shape, lambda p: abs(p.y - 20) < 1e-6 and abs(p.z - 10) < 1e-6)
        f1 = "Box1.Face%d" % face_index(b1.Shape, lambda c: abs(c.z - 10) < 1e-6)
        e2 = "Box2.Edge%d" % edge_index(b2.Shape, lambda p: abs(p.y - 35) < 1e-6 and abs(p.z - 20) < 1e-6)
        f2 = "Box2.Face%d" % face_index(b2.Shape, lambda c: abs(c.y - 35) < 1e-6)
        before = graph.head
        r = run(OP, name="Bad", first_edge=e1, second_edge=e2)
        check("a solid edge without its face is refused (%s)" % r.message,
              not r.succeeded and "bounds 2 faces" in (r.message or "") and graph.head == before)
        r = run(OP, name="BoxBlend", first_edge=e1, first_face=f1, second_edge=e2, second_face=f2)
        rep = report_of(r)
        check("G2 between box solids (top face to front face): seams %s (%s)"
              % (achieved(rep), r.message or "ok"),
              r.succeeded and achieved(rep) == ["G2", "G2"])
    finally:
        FoamApp.closeDocument(doc.Name)


def refusal_checks():
    doc, graph, run = session("BlendRefusals")
    try:
        ea, eb = curved(doc)
        box = feature(doc, "Box", Part.makeBox(10, 10, 10))
        disc = feature(doc, "Disc", Part.Face(Part.Wire(Part.makeCircle(5, V(0, 0, 50)))))
        doc.recompute()
        e_top = edge_index(box.Shape, lambda p: abs(p.y) < 1e-6 and abs(p.z - 10) < 1e-6)
        faces = [i for i, f in enumerate(box.Shape.Faces, 1)
                 if any(box.Shape.Edges[e_top - 1].isSame(e) for e in f.Edges)]
        other = [i for i in range(1, 7) if i not in faces][0]
        cases = [
            ({"first_edge": ea, "second_edge": ea}, "the same edge"),
            ({"first_edge": ea, "second_edge": eb, "continuity": "G3"}, "continuity must be one of 'G1', 'G2'"),
            ({"first_edge": ea, "second_edge": eb, "first_tension": 0}, "first_tension must be a number (>= 0.05, <= 10)"),
            ({"first_edge": ea, "second_edge": eb, "first_face": "B.Face1"}, "does not own"),
            ({"first_edge": "Box.Edge%d" % e_top, "first_face": "Box.Face%d" % other, "second_edge": eb},
             "does not own"),
            ({"first_edge": "Disc.Edge1", "second_edge": eb}, "closed edge"),
            ({"first_edge": "A.Face1", "second_edge": eb}, "is not an edge"),
            ({"second_edge": eb}, "requires parameter(s) ['first_edge']"),
            ({"first_edge": "Box.Edge%d" % e_top, "first_face": "Box.Face%d" % faces[0],
              "second_edge": "Box.Edge%d" % e_top, "second_face": "Box.Face%d" % faces[1]}, "same edge"),
        ]
        # An edge meeting the other at a corner: no gap there to blend across.
        e_post = edge_index(box.Shape, lambda p: abs(p.x) < 1e-6 and abs(p.y) < 1e-6)
        front = face_index(box.Shape, lambda c: abs(c.y) < 1e-6)
        cases.append(({"first_edge": "Box.Edge%d" % e_top, "first_face": "Box.Face%d" % front,
                       "second_edge": "Box.Edge%d" % e_post, "second_face": "Box.Face%d" % front},
                      "the edges touch"))
        n = len(doc.Objects)
        for p, needle in cases:
            before = graph.head
            r = run(OP, name="Refused", **p)
            check("refused: %s (%s)" % (needle, r.message),
                  not r.succeeded and needle in (r.message or "") and graph.head == before
                  and len(doc.Objects) == n)
    finally:
        FoamApp.closeDocument(doc.Name)


def undo_check():
    doc, graph, run = session("BlendUndo")
    try:
        ea, eb = curved(doc)
        n = len(doc.Objects)
        r = run(OP, name="Blend", first_edge=ea, second_edge=eb, continuity="G1")
        doc.undo()
        check("one undo removes the blend (%s)" % (r.message or "ok"),
              r.succeeded and len(doc.Objects) == n and doc.getObject("Blend") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    curved_checks()
    shape_checks()
    refusal_checks()
    undo_check()
    print("BLEND: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
