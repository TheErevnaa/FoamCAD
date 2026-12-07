# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SURFACE.CONTINUITY (SM-30) and CAD.SURFACE.DEVIATION (SM-33).

Every expected value is closed-form, not read back from the kernel:

- two planes meeting at a 30 degree crease: G0 pass, G1 fail at 30 deg;
- a plane and a tangent cylinder (R = 10): G0 and G1 pass, G2 fails with a
  curvature jump of 1/R = 0.1 per mm across the seam;
- one sphere and one B-spline surface each split into two faces: G2 pass;
- two coplanar squares 0.05 mm apart: G0 fails at 0.05 mm, G1 passes;
- the tangent pair with one face reversed: orientation reported reversed,
  G1 still passes (decided from the boundary, not an absolute dot product);
- a box edge in edge mode: G1 fails at 90 deg;
- unequal parameterisations: an analytic sphere half against the other half
  as a rational B-spline with U and V exchanged and rescaled knots: G2 pass,
  orientation reported reversed;
- a localised defect between the initial stations: a plate meeting a flat
  strip whose cross slope is tan(3 deg) times a 0.1 mm Gaussian centred at
  y = 32.3 on a 64 mm seam (base stations every 2 mm see under 0.5 deg):
  refinement finds G1 failing at 3 deg, located at the defect;
- two far-apart faces: inconclusive, not pass;
- deviation of a sphere against a concentric sphere 0.5 mm larger: 0.5 mm
  both ways; against a point set: point-to-surface evidence only, worst point
  located; against a mesh of the larger sphere: bidirectional, ~0.5 mm;
