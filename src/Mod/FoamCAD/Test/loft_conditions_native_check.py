"""Headless native check: CAD.LOFT start/end conditions and guides (SM-22).

Conditions (spike SM-22a's construction):
- normal at both ends of a circle -> offset ellipse -> circle loft: a valid
  capped solid that leaves and meets the end sections along their plane
  normals (independently: the side face's normal is perpendicular to the
  section normal along both seams), where a stock Part::Loft is ~30 deg off;
  every source section lies on the loft;
- tangent to a cone frustum whose top rim is the first section: the seam is
  G1 by CAD.SURFACE.CONTINUITY (section 12.1: 0.01 mm, 0.5 deg), the fused
  cone + loft is valid; the feature is parametric (cone edit, weight edit,
  a section pulled off the face fails loudly), survives save/reopen and one
  undo step removes it;
- tangent from an open section on a doubly curved patch edge (solid false).

Guides: open sections + guide curves through the SM-21 Gordon engine.
Plain lofts are unchanged and max_degree still reaches Part::Loft.

Refusals leave the revision and document unchanged.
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
OP = "CAD.LOFT"


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def circle(z, r, centre=(0, 0)):
    return Part.Wire([Part.Circle(V(centre[0], centre[1], z), V(0, 0, 1), r).toShape()])


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def report_of(result, kind="loft_conditions"):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def far(shape, edges, n=65):
    worst = 0.0
    for e in edges:
        a, b = e.ParameterRange
        for i in range(n):
            worst = max(worst, shape.distToShape(Part.Vertex(e.valueAt(a + (b - a) * i / (n - 1))))[0])
    return worst


def side_face(shape):
    return [f for f in shape.Faces if f.Surface.TypeId != "Part::GeomPlane"][0]


def side_index(shape):
    return [i for i, f in enumerate(shape.Faces, 1) if f.Surface.TypeId != "Part::GeomPlane"][0]


def normal_seam_angle(shape, z, n=97):
    """Largest angle (deg) between the side face's tangent plane and the z axis on the z seam."""
    worst = 0.0
    for f in shape.Faces:
        if f.Surface.TypeId == "Part::GeomPlane":
            continue
        u0, u1, v0, v1 = f.ParameterRange
        for v in (v0, v1):
            for i in range(n):
                u = u0 + (u1 - u0) * i / (n - 1)
                if abs(f.valueAt(u, v).z - z) > 1e-6:
                    continue
                worst = max(worst, math.degrees(math.asin(min(1.0, abs(f.normalAt(u, v).z)))))
    return worst


def condition_checks():
    doc, graph, run = session("LoftConditions")
    try:
        mid = Part.Wire([Part.Ellipse(V(5, 0, 60), 30, 15).toShape()])
        for name, wire in (("S0", circle(0, 20)), ("S1", mid), ("S2", circle(120, 10))):
            feature(doc, name, wire)
        doc.recompute()
        sections = ["S0", "S1", "S2"]

        stock = run(OP, name="Stock", sections=sections)
        stock_obj = made(doc, stock)
        stock_angle = normal_seam_angle(stock_obj.Shape, 0.0) if stock_obj else -1
        check("plain CAD.LOFT is still a Part::Loft (%s)" % (stock.message or "ok"),
              stock_obj is not None and stock_obj.TypeId == "Part::Loft")

        head, undo = graph.head, doc.UndoCount
        r = run(OP, name="Normal", sections=sections, start="normal", end={"condition": "normal"})
        obj = made(doc, r)
        rep = report_of(r)
        shape = obj.Shape if obj else Part.Shape()
        check("normal at both ends commits a ConditionedLoft (%s)" % (r.message or "ok"),
              r.succeeded and obj is not None and type(getattr(obj, "Proxy", None)).__name__
              == "ConditionedLoftFeature")
        check("one valid capped solid, 3 faces, positive volume (%.1f mm3)" % shape.Volume,
              shape.isValid() and len(shape.Solids) == 1 and len(shape.Faces) == 3 and shape.Volume > 0)
        print("  report: poles %s, fit %.3g mm, seams %s, attempts %d"
              % (rep.get("poles"), rep.get("section_fit_mm", -1), rep.get("seams"),
                 len(rep.get("attempts", []))), flush=True)
        a0, a1 = normal_seam_angle(shape, 0.0), normal_seam_angle(shape, 120.0)
        check("independent: the side face is tangent to the section normal on both seams "
              "(%.2g / %.2g deg; stock Part::Loft %.1f deg)" % (a0, a1, stock_angle),
              a0 <= 1e-3 and a1 <= 1e-3 and stock_angle > 10)
        fit = far(shape, [doc.getObject(n).Shape.Edges[0] for n in sections])
        check("every source section lies on the loft within 0.01 mm (%.3g)" % fit, fit <= 0.01)
        check("report seams match the properties (start %.2g, end %.2g deg)"
              % (float(obj.StartAngle), float(obj.EndAngle)) if obj else "report seams",
              obj is not None and rep.get("seams", {}).get("start", {}).get("condition") == "normal"
              and float(obj.StartAngle) <= 1e-6 and float(obj.EndAngle) <= 1e-6 and obj.Poles == rep.get("poles"))
        check("a revision and one undo entry were added; sections hidden",
              graph.head != head and doc.UndoCount == undo + 1
              and all(not doc.getObject(n).Visibility for n in sections))

        heavy = run(OP, name="Heavy", sections=sections, start={"condition": "normal", "weight": 2.0},
                    end="g0", solid=False)
        hobj = made(doc, heavy)
        check("weight 2 with a free end gives a different open surface (%s)" % (heavy.message or "ok"),
              hobj is not None and len(hobj.Shape.Faces) == 1 and not hobj.Shape.Solids
              and abs(hobj.Shape.Area - side_face(shape).Area) > 1.0)
    finally:
        FoamApp.closeDocument(doc.Name)


