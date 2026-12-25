# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3630 (PLAN-026 R831): Pull's Round radius resizes Schenkel's drafted corner round, driven live.

    python Distribution/gui_evidence.py --script Test/bug3630_drafted_round_pull_gui_check.py --json <out>

A copy of Schenkel.stp (data/examples, 409 faces) imported in the GUI; Face318 is an r8 drafted round between two
drafted walls with an r1.5 rim blend to the top.

* Pull opens its card on Face318 with Action "Round radius" (Offset face offered too), Radius 8 mm and an in-canvas
  handle;
* dragging the handle changes the radius and shows the live preview, committing nothing;
* Esc cancels cleanly: the card closes, the preview is gone, nothing is committed;
* a drag then Enter commits one undo step whose round has the dragged radius; one Ctrl+Z removes it;
* typing 9 and Enter commits one undo step: one valid solid whose round reads r9, still a drafted round with an r1.5
  toroidal rim blend running on into both walls' rim blends.

Heavy fixture: run alone. The record line ends the run.
"""

import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
sys.path.insert(0, str(_THIS))
sys.path.insert(0, str(_THIS.parent))
from job_wait import resolve, wait_idle  # noqa: E402

_failures = []
_passes = [0]


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if condition:
        _passes[0] += 1
    else:
        _failures.append(text)
    return condition


def wait(ms=200):
    QtTest.QTest.qWait(ms)


def until(condition, timeout_s):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if condition():
            return True
        wait(50)
    return bool(condition())


def panel(timeout_s=4.0):
    window = FoamGui.getMainWindow()
    found = []

    def look():
        found[:] = [d for d in window.findChildren(QtWidgets.QDockWidget)
                    if getattr(d, "_foamcad_tool_id", "") == "Pull" and d.isVisible()]
        return bool(found)

    until(look, timeout_s)
    return found[0] if found else None


def overlay():
    from Gui import preview  # noqa: PLC0415

    return preview._OVERLAY[0]


def open_pull(doc, name, face):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, name, "Face%d" % face)
    wait(200)
    started = time.monotonic()
    FoamGui.runCommand("FoamCAD_Pull")
    dock = panel(10.0)
    return dock, time.monotonic() - started


def type_distance(dock, text):
    field = dock._foamcad_fields["distance"][0]
    field.setFocus()
    wait(100)
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
    QtTest.QTest.keyClicks(field, text)
    wait(100)
    return field


def drag(dock, amount_mm):
    """Pull the Radius handle by ``amount_mm``; (value before, value after), or None without a handle."""
    handle = getattr(dock, "_foamcad_handle", None)
    if handle is None or handle.chooser.findData("distance") < 0:
        return None
    handle.chooser.setCurrentIndex(handle.chooser.findData("distance"))
    wait(200)
    if handle.dragger is None:
        return None
    widget = dock._foamcad_fields["distance"][0]
    before = widget.value()
    handle.on_start(handle.dragger)
    handle.dragger.translation.setValue(amount_mm / max(handle.scale, 1e-9), 0, 0)
    handle.on_motion(handle.dragger)
    handle.on_finish(handle.dragger)
    wait(200)
    return before, widget.value()


def esc(dock):
    QtTest.QTest.keyClick(dock._foamcad_fields["distance"][0], QtCore.Qt.Key_Escape)
    wait(300)
    still = panel(0.3)
    if still is not None:  # the first Esc may only revert the typed value
        QtTest.QTest.keyClick(still._foamcad_fields["distance"][0], QtCore.Qt.Key_Escape)
        wait(300)


def front_process():
    """The process id of the window in front (Windows), or 0."""
    try:
        import ctypes
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(pid))
        return pid.value
    except (AttributeError, OSError):
        return 0


def undo_once(doc, objects):
    window = FoamGui.getMainWindow()
    wait_idle(60.0)  # the commit's follow-up (the card re-armed on the result) settles first
    ready = until(lambda: any(a.isEnabled() for a in window.findChildren(QtGui.QAction)
                              if a.objectName() == "Std_Undo"), 10.0)
    for _attempt in range(10):
        window.activateWindow()
        window.setFocus()
        # isActiveWindow() stays True while the application is inactive: ask for the application's active window
        until(lambda: QtWidgets.QApplication.activeWindow() is window, 5.0)
        focus, active = QtWidgets.QApplication.focusWidget(), QtWidgets.QApplication.activeWindow() is window
        other = front_process() not in (0, os.getpid())
        print("    Ctrl+Z goes to %s %r (active %s, another program in front %s)" % (
            type(focus).__name__ if focus else None, focus.objectName() if focus else "", active, other), flush=True)
        if active or not other:  # with FoamCAD in front the key must work, active window or not
            QtTest.QTest.keyClick(window, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
            break
        wait(1000)  # another session's window is in front: no key of the user's would come here
    until(lambda: len(doc.Objects) == objects, 10.0)
    return ready


def resized(doc, body, radius, label, record):
    """Checks on the committed edit: one valid solid whose drafted round reads ``radius``, its rim blend rebuilt."""
    from foamcad.direct import drafted_round as dr  # noqa: PLC0415

    edits = [o for o in doc.Objects if o.Name != body.Name and hasattr(o, "Shape") and o.Shape.Solids]
    if not check(len(edits) == 1, "%s: one edit node (%s)" % (label, [o.Name for o in edits])):
        return
    shape = edits[0].Shape
    check(shape.isValid() and len(shape.Solids) == 1, "%s: one valid solid" % label)
    rounds = [f for f in shape.Faces if type(f.Surface).__name__ == "Cone" and abs(f.Surface.Radius - radius) < 1e-6]
    found = [g for g in (dr.recognise(shape.Solids[0], f) for f in rounds) if g is not None]
    record[label] = {"faces": len(shape.Faces), "rounds": len(found), "dV": round(shape.Volume - body.Shape.Volume, 3)}
    if check(len(found) == 1, "%s: a drafted round of r%.4g between the two walls" % (label, radius)):
        rims = [e for e in found[0].ends if e.blend is not None]
        check(len(rims) == 1 and type(rims[0].blend.Surface).__name__ == "Toroid" and abs(rims[0].radius - 1.5) < 1e-9
              and len(rims[0].rim) == 2, "%s: its r1.5 rim blend is rebuilt and runs on into both wall rim blends"
              % label)
    check(390 <= len(shape.Faces) <= 410, "%s: face count %d is sane" % (label, len(shape.Faces)))
    check(not body.ViewObject.Visibility and edits[0].ViewObject.Visibility, "%s: the body is hidden behind the edit"
          % label)


def schenkel(record):
    from Gui.commands import invoke  # noqa: PLC0415

    src = _THIS.parent
    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug3630-pull-"))
    path = folder / "Schenkel.stp"
    shutil.copy(str(src.parents[2] / "data" / "examples" / "Schenkel.stp"), str(path))
    doc = FoamApp.newDocument("Bug3630Pull")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    wait(500)
    try:
        result = resolve(invoke("DOC.IMPORT.STEP", path=str(path)))
        wait_idle(120.0)
        wait(1000)
        check(result is not None and result.succeeded, "Schenkel imports (%s)" % getattr(result, "status", None))
        body = next(o for o in doc.Objects if len(getattr(getattr(o, "Shape", None), "Faces", ())) == 409)
        check(type(body.Shape.Faces[317].Surface).__name__ == "Cone", "Face318 is the drafted round")
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        wait(300)
        undo, objects = doc.UndoCount, len(doc.Objects)

        print("\nopen and drag, then Esc", flush=True)
        dock, took = open_pull(doc, body.Name, 318)
        if not check(dock is not None, "Pull opens its card on Face318 (%.2f s)" % took):
            return
        fields = dock._foamcad_fields
        mode = fields["mode"][0]
        check(mode.currentText() == "Round radius", "Action reads Round radius (%s)" % mode.currentText())
        check([mode.itemText(i) for i in range(mode.count())] == ["Round radius", "Offset face"],
              "Offset face stays offered (%s)" % [mode.itemText(i) for i in range(mode.count())])
        check(abs(fields["distance"][0].value() - 8.0) < 1e-9, "Radius opens at 8 mm (%s)"
              % fields["distance"][0].value())
        moved = drag(dock, 1.0)
        record["drag1"] = moved
        if check(moved is not None and abs(moved[1] - moved[0]) > 1e-6, "dragging the handle changes the radius (%s)"
                 % (moved,)):
            check(until(lambda: overlay() is not None, 60.0), "the drag shows the live preview (60 s limit)")
        check(doc.UndoCount == undo and len(doc.Objects) == objects, "the preview commits nothing")
        esc(dock)
        check(panel(0.3) is None, "Esc closes the card")
        check(until(lambda: overlay() is None, 5.0), "Esc removes the preview")
        check(doc.UndoCount == undo and len(doc.Objects) == objects and body.ViewObject.Visibility,
              "Esc commits nothing (undo %d, objects %d)" % (doc.UndoCount, len(doc.Objects)))

        print("\ndrag and Enter, then Ctrl+Z", flush=True)
        dock, took = open_pull(doc, body.Name, 318)
        if not check(dock is not None, "Pull opens again (%.2f s)" % took):
            return
        moved = drag(dock, 1.5)
        record["drag2"] = moved
        if check(moved is not None and moved[1] > 0 and abs(moved[1] - 8.0) > 1e-6,
                 "the drag sets a new radius (%s)" % (moved,)):
            QtTest.QTest.keyClick(dock._foamcad_fields["distance"][0], QtCore.Qt.Key_Return)
            check(wait_idle(180.0), "the commit ends within 180 s")
            wait(500)
            check(doc.UndoCount == undo + 1, "Enter commits one undo step (%d -> %d)" % (undo, doc.UndoCount))
            resized(doc, body, moved[1], "dragged r%.4g" % moved[1], record)
        ready = undo_once(doc, objects)  # as the user does it: the card kept armed on the result stays open
        check(len(doc.Objects) == objects and body.ViewObject.Visibility,
              "one Ctrl+Z removes the edit and shows the body (objects %d, undo %d, Std_Undo ready %s)"
              % (len(doc.Objects), doc.UndoCount, ready))
        dock = panel(0.3)
        if dock is not None:  # the card re-armed on the result: close it before the next pick
            dock._foamcad_close()
            until(lambda: panel(0.1) is None, 5.0)

        print("\ntype 9 and Enter", flush=True)
        undo = doc.UndoCount
        dock, took = open_pull(doc, body.Name, 318)
        if not check(dock is not None, "Pull opens a third time (%.2f s)" % took):
            return
        field = type_distance(dock, "9")
        check(until(lambda: overlay() is not None, 60.0), "typing 9 mm shows the live preview (60 s limit)")
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        check(wait_idle(180.0), "the commit ends within 180 s")
        wait(500)
        check(doc.UndoCount == undo + 1, "Enter commits one undo step (%d -> %d)" % (undo, doc.UndoCount))
        resized(doc, body, 9.0, "typed r9", record)
    finally:
        dock = panel(0.2)
        if dock is not None:
            dock._foamcad_close()
            wait(200)
        FoamApp.closeDocument(doc.Name)
        wait(200)
        shutil.rmtree(str(folder), ignore_errors=True)


def main():
    window = FoamGui.getMainWindow()
    window.resize(1600, 1000)
    wait(400)
    record = {}
    try:
        schenkel(record)
    except Exception:  # noqa: BLE001 - reported as a failure, not a crash
        traceback.print_exc()
        check(False, "the check ran without an exception")
    print("\n  record: %s" % record, flush=True)
    print("BUG3630 DRAFTED ROUND PULL GUI: %d pass, %d fail" % (_passes[0], len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "bug3630_drafted_round_pull_gui_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
