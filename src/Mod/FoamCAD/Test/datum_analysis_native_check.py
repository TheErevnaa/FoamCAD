# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: reference datums, part compare, draft/undercut analysis (FT-15, FT-17, FT-18).

Every expected value is closed-form, not read back from the kernel:

- mean plane: points on z = 5 (+-0.1 alternating) give normal Z, centroid z 5, rms 0.1; a box's top face
  gives z = 10 exactly; collinear points, fewer than 3 points and no input are refused;
- bbox datums: box 10 x 20 x 30 at (5, 5, 5): six face planes with outward normals through the
  faces, centre (10, 15, 20), eight corners; a sphere R = 10 has a tight box of 20 (not the control
  polygon's); two targets give their union;
- composite curve: three square edges handed over out of order and one reversed join into one wire of
  length 30; a fourth closes it; a gap is refused with its size;
- curve from file: header, comments, comma/space columns; the spline passes through every point; unit cm
  scales by 10; a polyline's length is the sum of its segments; a bad line is named;
- compare: a 10 mm cube against itself is identical; with a 4 x 4 x 2 bump added the target adds 32 mm3
  and removes none (common 1000); a cube shifted 1 mm sideways adds and removes 100 mm3 each; reading
  creates nothing;
- draft: a cube pulled along Z has top/bottom faces ok and four vertical faces insufficient; a cone with
  a 5 degree wall measures +5 (-5 pulled the other way); 2 degrees is marginal, 0.5 insufficient; a ring
  groove makes exactly its two annulus faces undercut; a sphere is split; two opposed cones put the
  parting line on their shared circle (length 2 pi r).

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


doc = FoamApp.newDocument("DatumAnalysis")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def mm(rows):
    return [[Quantity(float(c), "mm") for c in row] for row in rows]


def deg(value):
    return Quantity(value, "deg")


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def add(name, shape, placement=None):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    if placement is not None:
        obj.Placement = placement
    doc.recompute()
    return obj


def payload(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def near(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def refused(label, result, *words):
    text = (getattr(result, "message", "") or "").lower()
    check(label, not result.succeeded and all(w.lower() in text for w in words), text[:160])


def vec_near(v, want, tol=1e-6):
    return all(abs(a - b) <= tol for a, b in zip(v, want))


# ------------------------------------------------------------------ mean plane
noisy = [[0, 0, 5.1], [10, 0, 4.9], [0, 10, 4.9], [10, 10, 5.1]]
r = run("CAD.DATUM.MEAN_PLANE", points=mm(noisy), name="Mean1")
fit = payload(r, "mean_plane") if r.succeeded else None
check("mean plane through typed points commits", r.succeeded and fit is not None, getattr(r, "message", ""))
if fit:
    check("normal is Z", abs(abs(fit["normal"][2]) - 1) < 1e-9, str(fit["normal"]))
    check("centroid z is 5", near(fit["centroid"][2], 5.0, 1e-9), str(fit["centroid"]))
    check("rms is 0.1", near(fit["rms_mm"], 0.1, 1e-9), str(fit["rms_mm"]))
    obj = doc.getObject(fit["object"])
    check("a Part::DatumPlane at the centroid, normal on Z",
          obj.TypeId == "Part::DatumPlane" and near(obj.Placement.Base.z, 5.0, 1e-9)
          and abs(abs(obj.Placement.Rotation.multVec(V(0, 0, 1)).z) - 1) < 1e-9)

tilted = add("Slab", Part.makeBox(10, 10, 10))
top = next(i for i, f in enumerate(tilted.Shape.Faces, 1) if abs(f.CenterOfMass.z - 10) < 1e-9 and f.normalAt(0, 0).z > 0.5)
r = run("CAD.DATUM.MEAN_PLANE", references=[f"{tilted.Name}.Face{top}"])
fit = payload(r, "mean_plane") if r.succeeded else None
check("mean plane of a box top face is z = 10", fit is not None and near(fit["centroid"][2], 10.0, 1e-9)
      and fit["rms_mm"] < 1e-9, getattr(r, "message", ""))
if fit:  # BUG-960: the plane is driven by its face
    tilted.Shape = Part.makeBox(10, 10, 14)
    doc.recompute()
    plane = doc.getObject(fit["object"])
    check("BUG-960 mean plane follows its face: box raised to 14 mm, plane refits at z = 14",
          fit.get("driver") is not None and near(plane.Placement.Base.z, 14.0, 1e-6)
          and plane.Placement.Rotation.multVec(V(0, 0, 1)).z > 0.999999,
          "driver=%s z=%s" % (fit.get("driver"), plane.Placement.Base.z))
refused("collinear points refused", run("CAD.DATUM.MEAN_PLANE", points=mm([[0, 0, 0], [1, 1, 1], [2, 2, 2]])), "line")
refused("fewer than 3 points refused", run("CAD.DATUM.MEAN_PLANE", points=mm([[0, 0, 0], [1, 0, 0]])), "3 points")
refused("no input refused", run("CAD.DATUM.MEAN_PLANE"), "references")
refused("a missing face is refused", run("CAD.DATUM.MEAN_PLANE", references=[f"{tilted.Name}.Face99"]), "face99")

# ----------------------------------------------------------------- bbox datums
box = add("BoxA", Part.makeBox(10, 20, 30), FoamApp.Placement(V(5, 5, 5), FoamApp.Rotation()))
before = len(doc.UndoNames)
r = run("CAD.DATUM.BBOX", targets=[box.Name], planes="faces", points="all", name="BB")
info = payload(r, "bbox_datums") if r.succeeded else None
check("bbox datums commit", r.succeeded and info is not None, getattr(r, "message", ""))
if info:
    check("box min/max/size exact", vec_near(info["min"], (5, 5, 5)) and vec_near(info["max"], (15, 25, 35))
          and vec_near(info["size"], (10, 20, 30)), str(info))
    check("15 datums: 6 planes + 8 corners + centre", len(info["created"]) == 15, str(len(info["created"])))
    xmin = doc.getObject("BBXMin")
    check("XMin plane at x = 5 facing -X", xmin is not None and near(xmin.Placement.Base.x, 5.0, 1e-9)
          and near(xmin.Placement.Rotation.multVec(V(0, 0, 1)).x, -1.0, 1e-9))
    zmax = doc.getObject("BBZMax")
    check("ZMax plane at z = 35 facing +Z", zmax is not None and near(zmax.Placement.Base.z, 35.0, 1e-9)
          and near(zmax.Placement.Rotation.multVec(V(0, 0, 1)).z, 1.0, 1e-9))
    centre = doc.getObject("BBCentre")
    check("centre point (10, 15, 20)", centre is not None and vec_near(tuple(centre.Placement.Base), (10, 15, 20), 1e-9))
    check("one undo step for the whole set", len(doc.UndoNames) - before == 1, str(doc.UndoNames[before:]))
sphere = add("BallA", Part.makeSphere(10))
r = run("CAD.DATUM.BBOX", targets=[sphere.Name], planes="none", points="centre", name="BallBB")
info = payload(r, "bbox_datums") if r.succeeded else None
check("sphere R=10 tight box is 20 across", info is not None and vec_near(info["size"], (20, 20, 20), 1e-3),
      str(info and info["size"]))
r = run("CAD.DATUM.BBOX", targets=[box.Name, sphere.Name], planes="mid", points="none", name="UBB")
info = payload(r, "bbox_datums") if r.succeeded else None
check("union of two bodies", info is not None and vec_near(info["min"], (-10, -10, -10), 1e-3)
      and vec_near(info["max"], (15, 25, 35), 1e-3), str(info))
refused("planes none + points none refused", run("CAD.DATUM.BBOX", targets=[box.Name], planes="none", points="none"),
        "nothing")
refused("an unknown choice is refused", run("CAD.DATUM.BBOX", targets=[box.Name], planes="bogus"), "planes")
box.Placement = FoamApp.Placement(V(105, 5, 5), FoamApp.Rotation())  # BUG-960: the datums follow
doc.recompute()
got = (doc.getObject("BBXMin").Placement.Base.x, tuple(doc.getObject("BBCentre").Placement.Base),
       doc.getObject("UBBXMid").Placement.Base.x)
check("BUG-960 bbox datums follow a moved body: XMin x = 105, centre (110, 15, 20), union mid x = 52.5",
      near(got[0], 105.0, 1e-6) and vec_near(got[1], (110, 15, 20), 1e-6) and near(got[2], 52.5, 1e-3), str(got))
box.Placement = FoamApp.Placement(V(5, 5, 5), FoamApp.Rotation())
doc.recompute()

# ------------------------------------------------------------- composite curve


def seg(a, b):
    return Part.LineSegment(V(*a), V(*b)).toShape()


l1, l2, l3, l4 = seg((0, 0, 0), (10, 0, 0)), seg((10, 10, 0), (10, 0, 0)), seg((10, 10, 0), (0, 10, 0)), seg((0, 10, 0), (0, 0, 0))
parts = [add("SegA", Part.Compound([l1])), add("SegB", Part.Compound([l2])), add("SegC", Part.Compound([l3])),
         add("SegD", Part.Compound([l4])), add("Far", Part.Compound([seg((50, 50, 0), (60, 50, 0))]))]
r = run("CAD.CURVE.COMPOSITE", sources=["SegC", "SegA", "SegB"], name="Join3")
info = payload(r, "composite_curve") if r.succeeded else None
check("three out-of-order, one reversed edge join", info is not None and info["edges"] == 3
      and near(info["length_mm"], 30.0, 1e-9) and not info["closed"], getattr(r, "message", str(info)))
r = run("CAD.CURVE.COMPOSITE", sources=["SegA", "SegB", "SegC", "SegD"], name="Join4")
info = payload(r, "composite_curve") if r.succeeded else None
check("four edges close the square", info is not None and info["closed"] and near(info["length_mm"], 40.0, 1e-9),
      getattr(r, "message", str(info)))
doc.getObject("SegA").Shape = Part.Compound([seg((0, -5, 0), (10, 0, 0))])  # BUG-960: the join follows
doc.getObject("SegD").Shape = Part.Compound([seg((0, 10, 0), (0, -5, 0))])
doc.recompute()
join4 = doc.getObject("Join4")
want = math.hypot(10, 5) + 10 + 10 + 15
check("BUG-960 composite rebuilds from edited sources: still closed, length %.4f" % want,
      join4.Shape.isClosed() and near(join4.Shape.Length, want, 1e-6), "%s %.6f" % (join4.TypeId, join4.Shape.Length))
refused("a gap is refused with its size", run("CAD.CURVE.COMPOSITE", sources=["SegA", "Far"]), "do not connect", "gap")
refused("one edge is not enough", run("CAD.CURVE.COMPOSITE", sources=["SegA"]), "two edges")
check("composite result is a wire", doc.getObject("Join4").Shape.ShapeType == "Wire")

# ------------------------------------------------------------- curve from file
tmp = Path(tempfile.mkdtemp())
pts = [(0, 0, 0), (10, 5, 0), (20, 0, 3), (30, 5, 0), (40, 0, 0)]
(tmp / "pts.csv").write_text("x,y,z\n# a comment\n" + "\n".join("%g,%g,%g" % p for p in pts) + "\n", encoding="utf-8")
(tmp / "pts_cm.txt").write_text("\n".join("%g %g %g" % tuple(c / 10 for c in p) for p in pts), encoding="utf-8")
(tmp / "bad.txt").write_text("0 0 0\n1 1 1\nfoo bar baz\n", encoding="utf-8")
r = run("CAD.CURVE.FROM_FILE", path=str(tmp / "pts.csv"), name="FileSpline")
info = payload(r, "curve_from_file") if r.succeeded else None
check("spline from a csv file", info is not None and info["points"] == 5, getattr(r, "message", str(info)))
if info:
    shape = doc.getObject(info["object"]).Shape
    worst = max(shape.distToShape(Part.Vertex(V(*p)))[0] for p in pts)
    check("the spline passes through every point (<1e-6 mm)", worst < 1e-6, "%.3g" % worst)
    moved = [(0, 0, 0), (10, 5, 0), (20, 0, 8), (30, 5, 0), (40, 0, 0)]  # BUG-960: re-read on recompute
    (tmp / "pts.csv").write_text("x,y,z\n" + "\n".join("%g,%g,%g" % p for p in moved) + "\n", encoding="utf-8")
    doc.recompute()
    worst = max(shape.distToShape(Part.Vertex(V(*p)))[0] for p in moved
                for shape in [doc.getObject(info["object"]).Shape])
    check("BUG-960 file curve re-reads its edited file on recompute (passes the moved point)", worst < 1e-6,
          "%.3g" % worst)
    (tmp / "pts.csv").write_text("x,y,z\n# a comment\n" + "\n".join("%g,%g,%g" % p for p in pts) + "\n",
                                 encoding="utf-8")
r = run("CAD.CURVE.FROM_FILE", path=str(tmp / "pts_cm.txt"), unit="cm", kind="polyline", name="FilePoly")
info = payload(r, "curve_from_file") if r.succeeded else None
expect = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
check("cm polyline length = sum of segments", info is not None and near(info["length_mm"], expect, 1e-4),
      "%s vs %.6f" % (info and info["length_mm"], expect))
r = run("CAD.CURVE.FROM_FILE", path=str(tmp / "pts.csv"), stride=2, kind="polyline", name="Thin")
info = payload(r, "curve_from_file") if r.succeeded else None
check("stride 2 keeps 3 of 5 points", info is not None and info["points"] == 3, str(info))
refused("a bad line is named", run("CAD.CURVE.FROM_FILE", path=str(tmp / "bad.txt")), "line 3")
refused("a missing file is refused", run("CAD.CURVE.FROM_FILE", path=str(tmp / "nope.txt")), "no such file")
refused("an unknown unit is refused", run("CAD.CURVE.FROM_FILE", path=str(tmp / "pts.csv"), unit="furlong"), "unit")

# --------------------------------------------------------------------- compare
# bodies only: a datum or curve feature regenerates its shape (a new hash) on every recompute
SNAP = {o.Name: o.Shape.hashCode() for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids}
cube = add("CubeOld", Part.makeBox(10, 10, 10))
same = add("CubeSame", Part.makeBox(10, 10, 10))
bumped = add("CubeBump", Part.makeBox(10, 10, 10).fuse(Part.makeBox(4, 4, 2, V(3, 3, 10))).removeSplitter())
shifted = add("CubeShift", Part.makeBox(10, 10, 10, V(1, 0, 0)))
count = len(doc.Objects)
r = run("CAD.COMPARE.BODIES", target=same.Name, reference=cube.Name)
info = payload(r, "part_comparison") if r.succeeded else None
check("a cube against its copy is identical", info is not None and info["identical"]
      and near(info["volume"]["added"], 0, 1e-6), getattr(r, "message", str(info and info["volume"])))
r = run("CAD.COMPARE.BODIES", target=bumped.Name, reference=cube.Name)
info = payload(r, "part_comparison") if r.succeeded else None
check("bump: +32 mm3 added, none removed, common 1000",
      info is not None and near(info["volume"]["added"], 32.0, 1e-4) and near(info["volume"]["removed"], 0, 1e-4)
      and near(info["volume"]["common"], 1000.0, 1e-4), str(info and info["volume"]))
if info:
    counts = info["status_counts"]["target"]
    check("bump: 5 added faces (4 sides + new top); the old top ring lies on the cube so it is unchanged",
          counts.get("added") == 5 and counts.get("changed", 0) == 0 and counts.get("unchanged") == 6, str(counts))
    check("bump: reference top changed, the rest unchanged", info["status_counts"]["reference"].get("changed") == 1
          and info["status_counts"]["reference"].get("unchanged") == 5, str(info["status_counts"]["reference"]))
    check("not identical", not info["identical"])
r = run("CAD.COMPARE.BODIES", target=shifted.Name, reference=cube.Name)
info = payload(r, "part_comparison") if r.succeeded else None
check("shifted 1 mm: +100 and -100 mm3",
      info is not None and near(info["volume"]["added"], 100.0, 1e-4) and near(info["volume"]["removed"], 100.0, 1e-4),
      str(info and info["volume"]))
check("comparison created nothing", len(doc.Objects) == count and not r.created)
# BUG-961: a 0.2 mm pin between the 4 x 4 probe cells is still seen (exact boolean, not sampled)
pinned = add("CubePin", Part.makeBox(10, 10, 10).fuse(Part.makeBox(0.2, 0.2, 1, V(4.9, 4.9, 10))).removeSplitter())
r = run("CAD.COMPARE.BODIES", target=pinned.Name, reference=cube.Name)
info = payload(r, "part_comparison") if r.succeeded else None
ref_top = None
if info:
    top_i = next(i for i, f in enumerate(cube.Shape.Faces, 1) if abs(f.CenterOfMass.z - 10) < 1e-9)
    ref_top = next(row for row in info["reference_faces"] if row["face"] == f"Face{top_i}")
check("pin 0.2 mm between probe cells: reference top is changed (99.96 % overlap), 5 pin faces added",
      ref_top is not None and ref_top["status"] == "changed" and near(ref_top.get("overlap") or 0, 0.9996, 1e-6)
      and info["status_counts"]["target"].get("added") == 5,
      str(info and (ref_top, info["status_counts"])))
refused("same object refused", run("CAD.COMPARE.BODIES", target=cube.Name, reference=cube.Name), "same")
refused("samples out of range refused", run("CAD.COMPARE.BODIES", target=bumped.Name, reference=cube.Name, samples=99),
        "samples")

# ----------------------------------------------------------------------- draft


def draft(obj, **params):
    r = run("CAD.ANALYZE.DRAFT", target=obj.Name, **params)
    return (payload(r, "draft_analysis") if r.succeeded else None), r


def classes(info):
    return sorted(f["class"] for f in info["faces"])


info, r = draft(cube)
check("cube along Z: 1 top, 1 bottom, 4 insufficient",
      info is not None and classes(info) == sorted(["ok_top", "ok_bottom"] + ["insufficient"] * 4),
      getattr(r, "message", str(info and classes(info))))
check("cube is not mouldable at zero draft", info is not None and not info["moldable"])
r5 = add("Cone5", Part.makeCone(10, 10 - 20 * math.tan(math.radians(5)), 20))
info, r = draft(r5)
lateral = next((f for f in info["faces"] if abs(f["max_deg"] - 5.0) < 1e-3), None) if info else None
check("5 degree wall measures +5.000 and is ok_top", lateral is not None and near(lateral["min_deg"], 5.0, 1e-6)
      and lateral["class"] == "ok_top", str(info and info["faces"]))
info, r = draft(r5, pull_direction="-Z")
lateral = next((f for f in info["faces"] if abs(f["max_deg"] + 5.0) < 1e-3), None) if info else None
check("pulled the other way it is -5 and ok_bottom", lateral is not None and lateral["class"] == "ok_bottom",
      str(info and info["faces"]))
c2 = add("Cone2", Part.makeCone(10, 10 - 20 * math.tan(math.radians(2)), 20))
info, r = draft(c2)
check("2 degrees (min 1, target 3) is marginal", info is not None and "marginal" in classes(info), str(info and classes(info)))
c05 = add("Cone05", Part.makeCone(10, 10 - 20 * math.tan(math.radians(0.5)), 20))
info, r = draft(c05)
check("0.5 degrees is insufficient", info is not None and "insufficient" in classes(info), str(info and classes(info)))
info, r = draft(c05, min_draft=deg(0.25), target_draft=deg(0.4))
check("thresholds move the class: 0.5 degrees is ok with min 0.25 / target 0.4",
      info is not None and "ok_top" in classes(info), str(info and classes(info)))
groove = Part.makeCylinder(10, 30).cut(Part.makeCylinder(12, 4, V(0, 0, 13)).cut(Part.makeCylinder(8, 4, V(0, 0, 13))))
ringed = add("Grooved", groove)
info, r = draft(ringed)
check("a ring groove makes exactly its two annulus faces undercut",
      info is not None and len(info["undercut_faces"]) == 2 and not info["moldable"],
      str(info and (info["undercut_faces"], classes(info))))
if info:
    zs = sorted(round(ringed.Shape.getElement(f).CenterOfMass.z, 3) for f in info["undercut_faces"])
    check("the undercut faces are at z = 13 and 17", zs == [13.0, 17.0], str(zs))
info, r = draft(ringed, undercuts=False)
check("undercut check off reports none", info is not None and not info["undercut_faces"])
ball = add("Ball", Part.makeSphere(10))
info, r = draft(ball)
check("a sphere is split by the parting plane", info is not None and classes(info) == ["split"], str(info and classes(info)))
up = Part.makeCone(10, 10 - 20 * math.tan(math.radians(5)), 20)
down = Part.makeCone(10, 10 - 20 * math.tan(math.radians(5)), 20, V(0, 0, 0), V(0, 0, -1))
spindle = add("Spindle", up.fuse(down).removeSplitter())
info, r = draft(spindle)
check("two opposed cones: parting line is the shared circle (one or two edges, total 2 pi r)",
      info is not None and 1 <= len(info["parting_edges"]) <= 2
      and near(info["parting_length_mm"], 2 * math.pi * 10, 1e-3), str(info and info["parting_edges"]))
# BUG-962: undercuts are swept (exact), a best axis can be chosen, side actions are named
tee = Part.makeBox(20, 20, 10).fuse([Part.makeBox(1, 1, 5, V(9.5, 9.5, 10)),
                                     Part.makeBox(2, 2, 1, V(9, 9, 15))]).removeSplitter()
teed = add("Tee", tee)
info, r = draft(teed)
base_top = next((f"Face{i}" for i, f in enumerate(teed.Shape.Faces, 1)
                 if abs(f.CenterOfMass.z - 10) < 1e-6 and f.Area > 300), None)
row = next((f for f in info["faces"] if f["face"] == base_top), None) if info else None
check("a 2 mm cap over a 20 mm top face (between the 4 x 4 probes) makes the top face an undercut (swept)",
      row is not None and row["class"] == "undercut" and row["undercut_method"] == "swept",
      str(row))
info, r = draft(ringed)
check("groove annuli are found by the exact sweep", info is not None and bool(info["undercut_faces"]) and all(
    f["undercut_method"] == "swept" for f in info["faces"] if f["face"] in info["undercut_faces"]),
    str(info and [(f["face"], f["undercut_method"]) for f in info["faces"]]))
pocket = add("SidePocket", Part.makeBox(30, 20, 20).cut(
    Part.makeCylinder(4, 15, V(15, 10, 10), V(1, 0, 0))))
info, r = draft(pocket, pull_direction="auto")
check("auto pull: a side pocket along X picks X (no undercut) and reports all three axes",
      info is not None and info["pull"] == [1.0, 0.0, 0.0] and info["counts"]["undercut"] == 0
      and sorted(c["axis"] for c in info["pull_candidates"]) == ["X", "Y", "Z"],
      str(info and (info["pull"], info["pull_candidates"])))
info, r = draft(pocket)
pocket_wall = next((s for s in (info or {}).get("side_actions", [])
                    if type(pocket.Shape.getElement(s["face"]).Surface).__name__ == "Cylinder"), None)
check("pulled along Z the pocket wall is an undercut released by a +X side action",
      pocket_wall is not None and pocket_wall["release"] == "+X", str(info and info["side_actions"]))
info, r = draft(spindle, parting_line=False)
check("parting_line off lists no edges", info is not None and info["parting_edges"] == [])
refused("zero pull is refused", run("CAD.ANALYZE.DRAFT", target=cube.Name, pull_direction=[0, 0, 0]), "axis")
refused("target below min is refused", run("CAD.ANALYZE.DRAFT", target=cube.Name, min_draft=deg(5), target_draft=deg(2)),
        "below")
refused("unknown target refused", run("CAD.ANALYZE.DRAFT", target="NoSuch"), "nosuch")
changed = [n for n, h in SNAP.items() if doc.getObject(n).Shape.hashCode() != h]
check("analysis changed no existing shape", not changed, str(changed))

# -------------------------------------------- revision colour diff per face (BUG-963)
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.query import QueryStatus, query_facade  # noqa: E402

register_direct(facade)

r = run("CAD.PRIMITIVE.CREATE", kind="box", name="RevBox", length=Quantity(20.0, "mm"),
        width=Quantity(20.0, "mm"), height=Quantity(20.0, "mm"))
for other in doc.Objects:  # the pull would join the bodies standing in the same place (BUG-5140)
    other.Visibility = other.Name == "RevBox"
rev_before = facade.head
revbox = doc.getObject("RevBox")
top = next(i for i, f in enumerate(revbox.Shape.Faces, 1) if f.CenterOfMass.z > 19.9)
r = run("DIRECT.PULL.PLANAR", base="RevBox", faces=[top], distance=Quantity(5.0, "mm"), result_policy="modify")
check("fixture: the box top is pulled 5 mm (a Pull feature of RevBox)", r.succeeded, getattr(r, "message", ""))
answer = query_facade(facade).ask("QUERY.REVISION_COMPARISON", actor=Actor.USER, source=Source.API,
                                  left=str(rev_before), right=str(facade.head))
diff = answer.payload if answer.status is QueryStatus.ANSWERED else {}
changed_names = [n for n, v in (diff.get("face_diff") or {}).items() if v.get("against") == "RevBox"]
row = (diff.get("face_diff") or {}).get(changed_names[0]) if changed_names else None
body = doc.getObject(changed_names[0]) if changed_names else None
if row and body is not None:
    by_face = {}
    for i, status in enumerate(row["faces"], 1):
        z = body.Shape.Faces[i - 1].CenterOfMass.z
        kind = "top" if z > 24.9 else "bottom" if z < 0.1 else "side"
        by_face.setdefault(kind, set()).add(status)
    check("BUG-963 revision diff is per face (the Pull against RevBox): bottom unchanged, 4 sides changed, new top added",
          by_face == {"bottom": {"unchanged"}, "side": {"changed"}, "top": {"added"}}
          and row["counts"] == {"unchanged": 1, "changed": 4, "added": 1}, "%s %s" % (by_face, row["counts"]))
else:
    check("BUG-963 revision diff is per face (the Pull against RevBox): bottom unchanged, 4 sides changed, new top added", False,
          "changed=%s face_diff=%s msg=%s" % (changed_names, diff.get("face_diff"), answer.message))

print("SUMMARY passed=%d failed=%d" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
