"""Headless native check: CAD.SURFACE.FILL method="filling" (SM-20).

- a four-sided G0 fill of a closed non-planar edge loop (edges given out of
  order), and the same loop through boundary=/wire=;
- a G1 fill closing the hole left by removing a box's fillet face, against the
  neighbouring planar faces: the measured normal angle is small, and smaller
  than the same hole filled G0 only;
- a pass-through point (coordinates -> Part::Vertex) and a free guide edge are met
  within tolerance, and change the surface;
- a support face that does not own its edge, G1 without a support and filling
  keys without method="filling" are refused with the revision unchanged;
- the legacy call still builds the Part.makeFilledFace result;
- a moved boundary source recomputes the fill; save/reopen keeps it parametric;
- the report's overshoot (BUG-183) is ~0 on a fill that stays in its loop's box
  and flags a face reaching far beyond its boundaries;
- BUG-183: a six-sided loop bowed 1 mm out of plane, which the stock default
  (degree 3) balloons 210 mm outside, is rebuilt at degree 2 and fills flat;
  degree=3, asked for, is still honoured (and balloons, the stock behaviour);
- BUG-209: the same loop bowed 0.26 mm is rebuilt at degree 2 with a larger
  approximation budget, so its corners and edges are within 0.01 mm of the fill's
  surface, measured here from the boundary curves' own points (the fill's
  tolerant vertices hide the miss from distToShape); the budget persists through
  save/reopen; at 1 mm no budget meets 0.01 mm and the stock one is restored;
- BUG-182: a loop mixing one line object with three edges of one polyline
  (and a G1 hole with one boundary moved to its own object) fills to a valid
  face through BoundaryCopy links, stays parametric and survives save/reopen.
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
QUAD = [V(0, 0, 0), V(10, 0, 2), V(10, 10, 0), V(0, 10, 2)]


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def session(name):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def subs(link_list):
    """Sub-element names of a PropertyLinkSubList, flattened in order."""
    return [s for _, group in link_list for s in (group if isinstance(group, (list, tuple)) else (group,))]


def report_of(result):
    found = [a.payload for a in result.artifacts if a.kind == "fill_report"]
    return found[0] if found else {"boundaries": [], "guides": [], "points": []}


def polygon(doc, nodes, name="Quad"):
    poly = doc.addObject("Part::Polygon", name)
    poly.Nodes = nodes
    poly.Close = True
    doc.recompute()
    return poly


def holed_box(doc):
    """A 20 mm box with one top edge filleted (r 5), the fillet face removed."""
    box = Part.makeBox(20, 20, 20)
    edge = next(e for e in box.Edges if all(abs(v.Point.z - 20) < 1e-9 and abs(v.Point.x - 20) < 1e-9
                                              for v in e.Vertexes))
    filleted = box.makeFillet(5, [edge])
    shell = Part.Shell([f for f in filleted.Faces if type(f.Surface).__name__ == "Plane"])
    obj = doc.addObject("Part::Feature", "Holed")
    obj.Shape = shell
    doc.recompute()
    s = obj.Shape
    free = []
    for i, e in enumerate(s.Edges):
        owners = [j for j, f in enumerate(s.Faces) if any(e.isSame(x) for x in f.Edges)]
        if len(owners) == 1:
            free.append((i + 1, owners[0] + 1, type(e.Curve).__name__))
    return obj, free


def bowed_edges(doc, bow):
    """A near-planar six-sided loop, one edge bowed `bow` mm out of the x = 0 plane."""
    def feature(name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj

    def spline(name, pts):
        curve = Part.BSplineCurve()
        curve.interpolate([V(*p) for p in pts])
        return feature(name, curve.toShape())

    spline("Bon", [(0, 0, 46), (0, 7.5, 45.75), (0, 15, 45), (0, 22.5, 43.75), (0, 30, 42)])
    spline("Bow", [(0, 30, 42), (bow, 33, 40.5), (bow, 37, 37.5), (0, 40, 34)])
    spline("Wi", [(0, 40, 34), (0, 42, 30), (0, 43, 26), (0, 43, 22)])
    feature("DF", Part.makeLine(V(0, 43, 22), V(0, 43, 5)))
    feature("UF", Part.makeLine(V(0, 43, 5), V(0, 0, 5)))
    feature("CF", Part.makeLine(V(0, 0, 5), V(0, 0, 46)))
    doc.recompute()
    return ["Bon.Edge1", "Bow.Edge1", "Wi.Edge1", "DF.Edge1", "UF.Edge1", "CF.Edge1"]


def strict_gaps(doc, fill, loop):
    """[corner gap, edge gap] in mm: each boundary curve's own ends and 31 inner points
    projected onto the fill's surface (not distToShape, which the tolerant vertices fool)."""
    surface = fill.Shape.Faces[0].Surface
    corner = inner = 0.0
    for ref in loop:
        name, sub = ref.split(".")
        edge = doc.getObject(name).Shape.getElement(sub)
        for k in range(33):
            p = edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / 32)
            d = surface.value(*surface.parameter(p)).distanceToPoint(p)
            if k in (0, 32):
                corner = max(corner, d)
            else:
                inner = max(inner, d)
    return [corner, inner]


