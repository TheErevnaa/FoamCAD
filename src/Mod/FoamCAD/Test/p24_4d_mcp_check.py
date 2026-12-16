# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-2765 Draft half, BUG-3008, BUG-3150): every new typed op over MCP, headless.

A stdio MCP server runs, one recipe per step (workflow_put + workflow_run), the ops the native buttons now have:
DRAFT.DRAW on a working plane (Select Plane), DRAFT.EDIT (Edit Points), DRAFT.ANNOTATION_STYLE, CAD.OBJECT.COPY
(Copy + Paste), CAD.SKETCH.GEOMETRY.COPY (Sketcher Copy/Cut + Paste), CAD.SKETCH.CONSTRAINT.AUTO, the four
CAD.SPREADSHEET ops, CAD.BIM.AXIS / AXIS_SYSTEM / CLASSIFICATION / IFC_PROPERTIES / IFC_ELEMENTS. Pass: every step
commits and its artifact carries what was asked; the ops are in the server's capabilities; bad calls are refused
over MCP with their reason, including BUG-3150's PARAM.REGISTER.BATCH bare integer.

Run: python Distribution/run_checks.py --filter p24_4d_mcp_check --no-units --no-native
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("p24_4d_mcp_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-4d-")) / "p24_4d_mcp"
mm, S = J.mm, J.step
deg = lambda v: J.codec()[3](float(v), "deg")  # noqa: E731
P = lambda *c: [mm(v) for v in c]  # noqa: E731
CSV = OUT / "dims.csv"
NEW_OPS = ("DRAFT.EDIT", "DRAFT.ANNOTATION_STYLE", "CAD.OBJECT.COPY", "CAD.SKETCH.GEOMETRY.COPY",
           "CAD.SKETCH.CONSTRAINT.AUTO", "CAD.SPREADSHEET.CREATE", "CAD.SPREADSHEET.IMPORT", "CAD.SPREADSHEET.ALIAS",
           "CAD.SPREADSHEET.EXPORT", "CAD.BIM.AXIS", "CAD.BIM.AXIS_SYSTEM", "CAD.BIM.CLASSIFICATION",
           "CAD.BIM.IFC_PROPERTIES", "CAD.BIM.IFC_ELEMENTS", "CAD.MATERIAL.SET")


def step_result(result, step_id):
    return next((s for s in result.get("steps", []) if s.get("step_id") == step_id), {})


def payload(step, kind):
    found = [a["payload"] for a in step.get("artifacts", []) if a.get("kind") == kind]
    return found[-1] if found else {}


def created(step):
    out = []
    for item in step.get("created", []) or []:
        out.append(item.get("identifier") or item.get("id") if isinstance(item, dict) else str(item).split(":")[-1])
    return out


def one(c, number, st):
    result, error = J.run_recipe(c, f"r{number}-{st['step_id']}", [st])
    sr = step_result(result, st["step_id"]) if not error else {}
    ok = bool(not error and result.get("ok") and sr.get("committed"))
    return ok, sr, ("" if ok else (sr.get("message") or str(result)[:400]))


def refused(c, name, st, *words):
    bad, error = J.run_recipe(c, name, [st])
    text = str(bad)
    lane.check((error or not bad.get("ok")) and all(w in text for w in words),
               f"{name}: refused over MCP naming {words}", text[:300])