- the analysis adds no object, reshapes nothing, adds no Undo entry, and
  (the plan's requirement) creates no revision.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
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
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("SurfaceAnalysis")
doc.UndoMode = 1
graph = RevisionGraph()
facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def add(name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj.Name


def quad(*points):
    return Part.Face(Part.makePolygon([V(*p) for p in points] + [V(*points[0])]))


def report(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def continuity(**params):
    result = run("CAD.SURFACE.CONTINUITY", **params)
    return result, report(result, "surface_continuity_report") or {}


def summary(rep):
    return "G0 %s %s | G1 %s %s | G2 %s %s | %s | cov %s" % (
        rep.get("g0", {}).get("status"), rep.get("g0", {}).get("max_gap_mm"),
        rep.get("g1", {}).get("status"), rep.get("g1", {}).get("max_angle_deg"),
        rep.get("g2", {}).get("status"), rep.get("g2", {}).get("max_difference_per_mm"),
        rep.get("orientation"), rep.get("coverage", {}).get("station_status"))


R = 10.0


def tangent_cylinder():
    """A quarter cylinder (axis Z through (0, R, 0)) leaving the plane y = 0 tangentially at x = 0."""
    cyl = Part.Cylinder()
    cyl.Radius = R
    cyl.Center = V(0, R, 0)
    cyl.Axis = V(0, 0, 1)
    return cyl.toShape(1.5 * math.pi, 2.0 * math.pi, 0.0, 10.0)


DEFECT_DEG, DEFECT_SEAM, DEFECT_AT, DEFECT_SIGMA = 3.0, 64.0, 32.3, 0.1


def fixtures():
    a = math.radians(30.0)
    crease_a = add("CreaseA", quad((-10, 0, 0), (0, 0, 0), (0, 10, 0), (-10, 10, 0)))
    crease_b = add("CreaseB", quad((0, 0, 0), (10 * math.cos(a), 0, 10 * math.sin(a)),
                                   (10 * math.cos(a), 10, 10 * math.sin(a)), (0, 10, 0)))
    plane = add("TanPlane", quad((-10, 0, 0), (0, 0, 0), (0, 0, 10), (-10, 0, 10)))
    cylinder = add("TanCyl", tangent_cylinder())
    flipped = add("TanCylReversed", tangent_cylinder().reversed())
    sphere = Part.Sphere()
    sphere.Radius = 5.0
    sph_a = add("SphA", sphere.toShape(0.0, 1.0, -0.6, 0.6))
    sph_b = add("SphB", sphere.toShape(1.0, 2.2, -0.6, 0.6))
    grid = [[V(i * 5.0, j * 5.0, 2.0 * math.sin(i * 0.5) * math.cos(j * 0.4)) for j in range(7)] for i in range(7)]
    spline = Part.BSplineSurface()
    spline.interpolate(grid)
    u0, u1, v0, v1 = spline.bounds()
    um = 0.5 * (u0 + u1)
    shell = Part.Shell([spline.toShape(u0, um, v0, v1), spline.toShape(um, u1, v0, v1)])
    shell.sewShape()
    smooth = add("SplineShell", shell)
    gap_a = add("GapA", quad((-10, 0, 0), (0, 0, 0), (0, 10, 0), (-10, 10, 0)))
    gap_b = add("GapB", quad((0.05, 0, 0), (10, 0, 0), (10, 10, 0), (0.05, 10, 0)))
    far = add("Far", quad((50, 0, 0), (60, 0, 0), (60, 10, 0), (50, 10, 0)))
    box = add("Box", Part.makeBox(10, 10, 10))
    unequal_a = add("UnequalA", sphere.toShape(0.0, 1.0, -0.6, 0.6))
    nurbs = sphere.toShape(1.0, 2.2, -0.6, 0.6).toNurbs().Faces[0].Surface
    nurbs.exchangeUV()
    nurbs.scaleKnotsToBounds(0.0, 7.0, -3.0, 40.0)
    unequal_b = add("UnequalB", nurbs.toShape())
    slope = math.tan(math.radians(DEFECT_DEG))
    rows = [i * 0.05 for i in range(int(DEFECT_SEAM / 0.05) + 1)]
    bump = [[V(x, y, x * slope * math.exp(-0.5 * ((y - DEFECT_AT) / DEFECT_SIGMA) ** 2)) for y in rows]
            for x in (0.0, 5.0, 10.0)]
    strip = Part.BSplineSurface()
    strip.interpolate(bump)
    defect_a = add("DefectPlate", quad((-10, 0, 0), (0, 0, 0), (0, DEFECT_SEAM, 0), (-10, DEFECT_SEAM, 0)))
    defect_b = add("DefectStrip", strip.toShape())
    return locals()


def check_continuity(f):
    print("\ncontinuity")
    r, rep = continuity(first=f["crease_a"] + ".Face1", second=f["crease_b"] + ".Face1")
    check("crease: committed", r.succeeded, r.message)
    check("crease: G0 pass, G1 fail at 30 deg, G2 fail",
          rep["g0"]["status"] == "pass" and rep["g1"]["status"] == "fail"
          and abs(rep["g1"]["max_angle_deg"] - 30.0) < 1e-6 and rep["g2"]["status"] == "fail",
          summary(rep))
    worst = rep["g1"]["worst"][0]
    check("crease: worst G1 located on the seam x = 0, z = 0",
          abs(worst["point"][0]) < 1e-6 and abs(worst["point"][2]) < 1e-6, str(worst))
    check("crease: at least 33 base stations, doubled density sampled",
          rep["coverage"]["base_stations_per_span"] == 33 and rep["coverage"]["stations"] >= 65,
          str(rep["coverage"]["stations"]))
    check("crease: achieved class G0", rep["achieved"] == "G0", rep["achieved"])

    r, rep = continuity(first=f["plane"] + ".Face1", second=f["cylinder"] + ".Face1")
    g2 = rep.get("g2", {})
    check("tangent cylinder: G0 and G1 pass", rep["g0"]["status"] == "pass" and rep["g1"]["status"] == "pass",
          summary(rep))
    check("tangent cylinder: G2 fails with jump 1/R = 0.1 per mm",
          g2.get("status") == "fail" and abs(g2.get("max_difference_per_mm", 0) - 1.0 / R) < 1e-6,
          summary(rep))
    direction = g2["worst"][0]["direction"]
    check("tangent cylinder: the jump direction is across the seam (x), not along it (z)",
          abs(abs(direction[0]) - 1.0) < 1e-6 and abs(direction[2]) < 1e-6, str(direction))
    check("tangent cylinder: orientation consistent", rep["orientation"] == ["consistent"], str(rep["orientation"]))

    r, rep = continuity(first=f["plane"] + ".Face1", second=f["flipped"] + ".Face1")
    check("reversed cylinder: orientation reported reversed, G1 still passes, G2 still 1/R",
          rep["orientation"] == ["reversed"] and rep["g1"]["status"] == "pass"
          and abs(rep["g2"]["max_difference_per_mm"] - 1.0 / R) < 1e-6, summary(rep))

    # BUG-185: with R = 2 mm the cylinder's z = 0 arc edge passes 0.78 mm from the plane's corner; at the default
    # 1 mm search it was taken as part of the seam, its stations found no partner and G1/G2 read wrong.
    small = Part.Cylinder()
    small.Radius, small.Center, small.Axis = 2.0, V(0, 2.0, 0), V(0, 0, 1)
    tight = add("TanCylR2", small.toShape(1.5 * math.pi, 2.0 * math.pi, 0.0, 10.0))
    r, rep = continuity(first=f["plane"] + ".Face1", second=tight + ".Face1")
    check("BUG-185: R 2 tangent cylinder at the default search: G0/G1 pass, G2 jump 1/R = 0.5, full coverage",
          r.succeeded and rep["g0"]["status"] == "pass" and rep["g1"]["status"] == "pass"
          and abs(rep["g2"].get("max_difference_per_mm", 0) - 0.5) < 1e-6
          and not rep["coverage"]["unresolved_intervals"] and rep["coverage"]["first_to_second"] >= 0.999,
          summary(rep) + " " + str({k: rep["coverage"].get(k) for k in ("first_to_second", "second_to_first", "unresolved_intervals")}))
    r, rep = continuity(first=f["sph_a"] + ".Face1", second=f["sph_b"] + ".Face1")
    check("split sphere: G0, G1, G2 pass", (rep["g0"]["status"], rep["g1"]["status"], rep["g2"]["status"])
          == ("pass", "pass", "pass") and rep["achieved"] == "G2", summary(rep))

    shell = doc.getObject(f["smooth"]).Shape
    seam = next(i for i, e in enumerate(shell.Edges, 1) if len(shell.ancestorsOfType(e, Part.Face)) == 2)
    r, rep = continuity(edge="%s.Edge%d" % (f["smooth"], seam))
    check("split B-spline surface, edge mode: G2 pass", r.succeeded and rep.get("achieved") == "G2",
          summary(rep) + " " + r.message[:120])
    check("split B-spline surface: max curvature difference below 1e-6 per mm",
          rep.get("g2", {}).get("max_difference_per_mm", 1) < 1e-6, str(rep.get("g2", {}).get("max_difference_per_mm")))

    r, rep = continuity(first=f["gap_a"] + ".Face1", second=f["gap_b"] + ".Face1")
    check("gapped pair: G0 fails at 0.05 mm, G1 passes",
          rep["g0"]["status"] == "fail" and abs(rep["g0"]["max_gap_mm"] - 0.05) < 1e-9
          and rep["g1"]["status"] == "pass" and rep["g2"]["status"] == "fail", summary(rep))
    r, rep = continuity(first=f["gap_a"] + ".Face1", second=f["gap_b"] + ".Face1",
                        g0_tolerance=Quantity(0.1, "mm"))
    check("gapped pair with a 0.1 mm G0 tolerance: G0 passes, tolerance echoed",
          rep["g0"]["status"] == "pass" and rep["thresholds"]["g0_mm"] == 0.1, summary(rep))

    box = doc.getObject(f["box"]).Shape
    edge = next(i for i, e in enumerate(box.Edges, 1))
    r, rep = continuity(edge="%s.Edge%d" % (f["box"], edge))
    check("box edge: G1 fails at 90 deg", rep.get("g1", {}).get("status") == "fail"
          and abs(rep["g1"]["max_angle_deg"] - 90.0) < 1e-6, summary(rep))

    r, rep = continuity(first=f["unequal_a"] + ".Face1", second=f["unequal_b"] + ".Face1")
    check("unequal parameterisations (analytic vs rational, UV exchanged): G2 pass, orientation reversed",
          r.succeeded and rep.get("achieved") == "G2" and rep["orientation"] == ["reversed"], summary(rep))

    r, rep = continuity(first=f["defect_a"] + ".Face1", second=f["defect_b"] + ".Face1")
    base_g1 = rep.get("stability", {}).get("base_max", {}).get("g1_deg")
    check("localised defect: the 33 base stations alone see under 0.5 deg", base_g1 is not None and base_g1 < 0.5,
          str(base_g1))
    worst = (rep.get("g1", {}).get("worst") or [{}])[0]
    check("localised defect: refinement finds G1 failing at 3 deg, located at y = 32.3",
          rep.get("g1", {}).get("status") == "fail" and abs(rep["g1"]["max_angle_deg"] - DEFECT_DEG) < 0.1
          and abs(worst.get("point", [0, 0])[1] - DEFECT_AT) < 0.1 and rep["achieved"] != "G2",
          summary(rep) + " worst " + str(worst.get("point")))

    r, rep = continuity(first=f["crease_a"] + ".Face1", second=f["far"] + ".Face1")
    check("far-apart faces: inconclusive, never pass",
          r.succeeded and rep["g0"]["status"] == "inconclusive" and rep["achieved"] == "inconclusive"
          and rep["inconclusive_reasons"], summary(rep) + " " + str(rep.get("inconclusive_reasons")))

    bad = run("CAD.SURFACE.CONTINUITY", first=f["crease_a"] + ".Face1")
    check("missing second face refused", not bad.succeeded, bad.message[:100])
    bad = run("CAD.SURFACE.CONTINUITY", first=f["crease_a"] + ".Face1", second=f["crease_b"] + ".Face1",
              stations=10)
    check("fewer than 33 stations refused", not bad.succeeded and "33" in bad.message, bad.message[:100])
    bad = run("CAD.SURFACE.CONTINUITY", edge="%s.Edge1" % f["crease_a"])
    check("an edge with one face refused", not bad.succeeded, bad.message[:100])


def check_deviation(f):
    print("\ndeviation")
    small = add("Sphere5", Part.makeSphere(5.0))
    big = add("Sphere55", Part.makeSphere(5.5))
    r = run("CAD.SURFACE.DEVIATION", target=small, reference=big)
    rep = report(r, "surface_deviation_report") or {}
    d = rep.get("directions", {})
    fwd, back = d.get("target_to_reference", {}), d.get("reference_to_target", {})
    check("sphere vs +0.5 mm sphere: bidirectional evidence", r.succeeded and rep.get("evidence") == "bidirectional",
          r.message[:100])
    check("sphere vs +0.5 mm sphere: max/mean/rms/p50/p95/p99 = 0.5 both ways",
          all(abs(x.get(k, 0) - 0.5) < 1e-6 for x in (fwd, back)
              for k in ("max", "mean", "rms", "p50", "p95", "p99", "min")),
          "fwd %s back %s" % ({k: fwd.get(k) for k in ("max", "mean", "p99")},
                              {k: back.get(k) for k in ("max", "mean", "p99")}))
    check("sphere: sample counts and coverage reported",
          fwd.get("count", 0) > 50 and rep["coverage"]["target_samples"] == fwd["count"]
          and rep["coverage"]["reference_samples"] == back.get("count"), str(rep.get("coverage")))
    check("sphere: tolerance 0.4 mm -> fail with every sample exceeding",
          (report(run("CAD.SURFACE.DEVIATION", target=small, reference=big, tolerance=Quantity(0.4, "mm")),
                  "surface_deviation_report") or {}).get("status") == "fail")

    pts = [[Quantity(5.2 * c, "mm") for c in v] for v in ((1, 0, 0), (0, 1, 0), (0, 0, -1))]
    pts.append([Quantity(0, "mm"), Quantity(0, "mm"), Quantity(6.0, "mm")])
    r = run("CAD.SURFACE.DEVIATION", target=small, points=pts)
    rep = report(r, "surface_deviation_report") or {}
    back = rep.get("directions", {}).get("reference_to_target", {})
    check("point set: point-to-surface evidence only, stated",
          rep.get("evidence") == "point_to_surface_only" and "target_to_reference" not in rep.get("directions", {}),
          str(rep.get("evidence")))
    check("point set: max 1.0 located at (0, 0, 6), p50 0.2",
          abs(back.get("max", 0) - 1.0) < 1e-9 and back["worst"][0]["point"] == [0.0, 0.0, 6.0]
          and abs(back.get("p50", 0) - 0.2) < 1e-9 and back.get("count") == 4, str(back))
    check("point set: nearest surface point of the outlier is (0, 0, 5)",
          back["worst"][0]["nearest"] == [0.0, 0.0, 5.0], str(back["worst"][0]))

    import Mesh  # noqa: PLC0415
    mesh_obj = doc.addObject("Mesh::Feature", "Sphere55Mesh")
    mesh_obj.Mesh = Mesh.Mesh(Part.makeSphere(5.5).tessellate(0.01))
    doc.recompute()
    r = run("CAD.SURFACE.DEVIATION", target=small, reference=mesh_obj.Name, samples=6)
    rep = report(r, "surface_deviation_report") or {}
    d = rep.get("directions", {})
    check("mesh reference (deflection 0.01 mm): bidirectional, both directions within 0.5 +/- 0.02 mm",
          r.succeeded and rep.get("evidence") == "bidirectional" and rep.get("reference_kind") == "mesh"
          and all(abs(x.get("max", 0) - 0.5) < 0.02 and abs(x.get("min", 0) - 0.5) < 0.02 for x in d.values())
          and len(d) == 2, "%s %s" % (r.message[:80], {k: (v.get("min"), v.get("max")) for k, v in d.items()}))

    bad = run("CAD.SURFACE.DEVIATION", target=small)
    check("no reference refused", not bad.succeeded, bad.message[:100])


def main():
    f = fixtures()
    shapes = lambda: (len(doc.Objects), [o.Shape.hashCode() for o in doc.Objects if hasattr(o, "Shape")])  # noqa: E731
    before, undo_before = shapes(), doc.UndoCount
    head = facade.head
    probe = run("CAD.SURFACE.CONTINUITY", first=f["crease_a"] + ".Face1", second=f["crease_b"] + ".Face1")
    check("read-only: no revision created (plan section 15 Analysis row)", facade.head == head,
          "head %s -> %s (CAD.MEASURE/CAD.CURVATURE behave the same; the Facade commits a revision "
          "for every successful op)" % (head, facade.head) if facade.head != head else "")
    del probe
    for step in (check_continuity, check_deviation):
        try:
            step(f)
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    after = shapes()
    check("read-only: no object reshaped (fixture objects only)",
          before[1] == after[1][: len(before[1])], "")
    check("read-only: no Undo entry added", doc.UndoCount == undo_before, "%d -> %d" % (undo_before, doc.UndoCount))
    print("\n%d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
