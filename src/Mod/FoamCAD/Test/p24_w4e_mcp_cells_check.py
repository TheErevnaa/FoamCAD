# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-E: the lane's MCP ledger cells (PLAN-023 "ADVERTISED (execution NOT-RUN)") run through the
real stdio MCP server.

    python Distribution/run_checks.py --no-units --filter p24_w4e_mcp_cells

One operation per ledger tool row, plain form, as an agent sends it: workflow_put + execution_step on a fresh
`foamcad.agent.mcp` process (mcp_surface_ops_matrix_check's Family). A cell passes when the step commits (and
any object it creates is valid), or, for an operation the agent may not run, when it is refused with the reason.
The operations with a published example (mcp_operation_examples_check) are listed there; this check covers the
others and the four CAD.CURVE.CREATE kinds of the Curves group.
"""
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

import mcp_surface_ops_matrix_check as S  # purges foamcad and puts this tree's module first

mm, deg, pt, spline, polyline, patch, lift = S.mm, S.deg, S.pt, S.spline, S.polyline, S.patch, S.lift
ROWS = []


def step_of(receipt):
    return (receipt.get("result", {}).get("steps") or [{}])[0]


def cell(f, row, label, op, created=None, **params):
    """Run *op* once; it must commit. *created*: True = it must create valid objects, None = either."""
    receipt = f.run([(op, params)])[-1]
    step = step_of(receipt)
    made = [c["identifier"] for c in step.get("created", [])]
    made += [a["payload"]["sem_id"] for a in step.get("artifacts", [])
             if a.get("kind") == "semantic_region" and (a.get("payload") or {}).get("sem_id")]
    objects = f.server.snapshot()[2]
    ok = f.committed(receipt) and all(objects.get(c["identifier"], (0, 0, False))[2] for c in step.get("created", []))
    if created:
        ok = ok and bool(made)
    kinds = [a.get("kind") for a in step.get("artifacts", [])]
    S.check(f"{row} {label}: {op} commits through MCP (created {made}, artifacts {kinds})", ok,
            f.text(receipt)[:600])
    ROWS.append({"row": row, "op": op, "result": "PASS" if ok else "FAIL", "created": made, "artifacts": kinds,
                 "message": step.get("message")})
    return made, receipt


def answered(f, row, label, op, needle, **params):
    """A repair on a clean solid: the op runs through MCP and answers with its reason, the model unchanged
    (the repair itself is certified by prep_corpus_check on damaged fixtures)."""
    before = f.server.snapshot()
    receipt = f.run([(op, params)])[-1]
    text = f.text(receipt)
    after = f.server.snapshot()
    done = f.committed(receipt)
    ok = done or (receipt.get("status") == "failed" and needle in text and after[0] == before[0]
                  and after[2] == before[2])
    S.check(f"{row} {label}: {op} runs through MCP and {'commits' if done else 'answers ' + repr(needle)}", ok,
            text[:500])
    ROWS.append({"row": row, "op": op, "result": ("PASS" if done else "PASS (reasoned no-op on a clean solid)")
                 if ok else "FAIL", "message": text[:300]})


def refused_by_policy(f, row, label, op, needle, **params):
    try:
        receipt = f.run([(op, params)])[-1]
        text = f.text(receipt)
        ok = receipt.get("status") == "failed" and needle in text
    except AssertionError as refusal:
        text = str(refusal)
        ok = needle in text
    S.check(f"{row} {label}: {op} is refused for an agent with the reason ({needle})", ok, text[:500])
    ROWS.append({"row": row, "op": op, "result": "PASS (refused by policy)" if ok else "FAIL", "message": text[:300]})


def stl_tetra(path):
    v = [(0, 0, 0), (20, 0, 0), (0, 20, 0), (0, 0, 20)]
    tris = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    lines = ["solid t"]
    for a, b, c in tris:
        lines += ["facet normal 0 0 0", "outer loop"] + ["vertex %g %g %g" % v[i] for i in (a, b, c)] + \
                 ["endloop", "endfacet"]
    Path(path).write_text("\n".join(lines + ["endsolid t"]) + "\n", encoding="ascii")


def box(name, size=20.0, at=(0, 0, 0)):
    return ("CAD.PRIMITIVE.CREATE", dict(kind="box", name=name, length=mm(size), width=mm(size), height=mm(size),
                                         position=pt(*at)))


def five_rails(name):
    rails = [spline(f"{name}R{k}", [(10.0 * k, y, 3 * math.sin(math.pi * (y + 7 * k) / 40)) for y in (0, 10, 20, 30, 40)])
             for k in range(5)]
    return rails + [("CAD.LOFT", dict(name=name, sections=[r[1]["name"] for r in rails], solid=False))]


def curves_and_analysis(tmp):
    fixture = [box("Box"), box("Twin", at=(40, 0, 0)), box("Bump", 21.0, at=(80, 0, 0)),
               polyline("SegA", [(0, 0, 40), (10, 0, 40)]), polyline("SegB", [(10, 0, 40), (10, 10, 40)]),
               ("CAD.CURVE.CREATE", dict(kind="polyline", name="Ring", closed=True,
                                         points=[pt(0, 0, 120), pt(20, 0, 120), pt(20, 10, 120), pt(0, 10, 120)]))]
    f = S.Family("w4e_curves", fixture)
    try:
        cell(f, "T267", "Spline", "CAD.CURVE.CREATE", True, kind="spline", name="Sp",
             points=[pt(0, 0, 60), pt(10, 5, 60), pt(20, 0, 62)])
        cell(f, "T268", "Polyline", "CAD.CURVE.CREATE", True, kind="polyline", name="Pl",
             points=[pt(0, 0, 70), pt(10, 0, 70), pt(10, 10, 70)])
        cell(f, "T269", "Helix", "CAD.CURVE.CREATE", True, kind="helix", name="Hx", radius=mm(5), pitch=mm(2),
             height=mm(10))
        cell(f, "T270", "Iso curve", "CAD.CURVE.CREATE", True, kind="iso", name="Iso", face="Box.Face6",
             parameter=0.5)
        cell(f, "T279", "Composite", "CAD.CURVE.COMPOSITE", True, sources=["SegA", "SegB"], name="Join")
        csv = Path(tmp) / "pts.csv"
        csv.write_text("0,0,80\n10,2,80\n20,0,81\n30,-2,80\n40,0,80\n", encoding="ascii")
        cell(f, "T280", "Curve from file", "CAD.CURVE.FROM_FILE", True, path=str(csv), name="FileSp")
        cell(f, "T281", "3D Sketch", "CAD.SKETCH3D.CREATE", True, name="K", elements=[
            {"kind": "polyline", "points": [pt(0, 0, 90), pt(10, 1, 90), pt(10, 9, 93)]}])
        cell(f, "T294", "3D Sketch edit", "CAD.SKETCH3D.EDIT", None, target="K", action="constrain",
             constraint={"kind": "length", "a": [1, 1], "value": mm(20)})
        cell(f, "T293", "Style Spline", "CAD.CURVE.STYLE", None, target="Sp", action="degree", degree=4)
        cell(f, "T314", "Quality Report", "CAD.ANALYZE.CONTINUITY", None, target="Box")
        cell(f, "T319", "Draft Analysis", "CAD.ANALYZE.DRAFT", None, target="Box")
        cell(f, "T320", "Compare Bodies", "CAD.COMPARE.BODIES", None, target="Bump", reference="Box")
        cell(f, "T313", "Surface Continuity", "CAD.SURFACE.CONTINUITY", None, first="Box.Face1", second="Box.Face3")
        cell(f, "T108", "List Relations", "CAD.RELATION.LIST", None)
        cell(f, "T348", "Select by Rule", "DIRECT.SELECT.RULE", None, target="Box", surface_type="Plane")
        cell(f, "T079", "Loop Patch", "DIRECT.FILL.LOOP_PATCH", True, base="Ring", name="LP")
    finally:
        f.close()


def surfaces():
    fixture = patch("Patch", 0, 60) + five_rails("Net") + [
        ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="Cutter", radius=mm(5), height=mm(40),
                                      position=pt(15, 20, -20))),
        polyline("Open", [(0, 0, 100), (15, 0, 100)]), box("Box", at=(0, 100, 0))]
    fixture += [spline(a, S.arc(x, r, zc)) for a, x, r, zc in
                (("InletMouth", 400, 20, 0), ("InletEnd", 460, 18, 0), ("OutletStart", 520, 18, 30),
                 ("OutletEnd", 580, 16, 30))]
    fixture += [("CAD.LOFT", dict(name=n, sections=[a, b], solid=False))
                for n, a, b in (("Inlet", "InletMouth", "InletEnd"), ("Outlet", "OutletStart", "OutletEnd"))]
    quad = []
    for name, a, b, bulge in (("NA", (200, 0), (300, 0), 6), ("NB", (300, 0), (300, 80), 4),
                              ("NC", (300, 80), (200, 80), 6), ("ND", (200, 80), (200, 0), 4)):
        (x0, y0), (x1, y1) = a, b
        fixture.append(spline(name, [(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, bulge * math.sin(math.pi * t))
                                     for t in (0, 1 / 3, 2 / 3, 1)]))
        quad.append(name)
    f = S.Family("w4e_surfaces", fixture)
    try:
        cell(f, "T283", "Network", "CAD.SURFACE.NETWORK", True, name="Quad", boundaries=quad, fill_type="coons")
        cell(f, "T291", "Profile surface", "CAD.SURFACE.PROFILE", True, profile="Open", kind="extrude",
             length=mm(20), direction="Z", name="Ex")
        cell(f, "T297", "Trim", "CAD.SURFACE.TRIM", True, name="Holed", target="Patch", tool="Cutter",
             discard=[pt(15, 20, lift(20))])
        cell(f, "T306", "Untrim", "CAD.SURFACE.UNTRIM", True, source="Holed.Face1", mode="holes", name="Un")
        cell(f, "T309", "To NURBS", "CAD.SURFACE.TO_NURBS", True, source="Box.Face1", name="Nb")
        cell(f, "T302", "Transform", "CAD.SURFACE.TRANSFORM", True, source=["Patch"], mode="rotate",
             angle=deg(30), axis=[0, 0, 1], copy=True, name="Rot")
        cell(f, "T303", "Fair", "CAD.SURFACE.FAIR", True, source="Net.Face1", max_deviation=mm(0.5), hold="G0",
             name="Faired")
        cell(f, "T304", "Deform", "CAD.SURFACE.DEFORM", True, source="Nb.Face1", mode="twist", angle=deg(20),
             length=mm(40), axis=[0, 1, 0], name="Tw")
        cell(f, "T305", "Flatten", "CAD.SURFACE.FLATTEN", True, source="Patch.Face1", name="Flat")
        cell(f, "T328", "Fill", "CAD.SURFACE.FILL", True, method="filling", name="Filled",
             boundaries=["Box.Edge1", "Box.Edge2", "Box.Edge3", "Box.Edge4"])
        objects = {o["id"]: o for o in f.server.tool("document_inspect")["objects"]}

        def edge(name):  # each loft's r = 18 mm half circle at the gap, as in mcp_surface_ops_matrix_check
            return next(f"{name}.{e['reference']}" for e in objects[name]["edges"] if 55 <= e["length_mm"] <= 58)
        cell(f, "T284", "Blend", "CAD.SURFACE.BLEND", True, name="Bl", first_edge=edge("Inlet"),
             second_edge=edge("Outlet"), continuity="G1")
    finally:
        f.close()


def prep(tmp):
    stl = Path(tmp) / "tetra.stl"
    stl_tetra(stl)
    fixture = [box("Box"), box("Box2", at=(40, 0, 0))]
    f = S.Family("w4e_prep", fixture)
    try:
        cell(f, "T321", "Repair check", "PREP.ANALYZE", None, target="Box")
        answered(f, "T326", "Sew", "PREP.SEW", "nothing to stitch", target="Box")
        answered(f, "T327", "Heal", "PREP.HEAL", "nothing to change", target="Box")
        answered(f, "T329", "Remove small", "PREP.REMOVE_SMALL", "can be collapsed", target="Box", min_edge=mm(0.1))
        answered(f, "T330", "Orient fix", "PREP.ORIENT_FIX", "nothing to change", target="Box")
        answered(f, "T331", "Remove duplicates", "PREP.REMOVE_DUPLICATES", "nothing to change", target="Box")
        answered(f, "T332", "Remove extra edges", "PREP.REMOVE_EXTRA_EDGES", "nothing to change", target="Box")
        answered(f, "T333", "Fix inexact edges", "PREP.FIX_INEXACT_EDGES", "nothing to change", target="Box")
        answered(f, "T335", "Merge faces", "PREP.MERGE_FACES", "nothing to change", target="Box")
        answered(f, "T337", "Fill holes", "PREP.FILL_HOLES", "no holes to fill", target="Box")
        answered(f, "T338", "Fix topology", "PREP.FIX_TOPOLOGY", "no edge shared by more than two faces", target="Box2")
        cell(f, "T336", "Mesh to solid", "PREP.MESH_TO_SOLID", True, path=str(stl), name="Tet")
    finally:
        f.close()


def semantic():
    f = S.Family("w4e_semantic", [box("Box")])
    try:
        made, _ = cell(f, "T339", "Name surface", "SEM.SURFACE.CREATE", None, name="Inlet", members=["Box.Face1"])
        walls, _ = cell(f, "T339b", "Name surface (second)", "SEM.SURFACE.CREATE", None, name="Walls",
                        members=["Box.Face3", "Box.Face4"])
        side, _ = cell(f, "T339c", "Name surface (third)", "SEM.SURFACE.CREATE", None, name="Side",
                       members=["Box.Face5"])
        outlet, _ = cell(f, "T339d", "Name surface (opposite face)", "SEM.SURFACE.CREATE", None, name="Outlet",
                         members=["Box.Face2"])
        cell(f, "T345", "Cell-zone intent", "SEM.CELL_ZONE_INTENT.CREATE", None, name="FluidZone", members=["Box"])
        cell(f, "T346", "Face-zone intent", "SEM.FACE_ZONE_INTENT.CREATE", None, name="Baffle",
             members=["Box.Face6"])
        cell(f, "T341", "Save selection", "SEM.SELECTION.SAVE", None, name="Sides",
             members=["Box.Face3", "Box.Face4"])
        cell(f, "T349", "Evaluate rule", "SEM.RULE.EVALUATE", None, target="Box",
             rule={"predicate": {"predicate": "surface_type", "surface_type": "plane"}, "entity_kind": "face",
                   "name": "flat"})
        if made and walls and side and outlet:
            cell(f, "T342", "Interface", "SEM.INTERFACE.CREATE", None, name="Pair", side_a=made[0], side_b=side[0])
            cell(f, "T343", "Periodic interface", "SEM.INTERFACE.CREATE", None, name="Per", side_a=made[0],
                 side_b=outlet[0], kind="periodic")
            cell(f, "T354", "Rename export", "SEM.RENAME.EXPORT", None, region=made[0], name="inlet_primary")
            cell(f, "T350", "Bulk rename", "SEM.BULK_RENAME", None, regions=[made[0], walls[0]],
                 operation="prefix_suffix", prefix="p_")
            cell(f, "T353", "Merge regions", "SEM.SURFACE.MERGE", None, into=walls[0], regions=[side[0]])
        else:
            S.check("semantic: the regions the pair/rename/merge cells need were created", False, [made, walls, side, outlet])
        cell(f, "T355", "Detect overlap", "SEM.DETECT_OVERLAP", None)
        cell(f, "T356", "Find unassigned", "SEM.FIND_UNASSIGNED", None)
        cell(f, "T360", "Check references", "SEMANTIC.REFERENCES.CHECK", None)
        refused_by_policy(f, "T351", "Auto group", "SEM.AUTO_GROUP", "human_review_required", target="Box")
    finally:
        f.close()


def main(output):
    S.B.OUT = output
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    tmp = tempfile.mkdtemp(prefix="w4e_mcp")
    only = [a for a in os.environ.get("W4E_MCP_ONLY", "").split(",") if a]
    for case in (curves_and_analysis, surfaces, prep, semantic):
        if only and case.__name__ not in only:
            continue
        try:
            case(tmp) if case.__code__.co_argcount else case()
        except Exception as exc:  # a crashed family is a failure, not a skip
            S.check(f"{case.__name__} ran to the end", False, repr(exc))
    summary = {"passed": S.passed, "failed": S.failed, "seconds": round(time.perf_counter() - started, 1),
               "cells": ROWS, "checks": S.records}
    (output / "results.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    keep = os.environ.get("P24_CHECK_EVIDENCE")
    if keep:
        Path(keep).mkdir(parents=True, exist_ok=True)
        (Path(keep) / "p24_w4e_mcp_cells.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print("CELLS " + " ".join("%s=%s" % (r["row"], r["result"].split(" ")[0] + ("*" if " " in r["result"] else ""))
                              for r in ROWS), flush=True)  # * = refused with its reason (see results.json)
    print("P24_W4E_MCP_CELLS: %d pass, %d fail" % (S.passed, S.failed), flush=True)
    return S.failed == 0 and S.passed > 0


def output_root(argv=None):
    """run_checks.py passes an existing folder as argv[1]. BUG-3244: FoamCADCmd (gui_slot --cmd) runs this file as
    module ``p24_w4e_mcp_cells_check`` with no such folder; it now runs into $P24_CHECK_EVIDENCE or a fresh temporary
    folder instead of printing nothing and exiting 0."""
    argv = sys.argv if argv is None else argv
    if len(argv) > 1 and Path(argv[1]).is_dir():
        return Path(argv[1]).resolve()
    keep = os.environ.get("P24_CHECK_EVIDENCE")
    if keep:
        Path(keep).mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="w4e_mcp_out", dir=keep or None))


if __name__ in ("__main__", "p24_w4e_mcp_cells_check") or globals().get("__spec__") is None:
    sys.exit(0 if main(output_root() / "p24-w4e-mcp-cells") else 1)
