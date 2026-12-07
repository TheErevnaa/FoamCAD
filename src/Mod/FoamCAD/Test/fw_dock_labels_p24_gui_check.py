# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-FW, BUG-3194: ui_state names the text-less title-bar buttons of a dock by their accessible name.

Baseline fault: the recorder labelled a button by its text only, so the options dock's Float and Close title-bar
buttons (qt_dockwidget_floatbutton / qt_dockwidget_closebutton, icons with no text) were listed with an empty label
and the W3-C a11y check had to leave them out.
Acceptance: with a tool's options dock open (New Sheet, from the ribbon), ui_state lists both buttons with a label
(their accessibleName, else the first tooltip line), and every button field of the panel has a label.
Run: python <gui_slot.py> p24-fw --runtime b --script Test/fw_dock_labels_p24_gui_check.py --json <out.json>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def scenario(live, lane):
    live.esc_to_idle()
    live.open_tool("FoamCAD_DrawingNewSheet")
    end = time.monotonic() + 6.0
    panel = {}
    while time.monotonic() < end and not panel.get("fields"):
        time.sleep(0.3)
        panel = live.panel()
    fields = panel.get("fields") or []
    lane.check(bool(fields), "New Sheet opens its options panel", panel.get("objectName"))
    for name in ("qt_dockwidget_floatbutton", "qt_dockwidget_closebutton"):
        row = next((f for f in fields if f.get("objectName") == name), None)
        lane.check(row is not None and bool(row.get("label")), "%s has a label in ui_state" % name, row)
    unlabelled = [f.get("objectName") for f in fields if f.get("kind") == "button" and not f.get("label")]
    lane.check(not unlabelled, "every button of the panel has a label", unlabelled)
    live.shot("new-sheet-panel")
    live.esc_to_idle()


L.run(scenario, "fw_dock_labels", timeout=300)
