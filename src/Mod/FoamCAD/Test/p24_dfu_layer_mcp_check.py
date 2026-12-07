# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-D FU (T245): DRAFT.LAYER over MCP, headless -- the Layer Manager row's model half.

A stdio MCP server runs one recipe per step: create a layer, rename it and switch it off with the new ``set``
action (the Layer Manager's name and on/off columns), lock it. Refused over MCP with their reason: ``set`` with
nothing to change, ``set`` without a layer, a draw style that does not exist, a transparency above 100, and the
display-only style keys headless (BUG-2913: they live on the view provider). The style columns themselves are
compared against the stock dialog in the live `Test/p24_dfu_bim_gui_check.py`.

Run: python Distribution/run_checks.py --filter p24_dfu_layer_mcp_check --no-units --no-native
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("p24_dfu_layer_mcp_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-dfu-")) / "p24_dfu_layer_mcp"
S = J.step


def step_result(result, step_id):
    return next((s for s in result.get("steps", []) if s.get("step_id") == step_id), {})


def one(c, name, st):
    result, error = J.run_recipe(c, name, [st])
    sr = step_result(result, st["step_id"]) if not error else {}
    ok = bool(not error and result.get("ok") and sr.get("committed"))
    return ok, sr, ("" if ok else (sr.get("message") or str(result)[:400]))


def refused(c, name, st, *words):
    bad, error = J.run_recipe(c, name, [st])
    text = str(bad) + str(error or "")
    lane.check((error or not bad.get("ok")) and all(w in text for w in words),
               f"{name}: refused over MCP naming {words}", text[:300])


def layer_state(c, name):
    return next((o for o in c.tool("document_inspect")[0].get("objects", []) if o.get("id") == name), {})


c = J.Client(OUT / "server", checkpoints=False, reply_timeout=180)
try:
    ok, sr, detail = one(c, "create", S("DRAFT.LAYER", "Make", action="create", name="Walls2D"))
    made = [(i.get("identifier") if isinstance(i, dict) else str(i)) for i in sr.get("created", []) or []]
    lane.check(ok and made, "create: DRAFT.LAYER create commits a layer", detail or made)
    layer = (made or ["Layer"])[0]
    ok, sr, detail = one(c, "set", S("DRAFT.LAYER", "Set", action="set", layer=layer, name="Walls2D-off",
                                     visible=False))
    modified = [(i.get("identifier") if isinstance(i, dict) else str(i)) for i in sr.get("modified", []) or []]
    lane.check(ok and layer in modified, "set: rename and switch off commit and modify the layer", detail or modified)
    state = layer_state(c, layer)
    text = str(state)
    lane.check("Walls2D-off" in text, "set: the layer's label is the new name", text[:300])
    ok, sr, detail = one(c, "lock", S("DRAFT.LAYER", "Lock", action="lock", layer=layer))
    lane.check(ok, "lock still commits", detail)

    refused(c, "set-nothing", S("DRAFT.LAYER", "Bad", action="set", layer=layer), "changes nothing")
    refused(c, "set-no-layer", S("DRAFT.LAYER", "Bad", action="set", name="X"), "layer")
    refused(c, "bad-style", S("DRAFT.LAYER", "Bad", action="create", draw_style="Wavy"), "draw_style")
    refused(c, "bad-transparency", S("DRAFT.LAYER", "Bad", action="create", transparency=140), "transparency")
    refused(c, "style-headless", S("DRAFT.LAYER", "Bad", action="set", layer=layer, draw_style="Dashed"),
            "GUI session")
    refused(c, "empty-name", S("DRAFT.LAYER", "Bad", action="set", layer=layer, name=" "), "name")
finally:
    c.close()
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
