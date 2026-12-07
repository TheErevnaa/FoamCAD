# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F, BUG-2990: one default sheet template for the operations and the sheet forms.

PLAN-023A A-L5-002: the New Drawing Sheet / Make Drawing forms offered A3_Landscape_titleblock, while
DRAWING.NEW_SHEET and DRAWING.MAKE without `template` made a blank A3_Landscape sheet, on which
DRAWING.TITLEBLOCK.SET has no fields to write.
Pass: NEW_SHEET and MAKE without `template` both make the sheet the forms offer (A3_Landscape_titleblock), the
operation pages advertise that default, and TITLEBLOCK.SET writes a field on the default sheet.
Run: python Distribution/run_checks.py --filter bug2990_default_template_p24_check --no-units --no-native
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2990_default_template_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2990-")) / "bug2990"
mm, S = J.mm, J.step
FORM_DEFAULT = "A3_Landscape_titleblock"  # Gui.drawing_panels.sheet_default("template") with nothing remembered

results = {}


def one(c, label, *steps):
    result, error = J.run_recipe(c, label, list(steps))
    ok = bool(isinstance(result, dict) and result.get("ok") and not error)
    err = (result or {}).get("error") or {}
    sheets = [a.get("payload") for s in (result or {}).get("steps", []) for a in s.get("artifacts", [])
              if a.get("kind") == "drawing_sheet"]
    results[label] = {"ok": ok, "error": err, "sheets": sheets}
    return ok, err, sheets


c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    ok, err, sheets = one(c, "new_sheet", S("DRAWING.NEW_SHEET", "Sheet", name="Sheet"))
    template = sheets[0].get("template") if sheets else None
    lane.check(ok and template == FORM_DEFAULT, "NEW_SHEET without template makes the form's default sheet",
               {"template": template, "error": err.get("message")})

    ok, err, sheets = one(c, "make", S("CAD.PRIMITIVE.CREATE", "Box", kind="box", name="Box", length=mm(20),
                                       width=mm(10), height=mm(5)),
                          S("DRAWING.MAKE", "D", source=["Box"], name="D"))
    template = sheets[0].get("template") if sheets else None
    lane.check(ok and template == FORM_DEFAULT, "MAKE without template makes the form's default sheet",
               {"template": template, "error": err.get("message")})

    ok, err, _ = one(c, "titleblock", S("DRAWING.TITLEBLOCK.SET", "T", sheet="Sheet",
                                        fields={"drawing_number": "DN-2990"}))
    lane.check(ok, "TITLEBLOCK.SET writes a field on the default sheet", err.get("message", ""))

    for op in ("DRAWING.NEW_SHEET", "DRAWING.MAKE"):
        text = c.rpc("resources/read", {"uri": "foamcad://operations/" + op})["result"]["contents"][0]["text"]
        prop = json.loads(text)["parameters"]["input_schema"]["properties"].get("template", {})
        results["doc_" + op] = prop
        default = prop.get("description", "").partition("Default:")[2]
        lane.check(FORM_DEFAULT in default, "%s documents the default %s" % (op, FORM_DEFAULT), default)
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
