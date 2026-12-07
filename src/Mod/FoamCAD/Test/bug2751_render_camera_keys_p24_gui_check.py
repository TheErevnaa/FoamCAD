# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2751 (High): Render Camera Image exposes every CAD.CAMERA.RENDER key (live).

Baseline fault (PLAN-023 L4-007, confirmed by V2): Gui/commands.py RenderCamera sends only camera+path (a camera pick
dialog, then the native Save dialog); width, height, scale, scale_bar, fit, objects, tolerance are unreachable.
Acceptance (PLAN-024 wave 1, lane 1-I): Render Camera exposes every RENDER key.

A camera Cam1 is stored over MCP; Display > Camera > Render Camera Image is clicked through input_pointer and ui_state
reads what opens. A dialog that opens instead of a panel is closed with Escape (the native Save dialog is never
reached: Escape on the camera pick cancels the command).
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2751_render_camera_keys_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

KEYS = ["width", "height", "scale", "scale_bar", "fit", "objects", "tolerance"]


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
    ok, v = live.ex("CAD.CAMERA.SET", name="Cam1", eye=[60.0, -60.0, 40.0], target=[5.0, 5.0, 5.0],
                    projection="perspective", width=640, height=480)
    if not lane.check(ok, "fixture: camera Cam1 stored over MCP", "" if ok else str(v)[:300]):
        return
    live.esc_to_idle()
    out, err = live.open_tool("FoamCAD_RenderCamera", wait_ms=2500)
    st = live.ui()
    live.shot("render-camera-opened")
    dialogs = st.get("dialogs") or []
    panel = st.get("panel") or {}
    lane.note("click: %s; dialogs=%s; panel=%s" % (str(out)[:200], [(d.get("title"), d.get("class"), d.get("text"))
                                                                     for d in dialogs], panel.get("objectName")))
    opened = lane.check(bool(panel.get("fields")), "Render Camera Image opens an options panel",
                        "dialogs instead: %s" % [d.get("class") for d in dialogs] if dialogs else "")
    for key in KEYS:
        lane.check(opened and live.has_key(key, panel), "Render Camera Image: the panel has a control for '%s'" % key)
    for _ in range(3):
        if not (live.ui().get("dialogs")):
            break
        live.keys("Escape", wait_ms=800)
    live.esc_to_idle()


L.run(scenario, "bug2751_render_camera_keys_p24_gui_check")