def bowed_corners():
    """BUG-209: the degree-2 retry must meet its boundary corners within 0.01 mm."""
    doc, graph, run = session("FillingCorners")
    try:
        loop = bowed_edges(doc, 0.26)
        result = run("CAD.SURFACE.FILL", method="filling", name="Corners", boundaries=loop, tolerance_3d=mm(1e-4))  # OD-10 opens at 0.01; BUG-209 is judged at 1e-4
        rep = report_of(result)
        fill = doc.getObject("Corners") if result.succeeded else None
        gaps = strict_gaps(doc, fill, loop) if fill is not None else [None, None]
        print("  bowed 0.26 mm: settings %s overshoot %s strict gaps %s warnings %s"
              % (rep.get("settings"), rep.get("overshoot_mm"), gaps, result.warnings), flush=True)
        check("BUG-209: the 0.26 mm bowed loop is rebuilt at degree 2 and stays in its box (%s)"
              % rep.get("overshoot_mm"),
              fill is not None and fill.Degree == 2 and "BUG-183" in rep["settings"]["degree_source"]
              and rep["overshoot_mm"][0] <= 0.1)
        check("BUG-209: its corners and edges are within 0.01 mm of the fill, measured from the "
              "boundary curves (corner %s, edge %s mm)" % tuple(gaps),
              fill is not None and max(gaps) <= 0.01 and not [w for w in result.warnings if " off the fill" in w])
        check("BUG-209: the raised budget is persisted and reported (%s/%s, %s)"
              % (fill and fill.MaximumSegments, fill and fill.MaximumDegree,
                 rep.get("settings", {}).get("degree_source")),
              fill is not None and (fill.MaximumSegments, fill.MaximumDegree)
              == (rep["settings"]["max_segments"], rep["settings"]["max_degree"]) != (9, 8)
              and "BUG-209" in rep["settings"]["degree_source"])
        if fill is None:
            return
        path = os.path.join(tempfile.mkdtemp(), "corners.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        fill = doc.getObject("Corners")
        fill.touch()
        doc.recompute()
        again = strict_gaps(doc, fill, loop)
        check("BUG-209: reopened and recomputed, the corners still meet (%s mm)" % again,
              "Invalid" not in fill.State and max(again) <= 0.01)
    finally:
        FoamApp.closeDocument(doc.Name)


def bowed_loop():
    """BUG-183: a near-planar six-sided loop, one edge bowed 1 mm out of the x = 0 plane."""
    doc, graph, run = session("FillingBowed")
    try:
        loop = bowed_edges(doc, 1)
        result = run("CAD.SURFACE.FILL", method="filling", name="Bowed", boundaries=loop, tolerance_3d=mm(1e-4))  # OD-10, as above
        rep = report_of(result)
        over = rep.get("overshoot_mm", [None, None])
        print("  bowed default: settings %s overshoot %s area %s" % (rep.get("settings"), over, rep.get("area_mm2")),
              flush=True)
        check("BUG-183: the ballooned default is rebuilt at degree 2 (%s)" % (result.message or "ok"),
              result.succeeded and rep["settings"]["degree"] == 2 and "BUG-183" in rep["settings"].get("degree_source", "")
              and doc.getObject("Bowed").Degree == 2)
        check("BUG-183: it stays within its boundaries' box (overshoot %s mm, the bow is 1 mm), no balloon "
              "warning" % over, over[0] is not None and over[0] <= 0.1
              and not [w for w in result.warnings if "ballooned" in w])
        gaps = [round(b["max_gap_mm"], 6) for b in rep["boundaries"]]
        check("BUG-183: area within 1 %% of the planar loop's 1606 mm^2 (%s)" % rep.get("area_mm2"),
              result.succeeded and abs(rep["area_mm2"] / 1606.0 - 1) <= 0.01)
        # Degree 2 misses the two kinked corners by ~0.2 mm (degree 3: 0.06 mm,
        # ballooned) and no approximation budget up to 100/14 meets 0.01 mm
        # (BUG-209); the miss is the kernel's and must be reported, not hidden.
        check("every boundary gap above 0.01 mm is warned about (%s)" % gaps,
              all(b["max_gap_mm"] <= 0.01 or [w for w in result.warnings if b["edge"] + " is" in w]
                  for b in rep["boundaries"]))
        bowed = doc.getObject("Bowed")
        check("BUG-209: no budget met the corners, so the stock one is restored and that is reported (%s)"
              % rep["settings"].get("degree_source"),
              (bowed.MaximumSegments, bowed.MaximumDegree) == (9, 8)
              and (rep["settings"]["max_segments"], rep["settings"]["max_degree"]) == (9, 8)
              and "no budget" in rep["settings"]["degree_source"])
        asked = run("CAD.SURFACE.FILL", method="filling", name="BowedD3", boundaries=loop, degree=3, tolerance_3d=mm(1e-4))  # OD-10, as above
        arep = report_of(asked)
        print("  bowed degree=3: overshoot %s area %s warnings %s"
              % (arep.get("overshoot_mm"), arep.get("area_mm2"), asked.warnings), flush=True)
        check("an explicit degree=3 is honoured and its balloon is still flagged (%s)" % arep.get("overshoot_mm"),
              asked.succeeded and arep["settings"]["degree"] == 3 and arep["settings"].get("degree_source", "") == "request"
              and [w for w in asked.warnings if "ballooned" in w])
    finally:
        FoamApp.closeDocument(doc.Name)


def mixed_polyline():
    """BUG-182: boundaries mixing shared-vertex joints (one polyline) with coincident ones."""
    import Surface  # noqa: F401, PLC0415

    doc, graph, run = session("FillingMixed")
    try:
        line = doc.addObject("Part::Polygon", "DoorL")
        line.Nodes = [V(0, 43, 5), V(100, 43, 5)]
        poly = doc.addObject("Part::Polygon", "UnderP")
        poly.Nodes = [V(100, 43, 5), V(100, 0, 5), V(0, 0, 5), V(0, 43, 5)]
        doc.recompute()
        stock = doc.addObject("Surface::Filling", "Stock")
        stock.BoundaryEdges = [(line, "Edge1"), (poly, "Edge1"), (poly, "Edge2"), (poly, "Edge3")]
        doc.recompute()
        print("  stock Surface::Filling on the same links: valid %s area %.3f (BUG-182 upstream)"
              % (stock.Shape.isValid(), stock.Shape.Area), flush=True)
        doc.removeObject("Stock")
        result = run("CAD.SURFACE.FILL", method="filling", name="Under",
                     boundaries=["DoorL.Edge1", "UnderP.Edge1", "UnderP.Edge2", "UnderP.Edge3"])
        rep = report_of(result)
        fill = doc.getObject(result.created[-1].identifier) if result.succeeded else None
        print("  mixed: %s copies %s area %s" % (result.message, rep.get("boundary_copies"), rep.get("area_mm2")),
              flush=True)
        check("BUG-182: line + three polyline edges fill to one valid face (%s)" % (result.message or "ok"),
              fill is not None and fill.Shape.isValid() and abs(fill.Shape.Area - 4300) < 1e-3)
        check("BUG-182: only the polyline's three edges are linked through copies (%s)" % rep.get("boundary_copies"),
              len(rep.get("boundary_copies", [])) == 3
              and all(c.split(" <- ")[1].startswith("UnderP.") for c in rep.get("boundary_copies", []))
              and fill.BoundaryEdges[0][0].Name == "DoorL")
        check("BUG-182: the fill is the last created object, after its copies (%s)"
              % [c.identifier for c in result.created],
              result.succeeded and result.created[-1].identifier == "Under" and len(result.created) == 4)
        if fill is None:
            check("BUG-182: the parametric and save/reopen checks need the fill; it was refused", False)
            return
        poly.Nodes = [V(100, 43, 5), V(100, 0, 9), V(0, 0, 9), V(0, 43, 5)]
        doc.recompute()
        edge = poly.Shape.Edges[1]
        miss = max(fill.Shape.distToShape(Part.Vertex(edge.valueAt(edge.FirstParameter + t * (
            edge.LastParameter - edge.FirstParameter))))[0] for t in (0.0, 0.3, 0.7, 1.0))
        check("BUG-182: moving the polyline recomputes the fill through the copies (valid %s, miss %.2g mm)"
              % (fill.Shape.isValid(), miss), fill.Shape.isValid() and miss <= 0.01)
        path = os.path.join(tempfile.mkdtemp(), "mixed.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        poly, fill = doc.getObject("UnderP"), doc.getObject("Under")
        poly.Nodes = [V(100, 43, 5), V(100, 0, 5), V(0, 0, 5), V(0, 43, 5)]
        doc.recompute()
        check("BUG-182: reopened, editing the polyline regenerates a valid flat fill (area %.3f)" % fill.Shape.Area,
              "Invalid" not in fill.State and fill.Shape.isValid() and abs(fill.Shape.Area - 4300) < 1e-3)
    finally:
        FoamApp.closeDocument(doc.Name)

    # G1 hole with one arc boundary moved to its own object: the supported
    # edges are linked through copies of their faces.
    doc, graph, run = session("FillingMixedG1")
    try:
        holed, free = holed_box(doc)
        arc_edge = next(e for e, _, c in free if c == "Circle")
        loose = doc.addObject("Part::Feature", "LooseArc")
        loose.Shape = holed.Shape.Edges[arc_edge - 1].copy()
        doc.recompute()
        g1 = [{"edge": "Holed.Edge%d" % e, "continuity": "G1", "support": "Holed.Face%d" % f}
              if c == "Line" else ("LooseArc.Edge1" if e == arc_edge else "Holed.Edge%d" % e) for e, f, c in free]
        result = run("CAD.SURFACE.FILL", method="filling", name="G1Mixed", boundaries=g1)
        rep = report_of(result)
        angles = [b.get("max_normal_angle_deg") for b in rep["boundaries"] if b["continuity"] == "G1"]
        patch = doc.getObject("G1Mixed") if result.succeeded else None
        print("  mixed G1: %s copies %s angles %s" % (result.message, rep.get("boundary_copies"), angles), flush=True)
        check("BUG-182: the mixed G1 hole fills valid through face copies, G1 within 0.5 deg (%s)" % angles,
              patch is not None and patch.Shape.isValid() and len(angles) == 2 and max(angles) <= 0.5
              and any("Holed.Face" in c for c in rep.get("boundary_copies", []))
              and abs(patch.Shape.Area - math.pi * 5 / 2 * 20) < 0.02 * math.pi * 5 / 2 * 20)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    doc, graph, run = session("Filling")
    try:
        quad = polygon(doc, QUAD)
        # 1. Four-sided G0 fill, edges out of order.
        result = run("CAD.SURFACE.FILL", method="filling", name="Quad4",
                     boundaries=["Quad.Edge1", "Quad.Edge3", "Quad.Edge2", "Quad.Edge4"])
        check("four-sided G0 fill commits (%s)" % (result.message or "ok"), result.succeeded)
        fill = doc.getObject(result.created[0].identifier) if result.succeeded else None
        check("it is a Surface::Filling with one valid face",
              fill is not None and fill.TypeId == "Surface::Filling" and len(fill.Shape.Faces) == 1
              and fill.Shape.isValid())
        rep = report_of(result)
        print("  report: %s" % rep, flush=True)
        check("the boundary was chained into a consecutive loop (%s)" % subs(fill.BoundaryEdges),
              fill is not None and subs(fill.BoundaryEdges) == ["Edge1", "Edge2", "Edge3", "Edge4"])
        check("four boundaries reported, every sampled gap <= 0.01 mm (%s)"
              % [round(b["max_gap_mm"], 6) for b in rep["boundaries"]],
              len(rep["boundaries"]) == 4 and all(b["max_gap_mm"] <= 0.01 and b["samples"] >= 33
                                                  for b in rep["boundaries"]))
        check("default settings are reported (%s)" % rep.get("settings"),
              rep.get("settings", {}).get("degree") == 3 and rep["settings"]["max_segments"] == 9
              and rep["settings"].get("degree_source", "") == "default")
        over = rep.get("overshoot_mm", [None, None])
        check("overshoot is reported and ~0 for a fill inside its loop's box (%s)" % over,
              over[0] is not None and over[0] < 0.01 and over[1] > 10
              and not [w for w in result.warnings if "ballooned" in w])
        from foamcad.cad.filling import _BULGE_WARN, overshoot  # noqa: PLC0415
        loop = Part.makePlane(10, 10).Edges
        big = Part.makePlane(100, 100, V(-45, -45, 0))
        far = overshoot(big, loop)
        check("a face reaching far beyond its boundaries is flagged (%s)" % far,
              abs(far[0] - 45) < 1e-6 and far[0] > _BULGE_WARN * far[1])
        unconstrained_z = fill.Shape.Faces[0].valueAt(*fill.Shape.Faces[0].Surface.parameter(V(5, 5, 1))).z \
            if fill else None

        wired = run("CAD.SURFACE.FILL", method="filling", boundary="Quad", name="QuadWire")
        check("boundary=/wire= form fills the same loop (%s)" % (wired.message or "ok"),
              wired.succeeded and abs(doc.getObject(wired.created[0].identifier).Shape.Area
                                      - fill.Shape.Area) < 1e-6)

        # 2. Pass-through point and settings.
        result = run("CAD.SURFACE.FILL", method="filling", name="Pointed", boundaries=["Quad.Edge1", "Quad.Edge2",
                     "Quad.Edge3", "Quad.Edge4"], points=[[mm(5), mm(5), mm(4)]], degree=3,
                     points_on_curve=20, iterations=3, max_degree=9, max_segments=12,
                     tolerance_3d=mm(0.0001), tolerance_g1=Quantity(0.5, "deg"), tolerance_g2=0.1)
        check("point-constrained fill commits (%s)" % (result.message or "ok"), result.succeeded)
        rep = report_of(result)
        pointed = doc.getObject(result.created[-1].identifier) if result.succeeded else None
        dist = rep["points"][0]["distance_mm"] if rep["points"] else None
        check("the fill passes within 0.01 mm of the point (%s mm)" % dist, dist is not None and dist <= 0.01)
        check("the point is a persisted Part::Vertex link (%s)" % [result.created],
              pointed is not None and pointed.Points and pointed.Points[0][0].TypeId == "Part::Vertex")
        check("settings were applied (%s)" % rep.get("settings"),
              pointed is not None and (pointed.PointsOnCurve, pointed.Iterations, pointed.MaximumDegree,
                                       pointed.MaximumSegments) == (20, 3, 9, 12)
              and abs(math.degrees(pointed.TolAngular) - 0.5) < 1e-9)
        check("the point moved the surface (unconstrained z %.3f at the centre)" % (unconstrained_z or 0),
              unconstrained_z is not None and abs(unconstrained_z - 4) > 1.0)

        # 3. Free guide edge.
        guide = doc.addObject("Part::Line", "Guide")
        guide.X1, guide.Y1, guide.Z1, guide.X2, guide.Y2, guide.Z2 = 2, 5, 3, 8, 5, 3
        doc.recompute()
        result = run("CAD.SURFACE.FILL", method="filling", name="Guided",
                     boundaries=["Quad.Edge1", "Quad.Edge2", "Quad.Edge3", "Quad.Edge4"], guides=["Guide.Edge1"])
        rep = report_of(result)
        gap = rep["guides"][0]["max_gap_mm"] if rep["guides"] else None
        check("a free guide edge is followed within 0.01 mm (%s, %s)" % (result.message or "ok", gap),
              result.succeeded and gap is not None and gap <= 0.01)

        # 4. Refusals leave the revision unchanged.
        for label, params, needle in (
            ("filling keys without method", dict(boundary="Quad", degree=4), "need method"),
            ("G1 without support", dict(method="filling", boundaries=[
                {"edge": "Quad.Edge1", "continuity": "G1"}, "Quad.Edge2", "Quad.Edge3", "Quad.Edge4"]),
             "needs a support face"),
            ("open boundary", dict(method="filling", boundaries=["Quad.Edge1", "Quad.Edge2"]), "not closed"),
        ):
            head = graph.head
            refused = run("CAD.SURFACE.FILL", **params)
            check("%s is refused (%s)" % (label, refused.message),
                  not refused.succeeded and needle in refused.message and graph.head == head)

        # 5. Legacy call is unchanged.
        expected = Part.makeFilledFace(quad.Shape.Wires[0].Edges)
        legacy = run("CAD.SURFACE.FILL", boundary="Quad", name="Legacy")
        obj = doc.getObject(legacy.created[0].identifier) if legacy.succeeded else None
        check("legacy call commits a Part::Feature (%s)" % (legacy.message or "ok"),
              obj is not None and obj.TypeId == "Part::Feature")
        check("legacy result equals Part.makeFilledFace (area %.9f vs %.9f)"
              % (obj.Shape.Area if obj else -1, expected.Area),
              obj is not None and abs(obj.Shape.Area - expected.Area) < 1e-9
              and obj.Shape.BoundBox.isInside(expected.BoundBox.Center)
              and len(obj.Shape.Faces[0].Surface.getPoles()) == len(expected.Surface.getPoles())
              and not [a for a in legacy.artifacts if a.kind == "fill_report"])

        # 6. Parametric update when a boundary source moves.
        before = fill.Shape.BoundBox.ZMax
        quad.Nodes = [QUAD[0], QUAD[1], V(10, 10, 6), QUAD[3]]
        doc.recompute()
        moved = fill.Shape
        corner = moved.distToShape(Part.Vertex(V(10, 10, 6)))[0]
        check("moving a boundary corner recomputes the fill (ZMax %.3f -> %.3f, corner %.2g mm)"
              % (before, moved.BoundBox.ZMax, corner),
              "Invalid" not in fill.State and moved.isValid() and moved.BoundBox.ZMax > before + 3
              and corner <= 1e-6)
        check("the recomputed fill still meets the moved edge",
              max(moved.distToShape(Part.Vertex(quad.Shape.Edges[1].valueAt(t)))[0]
                  for t in (0.25, 0.5, 0.75)) <= 0.01)

        # 7. Save / reopen.
        area = fill.Shape.Area
        names = fill.Name, pointed.Name
        path = os.path.join(tempfile.mkdtemp(), "filling.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        fill, pointed = doc.getObject(names[0]), doc.getObject(names[1])
        fill.touch()
        pointed.touch()
        doc.recompute()
        check("reopened: the fill recomputes to the same area (%.6f vs %.6f)" % (fill.Shape.Area, area),
              "Invalid" not in fill.State and abs(fill.Shape.Area - area) < 1e-6)
        check("reopened: links and orders persisted",
              subs(fill.BoundaryEdges) == ["Edge1", "Edge2", "Edge3", "Edge4"]
              and list(fill.BoundaryOrder) == [0, 0, 0, 0] and pointed.Points[0][0].TypeId == "Part::Vertex")
        doc.getObject("Quad").Nodes = QUAD
        doc.recompute()
        check("reopened: editing the source again regenerates (ZMax %.3f, originally %.3f)"
              % (fill.Shape.BoundBox.ZMax, before), abs(fill.Shape.BoundBox.ZMax - before) < 1e-6)
    finally:
        FoamApp.closeDocument(doc.Name)

    # G1 against neighbouring faces.
    doc, graph, run = session("FillingG1")
    try:
        holed, free = holed_box(doc)
        print("  free edges (edge, owner face, curve): %s" % free, flush=True)
        check("the fixture has a four-edge hole (two lines, two arcs)",
              len(free) == 4 and sorted(c for _, _, c in free) == ["Circle", "Circle", "Line", "Line"])
        g1 = [{"edge": "Holed.Edge%d" % e, "continuity": "G1", "support": "Holed.Face%d" % f}
              if c == "Line" else "Holed.Edge%d" % e for e, f, c in free]
        result = run("CAD.SURFACE.FILL", method="filling", name="G1Patch", boundaries=g1)
        check("G1 fill commits (%s)" % (result.message or "ok"), result.succeeded)
        rep = report_of(result)
        print("  G1 report: %s" % rep["boundaries"], flush=True)
        angles = [b["max_normal_angle_deg"] for b in rep["boundaries"] if b["continuity"] == "G1"]
        check("G1 boundaries meet their support within 0.5 deg (%s)" % angles,
              len(angles) == 2 and max(angles) <= 0.5)
        check("G1 boundaries are within 0.01 mm (%s)" % [b["max_gap_mm"] for b in rep["boundaries"]],
              all(b["max_gap_mm"] <= 0.01 for b in rep["boundaries"]))
        patch = doc.getObject(result.created[0].identifier) if result.succeeded else None
        check("the G1 patch area is near the removed quarter cylinder (%.3f vs %.3f)"
              % (patch.Shape.Area if patch else -1, math.pi * 5 / 2 * 20),
              patch is not None and abs(patch.Shape.Area - math.pi * 5 / 2 * 20) < 0.02 * math.pi * 5 / 2 * 20)

        # The same supports at G0 order: the angle is measured, and it is large.
        g0 = [dict(item, continuity="G0") if isinstance(item, dict) else item for item in g1]
        result = run("CAD.SURFACE.FILL", method="filling", name="G0Patch", boundaries=g0)
        g0_angles = [b["max_normal_angle_deg"] for b in report_of(result)["boundaries"]
                     if "max_normal_angle_deg" in b]
        check("the G0 fill of the same hole is measured worse, above the 0.5 deg G1 limit (%s deg)" % g0_angles,
              result.succeeded and len(g0_angles) == 2 and min(g0_angles) > 2 * max(angles or [0]) and
              min(g0_angles) > 0.5)
        check("the G0 fill warns about the angle only where G1 was asked (none here)",
              not [w for w in result.warnings if "deg" in w])

        # Rejection: a support face that does not own the edge.
        line_edge, owner, _ = next(x for x in free if x[2] == "Line")
        other = next(f for f in range(1, len(holed.Shape.Faces) + 1) if f != owner)
        bad = [dict(item, support="Holed.Face%d" % other) if isinstance(item, dict)
               and item["edge"] == "Holed.Edge%d" % line_edge else item for item in g1]
        head = graph.head
        refused = run("CAD.SURFACE.FILL", method="filling", name="Bad", boundaries=bad)
        check("a support face that does not own the edge is refused (%s)" % refused.message,
              not refused.succeeded and "does not own" in refused.message and graph.head == head)
    finally:
        FoamApp.closeDocument(doc.Name)

    bowed_loop()
    bowed_corners()
    mixed_polyline()
    print("SURFACE FILLING: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
