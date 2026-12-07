"""Headless native check: CAD.SURFACE.NETWORK (SM-21).

Gordon path (profiles + guides) on the analytic network
z = 20 sin(x/50) cos(y/40), 4 profiles x 5 guides, sent out of order with
half the curves reversed:
- one valid B-spline face that meets every input curve within tolerance and
  passes through every crossing; the report covers every curve;
- a tolerance tighter than the fit warns; samples changes the fit;
- the feature is parametric: replacing the sources recomputes it, and
  save/reopen keeps it parametric;
- one undo step removes it.
- BUG-213: a guide just past the profiles' start, and arcs across their
  circle's 0/2pi seam, get their true crossing parameters and commit.

Boundary path (boundaries) through Surface::GeomFillSurface: 4 edges with
each fill_type (coons on cubic edges), 3 edges and 2 edges; coons on lines
fills through cubic copies of the lines (BUG-136).

Refusals leave the revision unchanged: a guide that misses a profile, one
family only, both modes, keys of the other mode, a bad fill_type, five
boundaries, a face reference and a multi-edge object without an edge name.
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
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
OP = "CAD.SURFACE.NETWORK"
YS = (0, 40, 80, 120)
XS = (0, 50, 100, 150, 200)


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def z(x, y, amp=20.0):
    return amp * math.sin(x / 50) * math.cos(y / 40)


def spline(points):
    c = Part.BSplineCurve()
    c.interpolate(points)
    return c.toShape()


def profile_shape(y, amp=20.0, flip=False, dz=0.0):
    pts = [V(x, y, z(x, y, amp) + dz) for x in [200 * k / 40 for k in range(41)]]
    return spline(pts[::-1] if flip else pts)


def guide_shape(x, amp=20.0, flip=False, dz=0.0):
    pts = [V(x, y, z(x, y, amp) + dz) for y in [120 * k / 40 for k in range(41)]]
    return spline(pts[::-1] if flip else pts)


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
    found = [a.payload for a in result.artifacts if a.kind == "network_report"]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def far(shape, edges, n=33):
    """Largest distance from points along *edges* to *shape*."""
    worst = 0.0
    for e in edges:
        a, b = e.ParameterRange
        for i in range(n):
            worst = max(worst, shape.distToShape(Part.Vertex(e.valueAt(a + (b - a) * i / (n - 1))))[0])
    return worst


def gordon_checks():
    doc, graph, run = session("Network")
    try:
        # Out of order, odd ones reversed.
        for k, y in enumerate((80, 0, 120, 40)):
            feature(doc, "P%d" % y, profile_shape(y, flip=bool(k % 2)))
        for k, x in enumerate((150, 0, 200, 50, 100)):
            feature(doc, "G%d" % x, guide_shape(x, flip=bool(k % 2)))
        doc.recompute()
        profiles = ["P80", "P0", "P120", "P40"]
        guides = ["G150", "G0.Edge1", "G200", "G50", "G100"]

        head, undo = graph.head, doc.UndoCount
        result = run(OP, name="Gordon", profiles=profiles, guides=guides)
        check("Gordon network commits (%s)" % (result.message or "ok"), result.succeeded)
        net = made(doc, result)
        shape = net.Shape if net else Part.Shape()
        check("one valid B-spline face",
              net is not None and len(shape.Faces) == 1 and shape.isValid()
              and type(shape.Faces[0].Surface).__name__ == "BSplineSurface")
        rep = report_of(result)
        print("  report: method %s, degrees %s x %s, poles %s x %s, crossing gap %.3g mm"
              % (rep.get("method"), rep.get("u_degree"), rep.get("v_degree"), rep.get("u_poles"),
                 rep.get("v_poles"), rep.get("max_crossing_gap_mm", -1)), flush=True)
        dists = [r["max_distance_mm"] for r in rep.get("profiles", []) + rep.get("guides", [])]
        # u follows the first profile sent (P80, +x), v the guide at its start (G0, sent -y):
        # guides sort G0..G200 and profiles P120..P0.
        check("report covers 4 profiles and 5 guides, sorted, each within 0.01 mm (worst %.3g)"
              % max(dists or [-1]),
              [r["curve"] for r in rep.get("profiles", [])]
              == ["P120.Edge1", "P80.Edge1", "P40.Edge1", "P0.Edge1"]
              and [r["curve"] for r in rep.get("guides", [])]
              == ["G0.Edge1", "G50.Edge1", "G100.Edge1", "G150.Edge1", "G200.Edge1"]
              and len(dists) == 9 and max(dists) <= 0.01)
        flips = ([r["reversed"] for r in rep.get("profiles", [])], [r["reversed"] for r in rep.get("guides", [])])
        check("reversed is relative to the first curve of each family (%s, %s)" % flips,
              flips == ([False, False, True, True], [False, False, True, True, True]))
        src = [doc.getObject(n.split(".")[0]).Shape.Edges[0] for n in profiles + guides]
        measured = far(shape, src)
        check("independent check: every input curve lies on the surface within 0.01 mm (%.3g)" % measured,
              measured <= 0.01)
        cross = max(shape.distToShape(Part.Vertex(V(x, y, z(x, y))))[0] for x in XS for y in YS)
        check("the surface passes through all 20 crossings (worst %.3g mm)" % cross, cross <= 1e-3)
        mid = shape.distToShape(Part.Vertex(V(125, 60, z(125, 60))))[0]
        check("between the curves it stays near the analytic surface (%.3f mm at (125, 60))" % mid,
              mid <= 0.1)
        check("no warnings at the default tolerance (%s)" % result.warnings, not result.warnings)
        check("a revision and one undo entry were added",
              graph.head != head and doc.UndoCount == undo + 1)

        tight = run(OP, name="Tight", profiles=profiles, guides=guides, samples=2, tolerance=mm(1e-5))
        rt = report_of(tight)
        worst2 = max(r["max_distance_mm"] for r in rt.get("profiles", []) + rt.get("guides", [])) if rt else -1
        check("samples 2 with tolerance 1e-5 mm commits and warns per curve (%d warnings, worst %.3g mm)"
              % (len(tight.warnings), worst2),
              tight.succeeded and rt.get("samples_per_span") == 2 and len(tight.warnings) >= 1
              and all("raise samples" in w for w in tight.warnings) and worst2 > max(dists or [1]))

        # Parametric: a taller network replaces every source.
        for y in YS:
            doc.getObject("P%d" % y).Shape = profile_shape(y, amp=30.0)
        for x in XS:
            doc.getObject("G%d" % x).Shape = guide_shape(x, amp=30.0)
        doc.recompute()
        moved = net.Shape
        peak = moved.distToShape(Part.Vertex(V(50, 0, z(50, 0, 30.0))))[0]
        check("replacing the sources recomputes the surface (ZMax %.3f -> %.3f, new crossing %.2g mm)"
              % (shape.BoundBox.ZMax, moved.BoundBox.ZMax, peak),
              "Invalid" not in net.State and moved.isValid() and moved.BoundBox.ZMax > shape.BoundBox.ZMax + 5
              and peak <= 1e-3)

        net.Samples = 16
        doc.recompute()
        check("the Samples property re-fits the surface (%d u poles)"
              % len(net.Shape.Faces[0].Surface.getPoles()),
              "Invalid" not in net.State and len(net.Shape.Faces[0].Surface.getPoles()) > rep.get("u_poles", 99))

        # Save / reopen.
        area = net.Shape.Area
        path = os.path.join(tempfile.mkdtemp(), "network.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        net = doc.getObject("Gordon")
        net.touch()
        doc.recompute()
        check("reopened: the surface recomputes to the same area (%.6f vs %.6f)" % (net.Shape.Area, area),
              "Invalid" not in net.State and abs(net.Shape.Area - area) < 1e-6)
        check("reopened: links, samples and tolerance persisted",
              [o.Name for o, _ in net.Profiles] == ["P80", "P0", "P120", "P40"]
              and net.Samples == 16 and abs(float(net.Tolerance) - 0.01) < 1e-12)
        for y in YS:
            doc.getObject("P%d" % y).Shape = profile_shape(y)
        for x in XS:
            doc.getObject("G%d" % x).Shape = guide_shape(x)
        doc.recompute()
        back = net.Shape.distToShape(Part.Vertex(V(50, 0, z(50, 0))))[0]
        check("reopened: editing the sources again regenerates (crossing %.2g mm)" % back,
              "Invalid" not in net.State and back <= 1e-3)
    finally:
        FoamApp.closeDocument(doc.Name)

    # Undo and refusals on a fresh document.
    doc, graph, run = session("NetworkUndo")
    try:
        for y in YS:
            feature(doc, "P%d" % y, profile_shape(y))
        for x in XS:
            feature(doc, "G%d" % x, guide_shape(x))
        feature(doc, "Lifted", guide_shape(100, dz=1.0))
        feature(doc, "Box", Part.makeBox(5, 5, 5))
        doc.recompute()
        profiles = ["P%d" % y for y in YS]
        guides = ["G%d" % x for x in XS]
        count = len(doc.Objects)
        result = run(OP, name="Undone", profiles=profiles, guides=guides)
        doc.undo()
        check("one undo removes the network surface",
              result.succeeded and doc.getObject("Undone") is None and len(doc.Objects) == count)

        def refused(label, needle, **params):
            head, n = graph.head, len(doc.Objects)
            r = run(OP, name="Bad", **params)
            check("%s is refused (%s)" % (label, r.message),
                  not r.succeeded and needle in (r.message or "") and graph.head == head
                  and len(doc.Objects) == n)

        refused("a guide 1 mm off the network", "misses guide Lifted",
                profiles=profiles, guides=["G0", "G50", "Lifted", "G150", "G200"])
        refused("one profile only", "at least 2 profiles", profiles=["P0"], guides=guides)
        refused("both modes", "not both", boundaries=["P0", "P120", "G0", "G200"], profiles=profiles,
                guides=guides)
        refused("fill_type on a Gordon network", "fill_type applies to boundaries only",
                profiles=profiles, guides=guides, fill_type="coons")
        refused("samples 1", "samples must be an integer", profiles=profiles, guides=guides, samples=1)
        refused("a face reference", "is not an edge of Box", profiles=["Box.Face1", "P40"], guides=guides)
        refused("a multi-edge object without an edge name", "Box has 12 edges", profiles=["Box", "P40"],
                guides=guides)
    finally:
        FoamApp.closeDocument(doc.Name)


def semicircle(y, r=50.0):
    """A cubic B-spline through a half circle in the plane at y, from (r, y, 0) over the top."""
    return spline([V(r * math.cos(math.pi * k / 20), y, r * math.sin(math.pi * k / 20)) for k in range(21)])


def seam_arc(y, r=50.0):
    """An arc of a circle about the y axis across the circle's 0/2pi seam (edge parameters
    1.5pi..2.5pi), so its middle sits at edge parameter 2pi."""
    circle = Part.Circle(V(0, y, 0), V(0, 1, 0), r)
    return Part.ArcOfCircle(circle, 1.5 * math.pi, 2.5 * math.pi).toShape()


def line_y(x, z_, length=100.0, dz=0.0):
    return Part.LineSegment(V(x, 0, z_), V(x, length, z_ + dz)).toShape()


def end_crossing_checks():
    """BUG-213: a crossing at a curve end, or past a periodic curve's seam, gets its own parameter."""
    doc, graph, run = session("NetworkEnds")
    try:
        # Half-circle B-spline profiles; the guide at their start passes through H0's start and
        # 1e-4 mm past H100's start along its tangent (well inside the 0.01 mm tolerance).
        # Curve.parameter() of that point finds no foot near the start and returned the far side
        # of the curve (normalized ~1), so the network was refused as "out of order".
        for y in (0, 100):
            feature(doc, "H%d" % y, semicircle(y))
        feature(doc, "HG0", line_y(50.0, 0.0, dz=-1e-4))
        feature(doc, "HG1", line_y(0.0, 50.0))
        feature(doc, "HG2", line_y(-50.0, 0.0))
        doc.recompute()
        result = run(OP, name="EndCross", profiles=["H0", "H100"], guides=["HG0", "HG1", "HG2"])
        check("BUG-213: a guide 1e-4 mm past the profiles' start commits (%s)" % (result.message or "ok"),
              result.succeeded)
        rep = report_of(result)
        net = made(doc, result)
        if net is not None:
            edges = [doc.getObject(n).Shape.Edges[0] for n in ("H0", "H100", "HG0", "HG1", "HG2")]
            worst = far(net.Shape, edges)
            check("BUG-213: the end-crossing surface meets every curve within 0.01 mm (%.3g), guides at "
                  "u %s" % (worst, [round(g["u"], 4) for g in rep.get("guides", [])]),
                  worst <= 0.01 and [g["curve"] for g in rep["guides"]] == ["HG0.Edge1", "HG1.Edge1", "HG2.Edge1"])
        else:
            check("BUG-213: the end-crossing surface meets every curve within 0.01 mm (no surface)", False)

        # Arc profiles over the circle's 0/2pi seam: the middle crossing sits at edge parameter 2pi,
        # which Curve.parameter() returns as 0 (clamped to the start before the fix).
        arc = seam_arc(0)
        for y in (0, 100):
            feature(doc, "A%d" % y, seam_arc(y))
        for k, t in enumerate((1.5 * math.pi, 2.0 * math.pi, 2.5 * math.pi)):
            p = arc.valueAt(t)
            feature(doc, "AG%d" % k, line_y(p.x, p.z))
        doc.recompute()
        result = run(OP, name="SeamCross", profiles=["A0", "A100"], guides=["AG0", "AG1", "AG2"])
        check("BUG-213: arc profiles across the circle seam commit (%s)" % (result.message or "ok"),
              result.succeeded)
        net = made(doc, result)
        if net is not None:
            edges = [doc.getObject(n).Shape.Edges[0] for n in ("A0", "A100", "AG0", "AG1", "AG2")]
            worst = far(net.Shape, edges)
            check("BUG-213: the seam-arc surface meets every curve within 0.01 mm (%.3g)" % worst,
                  worst <= 0.01)
        else:
            check("BUG-213: the seam-arc surface meets every curve within 0.01 mm (no surface)", False)
    finally:
        FoamApp.closeDocument(doc.Name)


