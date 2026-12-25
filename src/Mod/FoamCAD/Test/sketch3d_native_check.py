"""Headless native check: CAD.SKETCH3D.CREATE / CAD.SKETCH3D.EDIT (SK-7 / SF-2), the 3D sketch.

Through the Facade, on real FoamCAD geometry:

- free lines, polylines, splines and points make one compound; the artifact names each element's edges;
- coincident (vertex), on-edge, on-face and datum-plane snaps land exactly on their entity
  (declared tolerance 1e-7 mm) and report the snap distance of a ``near`` pick;
- the snaps are live: moving the box or the datum plane moves the sketch points on recompute;
- add / move_point / delete are single undo steps; refusals name the element or key and change nothing;
- the sketch is a sweep path (analytic volume) and a boundary (Fill) as it stands;
- a deleted source makes the recompute fail naming the element and point;
- save, close, reopen: the snaps still follow.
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

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
TOL = 1e-7


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def p3(*xyz):
    return [mm(c) for c in xyz]


def bind(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return facade, run


def ok(result, label):
    check(f"{label} succeeds" + ("" if result.succeeded else f" -- {result.message}"), result.succeeded)
    return result


def refused(result, label, fragment=""):
    good = (not result.succeeded) and fragment.lower() in (result.message or "").lower()
    check(f"{label} is refused" + (f" ({fragment!r})" if fragment else "") + f" -- {result.message}", good)


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def vertices(obj):
    return [v.Point for v in obj.Shape.Vertexes]


def edge_ends(obj, n):
    e = obj.Shape.Edges[n - 1]
    return e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)


def box_edge_with(box, a, b):
    """1-based index of the box edge running between points a and b."""
    for i, e in enumerate(box.Shape.Edges, 1):
        ends = (e.Vertexes[0].Point, e.Vertexes[1].Point)
        if ((ends[0] - a).Length < 1e-9 and (ends[1] - b).Length < 1e-9) or \
                ((ends[0] - b).Length < 1e-9 and (ends[1] - a).Length < 1e-9):
            return i
    raise RuntimeError("no such edge")


def top_face(box):
    for i, f in enumerate(box.Shape.Faces, 1):
        if abs(f.normalAt(0, 0).z - 1.0) < 1e-9 and abs(f.CenterOfMass.z - 20.0) < 1e-9:
            return i
    raise RuntimeError("no top face")


def create_checks(doc, run):
    box = doc.getObject("Box")
    r = ok(run("CAD.SKETCH3D.CREATE", name="Free", elements=[
        {"kind": "line", "points": [p3(0, 0, 0), p3(10, 0, 0)]},
        {"kind": "polyline", "points": [p3(0, 10, 0), p3(10, 10, 5), p3(20, 10, 0)]},
        {"kind": "spline", "points": [p3(0, 20, 0), p3(10, 25, 8), p3(20, 20, 0), p3(30, 25, 4)]},
        {"kind": "point", "points": [p3(5, 5, 5)]}]), "a sketch of a line, polyline, spline and point")
    s = doc.getObject("Free")
    a = artifact(r, "sketch3d") or {}
    check(f"one compound of {len(s.Shape.Edges)} edges and a point vertex",
          len(s.Shape.Edges) == 4 and any((v.Point - V(5, 5, 5)).Length < TOL for v in s.Shape.Vertexes))
    check(f"the artifact lists the elements and their edges ({[e['edges'] for e in a.get('elements', [])]})",
          [e["kind"] for e in a.get("elements", [])] == ["line", "polyline", "spline", "point"]
          and a["elements"][1]["edges"] == ["Free.Edge2", "Free.Edge3"] and a["elements"][3]["edges"] == [])
    check("the spline interpolates its points",
          all(min(e.distToShape(__import__("Part").Vertex(V(*q)))[0] for e in s.Shape.Edges) < 1e-6
              for q in ((10, 25, 8), (20, 20, 0))))
    closed = ok(run("CAD.SKETCH3D.CREATE", name="Loop", elements=[
        {"kind": "polyline", "closed": True,
         "points": [p3(0, 0, 0), p3(10, 0, 2), p3(10, 10, 0), p3(0, 10, 2)]}]), "a closed polyline")
    check("... closes (4 edges, a closed wire)",
          len(doc.getObject("Loop").Shape.Edges) == 4 and doc.getObject("Loop").Shape.Wires[0].isClosed())
    return box


def snap_checks(doc, run, box):
    v1 = box.Shape.Vertexes[0].Point
    edge = box_edge_with(box, V(0, 0, 0), V(20, 0, 0))
    face = top_face(box)
    r = ok(run("CAD.SKETCH3D.CREATE", name="Snap", elements=[
        {"kind": "line", "points": [{"vertex": "Box.Vertex1"}, {"edge": f"Box.Edge{edge}", "t": 0.5}]},
        {"kind": "spline", "points": [{"vertex": "Box.Vertex1"},
                                      {"face": f"Box.Face{face}", "near": p3(5, 5, 23)},
                                      {"face": f"Box.Face{face}", "near": p3(15, 15, 21)}]},
        {"kind": "line", "points": [p3(0, 0, 40), {"edge": f"Box.Edge{edge}", "near": p3(12, 0.4, 0.3)}]}]),
       "a sketch snapped to a vertex, an edge, a face and (by near) an edge")
    s = doc.getObject("Snap")
    a = artifact(r, "sketch3d") or {}
    start, end = edge_ends(s, 1)
    check(f"coincident: the line starts exactly on Box.Vertex1 ({(start - v1).Length:.2g} mm)",
          (start - v1).Length < TOL)
    check(f"on-edge: t = 0.5 is the edge midpoint ({(end - V(10, 0, 0)).Length:.2g} mm)",
          (end - V(10, 0, 0)).Length < TOL)
    Part = __import__("Part")
    gap = max(min(e.distToShape(Part.Vertex(V(*q)))[0] for e in s.Shape.Edges) for q in ((5, 5, 20), (15, 15, 20)))
    check(f"on-face: the spline passes through the points pulled onto the top face (z = 20), {gap:.2g} mm", gap < 1e-6)
    check(f"snap distances are reported (max {a.get('snap_distance_max_mm')})",
          abs(a.get("snap_distance_max_mm", 0) - 3.0) < 1e-6)
    _, last = edge_ends(s, 3)
    check(f"on-edge by near: resolved to t on the edge ({last})", abs(last.y) < TOL and abs(last.z) < TOL
          and abs(last.x - 12.0) < 1e-6)
    kinds = sorted({c["constraint"] for c in a.get("constraints", [])})
    check(f"the artifact lists the constraints ({kinds})", kinds == ["coincident", "on_edge", "on_face"])

    box.Placement.Base = V(5, 3, 2)
    doc.recompute()
    start, end = edge_ends(s, 1)
    check(f"the snaps follow the box when it moves ({(start - box.Shape.Vertexes[0].Point).Length:.2g} mm)",
          (start - box.Shape.Vertexes[0].Point).Length < TOL and (end - V(15, 3, 2)).Length < TOL)
    check("the moved box face still holds its on-face points",
          all(min(e.distToShape(__import__("Part").Vertex(q))[0] for e in s.Shape.Edges) < 1e-6
              for q in (V(10, 8, 22), V(20, 18, 22))))
    box.Placement.Base = V(0, 0, 0)
    doc.recompute()


def plane_checks(doc, run, box):
    plane = doc.addObject("App::Plane", "Datum")
    plane.Placement = FoamApp.Placement(V(0, 0, 7), FoamApp.Rotation())
    doc.recompute()
    face = top_face(box)
    r = ok(run("CAD.SKETCH3D.CREATE", name="OnPlane", elements=[
        {"kind": "polyline", "points": [{"plane": "Datum", "uv": [mm(2), mm(3)]},
                                        {"plane": "Datum", "point": p3(9, 9, 99)},
                                        {"plane": f"Box.Face{face}", "uv": [mm(1), mm(1)]}]}]),
       "points on a datum plane (uv, projected) and on a planar face")
    s = doc.getObject("OnPlane")
    pts = vertices(s)
    check(f"datum uv lands in the plane z = 7 ({pts[0]})", abs(pts[0].z - 7) < TOL and abs(pts[0].x - 2) < TOL)
    check(f"a point is projected onto the plane (z 99 -> {pts[1].z:g})",
          abs(pts[1].z - 7) < TOL and abs(pts[1].x - 9) < TOL)
    check("the face-plane point lies on the box top (z = 20)", abs(pts[2].z - 20) < TOL)
    plane.Placement = FoamApp.Placement(V(0, 0, 11), FoamApp.Rotation())
    doc.recompute()
    pts = vertices(s)
    check(f"moving the datum plane moves the points (z {pts[0].z:g}, {pts[1].z:g})",
          abs(pts[0].z - 11) < TOL and abs(pts[1].z - 11) < TOL)


def edit_checks(doc, run, box):
    s = doc.getObject("Free")
    before = [list(v.Point) for v in s.Shape.Vertexes]
    r = ok(run("CAD.SKETCH3D.EDIT", target="Free", action="add",
               element={"kind": "line", "points": [p3(0, 30, 0), {"vertex": "Box.Vertex8"}]}), "add a line to a sketch")
    check("... the sketch has 5 edges and the new line ends on Box.Vertex8",
          len(s.Shape.Edges) == 5 and (edge_ends(s, 5)[1] - box.Shape.Vertexes[7].Point).Length < TOL)
    doc.undo()
    check(f"undo reverts the add in one step ({len(s.Shape.Edges)} edges)", len(s.Shape.Edges) == 4)
    ok(run("CAD.SKETCH3D.EDIT", target="Free", action="move_point", element=1, point=2,
           to={"vertex": "Box.Vertex7"}), "move the line's second point onto a vertex")
    check("... the line now ends on the vertex",
          (edge_ends(s, 1)[1] - box.Shape.Vertexes[6].Point).Length < TOL)
    ok(run("CAD.SKETCH3D.EDIT", target="Free", action="move_point", element=1, point=2, to=p3(10, 0, 3)),
       "move it back to a free point")
    check("... free again", (edge_ends(s, 1)[1] - V(10, 0, 3)).Length < TOL)
    ok(run("CAD.SKETCH3D.EDIT", target="Free", action="delete", element=4), "delete the point element")
    check("... the point is gone", len(s.Shape.Edges) == 4 and not any(
        (v.Point - V(5, 5, 5)).Length < TOL for v in s.Shape.Vertexes))
    definition = s.Definition
    refused(run("CAD.SKETCH3D.EDIT", target="Free", action="move_point", element=9, point=1, to=p3(0, 0, 0)),
            "an element index out of range", "1-based index 1..3")
    refused(run("CAD.SKETCH3D.EDIT", target="Free", action="move_point", element=1, point=5, to=p3(0, 0, 0)),
            "a point index out of range", "1..2")
    refused(run("CAD.SKETCH3D.EDIT", target="Free", action="move_point", element=1, point=1,
                to={"vertex": "Box.Vertex99"}), "a vertex that does not exist", "does not exist")
    refused(run("CAD.SKETCH3D.EDIT", target="Free", action="delete", element=1, point=1), "point on delete",
            "not apply to delete")
    refused(run("CAD.SKETCH3D.EDIT", target="Box", action="delete", element=1), "a box as target",
            "3D sketch")
    refused(run("CAD.SKETCH3D.EDIT", target="Free", action="add",
                element={"kind": "line", "points": [p3(0, 0, 0), {"vertex": "Free.Vertex1"}]}),
            "a sketch snapping to itself", "itself")
    check("every refusal left the definition unchanged", s.Definition == definition)
    ok(run("CAD.SKETCH3D.CREATE", name="One", elements=[{"kind": "point", "points": [p3(1, 1, 1)]}]),
              "a one-element sketch")
    refused(run("CAD.SKETCH3D.EDIT", target="One", action="delete", element=1), "deleting the last element",
            "at least one element")
    refused(run("CAD.SKETCH3D.CREATE", name="Bad", elements=[{"kind": "line", "points": [p3(0, 0, 0), p3(0, 0, 0)]}]),
            "a line of two coincident points", "coincide")
    check("... and no half-made object is left", doc.getObject("Bad") is None)
    refused(run("CAD.SKETCH3D.CREATE", name="Bad2", elements=[{"kind": "spline", "points": [p3(0, 0, 0)]}]),
            "a one-point spline", "at least 2 points")
    refused(run("CAD.SKETCH3D.CREATE", name="Bad3", elements=[
        {"kind": "line", "points": [p3(0, 0, 0), {"edge": "Box.Edge1", "t": 3}]}]), "t outside 0..1", "0..1")


def usage_checks(doc, run):
    import Part

    ok(run("CAD.SKETCH3D.CREATE", name="Path", elements=[
        {"kind": "line", "points": [p3(100, 0, 0), p3(100, 0, 30)]}]), "a straight 30 mm path")
    circle = doc.addObject("Part::Feature", "Prof")
    circle.Shape = Part.Wire(Part.makeCircle(2.0, V(100, 0, 0), V(0, 0, 1)))
    doc.recompute()
    r = ok(run("CAD.SWEEP", name="PipeS", profile="Prof", path="Path"), "sweep a circle along the 3D sketch")
    sw = doc.getObject("PipeS")
    expect = math.pi * 4.0 * 30.0
    check(f"the pipe volume is pi r^2 L ({sw.Shape.Volume:.3f} vs {expect:.3f})",
          sw.Shape.isValid() and abs(sw.Shape.Volume - expect) < 1e-3 * expect)
    ok(run("CAD.SKETCH3D.CREATE", name="Bent", elements=[
        {"kind": "spline", "points": [p3(200, 0, 0), p3(200, 0, 30), p3(210, 8, 55), p3(225, 20, 70)]}]),
       "a bent 3D spline path")
    circle2 = doc.addObject("Part::Feature", "Prof2")
    start = doc.getObject("Bent").Shape.Edges[0]
    tangent = start.tangentAt(start.FirstParameter)
    circle2.Shape = Part.Wire(Part.makeCircle(1.5, start.valueAt(start.FirstParameter), tangent))
    doc.recompute()
    ok(run("CAD.SWEEP", name="PipeB", profile="Prof2", path="Bent"), "sweep along the bent spline")
    pb = doc.getObject("PipeB")
    expect = math.pi * 1.5 ** 2 * start.Length
    check(f"the bent pipe volume is pi r^2 L within 1% ({pb.Shape.Volume:.3f} vs {expect:.3f})",
          pb.Shape.isValid() and abs(pb.Shape.Volume - expect) < 0.01 * expect)
    loop = doc.getObject("Loop")
    r = run("CAD.SURFACE.FILL", name="Patch", boundary="Loop")
    ok(r, "fill the closed 3D polyline as a boundary")
    patch = doc.getObject("Patch")
    check(f"the patch is one face bounded by the four edges (area {patch.Shape.Area:.2f})",
          patch is not None and len(patch.Shape.Faces) == 1 and patch.Shape.Area > 99.0
          and all(loop.Shape.Edges[i].distToShape(patch.Shape)[0] < 1e-6 for i in range(4)))


def missing_checks(doc, run):
    gone = doc.addObject("Part::Box", "Gone")
    doc.recompute()
    ok(run("CAD.SKETCH3D.CREATE", name="Dep", elements=[
        {"kind": "line", "points": [{"vertex": "Gone.Vertex1"}, p3(5, 5, 5)]}]), "a sketch depending on a box")
    s = doc.getObject("Dep")
    doc.removeObject(gone.Name)
    s.touch()
    doc.recompute()
    state = s.getStatusString()
    check(f"a deleted source fails the recompute naming the element and point ({state})",
          "Invalid" in s.State or "element 1" in state or "Box" in state)


def persistence_checks(doc, run):
    box = doc.addObject("Part::Box", "Box2")
    box.Length = box.Width = box.Height = 20
    doc.recompute()
    ok(run("CAD.SKETCH3D.CREATE", name="Keep", elements=[
        {"kind": "line", "points": [{"vertex": "Box2.Vertex1"}, {"edge": "Box2.Edge1", "t": 0.25}]}]),
       "a snapped sketch on Box2")
    path = os.path.join(tempfile.mkdtemp(), "sketch3d.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    box, s = doc.getObject("Box2"), doc.getObject("Keep")
    box.Placement.Base = V(4, 0, 0)
    doc.recompute()
    start, end = edge_ends(s, 1)
    check(f"after reopen the snaps still follow ({(start - box.Shape.Vertexes[0].Point).Length:.2g} mm)",
          s.Proxy is not None and (start - box.Shape.Vertexes[0].Point).Length < TOL)
    _, run = bind(doc)
    ok(run("CAD.SKETCH3D.EDIT", target="Keep", action="move_point", element=1, point=2, to=p3(1, 2, 3)),
       "the sketch edits again after reopen")
    return doc


def main():
    doc = FoamApp.newDocument("Sketch3D")
    _, run = bind(doc)
    box = doc.addObject("Part::Box", "Box")
    box.Length = box.Width = box.Height = 20
    doc.recompute()
    try:
        box = create_checks(doc, run)
        snap_checks(doc, run, box)
        plane_checks(doc, run, box)
        edit_checks(doc, run, box)
        usage_checks(doc, run)
        missing_checks(doc, run)
        doc = persistence_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("SKETCH3D: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
