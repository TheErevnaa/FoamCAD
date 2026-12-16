# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R5, rule H1 (and H4): a tab hidden in the GUI takes nothing away from MCP. Headless, FoamCADCmd.

The Ribbon tabs page keeps its choice in ``Mod/FoamCAD/Layout`` (``Preset``, ``ShownTabs``, ``PinnedTabs``). This
check writes those settings twice, once with every optional tab unticked (Drafting, BIM, Drawing, Material) and once
with every one ticked, saves the profile, and each time starts a real stdio MCP server on that profile and runs the
same calls:

  the tool list (tools/list), the operation list (resources/list) and the ``capabilities`` tool;
  a BIM wall (CAD.BIM.WALL); a Draft line (DRAFT.DRAW); a drawing sheet (DRAWING.NEW_SHEET);
  the material library (CAD.MATERIAL.LIST), a material by library id (CAD.MATERIAL.SET) and the domain fluid
  (CAD.MATERIAL.FLUID.SET);
  a DXF import (SKETCH.IMPORT.DXF) with its layers kept, and with a layer filter (rule H4).

Pass: every call works in both runs and gives the same result in both. The settings are put back at the end.

Run: python Distribution/run_checks.py --filter p34_r5 --no-units --no-native
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402

import dxf_corpus  # noqa: E402
import mcp_journey_common as J  # noqa: E402
from Gui import layout_context as lc  # noqa: E402
from Gui.ribbon_spec import TAB_ORDER  # noqa: E402

lane = J.Lane("p34_r5_hidden_tabs_mcp_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p34-r5-")) / "p34_r5_hidden_tabs_mcp"
LAYOUT = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout"
OPTIONAL = ("Drafting", "BIM", "Drawing", "Material")
OPERATIONS = ("CAD.BIM.WALL", "DRAFT.DRAW", "DRAWING.NEW_SHEET", "CAD.MATERIAL.LIST", "CAD.MATERIAL.SET",
              "CAD.MATERIAL.FLUID.SET", "SKETCH.IMPORT.DXF")
SOLID = "aluminium_6061_t6"
mm, S = J.mm, J.step
P = lambda *c: [mm(v) for v in c]  # noqa: E731
# OUTLINE rectangle, HOLES circle, NOTES text (a TEXT entity is not sketch geometry: the report counts it as unsupported)
DXF = dxf_corpus.write_all(OUT / "dxf")["layers"]


def set_tabs(shown):
    """Write what the Ribbon tabs page writes for the four optional tabs, and save the profile."""
    layout = FoamApp.ParamGet(LAYOUT)
    layout.SetString("Preset", "custom")
    layout.SetString("PinnedTabs", "")
    layout.SetString("ShownTabs", lc.serialize_shown({key: shown for key in OPTIONAL}))
    FoamApp.saveParameter()
    return layout.GetString("ShownTabs", "")


def ribbon_tabs(preset, shown_text):
    """The optional tabs the ribbon would show with these settings (no tab current, nothing pinned)."""
    visible = lc.visible_tab_labels(TAB_ORDER, preset, (), None, False, *lc.parse_shown(shown_text))
    return sorted(set(OPTIONAL) & set(visible))


def server_profile():
    """The Layout settings as a process started the way the MCP server is started reads them."""
    code = (f"import sys, json; sys.path.insert(0, {J.foamcad_bin()!r}); import FoamApp; "
            f"p = FoamApp.ParamGet({LAYOUT!r}); "
            "print('P34R5 ' + json.dumps([p.GetString('Preset', ''), p.GetString('ShownTabs', ''), "
            "p.GetString('PinnedTabs', '')]))")
    done = subprocess.run([J.python_interpreter(), "-c", code], capture_output=True, text=True, timeout=300)
    line = next((text for text in done.stdout.splitlines() if text.startswith("P34R5 ")), None)
    return json.loads(line[6:]) if line else {"exit": done.returncode, "stderr": done.stderr[-300:]}


