# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-FW, BUG-3209: after another window took FoamCAD's activation, one Esc still closes the open card.

Baseline fault (P24-W3E-001, W3/E/probe/probe6.json and probe8.json): with an adopted card open (Explode steps, Part
properties, ...), another window took the activation; when it came back the main window got it -- from Windows, or
from the activation guard when no window was active -- so the input tools sent Esc to the main window and the card
stayed open.
Acceptance, for each way the activation comes back (to the main window; to no window, the guard's case): one Esc
through input_keys closes the card with no undo step.
Steps: Part properties (a non-modal adopted card) opened from the ribbon on a box; another FoamCAD top-level window
is shown and activated, then closed (fixture set-up on the GUI thread, standing in for another application); the
activation is then given to the main window or to none; then input_keys Escape.
Run: python <gui_slot.py> p24-fw --runtime b --script Test/fw_card_activation_p24_gui_check.py --json <out.json>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402

CARD = "FoamCADPartProperties"


def steal_activation(back_to):
    """Another top-level window takes the activation and goes; the activation then goes to *back_to*."""
    import FoamGui
    from PySide6 import QtTest, QtWidgets
    app = QtWidgets.QApplication.instance()
    other = QtWidgets.QWidget()
    other.setWindowTitle("other window")
    other.resize(200, 100)
    other.show()
    other.activateWindow()
    QtWidgets.QApplication.setActiveWindow(other)
    QtTest.QTest.qWait(300)
    other.close()
    other.deleteLater()
    QtWidgets.QApplication.setActiveWindow(FoamGui.getMainWindow() if back_to == "main" else None)
    QtTest.QTest.qWait(50 if back_to == "main" else 900)  # "none": the 300 ms activation guard has run
    active = app.activeWindow()
    return active.objectName() or type(active).__name__ if active is not None else None


def close_card():
    for top in _qt_live.top_level_widgets():
        if top.objectName() == CARD and top.isVisible():
            top.reject()


def scenario(live, lane):
    live.esc_to_idle()
    ok, made = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="PartD", length=live.mm(10), width=live.mm(10),
                       height=live.mm(4))
    if not lane.check(ok, "fixture: box PartD", str(made)[:200]):
        return
    for back_to in ("main", "none"):
        live.esc_to_idle()
        live.select("PartD")
        live.open_tool("FoamCAD_PartProperties")
        end = time.monotonic() + 6.0
        while time.monotonic() < end and CARD not in [d.get("objectName") for d in live.ui().get("dialogs") or []]:
            time.sleep(0.3)
        opened = CARD in [d.get("objectName") for d in live.ui().get("dialogs") or []]
        lane.check(opened, "%s: Part properties opens its card" % back_to)
        if not opened:
            continue
        undo0 = live.undo() or 0
        active = on_gui(lambda: steal_activation(back_to))
        reply, err = live.keys("Escape", wait_ms=1200)
        time.sleep(0.8)
        left = [d.get("objectName") for d in live.ui().get("dialogs") or []]
        lane.check(CARD not in left and (live.undo() or 0) == undo0,
                   "activation back to %s: one Esc closes the open card with no undo step" % back_to,
                   "active after the steal %s; Esc receiver %s; dialogs %s; undo %s -> %s" % (
                       active, (reply or {}).get("receiver"), left, undo0, live.undo()))
        live.shot("card-after-esc-%s" % back_to)
        if CARD in left:  # clean-up for the next case
            on_gui(close_card)
    live.esc_to_idle()


L.run(scenario, "fw_card_activation", timeout=400)
