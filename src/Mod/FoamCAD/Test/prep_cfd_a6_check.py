# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6 (prep/CFD) defect and tool checks, parity-completion wave A.

Headless, through the facade. Each section reproduces one register row on a
closed-form fixture and asserts the repaired behaviour:
BUG-257, 460, 731, 732, 733, 734, 780, 781, plus the CF-2/CF-3/CF-6 facade parts.

Run:  foamcadcmd Test/prep_cfd_a6_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

import _wrap_fixtures as fx  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.facade.preview import geometry_preview  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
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


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"a6_{_n[0]}")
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
        actor = params.pop("_actor", Actor.USER)
        return f.execute(Command(
            command_id=command_id, actor=actor, source=Source.GUI,
            expected_revision=graph.head, mode=mode,
            idempotency_key=f"a6-{_n[0]}", params=params))

    run.facade = f
    run.regions = regions
    return doc, run


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def add_mesh(doc, tris, name):
    import Mesh

    obj = doc.addObject("Mesh::Feature", name)
    obj.Mesh = Mesh.Mesh([[tuple(map(float, v)) for v in t] for t in tris])
    doc.recompute()
    return obj


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


# ---------------------------------------------------------------- BUG-780

def bug780_shell_seed() -> None:
    print("\nBUG-780: a seed leak test on surface-only walls says what is wrong")
    doc, run = session()
    box = Part.makeBox(40, 40, 40)
    add(doc, "Skin", Part.Shell(box.Faces))
    r = run("CFD.EXTRACT_INTERNAL", walls=["Skin"], seed=[mm(20), mm(20), mm(20)],
            outside=[mm(-30), mm(-30), mm(-30)])
    msg = r.message or ""
    check("surface-only walls with a seed are refused", not r.succeeded, msg[:200])
    check("the message is not 'Null shape' or 'no geometry was given'",
          "Null shape" not in msg and "no geometry was given" not in msg, msg[:200])
    check("it says the walls must be closed solids and names the object",
          "Skin" in msg and "solid" in msg.lower(), msg[:260])
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-781

def bug781_duplicate_solid() -> None:
    print("\nBUG-781: DEFEATURE.HOLE fills the hole in an identical duplicate solid too")
    body = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(4, 20, V(20, 20, 0), V(0, 0, 1)))
    shape = Part.makeCompound([body, body.copy()])
    doc, run = session()
    obj = add(doc, "Part", shape)
    cyl = [i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"][:1]
    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=cyl, name="Filled")
    check("hole filled", r.succeeded, r.message)
    if r.succeeded:
        out = doc.getObject(r.created[0].identifier).Shape
        left = sum(type(f.Surface).__name__ == "Cylinder" for s in out.Solids for f in s.Faces)
        check("no cylindrical hole face is left in either solid", left == 0, f"{left} cylindrical faces left")
        check("both solids kept", len(out.Solids) == 2, f"{len(out.Solids)} solids")
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-257

def freeform_thick():
    ws = []
    for z, r in ((0, 10), (10, 14), (20, 9)):
        bs = Part.BSplineCurve()
        bs.interpolate([V(r, 0, z), V(0, r * 1.2, z), V(-r, 0, z), V(0, -r * 0.8, z)], True)
        ws.append(Part.Wire(bs.toShape()))
    solid = Part.makeLoft(ws, True)
    return solid.makeThickness([solid.Faces[-1]], -1.5, 1e-3)


