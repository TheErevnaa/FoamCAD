# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W6-C3 BUG-3137 / W7-X23 BUG-3302: a panel field keeps the keyboard when the main window is re-activated.

On re-activation the 3D view took the keyboard from a panel field, so the digits typed next went to the view
(BUG-3115). FoamCAD's keeper (``toolmode._ViewActivationKeeper``, in FoamCAD's event dispatcher) gives the field
back; the core guards (``MDIView::changeEvent``, BUG-3137; ``MainWindow::changeEvent``, BUG-2937) stop two of the
paths that moved it.

BUG-3302: the check passed on the unfixed build too. It "switched the keeper off" by overwriting the keeper's
``eventFilter`` attribute, but FoamCAD's event dispatcher calls the class's eventFilter, so the keeper stayed on and
gave the field back in every run. The keeper is now taken out of the dispatcher (``event_dispatch.remove``), and the
check is self-discriminating:

(control) keeper out: the field must LOSE the keyboard when the window loses and regains the activation (in one of up
          to four passes: the path does not take it every time). This shows
          the stimulus reproduces the fault; a control that keeps the field means the check cannot see the fault and
          fails. (W7-X23 probe: with the keeper out the focus still goes to View3DInventor, with OtherFocusReason,
          when QMdiArea re-activates its sub-window and MainWindow::setActiveWindow calls view->setFocus(); the
          docked MDIView gets no ActivationChange at all, so the core MDIView guard alone does not keep the field.)
(fixed)   keeper back in, three passes: the field keeps the keyboard and the next digit goes on in it, no undo step.

All input is ``input_keys`` / ``input_pointer`` (p24_live); the GUI thread is read, builds fixtures, moves the
activation between two of FoamCAD's own windows and takes the keeper out and back in.
Run: python <gui_slot.py> <lane> --runtime <rt> --script Test/bug3137_mdiview_activation_p24_gui_check.py --json ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_AWAY = []


def _keeper(on):
    """Take FoamCAD's activation keeper out of the event dispatcher (False) or put it back (True); returns whether
    it is now out (on=False) / in (on=True). The dispatcher calls the keeper's class eventFilter (BUG-3302)."""
    from PySide6 import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance()
    for name, module in list(sys.modules.items()):
        keeper = getattr(module, "_KEEPER", [None])[0] if name.endswith("toolmode") else None
        if keeper is None:
            continue
        package = name.rpartition(".")[0]
        dispatch = sys.modules.get(package + ".event_dispatch" if package else "event_dispatch")
        if dispatch is None:
            return False
        if not on:
            dispatch.remove(app, keeper)
            keeper.held = None
            return not dispatch.installed(app, keeper)
        dispatch.install(app, keeper, (QtCore.QEvent.ActivationChange,))
        return bool(dispatch.installed(app, keeper))
    return False


def _focus(window=False):
    import FoamGui
    from PySide6 import QtWidgets
    w = FoamGui.getMainWindow().focusWidget() if window else QtWidgets.QApplication.focusWidget()
    return (w.metaObject().className(), w.objectName()) if w is not None else (None, "")


def _activate_elsewhere():
    """A second top-level window takes the activation (as another application in front would)."""
    from PySide6 import QtCore, QtWidgets
    w = QtWidgets.QWidget(None, QtCore.Qt.Tool)
    w.setObjectName("P24C3ActivationThief")
    w.resize(160, 60)
    w.show()
    w.activateWindow()
    w.raise_()
    _AWAY.append(w)
    QtWidgets.QApplication.processEvents()
    return QtWidgets.QApplication.activeWindow() is w


def _activate_main():
    import FoamGui
    from PySide6 import QtWidgets
    for w in _AWAY:
        w.close()
        w.deleteLater()
    del _AWAY[:]
    main = FoamGui.getMainWindow()
    main.activateWindow()
    QtWidgets.QApplication.processEvents()
    return QtWidgets.QApplication.activeWindow() is main


def _in_view(focus):
    return str(focus[0]).startswith(("Gui::View3DInventor", "QuarterWidget", "SIM::Coin3D::Quarter")) or \
        focus[0] in ("QOpenGLWidget", "QGraphicsView")


def _pass(live, lane, label):
    """One pass: the Rib thickness field has the keyboard, the activation goes away and comes back.
    Returns (before, after, kept, digit), or None when the activation could not be moved."""
    for attempt in range(1, 4):
        live.esc_to_idle()
        live.select("KBox", "KPath")
        live.open_tool("FoamCAD_Rib")
        out, err = live.set_field("thickness", "2", then=None)
        if not lane.check(not err, "%s: the Rib thickness field takes the keyboard (try %d)" % (label, attempt),
                          str(out)[:200]):
            continue
        u0 = live.undo()
        before = live.gui(lambda d: _focus())
        away = live.gui(lambda d: _activate_elsewhere())
        time.sleep(0.8)
        back = live.gui(lambda d: _activate_main())
        time.sleep(0.8)
        after = live.gui(lambda d: _focus(window=True))
        if not (away and back):
            lane.note("%s try %d: the activation did not move between FoamCAD's windows (away=%s back=%s); "
                      "another application holds the foreground, trying again" % (label, attempt, away, back))
            time.sleep(2.0 * attempt)
            continue
        kept = after == before and not _in_view(after)
        lane.note("%s: before=%s after=%s" % (label, before, after))
        digit = None
        if kept:
            live.typ("5", wait_ms=400)
            time.sleep(0.5)
            shown = (live.field("thickness") or {}).get("value")
            digit = ("25" in str(shown) and live.undo() == u0, "field=%r undo %s -> %s" % (shown, u0, live.undo()))
        live.esc_to_idle()
        return before, after, kept, digit
    return None


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="KBox", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.CURVE.CREATE", kind="polyline", name="KPath",
            points=[[mm(0), mm(10), mm(30)], [mm(10), mm(10), mm(25)], [mm(20), mm(10), mm(30)]])
    try:
        lane.check(L.on_gui(lambda: _keeper(False)), "control: FoamCAD's activation keeper is out of the dispatcher")
        lost = []
        for _ in range(4):  # the core path that moves the keyboard does not take it on every re-activation
            control = _pass(live, lane, "control")
            if control is None:
                break
            lost.append(not control[2])
            if lost[-1]:
                break
        lane.check(any(lost), "BUG-3302 control (keeper out): the field loses the keyboard on a re-activation, so this "
                   "check can see the fault", "lost per pass %s" % lost)
        lane.check(L.on_gui(lambda: _keeper(True)), "FoamCAD's activation keeper is back in the dispatcher")
        for n in range(1, 4):
            real = _pass(live, lane, "fixed")
            if not lane.check(real is not None, "fixed %d: the activation could be moved between FoamCAD's windows" % n):
                continue
            before, after, kept, digit = real
            lane.check(kept, "BUG-3137/3115 (fixed %d): after the window loses and regains the activation the field "
                       "keeps the keyboard" % n, "before=%s after=%s" % (before, after))
            lane.check(bool(digit and digit[0]), "BUG-3137/3115 (fixed %d): the next digit goes on in the field, no "
                       "undo step" % n, digit[1] if digit else "the field lost the keyboard")
    finally:
        L.on_gui(lambda: _keeper(True))
        live.esc_to_idle()


L.run(scenario, "bug3137_mdiview_activation_p24_gui_check", timeout=600)
