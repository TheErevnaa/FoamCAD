# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2744 (High; lane report only): Sized Rectangle uses the options host, all keys, preview, Esc.

Baseline fault (PLAN-023 L2-004): an old dock with width/height/unit/plane only; missing offset, position, name,
support, support_face, support_ref, station, target; no preview; Esc left the dock open.
Acceptance (PLAN-024 wave 1, lane 1-A): Sized Rectangle uses the options host with all keys, preview and Esc.

Steps (input tools): click Sketch > Sized Rectangle; ui_state must show the options host panel (FoamCADOptions) with a
control for every key; type width 30 and height 15; the options host's preview state (read on the GUI thread) must be
"ready"; Escape (up to 3 presses) must close every dock of the tool and create nothing.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2744_sized_rectangle_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

KEYS = ["width", "height", "offset", "position", "name", "support", "support_face", "support_ref", "station",
        "target"]
OLD_DOCK = "FoamCADSketchConstrain"


def preview_state(doc):
    from Gui import options_host
    dock = options_host._find()
    getter = getattr(dock, "_foamcad_preview_state", None) if dock is not None and dock.isVisible() else None
    return str(getter()) if getter else None


def scenario(live, lane):
    live.esc_to_idle()
    live.select()
    count0 = live.gui(lambda d: len(d.Objects))
    live.open_tool("FoamCAD_SketchConstrain")
    st = live.ui()
    panel = st.get("panel") or {}
    docks = [d["objectName"] for d in st.get("docks") or []]
    live.shot("sized-rectangle-open")
    lane.note("docks=%s panel=%s fields=%s" % (docks, panel.get("objectName"), sorted(live.field_keys(panel))))
    host = lane.check(panel.get("objectName") == L.DOCK_NAME and bool(panel.get("fields")),
                      "Sized Rectangle opens in the options host (FoamCADOptions)",
                      "open docks: %s" % docks)
    for key in KEYS:
        lane.check(host and live.has_key(key, panel), "Sized Rectangle: the panel has a control for '%s'" % key)
    if host:
        live.set_field("width", "30 mm")
        live.set_field("height", "15 mm")
        state = live.gui(preview_state)
        live.shot("sized-rectangle-preview")
        lane.check(state == "ready", "a live preview is shown after typing 30 x 15", "preview state %r" % state)
    else:
        lane.check(False, "a live preview is shown after typing 30 x 15", "no options host panel")
    for _ in range(3):
        st = live.ui()
        open_docks = [d["objectName"] for d in st.get("docks") or [] if d["objectName"] in (OLD_DOCK, L.DOCK_NAME)]
        if not open_docks and not (st.get("active_tool") or {}).get("options_tool"):
            break
        live.keys("Escape", wait_ms=600)
    st = live.ui()
    open_docks = [d["objectName"] for d in st.get("docks") or [] if d["objectName"] in (OLD_DOCK, L.DOCK_NAME)]
    lane.check(not open_docks, "Escape closes the tool (3 presses at most)", "still open: %s" % open_docks)
    count1 = live.gui(lambda d: len(d.Objects))
    lane.check(count1 == count0, "Escape creates nothing (objects %d -> %d)" % (count0, count1))
    on_gui_close = live.gui(lambda d: _close_old_dock())
    if on_gui_close:
        lane.note("the old dock was still open and was closed by the harness after the checks")


def _close_old_dock():
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, OLD_DOCK)
    if dock is not None and dock.isVisible():
        dock.close()
        return True
    return False


L.run(scenario, "bug2744_sized_rectangle_p24_gui_check")