def tangent_checks():
    doc, graph, run = session("LoftTangent")
    try:
        cone = doc.addObject("Part::Cone", "Cone")
        cone.Radius1, cone.Radius2, cone.Height = 30, 20, 30
        cone.Placement.Base = V(0, 0, -30)
        for name, wire in (("T0", circle(0, 20)), ("T1", circle(60, 12)), ("T2", circle(100, 15))):
            feature(doc, name, wire)
        doc.recompute()
        conic = [i for i, f in enumerate(cone.Shape.Faces, 1) if f.Surface.TypeId == "Part::GeomCone"][0]
        face = "Cone.Face%d" % conic
        sections = ["T0", "T1", "T2"]

        stock = made(doc, run(OP, name="Stock", sections=sections))
        r = run(OP, name="Tangent", sections=sections, start={"condition": "tangent", "face": face})
        obj = made(doc, r)
        rep = report_of(r)
        seam = rep.get("seams", {}).get("start", {})
        check("tangent start commits (%s); report poles %s, seam %.3g deg / %.3g mm"
              % (r.message or "ok", rep.get("poles"), seam.get("max_angle_deg", -1), seam.get("max_gap_mm", -1)),
              r.succeeded and obj is not None and obj.Shape.isValid() and len(obj.Shape.Solids) == 1
              and seam.get("max_angle_deg", 9) <= 0.5 and seam.get("max_gap_mm", 9) <= 0.01)

        def continuity(name):
            c = run("CAD.SURFACE.CONTINUITY", first=face, second="%s.Face%d" % (name, side_index(
                doc.getObject(name).Shape)))
            return report_of(c, "surface_continuity_report")

        cr = continuity("Tangent")
        g0, g1 = cr.get("g0", {}), cr.get("g1", {})
        check("independent CAD.SURFACE.CONTINUITY: G0 %s (%.3g mm), G1 %s (%.3g deg)"
              % (g0.get("status"), g0.get("max_gap_mm") or -1, g1.get("status"), g1.get("max_angle_deg") or -1),
              g0.get("status") == "pass" and g1.get("status") == "pass")
        sr = continuity("Stock")
        check("the stock Part::Loft on the same sections fails G1 there (%s, %.3g deg)"
              % (sr.get("g1", {}).get("status"), sr.get("g1", {}).get("max_angle_deg") or -1),
              sr.get("g1", {}).get("status") == "fail")
        fused = cone.Shape.fuse(obj.Shape)
        check("cone + loft fuse to one valid solid", fused.isValid() and len(fused.Solids) == 1)

        # Parametric: a steeper cone changes the tangent direction.
        before = obj.Shape.copy()
        cone.Radius1 = 40
        doc.recompute()
        moved = abs(obj.Shape.Volume - before.Volume)
        check("editing the cone re-runs the tangent (volume change %.1f mm3, seam %.3g deg)"
              % (moved, float(obj.StartAngle)),
              "Invalid" not in obj.State and moved > 1.0 and float(obj.StartAngle) <= 0.5)
        weighted = obj.Shape.Volume
        obj.StartWeight = 2.0
        doc.recompute()
        check("StartWeight 2 recomputes the loft, still tangent (volume %.1f -> %.1f, seam %.3g deg)"
              % (weighted, obj.Shape.Volume, float(obj.StartAngle)),
              "Invalid" not in obj.State and abs(obj.Shape.Volume - weighted) > 1.0
              and float(obj.StartAngle) <= 0.5)
        cone.Radius2 = 21
        doc.recompute()
        check("a section pulled off the face fails the loft loudly (state %s)" % list(obj.State),
              "Invalid" in obj.State or "Error" in str(obj.State))
        cone.Radius2 = 20
        doc.recompute()
        check("restoring the face recovers the loft", "Invalid" not in obj.State and obj.Shape.isValid())

        volume = obj.Shape.Volume
        path = os.path.join(tempfile.mkdtemp(), "loft_conditions.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        obj = doc.getObject("Tangent")
        obj.touch()
        doc.recompute()
        check("reopened: recomputes to the same volume (%.6f vs %.6f)" % (obj.Shape.Volume, volume),
              "Invalid" not in obj.State and abs(obj.Shape.Volume - volume) < 1e-6)
        check("reopened: condition, face link, weight and tolerance persisted",
              obj.Start == "Tangent" and obj.End == "G0" and obj.StartFace[0].Name == "Cone"
              and list(obj.StartFace[1]) == ["Face%d" % conic] and obj.StartWeight == 2.0
              and abs(float(obj.Tolerance) - 0.01) < 1e-12 and [s.Name for s in obj.Sections] == sections)
    finally:
        FoamApp.closeDocument(doc.Name)

    doc, graph, run = session("LoftTangentUndo")
    try:
        cone = doc.addObject("Part::Cone", "Cone")
        cone.Radius1, cone.Radius2, cone.Height = 30, 20, 30
        cone.Placement.Base = V(0, 0, -30)
        for name, wire in (("T0", circle(0, 20)), ("T1", circle(60, 12))):
            feature(doc, name, wire)
        feature(doc, "Line", Part.Wire([Part.LineSegment(V(0, 0, 0), V(10, 0, 0)).toShape()]))
        feature(doc, "Line2", Part.Wire([Part.LineSegment(V(0, 5, 20), V(10, 5, 20)).toShape()]))
        feature(doc, "Far", circle(5, 20))
        doc.recompute()
        conic = [i for i, f in enumerate(cone.Shape.Faces, 1) if f.Surface.TypeId == "Part::GeomCone"][0]
        face = "Cone.Face%d" % conic
        count = len(doc.Objects)
        r = run(OP, name="Undone", sections=["T0", "T1"], start={"condition": "tangent", "face": face})
        doc.undo()
        check("one undo removes the conditioned loft (%s)" % (r.message or "ok"),
              r.succeeded and doc.getObject("Undone") is None and len(doc.Objects) == count)

        def refused(label, needle, **params):
            head, n = graph.head, len(doc.Objects)
            res = run(OP, name="Bad", **params)
            check("%s is refused (%s)" % (label, res.message),
                  not res.succeeded and needle in (res.message or "") and graph.head == head
                  and len(doc.Objects) == n)

        refused("a tangent face the section is not on", "off its face",
                sections=["Far", "T1"], start={"condition": "tangent", "face": face})
        refused("tangent without a face", "face is required for tangent",
                sections=["T0", "T1"], start="tangent")
        refused("an edge as the tangent face", "is not a face of Cone",
                sections=["T0", "T1"], start={"condition": "tangent", "face": "Cone.Edge1"})
        refused("normal on a straight section", "has no plane",
                sections=["Line", "Line2"], start="normal", solid=False)
        refused("ruled with a condition", "ruled do not apply with start/end",
                sections=["T0", "T1"], start="normal", ruled=True)
        refused("tolerance on a plain loft", "applies to guides or start/end conditions only",
                sections=["T0", "T1"], tolerance=mm(0.1))
        refused("an unknown condition", "end must be one of", sections=["T0", "T1"], end="g2")
        refused("a zero weight", "weight must be positive", sections=["T0", "T1"],
                start={"condition": "normal", "weight": 0})
    finally:
        FoamApp.closeDocument(doc.Name)


def open_tangent_checks():
    doc, graph, run = session("LoftOpen")
    try:
        grid = [[V(x, y, 5 * math.sin(x / 15.0) + 0.02 * y * y - 20) for y in (-40, -25, -10, 0)]
                for x in (-30, -10, 10, 30)]
        patch = Part.BSplineSurface()
        patch.interpolate(grid)
        feature(doc, "Patch", patch.toShape())
        feature(doc, "E0", Part.Wire([patch.vIso(patch.bounds()[3]).toShape()]))
        c1, c2 = Part.BSplineCurve(), Part.BSplineCurve()
        c1.interpolate([V(x, 30, 10 + 4 * math.cos(x / 12.0)) for x in range(-30, 31, 10)])
        c2.interpolate([V(x, 60, 5 + 0.01 * x * x) for x in range(-30, 31, 10)])
        feature(doc, "E1", Part.Wire([c1.toShape()]))
        feature(doc, "E2", Part.Wire([c2.toShape()]))
        doc.recompute()
        r = run(OP, name="OpenTangent", sections=["E0", "E1", "E2"], solid=False,
                start={"condition": "tangent", "face": "Patch.Face1"})
        obj = made(doc, r)
        c = run("CAD.SURFACE.CONTINUITY", first="Patch.Face1", second="OpenTangent.Face1")
        cr = report_of(c, "surface_continuity_report")
        check("open sections leave a doubly curved patch tangentially (%s): G0 %s, G1 %s (%.3g deg)"
              % (r.message or "ok", cr.get("g0", {}).get("status"), cr.get("g1", {}).get("status"),
                 cr.get("g1", {}).get("max_angle_deg") or -1),
              obj is not None and len(obj.Shape.Faces) == 1 and obj.Shape.isValid()
              and cr.get("g0", {}).get("status") == "pass" and cr.get("g1", {}).get("status") == "pass")
        head, n = graph.head, len(doc.Objects)
        bad = run(OP, name="Bad", sections=["E0", "E1", "E2"], start={"condition": "tangent",
                                                                      "face": "Patch.Face1"})
        check("solid with open sections is refused (%s)" % bad.message,
              not bad.succeeded and "solid needs closed sections" in (bad.message or "")
              and graph.head == head and len(doc.Objects) == n)
    finally:
        FoamApp.closeDocument(doc.Name)


def z(x, y):
    return 20 * math.sin(x / 50) * math.cos(y / 40)


def spline(points):
    c = Part.BSplineCurve()
    c.interpolate(points)
    return c.toShape()


def guide_checks():
    doc, graph, run = session("LoftGuides")
    try:
        ys, xs = (0, 40, 80, 120), (0, 100, 200)
        for y in ys:
            feature(doc, "P%d" % y, spline([V(200 * k / 40, y, z(200 * k / 40, y)) for k in range(41)]))
        for x in xs:
            feature(doc, "G%d" % x, spline([V(x, 120 * k / 40, z(x, 120 * k / 40)) for k in range(41)]))
        feature(doc, "C0", circle(0, 10))
        feature(doc, "C1", circle(30, 10))
        doc.recompute()
        sections = ["P%d" % y for y in ys]
        guides = ["G%d" % x for x in xs]
        r = run(OP, name="Guided", sections=sections, guides=guides)
        obj = made(doc, r)
        rep = report_of(r, "network_report")
        dists = [i["max_distance_mm"] for i in rep.get("profiles", []) + rep.get("guides", [])]
        check("sections + guides make a Gordon loft through every curve (%s, worst %.3g mm)"
              % (r.message or "ok", max(dists or [-1])),
              obj is not None and type(getattr(obj, "Proxy", None)).__name__ == "NetworkSurfaceFeature"
              and rep.get("method") == "gordon" and len(dists) == 7 and max(dists) <= 0.01
              and obj.Shape.isValid() and len(obj.Shape.Faces) == 1)
        measured = far(obj.Shape, [doc.getObject(n).Shape.Edges[0] for n in sections + guides], 33)
        check("independent: every section and guide lies on it (%.3g mm)" % measured, measured <= 0.01)

        def refused(label, needle, **params):
            head, n = graph.head, len(doc.Objects)
            res = run(OP, name="Bad", **params)
            check("%s is refused (%s)" % (label, res.message),
                  not res.succeeded and needle in (res.message or "") and graph.head == head
                  and len(doc.Objects) == n)

        refused("guides with solid", "solid do not apply with guides", sections=sections, guides=guides,
                solid=True)
        refused("guides with closed sections", "is closed", sections=["C0", "C1"], guides=guides)
        refused("guides with an end condition", "end do not apply with guides", sections=sections,
                guides=guides, end="normal")

        r = run(OP, name="Degree9", sections=["C0", "C1"], max_degree=9)
        d = made(doc, r)
        check("max_degree still reaches Part::Loft (ISSUE-31): MaxDegree %s" % (d.MaxDegree if d else None),
              d is not None and d.TypeId == "Part::Loft" and d.MaxDegree == 9)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    condition_checks()
    tangent_checks()
    open_tangent_checks()
    guide_checks()
    print("LOFT CONDITIONS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
