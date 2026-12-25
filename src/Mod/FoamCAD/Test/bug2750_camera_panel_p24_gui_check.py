# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2750 (High): the Camera panel previews and stores a camera (live).

Baseline fault (PLAN-023 L4-005, confirmed by V2): camera_params() adds `name`, which cam.Camera.from_dict rejects
("REJECTED: unknown camera field(s) ['name']"): the view does not move, Done returns no result and the panel stays
open; MCP CAD.CAMERA.GET then answers BUSY_DOCUMENT.
Acceptance (PLAN-024 wave 1, lane 1-I): the Camera panel previews and commits from any view.

Steps (input tools only): click Display > Camera; type a name and a new Eye Z into the panel fields; the view camera
(ui_state view.position) must move (live preview); click Done: one undo step is added, the panel follows "Keep tool
open" (OD-1, owner 2026-12-19: unticked after one click, so it closes; ticked it stays open and Esc closes it with no
step), and CAD.CAMERA.GET over MCP lists the typed name.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2750_camera_panel_p24_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "CamP2750"


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
    live.esc_to_idle()
    live.open_tool("FoamCAD_Camera")
    panel = live.panel()
    if not lane.check(live.field("eye_z", panel) is not None, "the Camera panel opens with an Eye Z field",
                      sorted(live.field_keys(panel))):
        return
    before = (live.ui().get("view") or {}).get("position")
    eye_z = float(str(live.field("eye_z", panel)["value"]).split()[0].replace(",", "."))
    live.set_field("name", NAME)
    live.set_field("eye_z", "%.3f mm" % (eye_z + 50.0))
    after = (live.ui().get("view") or {}).get("position")
    live.shot("camera-after-edit")
    lane.check(before and after and abs(after[2] - before[2]) > 1.0,
               "typing Eye Z moves the 3D view (live preview)", "view position %s -> %s" % (before, after))
    undo0 = live.undo() or 0
    r = live.done(undo0)
    msg = (live.ui().get("status_bar") or {}).get("message")
    stays = r["tool"] == "CameraPanel" if r["keep"] else not r["tool"]
    lane.check(stays, "after Done the Camera panel follows Keep tool open (D9 C14)",
               "Keep tool open %s, open after Done: %s, status=%r" % (r["keep"], r["tool"], msg))
    lane.check(r["undo"] == undo0 + 1, "Done adds one undo step (%s -> %s)" % (undo0, r["undo"]))
    lane.check(r["esc"] is not None and r["undo_esc"] == r["undo"], "Esc then closes the panel with no undo step",
               "presses %s, undo %s -> %s" % (r["esc"], r["undo"], r["undo_esc"]))
    ok, v = live.ex("CAD.CAMERA.GET")
    lane.check(ok, "CAD.CAMERA.GET answers over MCP after Done (not BUSY_DOCUMENT)", "" if ok else str(v)[:300])
    lane.check(ok and NAME in str(v), "the stored cameras include %s" % NAME, str(v)[:300])


L.run(scenario, "bug2750_camera_panel_p24_gui_check")