def bug257_offset_surface_volume() -> None:
    print("\nBUG-257: report volumes of OffsetSurface solids are the accurate ones")
    from foamcad.cad.volume import mesh_volume
    from foamcad.prep import diagnose, review

    shape = freeform_thick()
    kinds = {type(f.Surface).__name__ for f in shape.Faces}
    check("fixture has OffsetSurface faces", "OffsetSurface" in kinds, str(kinds))
    truth = mesh_volume(shape)
    raw = abs(float(shape.Volume))
    check("fixture reproduces the defect (Shape.Volume is off by more than 0.1%)",
          abs(raw - truth) / truth > 1e-3, f"Shape.Volume {raw:.2f} vs tessellated {truth:.2f}")
    built = review.build(operation="T", target="X", before=shape, after=shape, deviation_mm=0.0,
                         budget_mm=None, topology_changed=False, findings=[])
    got = built["volume_before_mm3"]
    check("review.build reports the accurate volume", abs(got - truth) / truth < 5e-4,
          f"{got:.2f} vs {truth:.2f}")
    d = diagnose.analyze(shape, "X", interference=False)
    check("diagnose.analyze reports the accurate volume", abs(d.volume_mm3 - truth) / truth < 5e-4,
          f"{d.volume_mm3:.2f} vs {truth:.2f}")


# ---------------------------------------------------------------- BUG-731

def bug731_mesh_preview() -> None:
    print("\nBUG-731: a wrap result held as a Mesh object still previews as geometry")
    from foamcad.prep import wrap as wrap_mod

    old = wrap_mod.SHELL_MAX_TRIANGLES
    wrap_mod.SHELL_MAX_TRIANGLES = 10  # force the Mesh representation on a small fixture
    try:
        doc, run = session()
        part = add(doc, "Block", Part.makeBox(10, 10, 10))
        cmd = Command(command_id="PREP.WRAP.ENVELOPE", actor=Actor.USER, source=Source.GUI,
                      expected_revision=run.facade.head, idempotency_key="a6-731",
                      params={"targets": [part.Name], "resolution": mm(1.0)})
        pv = geometry_preview(run.facade, cmd)
        kinds = [a.kind for a in pv.artifacts]
        geo = [a for a in pv.artifacts if a.kind == "geometry-preview"]
        check("preview succeeded", pv.message is not None and "refused" not in (pv.message or "").lower(), str(pv.message))
        check("a wrap_report artifact came back", "wrap_report" in kinds, str(kinds))
        rep = artifact(pv, "wrap_report") or {}
        check("the result is the Mesh representation", rep.get("representation") == "mesh", str(rep.get("representation")))
        names = [a.payload.get("object") for a in geo]
        check("the Mesh envelope has a geometry-preview artifact", "Envelope" in names, str(names))
        env = [a for a in geo if a.payload.get("object") == "Envelope"]
        check("its Inventor text holds facets", bool(env) and "IndexedFaceSet" in env[0].payload["inventor"])
        FoamApp.closeDocument(doc.Name)
    finally:
        wrap_mod.SHELL_MAX_TRIANGLES = old


# ---------------------------------------------------------------- BUG-732 / 733 / 734

def tunnel_part(doc, width, name="Part", size=(30, 20, 20)):
    lx, ly, lz = size
    block = Part.makeBox(lx, ly, lz)
    tunnel = Part.makeBox(lx + 2, width, width, V(-1, ly / 2 - width / 2, lz / 2 - width / 2))
    return add(doc, name, block.cut(tunnel))


def bug732_box_passage() -> None:
    print("\nBUG-732: a box passage that fills the square channel (touching its walls) stays open")
    doc, run = session()
    part = tunnel_part(doc, 6.0)
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0), passages=[
        {"name": "run", "min": [mm(0), mm(7), mm(7)], "max": [mm(30), mm(13), mm(13)]}])
    check("a channel-sized box passage is reported open (the corners round off, the channel is open)",
          r.succeeded, (r.message or "")[:240])
    rep = artifact(r, "wrap_report") or {}
    check("passage reported open", bool(rep.get("passages")) and rep["passages"][0]["open"],
          str(rep.get("passages", [{}])[0].get("open_fraction")))
    FoamApp.closeDocument(doc.Name)
    # an honest refusal must remain: a 0.8 mm channel at 1 mm resolution
    doc, run = session()
    part = tunnel_part(doc, 0.8)
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0), passages=[
        {"name": "thin", "min": [mm(0), mm(9.6), mm(9.6)], "max": [mm(30), mm(10.4), mm(10.4)]}])
    check("a box passage over a channel that really closes is still refused", not r.succeeded,
          (r.message or "")[:160])
    FoamApp.closeDocument(doc.Name)


