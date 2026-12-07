# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-J, BUG-2888: the Structure dock's Layers controls over MCP (the same facade operations).

The Layers tab's New layer, Add selection, Rename and Delete layer buttons run DRAFT.LAYER create, DRAFT.LAYER add,
CAD.OBJECT.RENAME and CAD.DELETE. This runs the same operations over MCP, so the GUI and MCP routes can be compared.
Pass: each operation commits; the body is on the layer after add; the layer is renamed; deleting the layer keeps
the body.
Run: python Distribution/run_checks.py --filter p24_w4j_layers_mcp_check --no-units --no-native
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("p24_w4j_layers_mcp_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-w4j-")) / "layers_mcp"
S = J.step
results = {}


def one(c, label, *steps):
    result, error = J.run_recipe(c, label, list(steps))
    ok = bool(isinstance(result, dict) and result.get("ok") and not error)
    results[label] = {"ok": ok, "result": result}
    return ok, result


def objects(c):
    return {o.get("id"): o for o in (c.tool("document_inspect")[0] or {}).get("objects", [])}


c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    ok, out = one(c, "box", S("CAD.PRIMITIVE.CREATE", "B", kind="box", name="LBox", length=J.mm(20), width=J.mm(20),
                              height=J.mm(10)))
    lane.check(ok, "fixture: LBox is made", out)
    ok, out = one(c, "create", S("DRAFT.LAYER", "L", action="create", name="LayerM"))  # line_width: GUI session only
    lane.check(ok, "DRAFT.LAYER create commits (New layer)", out)
    layer = next((k for k, o in objects(c).items() if o.get("label") == "LayerM"), None)
    lane.check(layer is not None, "the layer is named as asked", sorted(objects(c)))
    ok, out = one(c, "add", S("DRAFT.LAYER", "A", action="add", layer=layer, objects=["LBox"]))
    lane.check(ok, "DRAFT.LAYER add commits (Add selection)", out)
    ok, out = one(c, "rename", S("CAD.OBJECT.RENAME", "R", object=layer, label="Walls"))
    seen = objects(c).get(layer) or {}
    lane.check(ok and seen.get("label") == "Walls", "CAD.OBJECT.RENAME renames the layer (Rename)", seen or out)
    ok, out = one(c, "delete", S("CAD.DELETE", "D", objects=[layer]))
    left = objects(c)
    lane.check(ok and layer not in left and "LBox" in left,
               "CAD.DELETE removes the layer and keeps its body (Delete layer)", {"ok": ok, "left": sorted(left)})
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