def cubic_loop(doc):
    """Four cubic B-spline edges round a non-planar quad (coons needs degree >= 3)."""
    corners = [V(0, 0, 30), V(10, 0, 32), V(10, 10, 30), V(0, 10, 32)]
    names = []
    for i, a in enumerate(corners):
        b = corners[(i + 1) % 4]
        c = Part.BSplineCurve()
        c.interpolate([a, (a + b) * 0.5 + V(0, 0, 1), b])
        c.increaseDegree(3)
        names.append(feature(doc, "Cubic%d" % i, c.toShape()).Name)
    return names


def boundary_checks():
    doc, graph, run = session("NetworkFill")
    try:
        quad = doc.addObject("Part::Polygon", "Quad")
        quad.Nodes = [V(0, 0, 0), V(10, 0, 2), V(10, 10, 0), V(0, 10, 2)]
        quad.Close = True
        tri = doc.addObject("Part::Polygon", "Tri")
        tri.Nodes = [V(0, 0, 10), V(10, 0, 12), V(5, 8, 10)]
        tri.Close = True
        feature(doc, "ArcA", Part.Arc(V(0, 0, 20), V(5, 0, 23), V(10, 0, 20)).toShape())
        feature(doc, "ArcB", Part.Arc(V(0, 10, 20), V(5, 10, 18), V(10, 10, 20)).toShape())
        cubic = cubic_loop(doc)
        doc.recompute()
        quad_edges = ["Quad.Edge%d" % i for i in (1, 2, 3, 4)]
        areas = {}
        for kind, edges in (("coons", cubic), ("stretch", quad_edges), ("curved", quad_edges)):
            r = run(OP, name="Quad_" + kind, boundaries=edges, fill_type=kind)
            obj = made(doc, r)
            ok = r.succeeded and obj is not None and obj.TypeId == "Surface::GeomFillSurface"
            ok = ok and obj.Shape.isValid() and len(obj.Shape.Faces) == 1
            loop = quad.Shape.Edges if edges is quad_edges else [doc.getObject(n).Shape.Edges[0] for n in edges]
            gap = far(obj.Shape, loop, 9) if ok else -1
            areas[kind] = obj.Shape.Area if ok else -1
            rep = report_of(r)
            check("4 boundaries, fill_type %s: valid GeomFill face on the loop (gap %.2g mm, %s)"
                  % (kind, gap, r.message or "ok"),
                  ok and 0 <= gap <= 1e-6 and rep.get("method") == "geomfill" and rep.get("fill_type") == kind
                  and obj.FillType == {"coons": "Coons", "stretch": "Stretched", "curved": "Curved"}[kind])
        print("  areas by fill_type: %s" % areas, flush=True)
        r = run(OP, name="Tri3", boundaries=["Tri.Edge1", "Tri.Edge2", "Tri.Edge3"])
        obj = made(doc, r)
        check("3 boundaries fill a triangle (default stretch, %s)" % (r.message or "ok"),
              obj is not None and obj.Shape.isValid() and far(obj.Shape, tri.Shape.Edges, 9) <= 1e-6
              and report_of(r).get("fill_type") == "stretch")
        r = run(OP, name="Two", boundaries=["ArcA", "ArcB"])
        obj = made(doc, r)
        arcs = [doc.getObject("ArcA").Shape.Edges[0], doc.getObject("ArcB").Shape.Edges[0]]
        gap = far(obj.Shape, arcs, 9) if obj is not None else -1
        check("2 boundaries span two arcs (gap %.2g mm, %s)" % (gap, r.message or "ok"),
              obj is not None and obj.Shape.isValid() and 0 <= gap <= 1e-3)

        quad.Nodes = [V(0, 0, 0), V(10, 0, 2), V(10, 10, 6), V(0, 10, 2)]
        doc.recompute()
        fill = doc.getObject("Quad_stretch")
        check("moving a boundary corner recomputes the fill",
              fill is not None and fill.Shape.isValid()
              and fill.Shape.distToShape(Part.Vertex(V(10, 10, 6)))[0] <= 1e-6)

        def refused(label, needle, **params):
            head = graph.head
            r = run(OP, name="Bad", **params)
            check("%s is refused (%s)" % (label, r.message),
                  not r.succeeded and needle in (r.message or "") and graph.head == head)

        r = run(OP, name="QuadCoonsLow", boundaries=quad_edges, fill_type="coons")
        obj = made(doc, r)
        ok = r.succeeded and obj is not None and obj.Shape.isValid() and len(obj.Shape.Faces) == 1
        gap = far(obj.Shape, quad.Shape.Edges, 9) if ok else -1
        check("coons on straight edges (BUG-136) fills through cubic copies (gap %.2g mm, %s)"
              % (gap, r.message or "ok"), ok and 0 <= gap <= 1e-6)
        refused("fill_type 'smooth'", "fill_type must be one of", boundaries=quad_edges, fill_type="smooth")
        refused("five boundaries", "boundaries must be a list of 2 to 4", boundaries=quad_edges + ["ArcA"])
        refused("one boundary", "boundaries must be a list of 2 to 4", boundaries=["ArcA"])
        refused("samples on a boundary fill", "samples applies to profiles", boundaries=quad_edges, samples=8)
        refused("Edge9 of a 4-edge polygon", "is not an edge of Quad", boundaries=["Quad.Edge9", "ArcA"])
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    gordon_checks()
    end_crossing_checks()
    boundary_checks()
    print("SURFACE NETWORK: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