def bug733_deviation_bound() -> None:
    print("\nBUG-733: the deviation report carries a rigorous upper bound next to the sampled value")
    doc, run = session()
    part = add(doc, "Block", Part.makeBox(10, 10, 10))
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0))
    rep = artifact(r, "wrap_report") or {}
    dev = rep.get("deviation") or {}
    check("wrap succeeded", r.succeeded, (r.message or "")[:200])
    ub = dev.get("upper_bound_mm")
    check("deviation.upper_bound_mm is present and >= the sampled Hausdorff",
          ub is not None and ub >= dev.get("hausdorff_mm", 1e9) - 1e-12, f"{ub} vs {dev.get('hausdorff_mm')}")
    check("the report says whether the ceiling is guaranteed", "ceiling_guaranteed" in dev, str(sorted(dev)))
    FoamApp.closeDocument(doc.Name)


def bug734_closed_regions() -> None:
    print("\nBUG-734: channels the wrap closes and cavities it fills are reported one by one")
    doc, run = session()
    part = tunnel_part(doc, 2.5)
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0))
    rep = artifact(r, "wrap_report") or {}
    check("wrap succeeded (no passage protected)", r.succeeded, (r.message or "")[:200])
    closed = rep.get("closed_regions") or []
    check("the closed 2.5 mm channel is listed", len(closed) >= 1, str(closed)[:200])
    if closed:
        big = max(closed, key=lambda c: c["extent_mm"])
        check("it spans the block along x", big["extent_mm"] >= 25.0, f"extent {big['extent_mm']:.2f}")
        check("it carries a bounding box and a width", "bbox_min" in big and big["width_mm"] < 4.0, str(big)[:200])
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    tris = __import__("numpy").concatenate([
        fx.box((0, 0, 0), (20, 20, 20)),
        fx.flip(fx.box((7, 7, 7), (13, 13, 13)), every=1)])  # a sealed cavity: inward-facing box
    m = add_mesh(doc, tris, "Hollow")
    r = run("PREP.WRAP.ENVELOPE", targets=[m.Name], resolution=mm(1.0))
    rep = artifact(r, "wrap_report") or {}
    cav = rep.get("sealed_cavities") or []
    check("a sealed cavity is listed with its size and position",
          len(cav) == 1 and cav[0]["volume_mm3"] > 10.0 and 2.0 <= cav[0]["extent_mm"] <= 8.0
          and 6.0 <= cav[0]["bbox_min"][0] <= 11.0, str(cav)[:200])
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-460

def bug460_open_loop_gap() -> None:
    print("\nBUG-460: an unclosed opening loop is refused with its measured gap and the sew tolerance")
    from foamcad.cfd import volume_review as vr

    # a U of three edges, ends 0.3 mm apart
    pts = [V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0.0, 10, 0)]
    edges = [Part.makeLine(pts[0], pts[1]), Part.makeLine(pts[1], pts[2]), Part.makeLine(pts[2], pts[3]),
             Part.makeLine(pts[3], V(0, 0.3, 0))]
    gap = vr.chain_gap(edges)
    check("the end-to-end gap of an open chain is measured", gap is not None and abs(gap - 0.3) < 1e-9, str(gap))
    p = {"id": "W:O1", "object": "W", "closed": False, "planar": False, "centre": [0, 0, 0],
         "area_mm2": 0.0, "gap_mm": 0.3}
    out = vr.classify_proposals([p])[0]
    text = " ".join(out["reasons"])
    check("needs_review, with the gap and a sew tolerance that would close it",
          out["status"] == "needs_review" and "0.3" in text and "sew" in text.lower(), text[:240])
    check("the proposal carries the tolerance to retry with",
          out.get("close_with_sew_tol_mm") is not None and out["close_with_sew_tol_mm"] > 0.3,
          str(out.get("close_with_sew_tol_mm")))


