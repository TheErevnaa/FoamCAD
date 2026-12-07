# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.ANALYZE.CONTINUITY (CR-09 / Q09 evidence).

Every expected value is closed-form, not read back from the kernel:

- two cylinders R = 10 end to end (axis Z), unsewn: G0 gap 0, G1 0 deg, G2 pass;
- the same pair 0.1 mm apart: G0 gap = 0.1 mm exactly, located on the joint circle;
- a cylinder and a cone sharing a circle, the cone's half-angle 5 deg: G0 0,
  G1 = 5 deg exactly, G2 fails;
- a cone with an apex: the degenerate apex edge and the periodic seam are listed
  as unsampled with their reason, and the base circle meets the cone at
  90 deg + atan(R / H);
- a box: twelve sewn edges, gap below the shape tolerance, G1 = 90 deg on each,
  achieved class G0 (so min_class G1 fails it and min_class G0 passes it);
- a sphere cut into two patches and sewn: the shared edge reaches G2;
- a plate against a strip with a 0.1 mm wide 3 deg cross-slope defect, away from
  the 2 mm base stations: adaptive refinement finds G1 failing at 3 deg at y = 32.3;
- a self-intersecting face: the B-Rep validity summary is invalid, the failing
  face is located (id and point);
- the report is stored on the document (hidden property), survives save, close
  and reopen, and a dry run stores nothing; one run is one undo step.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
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
from foamcad.cad import quality_report as qr  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0
OP = "CAD.ANALYZE.CONTINUITY"


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("QualityReport")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(**params):
    return facade.execute(Command(OP, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def add(name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj.Name


def report(result):
    return next((a.payload for a in result.artifacts if a.kind == "quality_continuity_report"), None)


def analyse(**params):
    result = run(**params)
    return result, report(result) or {}


def by_kind(rep, kind):
    return [e for e in rep.get("edges", []) if e["kind"] == kind]


def reasons(rep):
    return sorted(u["reason"] for u in rep.get("unsampled", []))


R, L = 10.0, 20.0


def lateral(radius, height, z):
    return Part.makeCylinder(radius, height, V(0, 0, z)).Faces[0]


def cone_lateral(r1, r2, height, z):
    return Part.makeCone(r1, r2, height, V(0, 0, z)).Faces[0]


def pair(name, first, second):
    return add(name, Part.Compound([first, second]))


def summarise(entry):
    return "gap %s | G1 %s | G2 %s | %s" % (entry["g0"]["max_gap_mm"], entry["g1"]["max_angle_deg"],
                                             entry["g2"]["max_difference_per_mm"], entry["achieved"])


# ------------------------------------------------------------------ fixtures
tangent = pair("TangentCyls", lateral(R, L, 0), lateral(R, L, L))
gapped = pair("GappedCyls", lateral(R, L, 0), lateral(R, L, L + 0.1))
kink_deg = 5.0
kinked = pair("KinkedCylCone", lateral(R, L, 0),
              cone_lateral(R, R - L * math.tan(math.radians(kink_deg)), L, L))
apex = add("ConeApex", Part.makeCone(R, 0.0, L))
box = add("Box", Part.makeBox(10, 10, 10))
sphere = Part.Sphere()
sphere.Radius = 5.0
patches = Part.Shell([sphere.toShape(0.0, 1.0, -0.6, 0.6), sphere.toShape(1.0, 2.2, -0.6, 0.6)])
patches.sewShape()
sewn = add("SewnSphere", patches)
DEFECT_DEG, DEFECT_SEAM, DEFECT_AT, DEFECT_SIGMA = 3.0, 64.0, 32.3, 0.1
slope = math.tan(math.radians(DEFECT_DEG))
rows = [i * 0.05 for i in range(int(DEFECT_SEAM / 0.05) + 1)]
strip = Part.BSplineSurface()
strip.interpolate([[V(x, y, x * slope * math.exp(-0.5 * ((y - DEFECT_AT) / DEFECT_SIGMA) ** 2)) for y in rows]
                   for x in (0.0, 5.0, 10.0)])
plate = Part.Face(Part.makePolygon([V(-10, 0, 0), V(0, 0, 0), V(0, DEFECT_SEAM, 0), V(-10, DEFECT_SEAM, 0),
                                    V(-10, 0, 0)]))
defect = pair("DefectPair", plate, strip.toShape())
bowtie = add("Bowtie", Part.Face(Part.makePolygon([V(0, 0, 0), V(10, 10, 0), V(10, 0, 0), V(0, 10, 0),
                                                   V(0, 0, 0)])))

# ---------------------------------------------------------------- the checks
print("\nunsewn cylinder pairs (free edges paired by proximity)")
r, rep = analyse(target=tangent, validity=False)
check("tangent cylinders: committed", r.succeeded, r.message)
pairs = by_kind(rep, "free_pair")
check("tangent cylinders: exactly one joint pair measured", len(pairs) == 1, str(len(pairs)))
if pairs:
    e = pairs[0]
    check("tangent cylinders: gap 0, G1 0 deg, achieved G2",
          e["g0"]["max_gap_mm"] < 1e-9 and e["g1"]["max_angle_deg"] < 1e-6 and e["achieved"] == "G2",
          summarise(e))
check("tangent cylinders: >= 33 base stations, doubled density sampled",
      pairs and pairs[0]["stations"] >= 65, str(pairs and pairs[0]["stations"]))
check("tangent cylinders: the two outer circles are listed unsampled (no partner), seams as periodic",
      reasons(rep).count("free_edge_no_partner") == 2 and reasons(rep).count("periodic_seam") == 2, str(reasons(rep)))
check("tangent cylinders: open outer ends make the scope inconclusive, not pass",
      rep["overall"]["status"] == "inconclusive" and rep["overall"]["unsampled_blocking"] == 2,
      str(rep["overall"]))

r, rep_v = analyse(target=tangent)
faults = [f for o in rep_v["validity"]["objects"].values() for f in o["faults"]]
check("tangent cylinders: the unsewn pair touches, so the B-Rep check fails and locates the interfering faces",
      rep_v["validity"]["valid"] is False and any(f["kind"] == "interference" and f["point"]
                                                  and abs(f["point"][2] - L) < 1e-6 for f in faults), str(faults[:1]))

r, rep = analyse(target=gapped)
e = (by_kind(rep, "free_pair") or [{}])[0]
check("0.1 mm gap: max gap = 0.1 mm", abs(e.get("g0", {}).get("max_gap_mm", 9) - 0.1) < 1e-9, summarise(e))
check("0.1 mm gap: G0 fails and the overall report fails", e.get("g0", {}).get("status") == "fail"
      and rep["overall"]["status"] == "fail" and e.get("achieved") == "none", str(rep["overall"]))
w = e.get("g0", {}).get("where") or {}
check("0.1 mm gap: located on the joint circle at z = 20 with an edge id and a parameter",
      w and abs(w["point"][2] - L) < 1e-6 and abs(math.hypot(w["point"][0], w["point"][1]) - R) < 1e-6
      and w["param"] is not None and e["id"].startswith("GappedCyls.Edge"), str(w))
check("0.1 mm gap: the partner point is 0.1 mm away along the axis",
      w and abs(w["partner_point"][2] - (L + 0.1)) < 1e-6, str(w.get("partner_point")))
check("0.1 mm gap: ranked in the worst list across edges", rep["worst"]["g0"]
      and abs(rep["worst"]["g0"][0]["value"] - 0.1) < 1e-9, str(rep["worst"]["g0"][:1]))

print("\ncylinder to 5 degree cone")
r, rep = analyse(target=kinked)
e = (by_kind(rep, "free_pair") or [{}])[0]
check("5 deg kink: gap 0, G1 = 5 deg, G1 fails, achieved G0",
      e.get("g0", {}).get("max_gap_mm", 9) < 1e-9 and abs(e.get("g1", {}).get("max_angle_deg", 0) - kink_deg) < 1e-6
      and e["g1"]["status"] == "fail" and e["achieved"] == "G0", summarise(e))
check("5 deg kink: located on the joint circle", abs(e["g1"]["where"]["point"][2] - L) < 1e-6,
      str(e["g1"]["where"]))
r, rep = analyse(target=kinked, g1_tolerance=Quantity(6.0, "deg"), min_class="G1")
e = (by_kind(rep, "free_pair") or [{}])[0]
check("5 deg kink with a 6 deg tolerance: G1 passes (the tolerance decides, not a constant)",
      e["g1"]["status"] == "pass", summarise(e))

print("\ncone apex (degenerate)")
r, rep = analyse(target=apex, min_class="G0")
check("apex: committed", r.succeeded, r.message)
check("apex: degenerate edge and periodic seam are listed with reasons",
      reasons(rep) == ["degenerate", "periodic_seam"], str(reasons(rep)))
deg = next((u for u in rep.get("unsampled", []) if u["reason"] == "degenerate"), {})
check("apex: the degenerate edge is located at (0, 0, 20)",
      deg and abs(deg["point"][2] - L) < 1e-6 and abs(deg["point"][0]) < 1e-6 and not deg["blocking"], str(deg))
base = next(iter(rep.get("edges", [])), {})
expected = 90.0 + math.degrees(math.atan(R / L))
check("apex: the base circle meets the cone at 90 deg + atan(R/H)",
      len(rep["edges"]) == 1 and abs(base["g1"]["max_angle_deg"] - expected) < 1e-4, summarise(base) + " expected %.6f" % expected)
check("apex: informational skips alone do not make the scope inconclusive",
      rep["overall"]["status"] == "pass" and rep["overall"]["unsampled_blocking"] == 0, str(rep["overall"]))

print("\nbox (sewn edges through p-curves)")
r, rep = analyse(target=box)
check("box: twelve edges measured, none unsampled", len(rep["edges"]) == 12 and not rep["unsampled"],
      "%d edges %s" % (len(rep["edges"]), reasons(rep)))
check("box: every edge is shared, gap below 1e-6 mm, G1 = 90 deg",
      all(e["kind"] == "shared" and e["g0"]["max_gap_mm"] < 1e-6 and abs(e["g1"]["max_angle_deg"] - 90) < 1e-6
          for e in rep["edges"]), summarise(rep["edges"][0]))
check("box: min_class G1 (default) fails it, the edges are named", rep["overall"]["status"] == "fail"
      and len(rep["overall"]["failing_edges"]) == 12, str(rep["overall"]["status"]))
r, rep = analyse(target=box, min_class="G0")
check("box: min_class G0 passes it, achieved class G0",
      rep["overall"]["status"] == "pass" and rep["overall"]["achieved_class"] == "G0", str(rep["overall"]))
r, rep = analyse(edge_refs=[box + ".Edge1", box + ".Edge2"])
check("box: an explicit edge set analyses only those edges, B-Rep validity summarised",
      [e["id"] for e in rep["edges"]] == [box + ".Edge1", box + ".Edge2"] and rep["validity"]["valid"] is True,
      str([e["id"] for e in rep["edges"]]))

print("\nsewn sphere patches")
shell = doc.getObject(sewn).Shape
seam = next(i for i, e in enumerate(shell.Edges, 1) if len(shell.ancestorsOfType(e, Part.Face)) == 2)
r, rep = analyse(edge_refs=["%s.Edge%d" % (sewn, seam)])
e = (rep.get("edges") or [{}])[0]
check("sewn sphere seam: shared, gap < 1e-6 mm, G2 achieved, curvature difference < 1e-6 per mm",
      e.get("kind") == "shared" and e["g0"]["max_gap_mm"] < 1e-6 and e["achieved"] == "G2"
      and e["g2"]["max_difference_per_mm"] < 1e-6, summarise(e))

print("\nlocalised defect between base stations")
r, rep = analyse(target=defect)
e = max(by_kind(rep, "free_pair"), key=lambda item: item["length_mm"], default={})
check("defect: G1 fails at 3 deg", e and e["g1"]["status"] == "fail"
      and abs(e["g1"]["max_angle_deg"] - DEFECT_DEG) < 0.05, summarise(e) if e else "no pair")
check("defect: located at y = 32.3 within 0.3 mm", e and abs(e["g1"]["where"]["point"][1] - DEFECT_AT) < 0.3,
      str(e and e["g1"]["where"]))

print("\nB-Rep validity")
r, rep = analyse(target=bowtie)
v = rep.get("validity") or {}
faults = [f for o in (v.get("objects") or {}).values() for f in o["faults"]]
check("bow-tie face: invalid, the failing face is located (id, kind, point)",
      v.get("valid") is False and any(f["kind"] == "face" and f["id"] == bowtie + ".Face1" and f["point"]
                                      for f in faults), str(faults[:2]))
check("bow-tie face: the located point is a real coordinate",
      faults and all(abs(c) < 1e6 for c in faults[0]["point"]), str(faults[:1]))
check("bow-tie face: the BOP check text is kept", v["objects"][bowtie]["bopcheck"] != "ok", v["objects"][bowtie]["bopcheck"])
check("bow-tie face: the overall status fails on validity", rep["overall"]["status"] == "fail"
      and rep["overall"]["brep_valid"] is False, str(rep["overall"]))

print("\nstorage on the document")
before = doc.UndoCount if hasattr(doc, "UndoCount") else None
r, rep = analyse(target=gapped)
check("stored: the property exists and holds this report",
      hasattr(doc, qr.PROPERTY) and qr.load_reports(doc)[0]["id"] == rep["id"] and rep["stored"], rep.get("id"))
check("stored: a document property is not transacted, so the run adds no Undo entry and no object",
      before is None or doc.UndoCount == before, "%s -> %s" % (before, getattr(doc, "UndoCount", None)))
n_before = len(qr.load_reports(doc))
dry = facade.execute(Command(OP, Actor.USER, Source.API, facade.head, uuid4().hex, {"target": box},
                             mode=ExecutionMode.DRY_RUN))
check("preview: stores nothing, reports what it would find", len(qr.load_reports(doc)) == n_before
      and not (report(dry) or {}).get("stored", False), str(dry.message))
r2, rep2 = analyse(target=gapped)
check("stored: a re-run of the same scope replaces its report, other scopes are kept",
      len(qr.load_reports(doc)) == n_before and qr.load_reports(doc)[0]["id"] == rep2["id"], str(n_before))
path = os.path.join(tempfile.mkdtemp(), "quality.FCStd")
doc.saveAs(path)
stored_id = qr.load_reports(doc)[0]["id"]
FoamApp.closeDocument(doc.Name)
reopened = FoamApp.openDocument(path)
loaded = qr.load_reports(reopened)
check("stored: survives save, close and reopen with its located worst gap",
      loaded and loaded[0]["id"] == stored_id and abs(loaded[0]["worst"]["g0"][0]["value"] - 0.1) < 1e-9,
      str(loaded and loaded[0]["id"]))
check("stored: the fingerprint of the reopened shape still matches",
      loaded[0]["fingerprints"]["GappedCyls"] == qr.fingerprint(reopened.getObject("GappedCyls").Shape),
      str(loaded[0]["fingerprints"]))
moved = Part.Compound([lateral(R, L, 0), lateral(R, L, L + 0.2)])
check("stored: a pair moved 0.1 mm apart (same area, faces and edges) no longer matches the fingerprint",
      qr.fingerprint(moved) != loaded[0]["fingerprints"]["GappedCyls"],
      str(qr.fingerprint(moved)[4:]))
meshed = Part.Compound([lateral(R, L, 0), lateral(R, L, L + 0.1)])
plain = qr.fingerprint(meshed)
meshed.tessellate(0.1)   # what displaying it in the GUI does to the master's shape
check("stored: BUG-2443 a displayed (triangulated) shape has the fingerprint of the bare one (worker copy, reopen)",
      qr.fingerprint(meshed) == plain, "%s vs %s" % (qr.fingerprint(meshed)[4:], plain[4:]))

print("\nQUALITY REPORT CHECK: %d passed, %d failed" % (passed, failed))
if failed:
    raise SystemExit(1)
