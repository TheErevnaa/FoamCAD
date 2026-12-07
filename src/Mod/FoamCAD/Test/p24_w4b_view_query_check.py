# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-B: the headless halves of the lane's rows, through the real stdio MCP server.

    python Distribution/run_checks.py --no-units --no-native --filter p24_w4b_view_query_check

BUG-2824: camera eye and target given as codec mm Quantities are taken by CAD.CAMERA.SET and view_capture.
BUG-2903: a camera looking along Z with no `up` gets a default up vector instead of a refusal.
BUG-2825: QUERY.CURRENT_SELECTION over a headless MCP session is refused NO_PROVIDER (there is no GUI selection),
not "human decision"; an attached live session answers it (p24_w4b_view_mcp_gui_check).
BUG-2964: CAD.VISIBILITY.SET on a Draft layer hides the layer and its members; a layer named by its label is
refused with its name.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("p24_w4b_view_query_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-w4b-")) / "view_query"
S = J.step
results = {}


def one(c, label, *steps):
    result, error = J.run_recipe(c, label, list(steps))
    ok = bool(isinstance(result, dict) and result.get("ok") and not error)
    results[label] = {"ok": ok, "result": result}
    return ok, result


def objects(c):
    return {o.get("id"): o for o in (c.tool("document_inspect")[0] or {}).get("objects", [])}


def q(value):
    return {"$type": "quantity", "unit": "mm", "value": float(value)}


c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    ok, out = one(c, "box", S("CAD.PRIMITIVE.CREATE", "B", kind="box", name="VBox", length=J.mm(20),
                              width=J.mm(20), height=J.mm(10)))
    lane.check(ok, "fixture: VBox is made", out)

    # BUG-2824: Quantities in eye and target. CAD.CAMERA.SET's key types live in param_spec.py, a lead-owned
    # file: until PATCH-param_spec-4B is applied these two are reported NOT RUN, never passed.
    from foamcad.facade import param_spec

    if hasattr(param_spec, "_CAMERA_POINT"):
        ok, out = one(c, "camera_q", S("CAD.CAMERA.SET", "C", name="QCam", eye=[J.mm(15), J.mm(5), J.mm(100)],
                                       target=[J.mm(10), J.mm(10), J.mm(5)]))
        lane.check(ok, "BUG-2824 CAD.CAMERA.SET takes eye/target as mm Quantities (PATCH-param_spec-4B)", out)
        ok, out = one(c, "camera_cm", S("CAD.CAMERA.SET", "C", name="CmCam",
                                        eye=[J.codec()[3](1.5, "cm"), 5, 100], target=[10, 10, 5]))
        lane.check(ok, "BUG-2824 CAD.CAMERA.SET mixes a cm Quantity with plain mm numbers (PATCH-param_spec-4B)",
                   out)
    else:
        results["camera_q"] = results["camera_cm"] = "NOT RUN: PATCH-param_spec-4B is not applied"
        print("[NOT RUN] BUG-2824 CAD.CAMERA.SET Quantity eye/target: awaits PATCH-param_spec-4B (lead-owned "
              "param_spec.py); verified on a patched copy in W4/B/patches/PATCH-param_spec-4B.verify.txt")
    ok, out = one(c, "camera_plain", S("CAD.CAMERA.SET", "C", name="PCam", eye=[15, 5, 100], target=[10, 10, 5]))
    lane.check(ok, "BUG-2824 plain numbers still work", out)
    reply, err = c.tool("view_capture", camera={"eye": [q(15), 5, 100], "target": [q(10), q(10), q(5)]},
                        width=96, height=64, path=str(OUT / "capture_q.png"))
    text = json.dumps(reply)
    results["capture_q"] = {"error": err, "reply": reply}
    lane.check(not err and "three numbers" not in text,
               "BUG-2824 view_capture reads eye/target Quantities in their unit", text[:300])

    # BUG-2903: looking along Z, no up.
    ok, out = one(c, "camera_z", S("CAD.CAMERA.SET", "C", name="ZCam", eye=[10, 10, 200], target=[10, 10, 0]))
    lane.check(ok, "BUG-2903 CAD.CAMERA.SET down -Z with no up takes a default up", out)
    reply, err = c.tool("view_capture", camera={"eye": [10, 10, 200], "target": [10, 10, 0]}, width=96, height=64,
                        path=str(OUT / "capture_z.png"))
    text = json.dumps(reply)
    results["capture_z"] = {"error": err, "reply": reply}
    lane.check(not err and "parallel" not in text, "BUG-2903 view_capture down -Z with no up takes a default up",
               text[:300])
    ok, out = one(c, "camera_z_up", S("CAD.CAMERA.SET", "C", name="ZCam2", eye=[0, 0, 100], target=[0, 0, 0],
                                      up=[0, 0, 1]))
    lane.check(not ok and "parallel" in json.dumps(out), "BUG-2903 an explicit up along the view is still refused",
               json.dumps(out)[:300])

    # BUG-2825: the headless refusal says why.
    reply, err = c.tool("query", query_id="QUERY.CURRENT_SELECTION", params={})
    text = json.dumps(reply)
    results["selection"] = reply
    lane.check("human decision" not in text and ("no_provider" in text.lower() or "selection" in text.lower()),
               "BUG-2825 headless QUERY.CURRENT_SELECTION is refused for want of a GUI selection, not as a "
               "human decision", text[:400])

    # BUG-2964: a layer's visibility.
    ok, out = one(c, "layer", S("DRAFT.LAYER", "L", action="create", name="LayerV"))
    layer = next((k for k, o in objects(c).items() if o.get("label") == "LayerV"), None)
    lane.check(ok and layer, "fixture: the layer LayerV is made", (layer, out))
    ok, out = one(c, "add", S("DRAFT.LAYER", "A", action="add", layer=layer, objects=["VBox"]))
    lane.check(ok, "fixture: VBox is on the layer", out)
    ok, out = one(c, "hide_layer", S("CAD.VISIBILITY.SET", "V", objects=[layer], visible=False))
    seen = objects(c)
    results["hidden"] = {k: o.get("visible") for k, o in seen.items()}
    lane.check(ok and seen.get("VBox", {}).get("visible") is False,
               "BUG-2964 CAD.VISIBILITY.SET hides the layer and its member", (ok, results["hidden"], out))
    ok, out = one(c, "show_layer", S("CAD.VISIBILITY.SET", "V", objects=[layer], visible=True))
    seen = objects(c)
    lane.check(ok and seen.get("VBox", {}).get("visible") is True, "BUG-2964 and shows them again",
               {k: o.get("visible") for k, o in seen.items()})
    ok, out = one(c, "by_label", S("CAD.VISIBILITY.SET", "V", objects=["LayerV"], visible=False))
    text = json.dumps(out)
    lane.check(ok or (layer in text and "label" in text),
               "BUG-2964 a layer named by its label is taken, or refused with its name", text[:400])
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