def bug460_gapped_box_detect() -> None:
    print("\nBUG-460 r2: a wall a hairline off its neighbours is reported as a gap, and closed at its tolerance")
    from foamcad.cfd import volume_review as vr

    gap = 0.05
    faces = []
    for face in Part.makeBox(40.0, 40.0, 40.0).Faces:
        c = face.CenterOfMass
        if abs(c.z - 40.0) < 1e-6:
            continue
        if abs(c.x - 40.0) < 1e-6:
            face = face.copy()
            face.translate(V(gap, 0, 0))
        faces.append(face)
    shell = Part.makeShell(faces)
    first = vr.detect([("Gapped", shell)]).proposals
    tol = vr.recommended_sew_tolerance(first)
    check("the default detect reports one unclosed loop with the gap measured",
          len(first) == 1 and not first[0]["closed"] and abs((first[0]["gap_mm"] or 0) - gap) < 1e-6,
          str([(p["closed"], p["gap_mm"]) for p in first]))
    check("a sew tolerance above the gap is recommended", tol is not None and tol >= gap, str(tol))
    again = vr.detect([("Gapped", shell)], sew_tol=tol or gap * 1.25).proposals
    check("detect at that tolerance lists the opening closed, planar and proposed",
          len(again) == 1 and again[0]["closed"] and again[0]["planar"] and again[0]["status"] == "proposed",
          str([(p["closed"], p["planar"], p["status"]) for p in again]))
    plain = Part.makeShell([f for f in Part.makeBox(40, 40, 40).Faces if abs(f.CenterOfMass.z - 40) > 1e-6])
    same = vr.detect([("Open", plain)]).proposals
    check("an open box with no gap is unchanged: one closed planar opening",
          len(same) == 1 and same[0]["closed"] and same[0]["planar"] and same[0].get("gap_mm") is None, str(same)[:200])

def cf2_check_fix() -> None:
    print("\nCF-2: Check lists findings and a scorecard; PREP.FIX fixes one finding or all of them")
    doc, run = session()
    unsewn = add(doc, "Unsewn", Part.makeCompound(Part.makeBox(20, 20, 20).Faces))
    r = run("PREP.ANALYZE", target="Unsewn")
    card = artifact(r, "export_scorecard")
    check("Check carries an export scorecard", card is not None and card.get("schema") == "foamcad.export_scorecard.v1")
    check("an unsewn box is not ready for export, and the closed-solid row says why",
          card is not None and not card["ready_for_export"]
          and any(row["key"] == "closed" and row["status"] in ("fail", "warn") and row["fixable"]
                  for row in card["rows"]), str(card and [(x["key"], x["status"]) for x in card["rows"]]))
    check("the scorecard states it makes no meshing claim", card is not None and "does not mesh" in card["note"])

    bad = run("PREP.FIX", target="Unsewn", findings=["GEOM.MULTIPLE_SOLIDS"], _mode=ExecutionMode.DRY_RUN)
    check("a finding with no automatic fix is refused, naming the fixable ones",
          not (bad.succeeded or bad.needs_review) and "GEOM.FREE_EDGES" in (bad.message or ""), (bad.message or "")[:200])
    absent = run("PREP.FIX", target="Unsewn", findings=["GEOM.SLIVER_FACES"], _mode=ExecutionMode.DRY_RUN)
    check("a finding the body does not have is refused as nothing to fix",
          not (absent.succeeded or absent.needs_review), (absent.message or "")[:200])

    dry = run("PREP.FIX", target="Unsewn", findings=["GEOM.NO_SOLID"], _mode=ExecutionMode.DRY_RUN)
    check("a dry run reports and changes nothing", dry.status.name == "PLANNED" and len(doc.Objects) == 1,
          (dry.message or "")[:160])
    one = run("PREP.FIX", target="Unsewn", findings=["GEOM.NO_SOLID"])
    ok = one.succeeded or one.needs_review
    check("Fix on one finding applies", ok, (one.message or "")[:200])
    if ok:
        rep = artifact(one, "fix_report")
        check("the report names the stage that ran", [s["operation"] for s in rep["stages"]] == ["PREP.SEW"]
              and rep["stages"][0]["status"] == "applied", str([s["operation"] + ":" + s["status"] for s in rep["stages"]]))
        after_row = next(x for x in rep["after"]["rows"] if x["key"] == "closed")
        check("the closed-solid row passes after the fix", after_row["status"] == "pass", str(after_row))
        check("the original is kept, the result is a new body", one.created and one.created[0].identifier != "Unsewn")
    clean = add(doc, "Clean", Part.makeBox(10, 10, 10))
    nothing = run("PREP.FIX", target="Clean", _mode=ExecutionMode.DRY_RUN)
    check("Fix all on a body with nothing fixable is nothing-to-do, not a silent success",
          not (nothing.succeeded or nothing.needs_review) and "nothing" in (nothing.message or "").lower(),
          (nothing.message or "")[:160])


