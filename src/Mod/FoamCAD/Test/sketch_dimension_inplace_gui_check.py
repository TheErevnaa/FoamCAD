# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-01 / A3-04: sketch dimension values in place, and Esc stays in the sketch (live GUI).

    python Distribution/gui_evidence.py --script Test/sketch_dimension_inplace_gui_check.py --json <out>

A3-01: placing a distance (with the line selected, Sketcher_ConstrainDistance) shows a value box in the 3D view
named `SketcherInPlaceDatum`, not a modal dialog. Typing + Enter sets the value; Esc keeps the measured value;
a click in the view commits what was typed; each placement is one undo step. The Dimension tool
(Sketcher_Dimension, picked with real mouse events) does the same and stays armed for the next pick.
A3-04: with no tool active, Esc clears the selection and the sketch stays open; a second Esc does too.

A modal dialog, when one opens (the build before A3-01), is closed by a timer and recorded, so the
"fails before" run ends instead of hanging.
"""

import importlib.util
from pathlib import Path

import FoamApp
import FoamGui
import Part
import Sketcher  # noqa: F401 - registers the Sketcher types
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
_failures = []
_modals = []


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if not condition:
        _failures.append(text)
    return condition


def _live():
    spec = importlib.util.spec_from_file_location("a3_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _close_modals():
    """Record and reject a modal dialog (the stock datum dialog) so the check never blocks on it."""
    modal = QtWidgets.QApplication.activeModalWidget()
    if modal is not None:
        _modals.append(modal.windowTitle() or modal.objectName() or type(modal).__name__)
        modal.reject() if hasattr(modal, "reject") else modal.close()


def _watch_modals():
    timer = QtCore.QTimer()
    timer.setInterval(150)
    timer.timeout.connect(_close_modals)
    timer.start()
    return timer


def box():
    mw = FoamGui.getMainWindow()
    for widget in mw.findChildren(QtWidgets.QAbstractSpinBox, "SketcherInPlaceDatum"):
        if widget.isVisible():
            return widget
    return None


def wait(ms=200):
    QtTest.QTest.qWait(ms)


def type_into(widget, text, key):
    edit = widget.findChild(QtWidgets.QLineEdit) or widget
    QtTest.QTest.keyClicks(edit, text)
    wait(80)
    if key is not None:
        QtTest.QTest.keyClick(edit, key)
    wait(250)


def place_distance(doc, sk, edge):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, sk.Name, edge)
    wait(100)
    count = sk.ConstraintCount
    FoamGui.runCommand("Sketcher_ConstrainDistance", 0)
    wait(400)
    return count


def length(sk, index):
    return round(sk.Constraints[index].Value, 6)


def main():
    live = _live()
    mw = FoamGui.getMainWindow()
    mw.resize(1600, 1000)
    wait(400)
    watcher = _watch_modals()
    record = {}
    doc = FoamApp.newDocument("A3InPlaceDatum")
    # Stock auto-scale (AutoScaleMode 0) rescales the whole sketch on its first dimension, in a second undo step
    # (seen live on build 2: 'Scale geometries' + 'Add length constraint', every later number x1.6). This check
    # is about the in-place box, so auto-scale is off here (isolated profile) and restored after.
    dimensioning = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher/dimensioning")
    scale_mode = dimensioning.GetInt("AutoScaleMode", 0)
    dimensioning.SetInt("AutoScaleMode", 1)  # SketcherGui::AutoScaleMode::Never
    try:
        sk = doc.addObject("Sketcher::SketchObject", "Sketch")
        sk.addGeometry(Part.LineSegment(V(0, 0, 0), V(50, 0, 0)))
        sk.addGeometry(Part.LineSegment(V(0, 20, 0), V(40, 20, 0)))
        sk.addGeometry(Part.LineSegment(V(0, 40, 0), V(30, 40, 0)))
        sk.addGeometry(Part.LineSegment(V(0, 60, 0), V(25, 60, 0)))
        sk.addGeometry(Part.LineSegment(V(0, 80, 0), V(20, 80, 0)))
        doc.recompute()
        FoamGui.getDocument(doc.Name).setEdit(sk.Name)
        wait(800)
        view = FoamGui.activeDocument().activeView()
        view.fitAll()
        wait(500)
        _gv, vp = live.viewport()
        check(vp is not None, "3D viewport is available in sketch edit")
        from Gui.input_tools import _activate  # noqa: PLC0415
        _activate(vp)  # BUG-4944: only the active window has a focus widget; a started one may stay behind another
        check(QtWidgets.QApplication.activeWindow() is not None, "the FoamCAD window is the active one")

        # A3-01 (1): placing a distance shows the in-place box, not a modal dialog; Enter applies the typed value.
        undo0 = len(doc.UndoNames)
        modals0 = len(_modals)
        count = place_distance(doc, sk, "Edge1")
        widget = box()
        check(len(_modals) == modals0, "placing a distance opened no modal dialog (closed: %s)" % _modals[modals0:])
        check(widget is not None, "a SketcherInPlaceDatum box is visible in the 3D view")
        check(sk.ConstraintCount == count + 1, "the distance was added (%d -> %d)" % (count, sk.ConstraintCount))
        if widget is not None:
            check(widget.hasFocus() or widget.findChild(QtWidgets.QLineEdit).hasFocus(), "the box has the keyboard focus")
            type_into(widget, "80", QtCore.Qt.Key_Return)
            check(box() is None, "Enter closed the box")
            check(abs(length(sk, count) - 80.0) < 1e-6, "Enter set the value to 80 (%s)" % length(sk, count))
            check(len(doc.UndoNames) - undo0 == 1, "placement and value are one undo step (%s)" % doc.UndoNames[:2])
        record["enter"] = {"value": length(sk, count) if sk.ConstraintCount > count else None, "undo": doc.UndoNames[:3]}

        # A3-01 (2): Esc on a placed dimension keeps it at the measured length.
        undo0 = len(doc.UndoNames)
        count = place_distance(doc, sk, "Edge2")
        widget = box()
        if check(widget is not None, "a second placement shows the box again"):
            type_into(widget, "99", QtCore.Qt.Key_Escape)
            check(box() is None, "Esc closed the box")
            check(sk.ConstraintCount == count + 1, "Esc kept the new dimension")
            check(abs(length(sk, count) - 40.0) < 1e-6, "Esc kept the measured 40 mm (%s)" % length(sk, count))
            check(len(doc.UndoNames) - undo0 == 1, "the kept dimension is one undo step")

        # A3-01 (3): a click in the view commits what was typed.
        count = place_distance(doc, sk, "Edge3")
        widget = box()
        if check(widget is not None and vp is not None, "a third placement shows the box"):
            type_into(widget, "45", None)
            corner = QtCore.QPoint(20, vp.height() - 20)
            live.press(vp, corner)
            live.release(vp, corner)
            wait(300)
            check(box() is None, "a click in the view closed the box")
            check(abs(length(sk, count) - 45.0) < 1e-6, "the click committed the typed 45 (%s)" % length(sk, count))

        # A3-01 (3b): with an Options dock visible, Enter in the box still lands in the dimension
        # (toolmode._commit_open_options must not take it).
        probe = None
        try:
            from Gui.options_host import OptionField, show_options
            # allow_edit: a card without it closes because a sketch is in edit (seen live on build 2)
            probe = show_options("A3InPlaceProbe", "Probe", [OptionField("size", "Size", "length", 7.0)],
                                 lambda _values: None, allow_edit=True)
        except Exception as exc:  # noqa: BLE001 - recorded, the check below then fails
            record["probe_error"] = str(exc)
        wait(300)
        dock = mw.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(dock is not None and dock.isVisible(), "an Options dock is visible for the Enter case")
        count = place_distance(doc, sk, "Edge4")
        widget = box()
        if check(widget is not None, "the box shows with the Options dock open"):
            type_into(widget, "33", QtCore.Qt.Key_Return)
            check(box() is None, "Enter closed the box with the Options dock open")
            check(abs(length(sk, count) - 33.0) < 1e-6,
                  "Enter landed 33 in the dimension with the Options dock open (%s)" % length(sk, count))
        if probe is not None and vp is not None:
            # BUG-4944: the box keeps its digits; those typed in the view itself still go to the form (BUG-3788)
            size = probe._foamcad_values()["size"]
            check(abs(float(size) - 7.0) < 1e-6, "the form's field did not take the box's digits (%s)" % size)
            vp.setFocus()
            QtTest.QTest.keyClicks(vp, "9")
            wait(200)
            size = probe._foamcad_values()["size"]
            check(abs(float(size) - 9.0) < 1e-6, "a digit typed in the view goes to the form's field (%s)" % size)
        close = getattr(probe if probe is not None else dock, "_foamcad_close", None)
        if close is not None:
            close()
            wait(200)

        # A3-01 (4): the Dimension tool, picked with the mouse, stays armed after Enter.
        FoamGui.Selection.clearSelection()
        count = sk.ConstraintCount
        FoamGui.runCommand("Sketcher_Dimension", 0)
        wait(400)
        if vp is not None:
            mid = live.to_qt(view, vp, (10.0, 80.0, 0.0))
            live.press(vp, mid)
            live.release(vp, mid)
            wait(250)
            above = live.to_qt(view, vp, (10.0, 86.0, 0.0))
            live.send(vp, QtCore.QEvent.MouseMove, above, QtCore.Qt.NoButton)
            wait(150)
            live.press(vp, above)
            live.release(vp, above)
            wait(500)
        widget = box()
        check(len(_modals) == modals0, "the Dimension tool opened no modal dialog (closed: %s)" % _modals[modals0:])
        if check(widget is not None, "the Dimension tool shows the in-place box"):
            type_into(widget, "30", QtCore.Qt.Key_Return)
            values = [round(c.Value, 6) for c in sk.Constraints[count:]]
            check(30.0 in values, "the Dimension tool's value is 30 (%s)" % values)
        handler = None
        try:
            handler = FoamGui.ActiveDocument.getInEdit() is not None and FoamGui.Control.activeDialog()
        except Exception:  # noqa: BLE001 - informational
            pass
        record["after_dimension"] = {"constraints": sk.ConstraintCount, "dialog": bool(handler)}
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)  # drop the armed tool
        wait(300)

        # A3-04: with no tool, Esc clears the selection and the sketch stays open (twice).
        prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher")
        record["LeaveSketchWithEscape"] = prefs.GetBool("LeaveSketchWithEscape", True)
        check(not record["LeaveSketchWithEscape"], "the profile has LeaveSketchWithEscape = false (r14 seed)")
        FoamGui.Selection.addSelection(doc.Name, sk.Name, "Edge1")
        wait(150)
        if vp is not None:
            vp.setFocus()
            QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
            wait(400)
        in_edit = FoamGui.getDocument(doc.Name).getInEdit() is not None
        check(in_edit, "Esc with nothing armed left the sketch open")
        check(not FoamGui.Selection.getSelectionEx(), "Esc cleared the selection")
        if in_edit and vp is not None:
            QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
            wait(400)
            check(FoamGui.getDocument(doc.Name).getInEdit() is not None, "a second Esc still left the sketch open")
    finally:
        dimensioning.SetInt("AutoScaleMode", scale_mode)
        watcher.stop()
        record["modals_closed"] = list(_modals)
        try:
            FoamGui.getDocument(doc.Name).resetEdit()
        except Exception:  # noqa: BLE001
            pass
        wait(300)
        FoamApp.closeDocument(doc.Name)
        wait(300)
    print("  record: %s" % record, flush=True)
    print("\n  %d checks failed" % len(_failures), flush=True)
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