def journey(tag):
    """Every call of one run: label -> {'ok': the call worked, 'value': what the two runs must agree on}."""
    out = {}
    c = J.Client(OUT / tag, checkpoints=False, reply_timeout=180)
    count = [0]

    def run(op, sid, **params):
        count[0] += 1
        result, error = J.run_recipe(c, "r%d-%s" % (count[0], sid), [S(op, sid, **params)])
        step = next((s for s in (result.get("steps") or []) if s.get("step_id") == sid), {}) \
            if isinstance(result, dict) else {}
        ok = bool(not error and result.get("ok") and step.get("committed"))
        artifacts = [{"kind": a.get("kind"), "payload": a.get("payload")} for a in step.get("artifacts") or []]
        return ok, {"committed": step.get("committed"), "created": step.get("created"), "artifacts": artifacts,
                    "message": "" if ok else (step.get("message") or str(result)[:300])}

    def payload(value, kind):
        return next((a["payload"] for a in value["artifacts"] if a["kind"] == kind), {}) or {}

    try:
        listing = c.rpc("tools/list", {})
        tools = (listing.get("result") or {}).get("tools") or []
        out["tool list"] = {"ok": len(tools) > 0, "value": tools}
        listing = c.rpc("resources/list", {})
        operations = [r.get("name") for r in (listing.get("result") or {}).get("resources") or []]
        missing = [op for op in OPERATIONS if op not in operations]
        out["operation list"] = {"ok": not missing, "value": operations, "detail": missing or len(operations)}
        caps, error = c.tool("capabilities")
        missing = [op for op in OPERATIONS if op not in str(caps)]
        out["capabilities"] = {"ok": not error and not missing, "value": caps, "detail": missing or ""}

        ok, value = run("CAD.BIM.WALL", "Wall", start=P(0, 0, 0), end=P(4000, 0, 0), height=mm(2500),
                        thickness=mm(200), label="H1Wall")
        out["BIM wall (CAD.BIM.WALL)"] = {"ok": ok, "value": value}
        ok, value = run("DRAFT.DRAW", "Line", kind="line", points=[P(0, 0), P(40, 0)], name="H1Line")
        out["Draft line (DRAFT.DRAW)"] = {"ok": ok, "value": value}
        ok, value = run("DRAWING.NEW_SHEET", "Sheet", name="H1Sheet", template="A3_Landscape")
        out["drawing sheet (DRAWING.NEW_SHEET)"] = {"ok": ok and bool(payload(value, "drawing_sheet")),
                                                    "value": value}

        run("CAD.PRIMITIVE.CREATE", "Box", kind="box", name="H1Box", length=mm(20), width=mm(20), height=mm(10))
        ok, value = run("CAD.MATERIAL.LIST", "ListSolid", search="aluminium 6061", kind="solid")
        listed = [m.get("id") for m in payload(value, "materials").get("materials") or []]
        out["material list (CAD.MATERIAL.LIST)"] = {"ok": ok and SOLID in listed, "value": value,
                                                    "detail": listed[:5]}
        ok, value = run("CAD.MATERIAL.SET", "SetSolid", objects=["H1Box"], material=SOLID)
        out["material set by library id (CAD.MATERIAL.SET)"] = {"ok": ok and bool(payload(value, "material")),
                                                                "value": value}
        ok, value = run("CAD.MATERIAL.LIST", "ListFluid", search="water", kind="fluid")
        fluids = [m.get("id") for m in payload(value, "materials").get("materials") or []]
        fluid = fluids[0] if fluids else "Water"
        ok, value = run("CAD.MATERIAL.FLUID.SET", "SetFluid", fluid=fluid)
        read_ok, read = run("CAD.MATERIAL.LIST", "ReadFluid", id=fluid)
        kept = payload(read, "materials").get("domain_fluid")
        out["domain fluid (CAD.MATERIAL.FLUID.SET)"] = {"ok": ok and read_ok and kept == fluid,
                                                        "value": {"set": value, "read": read},
                                                        "detail": {"asked": fluid, "document": kept}}

        ok, value = run("SKETCH.IMPORT.DXF", "Dxf", file=DXF, units="mm", name="H1Dxf")
        info = payload(value, "dxf_import")
        out["DXF import, layers kept (SKETCH.IMPORT.DXF)"] = {
            "ok": ok and set(info.get("layers") or {}) == {"OUTLINE", "HOLES"}
            and info.get("layers") == info.get("all_layers") and info.get("unsupported") == {"TEXT": 1},
            "value": value, "detail": {"layers": info.get("layers"), "all_layers": info.get("all_layers"),
                                       "unsupported": info.get("unsupported")}}
        ok, value = run("SKETCH.IMPORT.DXF", "DxfLayer", file=DXF, units="mm", name="H1DxfOutline",
                        layers=["OUTLINE"])
        info = payload(value, "dxf_import")
        out["DXF import, layer filter (SKETCH.IMPORT.DXF)"] = {
            "ok": ok and set(info.get("layers") or {}) == {"OUTLINE"} and info.get("filtered_out") == {"HOLES": 1},
            "value": value, "detail": {"layers": info.get("layers"), "filtered_out": info.get("filtered_out")}}

        inspection = c.tool("document_inspect")[0] or {}
        objects = sorted((o.get("id"), o.get("type"), o.get("label")) for o in inspection.get("objects") or [])
        out["the document after the calls"] = {"ok": len(objects) > 0, "detail": len(objects), "value": {
            "objects": objects, "geometry": J.fingerprint(inspection) if objects else {}}}
    finally:
        c.close()
    return out