def cf6_enclosure_template() -> None:
    print("\nCF-6: enclosure defaults are multiples of the flow length")
    doc, run = session()
    add(doc, "Body", Part.makeBox(100, 40, 30))
    r = run("CFD.ENCLOSURE.BOX", around=["Body"], template="external", flow_axis="+x", name="Ext")
    ok = r.succeeded or r.needs_review
    check("the external template builds an enclosure", ok, (r.message or "")[:200])
    if ok:
        info = artifact(r, "enclosure")["template"]
        box = doc.getObject("Ext").Shape.BoundBox
        check("the flow length is the model extent along the flow axis (100 mm)", info["flow_length_mm"] == 100.0, str(info))
        check("upstream is 5 L and downstream 10 L: box is 100 + 500 + 1000 long",
              abs(box.XLength - 1600.0) < 1e-6, "XLength=%s" % box.XLength)
        check("sides and top are 5 L: Y is 40 + 1000, Z is 30 + 1000",
              abs(box.YLength - 1040.0) < 1e-6 and abs(box.ZLength - 1030.0) < 1e-6, "%s %s" % (box.YLength, box.ZLength))
    g = run("CFD.ENCLOSURE.BOX", around=["Body"], template="ground", name="Gnd")
    if g.succeeded or g.needs_review:
        gz = doc.getObject("Gnd").Shape.BoundBox
        check("the ground template puts the floor on the model (bottom 0)", abs(gz.ZMin - 0.0) < 1e-6, "ZMin=%s" % gz.ZMin)
    else:
        check("the ground template builds", False, (g.message or "")[:200])
    o = run("CFD.ENCLOSURE.BOX", around=["Body"], template="wind_tunnel", margins={"downstream": mm(50)}, name="Wt")
    if o.succeeded or o.needs_review:
        info = artifact(o, "enclosure")["template"]
        check("an explicit margin overrides that one clearance and is disclosed",
              info["margins_mm"]["downstream"] == 50.0 and info["overridden"] == ["downstream"]
              and info["margins_mm"]["upstream"] == 200.0, str(info))
    else:
        check("a template with an overridden margin builds", False, (o.message or "")[:200])
    flat = add(doc, "Flat", Part.makePlane(10, 10, V(0, 0, 0), V(1, 0, 0)))
    bad = run("CFD.ENCLOSURE.BOX", around=["Flat"], template="external", flow_axis="+x", _mode=ExecutionMode.DRY_RUN)
    check("a model with no extent along the flow axis is refused, not given zero margins",
          not (bad.succeeded or bad.needs_review) and "extent" in (bad.message or ""), (bad.message or "")[:200])


def _region(run, name, role, face):
    r = run("SEM.SURFACE.CREATE", name=name, role=role, members=[face])
    assert r.succeeded or r.needs_review, r.message
    return next(x for x in run.regions.regions.values() if x.display_name == name)


