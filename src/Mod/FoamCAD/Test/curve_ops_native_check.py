"""Headless native check: CAD.CURVE.CREATE/PROJECT/INTERSECT/BLEND/ANALYZE (SM-12..16).

Through the Facade, on real FoamCAD geometry:

- CREATE: spline through points, spline from poles, polyline, closed
  polyline, spline and polyline through box vertices (parametric: a box edit
  moves them), helix (stock Part::Helix), iso curves on a box face and a
  cylinder; bad requests are refused cleanly;
- PROJECT: along a direction with a partial miss (reported), a full hit,
  along the normal onto a cylinder, a total miss refused; a target edit
  re-projects;
- INTERSECT: body/body (stock Part::Section), face/body, parallel faces
  refused, stations along X with an empty station reported; a body edit
  re-sections;
- BLEND: G2 and G1 bridges between chosen edge ends checked against OCC's
  own tangents and curvature, an impossible G1 at a zero-tangent end, G3 and
  same-end refused; a source edit re-bridges;
- ANALYZE: a circle of radius R, an S-curve with one inflection, a polyline
  with 90 and 45 degree corners, a closed square;
- save, close, reopen: every curve feature recomputes, and edits again.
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


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def pts(*points):
    return [[mm(c) for c in p] for p in points]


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


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def valid(obj):
    return obj is not None and "Invalid" not in obj.State and not obj.Shape.isNull() and obj.Shape.isValid()


def near(a, b, tol=1e-6):
    return (a - b).Length <= tol


def end_point(edge, end):
    return edge.valueAt(edge.FirstParameter if end == "start" else edge.LastParameter)


def tangent(edge, end):
    u = edge.FirstParameter if end == "start" else edge.LastParameter
    d = edge.derivative1At(u)
    return d.normalize()


def curvature(edge, end):
    return edge.curvatureAt(edge.FirstParameter if end == "start" else edge.LastParameter)


def create_checks(doc, run):
    box = made(doc, ok(run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20),
                           height=mm(10)), "box fixture"))
    cyl = made(doc, ok(run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(10),
                           height=mm(20), position=[mm(60), mm(0), mm(0)]), "cylinder fixture"))
    through = [V(0, 0, 0), V(10, 5, 0), V(20, 0, 3), V(30, -5, 0)]
    r = ok(run("CAD.CURVE.CREATE", kind="spline", name="SplinePts",
               points=pts(*[(p.x, p.y, p.z) for p in through])), "spline through points")
    s = made(doc, r)
    check("spline through points is one B-spline edge passing through every point",
          valid(s) and len(s.Shape.Edges) == 1 and type(s.Shape.Edges[0].Curve).__name__ == "BSplineCurve"
          and all(s.Shape.distToShape(Part.Vertex(p))[0] < 1e-6 for p in through))
    r = ok(run("CAD.CURVE.CREATE", kind="spline", name="SCurve", degree=3,
               poles=pts((0, 0, 0), (10, 10, 0), (20, -10, 0), (30, 0, 0))), "spline from poles")
    s = made(doc, r)
    curve = s.Shape.Edges[0].Curve if valid(s) else None
    check("pole spline keeps degree 3 and its 4 poles",
          curve is not None and curve.Degree == 3 and len(curve.getPoles()) == 4)
    poly = made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="Corners",
                            points=pts((0, 0, 0), (10, 0, 0), (10, 10, 0), (20, 20, 0))), "polyline"))
    check("polyline is a stock Part::Polygon with 3 edges",
          valid(poly) and poly.TypeId == "Part::Polygon" and len(poly.Shape.Edges) == 3)
    sq = made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="Square", closed=True,
                          points=pts((0, 0, 50), (10, 0, 50), (10, 10, 50), (0, 10, 50))), "closed polyline"))
    check("closed polyline has 4 edges and a closed wire",
          valid(sq) and len(sq.Shape.Edges) == 4 and sq.Shape.Wires[0].isClosed())
    vrefs = ["Box.Vertex1", "Box.Vertex6", "Box.Vertex8"]
    vs = made(doc, ok(run("CAD.CURVE.CREATE", kind="spline", name="VertexSpline", vertices=vrefs),
                      "spline through box vertices"))
    vp = made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="VertexPoly", vertices=vrefs),
                      "polyline through box vertices"))
    check("vertex curves link the box (parametric)",
          valid(vs) and valid(vp) and box in vs.OutList and box in vp.OutList)
    helix = made(doc, ok(run("CAD.CURVE.CREATE", kind="helix", name="Helix", radius=mm(5), pitch=mm(2),
                             height=mm(10), axis="X", position=pts((0, 40, 0))[0], left_handed=True),
                         "helix"))
    bb = helix.Shape.BoundBox if valid(helix) else None
    check("helix is a stock Part::Helix along X, left-handed, 10 mm long, radius 5",
          bb is not None and helix.TypeId == "Part::Helix" and helix.LocalCoord == "Left-handed"
          and abs(bb.XLength - 10) < 1e-3 and abs(bb.YLength - 10) < 0.1 and abs(bb.ZLength - 10) < 0.1)
    iso = made(doc, ok(run("CAD.CURVE.CREATE", kind="iso", name="IsoBox", face="Box.Face6", direction="u",
                           parameter=0.25), "iso curve on a box face"))
    e = iso.Shape.Edges[0] if valid(iso) else None
    check("box iso curve lies on the top face and spans it (20 mm)",
          e is not None and abs(e.Length - 20) < 1e-6 and abs(e.BoundBox.ZMin - 10) < 1e-9)
    ring = made(doc, ok(run("CAD.CURVE.CREATE", kind="iso", name="IsoCyl", face="Cyl.Face1", direction="v",
                            parameter=0.5), "v iso curve on the cylinder"))
    e = ring.Shape.Edges[0] if valid(ring) else None
    check("cylinder v-iso is a circle of radius 10 at mid height",
          e is not None and type(e.Curve).__name__ == "Circle" and abs(e.Curve.Radius - 10) < 1e-9
          and abs(e.Curve.Center.z - 10) < 1e-9)

    # Bad requests.
    refused(run("CAD.CURVE.CREATE", kind="spline", points=pts((0, 0, 0))), "a one-point spline", "at least 2")
    refused(run("CAD.CURVE.CREATE", kind="spline", degree=3, poles=pts((0, 0, 0), (1, 1, 0), (2, 0, 0))),
            "3 poles for degree 3", "at least 4 poles")
    refused(run("CAD.CURVE.CREATE", kind="spline", points=pts((0, 0, 0), (1, 0, 0)),
                poles=pts((0, 0, 0), (1, 0, 0))), "points and poles together", "exactly one")
    refused(run("CAD.CURVE.CREATE", kind="spline", points=pts((0, 0, 0), (0, 0, 0), (1, 0, 0))),
            "coincident points", "coincide")
    refused(run("CAD.CURVE.CREATE", kind="spline", points=[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]),
            "unit-less points", "quantity")
    refused(run("CAD.CURVE.CREATE", kind="iso", face="Box.Face6", parameter=1.5), "iso parameter 1.5", "parameter must be a number (>= 0, <= 1)")
    refused(run("CAD.CURVE.CREATE", kind="iso", face="Box.Edge1"), "iso on an edge", "Face")
    refused(run("CAD.CURVE.CREATE", kind="helix", radius=mm(5), pitch=mm(0), height=mm(10)), "zero pitch",
            "greater than zero")
    refused(run("CAD.CURVE.CREATE", kind="nurbs"), "an unknown kind", "kind must be one of")
    refused(run("CAD.CURVE.CREATE", kind="spline", vertices=["Box.Vertex99", "Box.Vertex1"]),
            "a missing vertex", "Vertex99")

    # Parametric: the box grows, the vertex curves and the iso curve follow.
    v6_before = box.Shape.Vertexes[5].Point
    ok(run("CAD.FEATURE.SET", object="Box", property="Length", value=mm(40)), "box length edit")
    v6 = box.Shape.Vertexes[5].Point
    check("box vertex 6 moved with the edit", not near(v6, v6_before))
    check("vertex spline and polyline pass through the moved vertex after recompute",
          valid(vs) and valid(vp) and vs.Shape.distToShape(Part.Vertex(v6))[0] < 1e-6
          and vp.Shape.distToShape(Part.Vertex(v6))[0] < 1e-6)
    e = iso.Shape.Edges[0]
    check("box iso curve recomputed on the edited face",
          valid(iso) and (abs(e.Length - 20) < 1e-6 or abs(e.Length - 40) < 1e-6)
          and abs(e.BoundBox.ZMin - 10) < 1e-9 and iso.Shape.BoundBox.XMax > 9.99)
    return box, cyl


def project_checks(doc, run):
    line = made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="Overhang",
                            points=pts((-5, 10, 30), (50, 10, 30))), "projection source (overhangs)"))
    r = ok(run("CAD.CURVE.PROJECT", name="ProjPartial", source="Overhang", targets=["Box.Face6"],
               direction=[0, 0, -1]), "partial projection along -Z")
    p = made(doc, r)
    rep = artifact(r, "curve_projection")
    check("partial projection lies on the top face (z=10) and spans the 40 mm face",
          valid(p) and abs(p.Shape.BoundBox.ZMax - 10) < 1e-6 and abs(p.Shape.BoundBox.XLength - 40) < 1e-4)
    check(f"missed parts are reported (coverage {rep and rep['coverage']}, spans {rep and rep['missed_spans']})",
          rep is not None and 0.6 < rep["coverage"] < 0.85 and len(rep["missed_spans"]) == 2
          and any("misses the targets" in w for w in r.warnings))
    inside = made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="Inside",
                              points=pts((2, 5, 30), (18, 15, 30))), "inside source"))
    r = ok(run("CAD.CURVE.PROJECT", name="ProjFull", source="Inside", targets=["Box"], direction=[0, 0, -1]),
           "full projection onto the whole box")
    rep = artifact(r, "curve_projection")
    check("full projection: coverage 1, no missed span, no warning",
          rep is not None and rep["coverage"] == 1.0 and rep["missed_spans"] == [] and not r.warnings)
    made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="NearCyl",
                     points=pts((75, -5, 5), (75, 5, 15))), "normal-projection source"))
    r = ok(run("CAD.CURVE.PROJECT", name="ProjNormal", source="NearCyl", targets=["Cyl.Face1"], mode="normal"),
           "normal projection onto the cylinder side")
    n = made(doc, r)
    radii = [math.hypot(v.x - 60, v.y) for v in n.Shape.Edges[0].discretize(16)] if valid(n) else []
    check("normal projection lies on the cylinder (radius 10 from its axis)",
          radii and all(abs(x - 10) < 1e-4 for x in radii))
    made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="FarAway",
                     points=pts((300, 300, 30), (310, 300, 30))), "far source"))
    refused(run("CAD.CURVE.PROJECT", source="FarAway", targets=["Box.Face6"], direction="Z"),
            "a projection that misses every face", "misses every target")
    refused(run("CAD.CURVE.PROJECT", source="Overhang", targets=["Box.Edge1"], direction="Z"),
            "an edge as a target", "Face")
    refused(run("CAD.CURVE.PROJECT", source="Overhang", targets=["Box.Face6"]), "direction mode without direction",
            "direction")
    ok(run("CAD.FEATURE.SET", object="Box", property="Height", value=mm(14)), "box height edit")
    full = doc.getObject("ProjFull")
    # BUG-3810 (PLAN-027): a whole-object target keeps the near side only: the top face, not the bottom one too.
    check(f"projected curves follow the raised top face (z=14) ({p.Shape.BoundBox}, {full.Shape.BoundBox})",
          valid(p) and abs(p.Shape.BoundBox.ZMax - 14) < 1e-6 and valid(full)
          and abs(full.Shape.BoundBox.ZMax - 14) < 1e-6 and abs(full.Shape.BoundBox.ZMin - 14) < 1e-6)
    return inside


def intersect_checks(doc, run):
    made(doc, ok(run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Post", radius=mm(4), height=mm(40),
                     position=[mm(10), mm(10), mm(-10)]), "post fixture"))
    sec = made(doc, ok(run("CAD.CURVE.INTERSECT", name="BoxPost", a="Box", b="Post"), "body/body intersection"))
    check("body/body uses stock Part::Section and yields the two post circles",
          valid(sec) and sec.TypeId == "Part::Section"
          and sum(1 for e in sec.Shape.Edges if type(e.Curve).__name__ == "Circle") >= 2)
    fb = made(doc, ok(run("CAD.CURVE.INTERSECT", name="TopPost", a="Box.Face6", b="Post"),
                      "face/body intersection"))
    check("face/body yields the circle on the top face",
          valid(fb) and fb.Shape.Edges and all(abs(e.BoundBox.ZMax - 14) < 1e-6 for e in fb.Shape.Edges))
    made(doc, ok(run("CAD.PRIMITIVE.CREATE", kind="box", name="Lid", length=mm(20), width=mm(20),
                     height=mm(2), position=[mm(0), mm(0), mm(30)]), "lid fixture"))
    refused(run("CAD.CURVE.INTERSECT", a="Box.Face6", b="Lid.Face5"), "parallel faces", "do not intersect")
    refused(run("CAD.CURVE.INTERSECT", a="Box.Face6", b="Box.Face6"), "a face with itself", "same")
    r = ok(run("CAD.CURVE.INTERSECT", kind="stations", name="Stations", target="Box", axis="X",
               stations=[mm(5), mm(15), mm(30), mm(55)]), "stations along X")
    st = made(doc, r)
    rep = artifact(r, "station_sections")
    check(f"stations: 4 edges at each station inside the box, none at 55 mm ({rep and rep['edge_counts']})",
          valid(st) and rep is not None and rep["edge_counts"] == [4, 4, 4, 0] and rep["empty_stations_mm"] == [55.0]
          and any("miss" in w for w in r.warnings))
    refused(run("CAD.CURVE.INTERSECT", kind="stations", target="Box", axis="X", stations=[mm(-50), mm(90)]),
            "stations that all miss", "no station plane")
    refused(run("CAD.CURVE.INTERSECT", kind="stations", target="Box", stations=[5.0]), "unit-less stations",
            "quantity")
    ok(run("CAD.FEATURE.SET", object="Box", property="Length", value=mm(60)), "box length edit to 60")
    check(f"the 55 mm station cuts the lengthened box ({list(st.EdgeCounts)})",
          valid(st) and list(st.EdgeCounts) == [4, 4, 4, 4])


def blend_checks(doc, run):
    made(doc, ok(run("CAD.CURVE.CREATE", kind="spline", name="RailA",
                     points=pts((0, 100, 0), (10, 102, 0), (20, 100, 0))), "rail A"))
    made(doc, ok(run("CAD.CURVE.CREATE", kind="spline", name="RailB",
                     points=pts((40, 120, 5), (50, 118, 5), (60, 120, 5))), "rail B"))
    a, b = doc.getObject("RailA"), doc.getObject("RailB")
    r = ok(run("CAD.CURVE.BLEND", name="Bridge", start="RailA.Edge1", start_end="end",
               end="RailB.Edge1", end_end="start", continuity="G2"), "G2 bridge end -> start")
    br = made(doc, r)
    rep = artifact(r, "curve_blend")
    if valid(br):
        e, ea, eb = br.Shape.Edges[0], a.Shape.Edges[0], b.Shape.Edges[0]
        check("bridge is a Surface::FeatureBlendCurve touching both picked ends",
              br.TypeId == "Surface::FeatureBlendCurve" and near(end_point(e, "start"), end_point(ea, "end"))
              and near(end_point(e, "end"), end_point(eb, "start")))
        check("bridge leaves rail A along its tangent and arrives along rail B's (OCC tangents)",
              (tangent(e, "start") - tangent(ea, "end")).Length < 1e-6
              and (tangent(e, "end") - tangent(eb, "start")).Length < 1e-6)
        check("bridge curvature matches both rails at the joins (OCC curvatureAt)",
              abs(curvature(e, "start") - curvature(ea, "end")) < 1e-6 * max(1, curvature(ea, "end")) + 1e-9
              and abs(curvature(e, "end") - curvature(eb, "start")) < 1e-6 * max(1, curvature(eb, "start")) + 1e-9)
    else:
        check("bridge built", False)
    check(f"blend artifact reports G2 achieved at both ends ({rep and rep['achieved']})",
          rep is not None and rep["achieved"] == ["G2", "G2"])
    r = ok(run("CAD.CURVE.BLEND", name="BridgeRev", start="RailA.Edge1", start_end="start",
               end="RailB.Edge1", end_end="end", continuity=["G1", "G1"], tension=[0.5, 2.0]),
           "G1 bridge start -> end with tension")
    br2 = made(doc, r)
    if valid(br2):
        e, ea, eb = br2.Shape.Edges[0], a.Shape.Edges[0], b.Shape.Edges[0]
        check("reverse bridge leaves backward from rail A's start and arrives backward into rail B's end",
              near(end_point(e, "start"), end_point(ea, "start")) and near(end_point(e, "end"), end_point(eb, "end"))
              and (tangent(e, "start") + tangent(ea, "start")).Length < 1e-6
              and (tangent(e, "end") + tangent(eb, "end")).Length < 1e-6)
    else:
        check("reverse bridge built", False)
    made(doc, ok(run("CAD.CURVE.CREATE", kind="spline", name="Cusp", degree=3,
                     poles=pts((0, 140, 0), (0, 140, 0), (5, 145, 0), (10, 140, 0))),
                 "spline with a repeated first pole"))
    refused(run("CAD.CURVE.BLEND", start="Cusp.Edge1", start_end="start", end="RailB", end_end="end",
                continuity="G1"), "G1 at a zero-tangent end", "impossible")
    refused(run("CAD.CURVE.BLEND", start="RailA", start_end="end", end="RailB", end_end="start", continuity="G3"),
            "G3", "continuity must be one of 'G0', 'G1', 'G2'")
    refused(run("CAD.CURVE.BLEND", start="RailA", start_end="end", end="RailA", end_end="end"),
            "the same edge end twice", "same edge end")
    refused(run("CAD.CURVE.BLEND", start="RailA", end="RailB", end_end="start"), "no start end", "start_end")
    refused(run("CAD.CURVE.BLEND", start="RailA", start_end="middle", end="RailB", end_end="start"),
            "an unknown end", "start_end must be one of 'start', 'end'")
    hb = made(doc, ok(run("CAD.CURVE.BLEND", name="HelixBridge", start="Helix", start_end="end", end="RailA",
                          end_end="start", continuity="G1"), "G1 bridge from the helix end"))
    ok(run("CAD.FEATURE.SET", object="Helix", property="Height", value=mm(12)), "helix height edit")
    helix_end = end_point(doc.getObject("Helix").Shape.Edges[-1], "end")
    check("the bridge re-anchors on the edited helix end (x=12)",
          valid(hb) and abs(helix_end.x - 12) < 1e-6 and near(end_point(hb.Shape.Edges[0], "start"), helix_end, 1e-5))
    return br


def analyze_checks(doc, run, facade):
    sk = made(doc, ok(run("CAD.SKETCH.CREATE", name="RingSketch", plane="XY",
                          position=[mm(0), mm(0), mm(-40)]), "circle sketch"))
    ok(run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", center=[mm(0), mm(0)],
           radius=mm(7)), "circle R7")
    head, undo = facade.head, doc.UndoCount
    r = ok(run("CAD.CURVE.ANALYZE", target=sk.Name), "analyze circle")
    rep = artifact(r, "curve_analysis")
    check(f"circle: min radius 7, no inflection, seam G2 ({rep and rep['min_radius']}, {rep and rep['joins']})",
          rep is not None and abs(rep["min_radius"] - 7) < 1e-9 and rep["inflection_count"] == 0
          and [j["continuity"] for j in rep["joins"]] == ["G2"] and rep["worst_continuity"] == "G2")
    print(f"[INFO] ANALYZE created a Facade revision: {facade.head != head}; "
          f"document undo entries {undo} -> {doc.UndoCount}", flush=True)
    r = ok(run("CAD.CURVE.ANALYZE", target="SCurve", samples=128), "analyze S-curve")
    rep = artifact(r, "curve_analysis")
    pt = rep and rep["edges"][0]["inflections"]
    check(f"S-curve: exactly one inflection, at (15, 0, 0) ({pt})",
          rep is not None and rep["inflection_count"] == 1 and len(pt) == 1
          and math.dist(pt[0], (15, 0, 0)) < 1e-6)
    # Independent: OCC's own curvatureAt, densely sampled.
    edge = doc.getObject("SCurve").Shape.Edges[0]
    u0, u1 = edge.ParameterRange
    k_max = max(edge.curvatureAt(u0 + (u1 - u0) * i / 4000) for i in range(4001))
    check(f"S-curve min radius {rep and rep['min_radius']} matches OCC's densest-sample radius {1 / k_max:.6f}",
          rep is not None and 0 <= 1 / k_max - rep["min_radius"] < 1e-4 * (1 / k_max))
    r = ok(run("CAD.CURVE.ANALYZE", target="Corners"), "analyze polyline")
    rep = artifact(r, "curve_analysis")
    angles = [j["angle_deg"] for j in rep["joins"]] if rep else []
    check(f"polyline: corners 90 and 45 deg, G0, no radius ({angles})",
          rep is not None and len(angles) == 2 and abs(angles[0] - 90) < 1e-6 and abs(angles[1] - 45) < 1e-6
          and all(j["continuity"] == "G0" for j in rep["joins"]) and rep["min_radius"] is None
          and rep["worst_continuity"] == "G0")
    r = ok(run("CAD.CURVE.ANALYZE", target="Square", edges=[1, 2]), "analyze two edges of the square")
    rep = artifact(r, "curve_analysis")
    check("edge subset: one 90 deg join between edges 1 and 2",
          rep is not None and len(rep["joins"]) == 1 and abs(rep["joins"][0]["angle_deg"] - 90) < 1e-6
          and sorted(rep["joins"][0]["edges"]) == [1, 2])
    r = ok(run("CAD.CURVE.ANALYZE", target="Square"), "analyze closed square")
    rep = artifact(r, "curve_analysis")
    check("closed square: four 90 deg joins including the closing one",
          rep is not None and len(rep["joins"]) == 4 and all(abs(j["angle_deg"] - 90) < 1e-6 for j in rep["joins"]))
    r = ok(run("CAD.CURVE.ANALYZE", target="Bridge.Edge1"), "analyze the bridge edge")
    rep = artifact(r, "curve_analysis")
    check("bridge analysis returns a comb sample per sample point",
          rep is not None and len(rep["edges"][0]["comb"]) == 64 and len(rep["edges"][0]["comb"][0]) == 6)
    # M7 D-B044-8: several curves in one call; the join between two objects is reported, edges by name
    made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="LegA", points=pts((0, 0, 80), (10, 0, 80))), "leg A"))
    made(doc, ok(run("CAD.CURVE.CREATE", kind="polyline", name="LegB", points=pts((10, 0, 80), (10, 10, 80))), "leg B"))
    r = ok(run("CAD.CURVE.ANALYZE", target=["LegA", "LegB.Edge1"]), "analyze two curves together")
    rep = artifact(r, "curve_analysis")
    check(f"two curves: one 90 deg join between LegA.Edge1 and LegB.Edge1 ({rep and rep['joins']})",
          rep is not None and len(rep["joins"]) == 1 and abs(rep["joins"][0]["angle_deg"] - 90) < 1e-6
          and sorted(rep["joins"][0]["edges"]) == ["LegA.Edge1", "LegB.Edge1"]
          and [e["edge"] for e in rep["edges"]] == ["LegA.Edge1", "LegB.Edge1"]
          and rep["target"] == ["LegA", "LegB.Edge1"])
    refused(run("CAD.CURVE.ANALYZE", target=["LegA", "LegB"], edges=[1]), "edges with a target list", "edges")
    refused(run("CAD.CURVE.ANALYZE", target="Square", edges=[9]), "a missing edge index", "no edge")
    refused(run("CAD.CURVE.ANALYZE", target="Square.Face1"), "a face reference", "Edge")
    refused(run("CAD.CURVE.ANALYZE", target="Square", samples=2), "two samples", "samples")


def persistence_checks(doc):
    names = ["SplinePts", "SCurve", "VertexSpline", "VertexPoly", "IsoBox", "IsoCyl", "ProjPartial",
             "ProjFull", "ProjNormal", "BoxPost", "TopPost", "Stations", "Bridge", "BridgeRev", "Helix",
             "HelixBridge"]
    path = os.path.join(tempfile.mkdtemp(), "curves.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    for name in names:
        obj = doc.getObject(name)
        if obj is not None:
            obj.touch()
    doc.recompute()
    broken = [n for n in names if not valid(doc.getObject(n))]
    check(f"after save/close/reopen every curve feature recomputes valid (broken: {broken})", not broken)
    proxies = [n for n in names if doc.getObject(n).TypeId == "Part::FeaturePython"]
    check(f"{len(proxies)} FeaturePython curves got their proxy back",
          proxies and all(doc.getObject(n).Proxy is not None for n in proxies))
    facade, run = bind(doc)
    ok(run("CAD.FEATURE.SET", object="Box", property="Height", value=mm(18)), "edit after reopen")
    check("after reopen a target edit still re-projects (z=18) and re-sections",
          abs(doc.getObject("ProjPartial").Shape.BoundBox.ZMax - 18) < 1e-6 and valid(doc.getObject("Stations"))
          and abs(doc.getObject("Stations").Shape.BoundBox.ZMax - 18) < 1e-6)
    return doc


def main():
    doc = FoamApp.newDocument("Curves")
    facade, run = bind(doc)
    try:
        create_checks(doc, run)
        project_checks(doc, run)
        intersect_checks(doc, run)
        blend_checks(doc, run)
        analyze_checks(doc, run, facade)
        doc = persistence_checks(doc)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("CURVE OPS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