def differences(a, b, path="", found=None):
    """Where two results differ, as a short list of paths."""
    found = [] if found is None else found
    if len(found) >= 6:
        return found
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a or key not in b:
                found.append("%s/%s only in the %s run" % (path, key, "shown" if key not in a else "hidden"))
            else:
                differences(a[key], b[key], "%s/%s" % (path, key), found)
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        for index, (x, y) in enumerate(zip(a, b)):
            differences(x, y, "%s[%d]" % (path, index), found)
    elif a != b:
        found.append("%s: %s != %s" % (path, str(a)[:80], str(b)[:80]))
    return found


layout = FoamApp.ParamGet(LAYOUT)
saved = {name: layout.GetString(name, "") for name in ("Preset", "ShownTabs", "PinnedTabs")}
runs = {}
try:
    for tag, shown in (("hidden", False), ("shown", True)):
        text = set_tabs(shown)
        lane.check(ribbon_tabs("custom", text) == (sorted(OPTIONAL) if shown else []),
                   "%s run: the ribbon would show %s of the optional tabs" % (tag, "all four" if shown else "none"),
                   {"ShownTabs": text, "optional tabs shown": ribbon_tabs("custom", text)})
        seen = server_profile()
        lane.check(seen == ["custom", text, ""], "%s run: the MCP server's process reads these settings" % tag, seen)
        runs[tag] = journey(tag)
    for label, hidden in runs["hidden"].items():
        shown = runs["shown"].get(label, {"ok": False, "value": None})
        lane.check(hidden["ok"], "tabs hidden: %s" % label,
                   hidden.get("detail", "") if hidden["ok"] else (hidden.get("detail") or hidden["value"]))
        lane.check(shown["ok"], "tabs shown: %s" % label,
                   shown.get("detail", "") if shown["ok"] else (shown.get("detail") or shown["value"]))
        diff = differences(hidden["value"], shown["value"])
        lane.check(not diff, "same result hidden and shown: %s" % label, diff or "")
finally:
    for name, value in saved.items():
        if value:
            layout.SetString(name, value)
        else:
            layout.RemString(name)
    FoamApp.saveParameter()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(runs, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
