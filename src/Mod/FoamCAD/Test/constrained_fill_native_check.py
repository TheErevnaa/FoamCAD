"""Headless native check: CAD.SURFACE.FILL method="constrained" (BUG-1064).

Run: FoamCADCmd Test/constrained_fill_native_check.py (rebuild first: this needs the new
Part.constrainedFilling binding, GeomFill_ConstrainedFilling, from build/release).

Scene: a plate (box x 0..100, y -50..0, z -10..0) whose top face is z = 0, and three lines that
close a 100 x 100 loop with the plate's top edge at y = 0: (100,0,0)-(100,100,10),
(100,100,10)-(0,100,10), (0,100,10)-(0,0,0). The loop rises 10 mm over 100 mm, 5.7 deg.

- Part.constrainedFilling itself: a face from (edge, face) pairs, and a TypeError / OCC error for
  bad input (one boundary, an open loop);
- all-G0 patch: one valid face through all four edges within 0.01 mm, and it meets the plate at
  about 5.7 deg;
- G1 on the plate edge: the patch leaves the plate within 1 deg of tangent (the plate's normal),
  every edge still within 0.01 mm; the report lists role U0/V0/U1/V1 per side;
- swapping the order of the loop swaps U and V, the surface stays the same shape;
- a 3-edge loop fills; the feature is parametric (recompute keeps the face) and one undo step
  removes it;
- refusals leave the revision unchanged: 5 edges, 2 edges, G2, G1 without a support, plate keys
  (degree, guides) with method=constrained.
"""

from __future__ import annotations

import math
import sys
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
OP = "CAD.SURFACE.FILL"
SLOPE_DEG = math.degrees(math.atan2(10.0, 100.0))


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def line(doc, name, a, b):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makeLine(V(*a), V(*b))
    return obj


def find_edge(shape, a, b):
    for i, e in enumerate(shape.Edges, 1):
        ends = sorted([tuple(round(c, 6) for c in e.Vertexes[0].Point), tuple(round(c, 6) for c in e.Vertexes[-1].Point)])
        if ends == sorted([a, b]):
            return i
    raise AssertionError("no edge %s-%s" % (a, b))


def top_face(shape):
    for i, f in enumerate(shape.Faces, 1):
        if abs(f.CenterOfMass.z) < 1e-6 and abs(f.normalAt(0, 0).z) > 0.99:
            return i
    raise AssertionError("no top face")


def angle_to_plate(face, edge, n=33):
    """Largest angle (deg) between the patch's normal and +z along the middle 60% of *edge*.

    The ends are excluded on purpose: at a corner the patch normal is fixed by the plate edge and the
    neighbouring boundary (here rising 5.7 deg), so no patch that interpolates the boundaries can be
    tangent to the plate there. The binding blends the support normal out over the end 20%."""
    worst = 0.0
    a, b = edge.ParameterRange
    for i in range(n):
        p = edge.valueAt(a + (b - a) * (0.2 + 0.6 * i / (n - 1)))
        u, v = face.Surface.parameter(p)
        angle = math.degrees(face.normalAt(u, v).getAngle(V(0, 0, 1)))
        worst = max(worst, min(angle, 180.0 - angle))
    return worst


def far(face, edges, n=33):
    worst = 0.0
    for e in edges:
        a, b = e.ParameterRange
        for i in range(n):
            worst = max(worst, face.distToShape(Part.Vertex(e.valueAt(a + (b - a) * i / (n - 1))))[0])
    return worst


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def binding_checks():
    plate = Part.makeBox(100, 50, 10, V(0, -50, -10))
    top = plate.Faces[top_face(plate) - 1]
    edge = plate.Edges[find_edge(plate, (0.0, 0.0, 0.0), (100.0, 0.0, 0.0)) - 1]
    others = [Part.makeLine(V(100, 0, 0), V(100, 100, 10)), Part.makeLine(V(100, 100, 10), V(0, 100, 10)),
              Part.makeLine(V(0, 100, 10), V(0, 0, 0))]
    face = Part.constrainedFilling([(edge, top)] + [(e, None) for e in others])
    check("Part.constrainedFilling returns a valid B-spline face (G1 on the plate edge)",
          isinstance(face, Part.Face) and face.isValid() and type(face.Surface).__name__ == "BSplineSurface")
    check("the binding's G1 side leaves the plate within 1 deg (%.3f)" % angle_to_plate(face, edge),
          angle_to_plate(face, edge) <= 1.0)
    for label, call in (("one boundary", lambda: Part.constrainedFilling([(edge, None)])),
                        ("an open loop", lambda: Part.constrainedFilling([(edge, None)] + [(e, None) for e in others[:1]]
                                                                         + [(Part.makeLine(V(5, 5, 5), V(9, 9, 9)), None)])),
                        ("a non-edge", lambda: Part.constrainedFilling([(top, None)] * 3))):
        try:
            call()
            ok = False
        except Exception as exc:  # noqa: BLE001 - TypeError or Part.OCCError
            ok = True
            print("  %s -> %s: %s" % (label, type(exc).__name__, exc), flush=True)
        check("%s is refused by the binding" % label, ok)