c = J.Client(OUT / "server", checkpoints=False, reply_timeout=180)
try:
    caps, _ = c.tool("capabilities")
    text = str(caps)
    missing = [op for op in NEW_OPS if op not in text]
    lane.check(not missing, "the 15 new ops are in the server's capabilities", missing or len(NEW_OPS))
    names = {}
    n = 0

    def run(_label, _art, _op, _sid, **params):
        global n
        n += 1
        ok, sr, detail = one(c, n, S(_op, _sid, **params))
        names[_sid] = created(sr)
        info = payload(sr, _art) if _art else {}
        lane.check(ok and (info or not _art), f"{_sid}: {_op} committed over MCP", detail or _label)
        return ok, sr, info

    ok, sr, info = run("line on XZ", "draft_draw", "DRAFT.DRAW", "PlaneLine", kind="line", points=[P(0, 0), P(10, 5)],
                       plane="XZ", plane_offset=mm(7))
    lane.check(ok and info.get("plane_axis") == [0.0, -1.0, 0.0], "Select Plane: the line is on Draft's Front plane",
               info)
    ok, sr, info = run("wire", "draft_draw", "DRAFT.DRAW", "Wire", kind="wire", points=[P(0, 0), P(10, 0), P(10, 10)])
    wire = (names["Wire"] or ["Wire"])[0]
    ok, sr, info = run("edit", "draft_edit", "DRAFT.EDIT", "EditMove", object=wire, index=1, point=P(20, 0))
    lane.check(ok and info.get("points_mm", [None, None])[1] == [20.0, 0.0, 0.0], "Edit Points: node 1 at (20, 0, 0)",
               info.get("points_mm"))
    ok, sr, info = run("style", "draft_annotation_style", "DRAFT.ANNOTATION_STYLE", "Style", name="Arch50",
                       font_size=mm(5), line_color=[1, 0, 0])
    ok, sr, info = run("box", None, "CAD.PRIMITIVE.CREATE", "Box", kind="box", name="CopyBox", length=mm(10),
                       width=mm(20), height=mm(30))
    ok, sr, info = run("copy", "object_copy", "CAD.OBJECT.COPY", "Copy", objects=["CopyBox"])
    lane.check(ok and len(info.get("copies", [])) == 1, "Copy + Paste: one copy", info)
    run("sketch", None, "CAD.SKETCH.CREATE", "SkA", name="SkA", plane="XY")
    run("sketch", None, "CAD.SKETCH.CREATE", "SkB", name="SkB", plane="XY")
    run("line", None, "CAD.SKETCH.GEOMETRY.CREATE", "L1", sketch="SkA", geometry="line", start=P(0, 0), end=P(10, 0))
    run("line", None, "CAD.SKETCH.GEOMETRY.CREATE", "L2", sketch="SkA", geometry="line", start=P(10, 0),
        end=P(10, 7))
    ok, sr, info = run("auto", "sketch_auto_constraints", "CAD.SKETCH.CONSTRAINT.AUTO", "Auto", sketch="SkA")
    lane.check(ok and info.get("added") == 3, "Auto Constraints: coincident + horizontal + vertical", info)
    ok, sr, info = run("copy", "sketch_geometry_copy", "CAD.SKETCH.GEOMETRY.COPY", "SkCopy", sketch="SkA",
                       geometry=[0, 1], target="SkB", cut=True)
    lane.check(ok and info.get("constraints") == 3 and info.get("created") == [0, 1],
               "Sketcher Cut + Paste: 2 lines and their 3 constraints moved into SkB", info)
    ok, sr, info = run("sheet", "spreadsheet", "CAD.SPREADSHEET.CREATE", "Sheet", name="Dims",
                       cells={"A1": "width", "B1": "=40mm"}, aliases={"B1": "width"})
    sheet = (names["Sheet"] or ["Spreadsheet"])[0]
    ok, sr, info = run("alias", "spreadsheet", "CAD.SPREADSHEET.ALIAS", "Alias", sheet=sheet, cell="A1", alias="label")
    OUT.mkdir(parents=True, exist_ok=True)
    CSV.write_text("name,value\nwidth,40\n", encoding="utf-8")
    ok, sr, info = run("import", "spreadsheet", "CAD.SPREADSHEET.IMPORT", "Import", path=str(CSV), delimiter="comma")
    lane.check(ok and info.get("range") == "A1:B2", "Import CSV: A1:B2", info)
    ok, sr, info = run("export", "spreadsheet", "CAD.SPREADSHEET.EXPORT", "Export", sheet=sheet,
                       path=str(OUT / "out.csv"), overwrite=True)
    lane.check(ok and (OUT / "out.csv").exists(), "Export CSV wrote the file", info)
    ok, sr, info = run("axis", "bim_element", "CAD.BIM.AXIS", "Axis", count=3, spacing=mm(2000))
    lane.check(ok and info.get("distances_mm") == [0.0, 2000.0, 2000.0], "Axis: 3 axes 2000 apart", info)
    axis = (names["Axis"] or ["Axis"])[0]
    ok, sr, info = run("axis2", "bim_element", "CAD.BIM.AXIS", "Axis2", count=2, spacing=mm(3000), yaw=deg(90))
    axis2 = (names["Axis2"] or ["Axis001"])[0]
    ok, sr, info = run("system", "bim_element", "CAD.BIM.AXIS_SYSTEM", "System", axes=[axis, axis2])
    lane.check(ok and info.get("axes") == [axis, axis2], "Axis System over both", info)
    ok, sr, info = run("wall", None, "CAD.BIM.WALL", "Wall", start=P(0, 0, 0), end=P(4000, 0, 0))
    wall = (names["Wall"] or ["Wall"])[0]
    ok, sr, info = run("classify", "bim_classification", "CAD.BIM.CLASSIFICATION", "Classify", objects=[wall],
                       code="Uniclass Pr_20_93")
    lane.check(ok and info.get("codes", {}).get(wall) == "Uniclass Pr_20_93", "Classification written", info)
    ok, sr, info = run("props", "bim_ifc_properties", "CAD.BIM.IFC_PROPERTIES", "Props", objects=[wall],
                       set=[{"name": "FireRating", "pset": "Pset_WallCommon", "type": "IfcLabel", "value": "REI60"}])
    lane.check(ok and info.get("properties", {}).get(wall) == {"FireRating;;Pset_WallCommon": "IfcLabel;;REI60"},
               "IFC Properties written in the dialog's encoding", info)
    ok, sr, info = run("elements", "bim_ifc_elements", "CAD.BIM.IFC_ELEMENTS", "Elements",
                       elements=[{"object": wall, "ifc_type": "Wall"}])
    lane.check(ok and info.get("elements") == [{"object": wall, "ifc_type": "Wall"}], "IFC Elements written", info)

    ok, sr, info = run("material", "material", "CAD.MATERIAL.SET", "Material", objects=["CopyBox"],
                       material="Steel-C15")
    lane.check(ok and info.get("material") == "Steel-C15" and info.get("objects") == ["CopyBox"],
               "Material (BUG-3186): Steel-C15 on the box", info)
    refused(c, "bad-plane", S("DRAFT.DRAW", "Bad", kind="line", points=[P(0, 0), P(1, 1)], plane="QQ"), "plane")
    refused(c, "bad-edit", S("DRAFT.EDIT", "Bad", object=wire, index=9, point=P(1, 1)), "0 to 2")
    refused(c, "bad-cut", S("CAD.SKETCH.GEOMETRY.COPY", "Bad", sketch="SkB", geometry=[0], cut=True), "another target")
    refused(c, "bad-alias", S("CAD.SPREADSHEET.ALIAS", "Bad", sheet=sheet, cell="A2", alias="width"), "B1")
    refused(c, "bad-axis-system", S("CAD.BIM.AXIS_SYSTEM", "Bad", axes=[wall]), wall)
    # PLAN-034 R4b: "Steel" is now the library material (an earlier FoamCAD name), so an unknown name is the refusal
    refused(c, "bad-material", S("CAD.MATERIAL.SET", "Bad", objects=["CopyBox"], material="Unobtainium"),
            "no library material or material card")
    refused(c, "bad-ifc-type", S("CAD.BIM.IFC_PROPERTIES", "Bad", objects=[wall],
                                 set={"name": "X", "pset": "P", "type": "IfcBanana"}), "IfcBanana")
    # BUG-3150: the bare integer is refused like the bare float, with the unit reason
    refused(c, "bug3150-int", S("PARAM.REGISTER.BATCH", "Bad", parameters=[{"name": "gw", "value": 40}]),
            "bare number", "Quantity")
    refused(c, "bug3150-float", S("PARAM.REGISTER.BATCH", "Bad", parameters=[{"name": "gw", "value": 40.0}]),
            "bare number", "Quantity")
    ok, sr, info = run("batch quantity", None, "PARAM.REGISTER.BATCH", "Batch",
                       parameters=[{"name": "gw", "value": mm(40)}])
finally:
    c.close()
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