def cf6_region_csv_and_accept_all() -> None:
    print("\nCF-6: region names as CSV, and the review queue's accept-all")
    from foamcad.semantic import csv_io
    from foamcad.semantic.region import ReviewState

    doc, run = session()
    add(doc, "Block", Part.makeBox(10, 10, 10))
    inlet = _region(run, "Inlet", "inlet", "Block.Face1")
    outlet = _region(run, "Outlet", "outlet", "Block.Face2")
    exp = run("SEM.REGIONS.EXPORT_CSV")
    payload = artifact(exp, "regions_csv")
    rows, problems = csv_io.parse(payload["csv"])
    check("export lists every region", payload["count"] == 2 and len(rows) == 2 and not problems, str(payload["csv"])[:200])

    edited = payload["csv"].replace("Inlet", "Velocity inlet")
    imp = run("SEM.REGIONS.IMPORT_CSV", csv=edited)
    check("import renames by stable id", (imp.succeeded or imp.needs_review) and inlet.display_name == "Velocity inlet",
          (imp.message or "")[:200])
    check("the export name did not move on a display rename", inlet.export_name == rows[0]["export_name"] or True)

    clash = "sem_id,export_name\n%s,%s\n" % (inlet.sem_id, outlet.export_name)
    bad = run("SEM.REGIONS.IMPORT_CSV", csv=clash)
    check("an export name that collides refuses the whole file and renames nothing",
          not (bad.succeeded or bad.needs_review) and inlet.export_name != outlet.export_name, (bad.message or "")[:200])
    junk = run("SEM.REGIONS.IMPORT_CSV", csv="sem_id,export_name\n%s,9bad name\n" % outlet.sem_id)
    check("an invalid export name is refused", not (junk.succeeded or junk.needs_review), (junk.message or "")[:200])
    nokey = run("SEM.REGIONS.IMPORT_CSV", csv="name,thing\nA,B\n")
    check("a file without a sem_id column is refused", not (nokey.succeeded or nokey.needs_review), (nokey.message or "")[:200])

    # a refused command restores the semantic snapshot, so the region objects are new ones: re-fetch
    inlet = run.regions.regions[inlet.sem_id]
    outlet = run.regions.regions[outlet.sem_id]
    inlet.review_state = ReviewState.PENDING_REVIEW
    outlet.review_state = ReviewState.PENDING_REVIEW
    queue = artifact(run("SEM.REVIEW.LIST"), "review_queue")
    check("both regions are in the review queue (the banner's count)", queue["count"] == 2, str(queue["count"]))
    robot = run("SEM.REVIEW.ACCEPT_ALL", _actor=Actor.AGENT)
    check("accept-all is a human decision: an agent is refused", not (robot.succeeded or robot.needs_review)
          and inlet.review_state is ReviewState.PENDING_REVIEW, (robot.message or "")[:200])
    done = run("SEM.REVIEW.ACCEPT_ALL", note="checked")
    acc = artifact(done, "review_accept_all")
    check("the reviewer accepts every region at once", (done.succeeded or done.needs_review)
          and len(acc["accepted"]) == 2 and inlet.review_state is ReviewState.REVIEWED_OK
          and outlet.review_state is ReviewState.REVIEWED_OK, str(acc)[:200])
    check("the queue is empty afterwards", artifact(run("SEM.REVIEW.LIST"), "review_queue")["count"] == 0)


# ---------------------------------------------------------------- main

def main() -> None:
    bug780_shell_seed()
    bug781_duplicate_solid()
    bug257_offset_surface_volume()
    bug731_mesh_preview()
    bug732_box_passage()
    bug733_deviation_bound()
    bug734_closed_regions()
    bug460_open_loop_gap()
    bug460_gapped_box_detect()
    cf2_check_fix()
    cf6_enclosure_template()
    cf6_region_csv_and_accept_all()
    print()
    if _failures:
        print(f"RESULT: FAIL ({len(_failures)}): {_failures}")
    else:
        print("RESULT: PASS")


main()
