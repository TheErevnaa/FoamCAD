# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave D1 (prep / heal / defeature) headless checks, parity-completion wave D.

Each section drives a facade operation on a closed-form fixture and asserts the behaviour the
register row asked for: R4-B2 (close gaps up to X), R4-m10 (gap/overlap fix), R4-m11 (fill all
holes), R4-m13 / R4-m14 (non-manifold and self-intersection on B-Rep), R4-m15/m16/m59/R4-B6/R4-m3
(small features: edge path, one minimum-feature number), R4-B7 (merge-face tolerance + preview),
R4-B4 (blind / through filter, similar holes), R4-C4 / R4-m7 (one size, candidate list),
R4-B18 (prepare after import), R4-B1 (Fix per finding for the new stages).

Run:  foamcadcmd Test/prep_d1_check.py
"""

from __future__ import annotations

import math
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import diagnose  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 260 else detail[:260] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def deg(v: float) -> Quantity:
    return Quantity(float(v), "deg")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"d1_{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    f = Facade(graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(),
               journal=OperationJournal(), document=doc)
    register_cad(f)
    register_prep(f)
    register_cfd(f)
    register_naming(f)

    def run(command_id, **params):
        _n[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return f.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=graph.head, mode=mode,
            idempotency_key=f"d1-{_n[0]}", params=params))

    run.facade = f
    return doc, run


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def made(doc, result):
    return doc.getObject(result.created[0].identifier)


def free(shape) -> int:
    return len(diagnose._free_edges(shape))


def finding_ids(shape, **kw):
    return [f.finding_id for f in diagnose.analyze(shape, "S", interference=True, **kw).findings]


# ------------------------------------------------------------------ R4-B2: close gaps up to X

def gap_fixture(gap: float):
    box = Part.makeBox(20, 20, 20)
    top = next(f for f in box.Faces if abs(f.CenterOfMass.z - 20) < 1e-6)
    top.translate(V(0, 0, gap))
    rest = [f for f in box.Faces if abs(f.CenterOfMass.z - 20) > 1e-6]
    return Part.makeCompound(rest + [top])


def sew_close_gaps() -> None:
    print("\nR4-B2: Stitch closes gaps up to one number")
    doc, run = session()
    obj = add(doc, "Gappy", gap_fixture(0.05))
    check("fixture: 8 free edges, no solid", free(obj.Shape) == 8 and not obj.Shape.Solids, str(free(obj.Shape)))
    r = run("PREP.SEW", target=obj.Name)
    check("the default 0.01 mm stitch cannot close a 0.05 mm gap", not r.succeeded, (r.message or "")[:140])
    r = run("PREP.SEW", target=obj.Name, close_gaps=mm(0.02))
    check("close_gaps 0.02 mm still refuses it", not r.succeeded, (r.message or "")[:140])
    r = run("PREP.SEW", target=obj.Name, close_gaps=mm(0.1), _mode=ExecutionMode.DRY_RUN)
    review = artifact(r, "prep_review") or {}
    check("a preview of close_gaps 0.1 mm reports the deviation and commits nothing",
          len(doc.Objects) == 1 and review.get("max_deviation_mm") is not None,
          f"deviation {review.get('max_deviation_mm')} mm, objects {len(doc.Objects)}")
    r = run("PREP.SEW", target=obj.Name, close_gaps=mm(0.1))
    ok = r.succeeded or r.needs_review
    check("close_gaps 0.1 mm stitches it", ok, (r.message or "")[:160])
    if ok:
        out = made(doc, r).Shape
        check("the result is a closed valid solid", len(out.Solids) == 1 and free(out) == 0 and out.isValid(),
              f"solids {len(out.Solids)} free {free(out)}")
        rec = artifact(r, "operation_record") or {}
        check("measured deviation within the 0.1 mm gap", rec.get("max_deviation_mm", 9) <= 0.1 + 1e-9,
              str(rec.get("max_deviation_mm")))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m11: fill all holes

def holed_box():
    """A closed box shell whose top has a 4 mm hole and whose +X side has a 12 mm hole."""
    box = Part.makeBox(40, 40, 40)
    faces = []
    for f in box.Faces:
        c = f.CenterOfMass
        if abs(c.z - 40) < 1e-6:
            hole = Part.Wire(Part.makeCircle(2, V(20, 20, 40)))
            faces.append(Part.Face(f.OuterWire, ) if False else Part.makeFace([f.OuterWire, hole], "Part::FaceMakerBullseye"))
        elif abs(c.x - 40) < 1e-6:
            hole = Part.Wire(Part.makeCircle(6, V(40, 20, 20), V(1, 0, 0)))
            faces.append(Part.makeFace([f.OuterWire, hole], "Part::FaceMakerBullseye"))
        else:
            faces.append(f)
    shell = Part.Shell(faces)
    shell.sewShape(1e-6)
    return shell


def fill_holes() -> None:
    print("\nR4-m11: Fill Holes closes every free loop, optionally only small ones")
    doc, run = session()
    obj = add(doc, "Holey", holed_box())
    loops = len(diagnose.openings(obj.Shape))
    check("fixture: two openings", loops == 2, f"{loops} openings, free edges {free(obj.Shape)}")
    r = run("PREP.FILL_HOLES", target=obj.Name, max_hole_size=mm(8))
    ok = r.succeeded or r.needs_review
    check("max_hole_size 8 mm (box diagonal 5.7 vs 17) fills only the small hole", ok, (r.message or "")[:160])
    if ok:
        out = made(doc, r)
        rep = artifact(r, "fill_holes_report") or {}
        check("one hole filled, one over the limit", rep.get("filled") == 1 and rep.get("too_large") == 1, str(rep))
        check("one opening remains", len(diagnose.openings(out.Shape)) == 1, str(len(diagnose.openings(out.Shape))))
    r = run("PREP.FILL_HOLES", target=obj.Name)
    ok = r.succeeded or r.needs_review
    check("with no limit every hole is filled", ok, (r.message or "")[:160])
    if ok:
        out = made(doc, r).Shape
        check("the result is a closed solid of the box volume (40^3)",
              len(out.Solids) == 1 and free(out) == 0 and abs(out.Volume - 64000) < 1.0,
              f"solids {len(out.Solids)} free {free(out)} volume {out.Volume:.1f}")
        rep = artifact(r, "fill_holes_report") or {}
        check("both planar", rep.get("planar") == 2 and rep.get("filled") == 2, str(rep))
    sound = add(doc, "Sound", Part.makeBox(5, 5, 5))
    r = run("PREP.FILL_HOLES", target=sound.Name)
    check("a closed solid is refused with the reason", not r.succeeded and "no free edges" in (r.message or ""),
          (r.message or "")[:140])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m13: non-manifold

def two_boxes_sharing_an_edge():
    a = Part.makeBox(10, 10, 10)
    b = Part.makeBox(10, 10, 10, V(10, 10, 0))
    fused, _map = a.generalFuse([b])
    return Part.Shell([f for s in fused.Solids for f in s.Faces])


def non_manifold() -> None:
    print("\nR4-m13: non-manifold edges are reported and split into manifold pieces")
    doc, run = session()
    obj = add(doc, "Pinched", two_boxes_sharing_an_edge())
    ids = finding_ids(obj.Shape)
    check("Check reports GEOM.NON_MANIFOLD", "GEOM.NON_MANIFOLD" in ids, str(ids))
    r = run("PREP.FIX_TOPOLOGY", target=obj.Name, mode="non_manifold")
    ok = r.succeeded or r.needs_review
    check("PREP.FIX_TOPOLOGY splits it", ok, (r.message or "")[:160])
    if ok:
        out = made(doc, r).Shape
        rep = artifact(r, "topology_fix_report") or {}
        check("two closed solids, no shared edge left", len(out.Solids) == 2 and rep.get("non_manifold_edges_after") == 0
              and "GEOM.NON_MANIFOLD" not in finding_ids(out), str(rep))
        check("the volume is unchanged (2000)", abs(sum(s.Volume for s in out.Solids) - 2000) < 1e-6,
              str(sum(s.Volume for s in out.Solids)))
    r = run("PREP.FIX", target=obj.Name, findings=["GEOM.NON_MANIFOLD"])
    check("Fix on the finding runs the same stage", r.succeeded or r.needs_review, (r.message or "")[:160])
    if r.succeeded or r.needs_review:
        rep = artifact(r, "fix_report") or {}
        check("the report names PREP.FIX_TOPOLOGY applied", any(
            s["operation"] == "PREP.FIX_TOPOLOGY" and s["status"] == "applied" for s in rep.get("stages", [])),
            str([(s["operation"], s["status"]) for s in rep.get("stages", [])]))
    clean = add(doc, "Clean", Part.makeBox(4, 4, 4))
    r = run("PREP.FIX_TOPOLOGY", target=clean.Name, mode="non_manifold")
    check("a manifold body has nothing to do", not r.succeeded, (r.message or "")[:120])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m14: self-intersection

def crossing_lumps():
    a = Part.makeBox(10, 10, 10)
    c = Part.makeBox(10, 10, 10, V(5, 5, 5))
    return Part.Shell(a.Faces + c.Faces)  # two closed surface lumps that cross: the kernel flags SelfIntersect


def self_intersection() -> None:
    print("\nR4-m14: a self-intersecting solid made of crossing lumps is fused")
    doc, run = session()
    obj = add(doc, "Crossed", crossing_lumps())
    ids = finding_ids(obj.Shape)
    check("Check reports GEOM.SELF_INTERSECT", "GEOM.SELF_INTERSECT" in ids, str(ids))
    r = run("PREP.FIX_TOPOLOGY", target=obj.Name, mode="self_intersection")
    ok = r.succeeded or r.needs_review
    check("PREP.FIX_TOPOLOGY mode self_intersection succeeds", ok, (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        check("a valid single solid of the union volume (1875)",
              out.isValid() and len(out.Solids) == 1 and abs(out.Volume - 1875) < 1e-3,
              f"valid {out.isValid()} solids {len(out.Solids)} volume {out.Volume:.3f}")
        check("Check no longer reports it", "GEOM.SELF_INTERSECT" not in finding_ids(out), str(finding_ids(out)))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m10: overlap and gap

def overlap_and_gap() -> None:
    print("\nR4-m10: overlap is trimmed; a gap is closed up to a limit")
    doc, run = session()
    a = Part.makeBox(10, 10, 10)
    b = Part.makeBox(10, 10, 10, V(5, 5, 5))
    obj = add(doc, "Overlap", Part.makeCompound([a, b]))
    check("Check reports GEOM.OVERLAP", "GEOM.OVERLAP" in finding_ids(obj.Shape), str(finding_ids(obj.Shape)))
    r = run("PREP.FIX_TOPOLOGY", target=obj.Name, mode="overlap")
    ok = r.succeeded or r.needs_review
    check("overlap trim succeeds", ok, (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        check("two solids that no longer share volume, union volume unchanged (1875)",
              len(out.Solids) == 2 and out.Solids[0].common(out.Solids[1]).Volume < 1e-6
              and abs(sum(s.Volume for s in out.Solids) - 1875) < 1e-3,
              f"volumes {[round(s.Volume, 3) for s in out.Solids]}")
        check("Check no longer reports GEOM.OVERLAP", "GEOM.OVERLAP" not in finding_ids(out), str(finding_ids(out)))
    gap = add(doc, "Gap", Part.makeCompound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10.3, 0, 0))]))
    r = run("PREP.FIX_TOPOLOGY", target=gap.Name, mode="gap", close_gaps=mm(0.1))
    check("a 0.3 mm gap is left alone under a 0.1 mm limit", not r.succeeded, (r.message or "")[:140])
    r = run("PREP.FIX_TOPOLOGY", target=gap.Name, mode="gap")
    check("mode gap without close_gaps is an input error", not r.succeeded and "close_gaps" in (r.message or ""),
          (r.message or "")[:140])
    r = run("PREP.FIX_TOPOLOGY", target=gap.Name, mode="gap", close_gaps=mm(0.5))
    ok = r.succeeded or r.needs_review
    check("close_gaps 0.5 mm snaps the bodies together", ok, (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        d = out.Solids[0].distToShape(out.Solids[1])[0]
        check("they now touch (distance 0) and keep their volumes", d < 1e-6 and abs(out.Volume - 2000) < 1e-6,
              f"distance {d:.3g} volume {out.Volume}")
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ small features

def notched_box():
    return Part.makeBox(20, 20, 20).cut(Part.makeBox(0.001, 5, 5, V(10, 0, 0)))


def small_features() -> None:
    print("\nR4-m16 / R4-B6 / R4-m59: short edges collapse; one minimum-feature number")
    doc, run = session()
    obj = add(doc, "Notched", notched_box())
    short = [e for e in obj.Shape.Edges if e.Length < 0.01]
    check("fixture has short edges", len(short) >= 3, str(len(short)))
    d = diagnose.analyze(obj.Shape, "S", interference=False, min_feature_mm=0.01)
    check("ANALYZE min_feature is the short-edge threshold and the one number reported",
          d.thresholds["short_edge_mm"] == 0.01 and d.thresholds["min_feature_mm"] == 0.01
          and d.thresholds["basis"] == "min_feature" and "GEOM.SHORT_EDGES" in [f.finding_id for f in d.findings],
          str(d.thresholds))
    r = run("PREP.ANALYZE", target=obj.Name, min_feature=mm(0.01))
    diag = artifact(r, "diagnosis") or {}
    check("the facade passes min_feature to Check", diag.get("thresholds", {}).get("min_feature_mm") == 0.01,
          str(diag.get("thresholds")))
    r = run("PREP.REMOVE_SMALL", target=obj.Name, min_edge=mm(0.01))
    ok = r.succeeded or r.needs_review
    check("min_edge collapses the short edges", ok, (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        left = [e for e in out.Edges if e.Length < 0.01]
        check("no short edge left, still a valid solid", not left and out.isValid() and len(out.Solids) == 1,
              f"{len(left)} short, valid {out.isValid()}")
        check("faces were left alone by an edge-only pass", len(out.Faces) >= 1 and artifact(r, "short_edge_report")
              is not None, str(artifact(r, "short_edge_report")))
    bump = Part.makeBox(30, 30, 30).fuse(Part.makeBox(0.2, 0.2, 0.2, V(10, 10, 30))).removeSplitter()
    obj2 = add(doc, "Bump", bump)
    r = run("PREP.REMOVE_SMALL", target=obj2.Name, min_feature=mm(0.5), max_deviation=mm(1))
    ok = r.succeeded or r.needs_review
    check("min_feature 0.5 mm removes a 0.2 mm bump (faces under 0.25 mm^2 and edges under 0.5 mm)", ok,
          (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        check("the box is a plain 6-face box again", len(out.Faces) == 6 and abs(out.Volume - 27000) < 1e-3,
              f"faces {len(out.Faces)} volume {out.Volume:.4f}")
    r = run("PREP.FIX", target=obj.Name, findings=["GEOM.SHORT_EDGES"], min_feature=mm(0.01))
    check("Fix with min_feature handles the short-edge finding", r.succeeded or r.needs_review, (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-B7: merge faces

def kinked_prism():
    profile = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 0, 10), V(5, 0, 10.0436), V(0, 0, 10), V(0, 0, 0)])
    return Part.Face(profile).extrude(V(0, 10, 0))


def merge_faces() -> None:
    print("\nR4-B7: Merge Faces takes an angular tolerance and previews the face count")
    doc, run = session()
    obj = add(doc, "Kinked", kinked_prism())
    before = len(obj.Shape.Faces)
    r = run("PREP.MERGE_FACES", target=obj.Name)
    check("exact merge finds nothing to merge on a 1 degree kink", not r.succeeded, (r.message or "")[:140])
    r = run("PREP.MERGE_FACES", target=obj.Name, angular_tolerance=deg(2), tolerance=mm(0.1),
            _mode=ExecutionMode.DRY_RUN)
    intent = artifact(r, "repair_intent") or {}
    check("the preview shows faces before -> after and commits nothing",
          len(doc.Objects) == 1 and intent.get("before", {}).get("faces") == before
          and intent.get("after", {}).get("faces") == before - 1, str(intent) + f" objs={len(doc.Objects)}")
    r = run("PREP.MERGE_FACES", target=obj.Name, angular_tolerance=deg(2), tolerance=mm(0.1))
    ok = r.succeeded or r.needs_review
    check("angular_tolerance 2 deg + tolerance 0.1 mm merges the two near-coplanar faces", ok, (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        check("one face fewer, valid solid", len(out.Faces) == before - 1 and out.isValid() and len(out.Solids) == 1,
              f"faces {len(out.Faces)} (was {before})")
    r = run("PREP.MERGE_FACES", target=obj.Name, angular_tolerance=deg(0.1), tolerance=mm(0.1))
    check("a tolerance narrower than the kink merges nothing", not r.succeeded, (r.message or "")[:140])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ holes and defeature rules

def plate():
    p = Part.makeBox(60, 40, 10)
    for x in (10, 25):  # two through holes d=6
        p = p.cut(Part.makeCylinder(3, 10, V(x, 10, 0)))
    p = p.cut(Part.makeCylinder(3, 6, V(45, 10, 4)))    # blind d=6
    p = p.cut(Part.makeCylinder(2, 6, V(45, 30, 4)))    # blind d=4
    return p.removeSplitter()


def hole_faces(shape):
    return [i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]


def holes_and_rules() -> None:
    print("\nR4-B4 / R4-C4 / R4-m7: hole kind filter, similar holes, one size, candidate list")
    doc, run = session()
    obj = add(doc, "Plate", plate())
    cyl = hole_faces(obj.Shape)
    check("fixture: four cylindrical hole faces", len(cyl) == 4, str(cyl))
    for kind, expect in (("through", 2), ("blind", 2), ("any", 4)):
        r = run("PREP.DEFEATURE.RULE", target=obj.Name, max_hole_diameter=mm(10), hole_type=kind, plan_only=True)
        plan = artifact(r, "defeature_plan") or {}
        n = sum(row["matched"] for row in plan.get("rules", []))
        check(f"rule hole_type={kind} matches {expect} holes", n == expect, str(n))
    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, max_diameter=mm(10), hole_type="blind")
    ok = r.succeeded or r.needs_review
    check("HOLE hole_type=blind removes the blind holes only", ok, (r.message or "")[:160])
    if ok:
        left = hole_faces(made(doc, r).Shape)
        check("the two through holes remain", len(left) == 2, str(left))
    one = [i for i in cyl if abs(obj.Shape.Faces[i - 1].Surface.Radius - 3) < 1e-6
           and obj.Shape.Faces[i - 1].CenterOfMass.x < 30][:1]
    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=one, similar=True)
    ok = r.succeeded or r.needs_review
    check("one through hole face + similar removes both d=6 through holes only", ok, (r.message or "")[:160])
    if ok:
        left = hole_faces(made(doc, r).Shape)
        check("the two blind holes remain", len(left) == 2, str(left))
    # one size
    block = Part.makeBox(60, 50, 40).fuse(Part.makeCylinder(3, 2, V(40, 25, 40))).cut(
        Part.makeCylinder(2, 40, V(10, 10, 0)))
    big = add(doc, "Block", block.removeSplitter())
    r = run("PREP.DEFEATURE.RULE", target=big.Name, size=mm(6), plan_only=True)
    plan = artifact(r, "defeature_plan") or {}
    rules = {row["rule"]: row["matched"] for row in plan.get("rules", [])}
    check("size 6 mm plans every feature type at once (7 rules)", len(rules) == 7, str(rules))
    check("it matches the d=4 hole and the d=6 boss", rules.get("hole_diameter_below_threshold") == 1
          and rules.get("boss_diameter_below_threshold") == 1, str(rules))
    r = run("PREP.DEFEATURE.RULE", target=big.Name, size=mm(6), max_hole_diameter=mm(1), plan_only=True)
    rules = {row["rule"]: row["matched"] for row in (artifact(r, "defeature_plan") or {}).get("rules", [])}
    check("an explicit rule overrides the size", rules.get("hole_diameter_below_threshold") == 0, str(rules))
    # candidate list and exclusion
    r = run("PREP.DEFEATURE.RULE", target=big.Name, size=mm(6), plan_only=True)
    plan = artifact(r, "defeature_plan") or {}
    cands = plan.get("candidates", [])
    check("the plan lists every candidate feature with its faces", len(cands) >= 2 and all(c["faces"] for c in cands),
          str(cands))
    skip = next(c for c in cands if c["rule"].startswith("boss"))
    r2 = run("PREP.DEFEATURE.RULE", target=big.Name, size=mm(6), exclude_faces=skip["faces"], plan_only=True)
    plan2 = artifact(r2, "defeature_plan") or {}
    check("excluding the boss's faces lowers the removal count and marks the candidate excluded",
          plan2["faces_to_remove"] == plan["faces_to_remove"] - len(skip["faces"])
          and any(c["excluded"] for c in plan2["candidates"]),
          f"{plan['faces_to_remove']} -> {plan2['faces_to_remove']}")
    r = run("PREP.DEFEATURE.RULE", target=big.Name, size=mm(6), exclude_faces=skip["faces"])
    ok = r.succeeded or r.needs_review
    check("applying with the exclusion removes the hole and keeps the boss", ok, (r.message or "")[:160])
    if ok:
        out = made(doc, r).Shape
        boss = [f for f in out.Faces if type(f.Surface).__name__ == "Cylinder"]
        check("a cylinder (the boss) is still there, the hole is gone", len(boss) == 1
              and boss[0].CenterOfMass.z > 39, str(len(boss)))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-B18: prepare after import

def prepare_after_import() -> None:
    print("\nR4-B18: prepare after import repairs the bodies in the same command")
    tmp = Path(tempfile.mkdtemp(prefix="d1imp_"))
    path = tmp / "sliver.step"
    box = Part.makeBox(20, 20, 20)
    sliver = box.makeChamfer(0.003, [box.Edges[0]]).removeSplitter()  # one 0.003 mm sliver face
    sliver.exportStep(str(path))

    def bodies(doc):
        return [o for o in doc.Objects if getattr(o, "Shape", None) is not None and not o.Shape.isNull()]

    doc, run = session()
    r = run("DOC.IMPORT.STEP", path=str(path), structure=False)
    plain = len(bodies(doc)[0].Shape.Faces) if r.succeeded and bodies(doc) else -1
    check("a plain import keeps the file as it is (sliver face present)", plain == 7, f"{plain} faces")
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    r = run("DOC.IMPORT.STEP", path=str(path), structure=False, prepare=True)
    ok = r.succeeded or r.needs_review
    check("import with prepare=True succeeds", ok, (r.message or "")[:200])
    if ok:
        rep = artifact(r, "import_report") or {}
        rows = rep.get("prepare") or []
        check("the import report has a prepare row saying repaired", rows and rows[0]["status"] == "repaired", str(rows))
        got = bodies(doc)
        check("the imported body lost its sliver faces", got and len(got[0].Shape.Faces) < plain
              and got[0].Shape.isValid() and len(got[0].Shape.Solids) == 1,
              str([(len(b.Shape.Faces), len(b.Shape.Solids)) for b in got]))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ main

SECTIONS = (sew_close_gaps, fill_holes, non_manifold, self_intersection, overlap_and_gap, small_features,
            merge_faces, holes_and_rules, prepare_after_import)


def main() -> None:
    for section in SECTIONS:
        try:
            section()
        except Exception:  # noqa: BLE001 - one section crashing is a failure, not the end of the run
            print(traceback.format_exc())
            check(section.__name__ + " ran to the end", False, "exception")
    print()
    if _failures:
        print(f"RESULT: FAIL ({len(_failures)}): {_failures}")
    else:
        print("RESULT: PASS")


main()