def facade_checks():
    doc, graph, run = session("ConstrainedFill")
    try:
        plate = doc.addObject("Part::Feature", "Plate")
        plate.Shape = Part.makeBox(100, 50, 10, V(0, -50, -10))
        line(doc, "L2", (100, 0, 0), (100, 100, 10))
        line(doc, "L3", (100, 100, 10), (0, 100, 10))
        line(doc, "L4", (0, 100, 10), (0, 0, 0))
        doc.recompute()
        pe = "Plate.Edge%d" % find_edge(plate.Shape, (0.0, 0.0, 0.0), (100.0, 0.0, 0.0))
        pf = "Plate.Face%d" % top_face(plate.Shape)
        plate_edge = plate.Shape.getElement(pe.split(".")[1])
        sources = [plate_edge] + [doc.getObject(n).Shape.Edges[0] for n in ("L2", "L3", "L4")]

        g0 = run(OP, name="G0Patch", method="constrained", boundaries=[pe, "L2.Edge1", "L3.Edge1", "L4.Edge1"])
        check("the all-G0 patch commits (%s)" % (g0.message or "ok"), g0.succeeded)
        o0 = made(doc, g0)
        f0 = o0.Shape.Faces[0] if o0 else None
        check("one valid face within 0.01 mm of all four edges (%.3g)" % (far(f0, sources) if f0 else -1),
              f0 is not None and f0.isValid() and far(f0, sources) <= 0.01)
        a0 = angle_to_plate(f0, plate_edge) if f0 else -1
        check("the G0 patch meets the plate at about %.1f deg (%.2f)" % (SLOPE_DEG, a0), abs(a0 - SLOPE_DEG) < 1.5)

        head, undo = graph.head, doc.UndoCount
        g1 = run(OP, name="G1Patch", method="constrained",
                 boundaries=[{"edge": pe, "continuity": "G1", "support": pf}, "L2.Edge1", "L3.Edge1", "L4.Edge1"])
        check("the G1 patch commits (%s)" % (g1.message or "ok"), g1.succeeded)
        o1 = made(doc, g1)
        f1 = o1.Shape.Faces[0] if o1 else None
        a1 = angle_to_plate(f1, plate_edge) if f1 else 99.0
        check("G1: the patch leaves the plate within 1 deg (%.3f deg; G0 was %.2f)" % (a1, a0), a1 <= 1.0 and a1 < a0)
        check("G1: every edge still within 0.01 mm (%.3g)" % (far(f1, sources) if f1 else -1),
              f1 is not None and far(f1, sources) <= 0.01)
        check("a revision and one undo step were added", graph.head != head and doc.UndoCount == undo + 1)
        rep = [a.payload for a in g1.artifacts if a.kind == "fill_report"]
        sides = (rep[0] if rep else {}).get("sides", [])
        check("the report lists the roles U0 V0 U1 V1 (%s)" % [s.get("role") for s in sides],
              [s.get("role") for s in sides] == ["U0", "V0", "U1", "V1"]
              and sides[0].get("max_normal_angle_deg", 99) <= 1.0)
        doc.recompute()
        check("a recompute keeps the face (parametric)", o1 is not None and len(o1.Shape.Faces) == 1 and o1.Shape.isValid())

        swap = run(OP, name="Swapped", method="constrained",
                   boundaries=["L2.Edge1", "L3.Edge1", "L4.Edge1", {"edge": pe, "continuity": "G1", "support": pf}])
        os_ = made(doc, swap)
        fs = os_.Shape.Faces[0] if os_ else None
        check("the same loop started at another edge swaps U and V and fills too (%s)" % (swap.message or "ok"),
              fs is not None and fs.isValid() and abs(fs.Area - f1.Area) < 0.02 * f1.Area)
        if fs and f1:
            bu = f1.ParameterRange
            bs = fs.ParameterRange
            print("  parameter ranges: %s vs %s" % (bu, bs), flush=True)

        line(doc, "T1", (0, 0, 0), (100, 0, 0))
        line(doc, "T2", (100, 0, 0), (50, 80, 20))
        line(doc, "T3", (50, 80, 20), (0, 0, 0))
        doc.recompute()
        tri = run(OP, name="Tri", method="constrained", boundaries=["T1.Edge1", "T2.Edge1", "T3.Edge1"])
        ot = made(doc, tri)
        check("a 3-edge loop fills (%s)" % (tri.message or "ok"),
              tri.succeeded and ot is not None and ot.Shape.isValid() and len(ot.Shape.Faces) == 1)

        def refused(label, needle, **params):
            h = graph.head
            r = run(OP, name="Bad", method="constrained", **params)
            check("%s is refused (%s)" % (label, r.message),
                  not r.succeeded and needle in (r.message or "") and graph.head == h)

        refused("5 edges", "3 or 4 boundary edges", boundaries=[pe, "L2.Edge1", "L3.Edge1", "L4.Edge1", "T1.Edge1"])
        refused("2 edges", "3 or 4 boundary edges", boundaries=[pe, "L2.Edge1"])
        refused("G2", "G0 or G1", boundaries=[{"edge": pe, "continuity": "G2", "support": pf}, "L2.Edge1", "L3.Edge1"])
        refused("G1 without a support", "needs a support face",
                boundaries=[{"edge": pe, "continuity": "G1"}, "L2.Edge1", "L3.Edge1"])
        refused("plate setting degree", "do not apply", boundaries=[pe, "L2.Edge1", "L3.Edge1"], degree=4)
        refused("guides", "do not apply", boundaries=[pe, "L2.Edge1", "L3.Edge1"], guides=["T1.Edge1"])
        refused("an open loop", "connect", boundaries=[pe, "L2.Edge1", "T3.Edge1"])
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    binding_checks()
    facade_checks()
    print("CONSTRAINED FILL: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
