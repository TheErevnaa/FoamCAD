# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F: assembly and assembly-drawing faults over MCP (BUG-2790, 2796, 2797, 2870).

BUG-2797 (PLAN-023 L5-019): an empty sub-assembly blocked the assembly base view ("Sub has no geometry to draw"),
and a balloon on a part inside a sub-assembly was refused ("is not drawn in view").
BUG-2796 (L5-017): COPY.INDEPENDENT name="LDcopy" named the copied part; the occurrence became LDIndependent.
BUG-2870 (L5-026): CAD.ASSEMBLY.PLACE and DIRECT.MOVE.COMPONENT advertised `name` and always refused it.
BUG-2790 (L5-004): the VIEW.BASE missing-sheet error named object "PartA" (the source), not the missing sheet.
Pass: the base view of an assembly with an empty sub-assembly commits and draws the parts; a balloon on a part inside
a sub-assembly commits; the independent copy's occurrence is called what `name` says and a taken name is refused;
PLACE and MOVE.COMPONENT do not list `name`; the missing-sheet error names "NoSheet".
Run: python Distribution/run_checks.py --filter bug2796_2797_assembly_drawing_p24_check --no-units --no-native
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2796_2797_assembly_drawing_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2797-")) / "bug2796_2797"
mm, S = J.mm, J.step

FIXTURE = [
    S("CAD.PRIMITIVE.CREATE", "A", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10)),
    S("CAD.PRIMITIVE.CREATE", "B", kind="box", name="PartB", length=mm(10), width=mm(10), height=mm(20)),
    S("CAD.ASSEMBLY.CREATE", "Asm", name="Asm"),
    S("CAD.ASSEMBLY.CREATE", "Sub", name="Sub", parent="Asm"),
    S("CAD.ASSEMBLY.CREATE", "Sub2", name="Sub2", parent="Asm"),
    S("CAD.ASSEMBLY.INSERT", "LA", assembly="Asm", source="PartA", name="LA"),
    S("CAD.ASSEMBLY.INSERT", "LB", assembly="Sub2", source="PartB", name="LB"),
    S("CAD.ASSEMBLY.PLACE", "P", target="LB", position=[mm(40), mm(0), mm(0)]),
    S("DRAWING.NEW_SHEET", "Sheet", name="Sheet"),
]

results = {}


def one(c, label, *steps):
    result, error = J.run_recipe(c, label, list(steps))
    ok = bool(isinstance(result, dict) and result.get("ok") and not error)
    err = (result or {}).get("error") or {}
    results[label] = {"ok": ok, "error": err,
                      "artifacts": [a.get("payload") for s in (result or {}).get("steps", [])
                                    for a in s.get("artifacts", []) if a.get("kind", "").startswith("drawing")]}
    return ok, err, result


c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    ok, err, _ = one(c, "fixture", *FIXTURE)
    lane.check(ok, "fixture commits (Asm with an empty Sub and a Sub2 holding PartB)", json.dumps(err)[:400])

    # BUG-2797: the base view of the assembly, with the empty Sub in it
    ok, err, _ = one(c, "asm_view", S("DRAWING.VIEW.BASE", "V", sheet="Sheet", assembly="Asm", direction="front",
                                      name="VA"))
    lane.check(ok, "2797: base view of an assembly holding an empty sub-assembly commits", err.get("message", ""))
    ok, err, _ = one(c, "bom", S("DRAWING.BOM", "Bom", sheet="Sheet", assembly="Asm", name="BOMT"))
    lane.check(ok, "2797: the BOM of the assembly commits", err.get("message", ""))
    ok, err, result = one(c, "balloon_sub", S("DRAWING.BALLOON", "Bal", view="VA", bom="BOMT", part="PartB"))
    payload = J.artifact(result, "drawing_balloon") if ok else None
    lane.check(ok and (payload or {}).get("part") == "PartB",
               "2797: a balloon on a part inside a sub-assembly commits", err.get("message", "") or payload)

    # BUG-2796: the occurrence takes the given name; a taken name is refused
    ok, err, _ = one(c, "copy_named", S("CAD.ASSEMBLY.COPY.INDEPENDENT", "Cp", assembly="Asm", target="LA",
                                        name="LAcopy"))
    lane.check(ok, "2796: COPY.INDEPENDENT name=LAcopy commits", err.get("message", ""))
    objects = J.objects_by_id(c.tool("document_inspect")[0])
    occ = objects.get("LAcopy") or {}
    results["copy_objects"] = {k: (v.get("label"), v.get("type")) for k, v in objects.items()
                               if "LA" in k or "PartA" in k}
    lane.check(bool(occ) and occ.get("label") == "LAcopy" and "Link" in str(occ.get("type", "")),
               "2796: the copied occurrence is LAcopy (id and label)", results["copy_objects"])
    copies = [v for k, v in objects.items() if k.startswith("PartA") and k != "PartA"]
    lane.check(len(copies) == 1 and copies[0].get("label") != "LAcopy",
               "2796: the copied definition is not the one called LAcopy", results["copy_objects"])
    ok, err, _ = one(c, "copy_taken", S("CAD.ASSEMBLY.COPY.INDEPENDENT", "Cp2", assembly="Asm", target="LA",
                                        name="LAcopy"))
    lane.check(not ok and "taken" in err.get("message", ""), "2796: a taken name is refused by name",
               err.get("message", ""))

    # BUG-2870: PLACE and MOVE.COMPONENT do not advertise `name`
    for op in ("CAD.ASSEMBLY.PLACE", "DIRECT.MOVE.COMPONENT"):
        text = c.rpc("resources/read", {"uri": "foamcad://operations/" + op})["result"]["contents"][0]["text"]
        props = json.loads(text)["parameters"]["input_schema"]["properties"]
        results["props_" + op] = sorted(props)
        lane.check("name" not in props, "2870: %s does not advertise name" % op, sorted(props))

    # BUG-2790: the missing-sheet error names the sheet
    ok, err, _ = one(c, "nosheet", S("DRAWING.VIEW.BASE", "V2", sheet="NoSheet", source=["PartA"], name="VX"))
    lane.check(not ok and err.get("object") == "NoSheet", "2790: the missing-sheet error names NoSheet",
               {"object": err.get("object"), "message": err.get("message")})
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
