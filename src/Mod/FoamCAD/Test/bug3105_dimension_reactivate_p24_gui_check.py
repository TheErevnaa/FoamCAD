# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A r2, BUG-3105: a dimension's in-place value box survives leaving the window and coming back.

AU1 saw Horizontal Dist, Vertical Dist and Diameter (ribbon menu) keep the current value instead of the typed one.
Lane 1-A r2 (W1/A2/runs/dimfocus_r1, dimfocus_r2) showed the OS foreground moving to other processes (other FoamCAD
sessions on the shared desktop) while the box was open, on the menu and the button route alike, and the typed value
lost each time the window was deactivated and activated again: on reactivation MainWindow::setActiveWindow gives the
3D view the focus (OtherFocusReason), which the box (EditDatumDialog) took as the person leaving it, so it committed
its start value or kept running without the keyboard. Alt+Tab and back does the same for a person.

Fix: core patch W1/A2/PATCH-core-sketcher-editdatum-reactivate-bug3105.diff (EditDatumDialog.cpp). This check fails
until the lead builds it.

r3 (W1/A3): under load the typed value was still lost. The bounce now models the whole OS switch (with the
application (de)activation events): QMdiArea activates the sub-window again, MainWindow::setActiveWindow called
view->setFocus() and the 3D canvas took the keyboard (FocusOut OtherFocusReason), which also dropped the box's
selection, so typed digits were appended to the start value ("19.0017"). Fix: W1/A3/patches (MainWindow.cpp keeps a
focus already inside the view, BUG-3127; EditDatumDialog.cpp selects the number again when it takes the focus back
with nothing typed). The keyboard must also stay in the box synchronously, right after the activation.

Steps: the dimension is opened by the real route (ribbon button, ribbon menu; input tools) with Edge1 selected; the
window is deactivated and activated at Qt level on the GUI thread (QApplication.setActiveWindow(None), then the main
window: the same FocusOut / ActivationChange events an OS switch delivers, without depending on other sessions); the
value is typed and Return pressed with the input tools. The box must have the keyboard after the reactivation and
the typed value must be applied.
Run: python <gui_slot.py> <token> --runtime c --script Test/bug3105_dimension_reactivate_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ROUTES = (("button", "Sketcher_ConstrainDistance", "27"), ("menu", "Sketcher_ConstrainDistanceX", "17"),
          ("menu", "Sketcher_ConstrainDistanceY", "21"))


def armer(name):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        v = g.ActiveView
        animated = v.isAnimationEnabled()
        v.setAnimationEnabled(False)  # a turn still running moves the camera set below
        v.viewTop()
        v.setAnimationEnabled(animated)
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(60)
        v.getCameraNode().position.setValue(0, 0, 100)
        FoamGui.Selection.addSelection(doc.Name, name, "Edge1")
    return f


def state(_doc):
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication
    # isinstance: allWidgets() once handed back a stale QWidgetItem wrapper at a reused address (W1/A3 check_after_r1)
    boxes = [b for b in app.allWidgets() if isinstance(b, QtWidgets.QWidget)
             and b.objectName() == "SketcherInPlaceDatum" and b.isVisible()]
    w = app.focusWidget()
    active = app.activeWindow() is not None
    # another session holding the desktop foreground (W1/A3 check_after_r5: focus None): no widget of FoamCAD has the
    # keyboard then; the box must be the window's focus widget, so it gets the keyboard when the window is active
    held = bool(boxes) and (boxes[-1].hasFocus() or (not active and boxes[-1].window().focusWidget() is boxes[-1]))
    return {"box_focus": held, "box": bool(boxes), "app_active": active,
            "focus": None if w is None else "%s/%s" % (type(w).__name__, w.objectName())}


def bounce(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication
    mw = FoamGui.getMainWindow()
    seen = []
    # r3: an OS switch also sends ApplicationDeactivate/ApplicationActivate to the application
    # (QGuiApplicationPrivate::setApplicationState); QMdiArea re-activates its sub-window on the latter, which is the
    # path that gave the keyboard to the 3D canvas and dropped the box's selection (W1/A3 osswitch_before_r1)
    from PySide6 import QtCore
    app.sendEvent(app.instance(), QtCore.QEvent(QtCore.QEvent.ApplicationDeactivate))
    app.setActiveWindow(None)
    app.processEvents()
    seen.append(("deactivated", state(None)))
    app.setActiveWindow(mw)
    app.sendEvent(app.instance(), QtCore.QEvent(QtCore.QEvent.ApplicationActivate))
    seen.append(("reactivated-sync", state(None)))
    app.processEvents()
    seen.append(("reactivated", state(None)))
    return seen


def cons(name):
    return lambda doc: [(c.Type, round(c.Value, 4)) for c in doc.getObject(name).Constraints]


def leave(doc):
    import FoamGui
    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()


def scenario(live, lane):
    mm = live.mm
    live.esc_to_idle()
    for rnd in (1, 2):
        for route, action, typed in ROUTES:
            name = "RA_%s_%d" % (action[-1], rnd)
            live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
            live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[mm(-8), mm(-9)],
                    end=[mm(11), mm(14)])
            live.gui(armer(name))
            if route == "menu":
                live.open_tool(action, wait_ms=900)
            else:
                live.tab("Sketch")
                live.ptr(action="click", widget="FoamCADRibbon_" + action, point=[6, 14], wait_ms=900)
            before = live.gui(state)
            if not lane.check(before["box_focus"], "%s %s r%d: the value box opens with the keyboard"
                              % (route, action, rnd), before):
                live.esc_to_idle(limit=2)
                live.gui(leave)
                continue
            seen = live.gui(bounce)
            lane.note("%s %s r%d bounce %s" % (route, action, rnd, seen))
            lane.check(seen[-1][1]["box_focus"], "%s %s r%d: the value box has the keyboard again after reactivation"
                       % (route, action, rnd), seen[-1][1])
            lane.check(seen[1][1]["box_focus"], "%s %s r%d: the activation never moves the keyboard to the canvas"
                       % (route, action, rnd), seen[1][1])
            live.typ(typed, wait_ms=200)
            live.keys("Return", wait_ms=1500)
            got = live.gui(cons(name))
            lane.check(any(abs(v - float(typed)) < 1e-6 for _t, v in got), "%s %s r%d: typed %s is applied"
                       % (route, action, rnd, typed), got)
            live.keys("Escape", wait_ms=400)
            live.esc_to_idle(limit=2)
            live.gui(leave)


L.run(scenario, "bug3105_dimension_reactivate", timeout=700)
