# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AE, live GUI rows (written for the lead; lane AE does not launch the GUI).

1. BUG-3737/3971 (R739): entering and leaving a sketch with no edit adds no undo step (Leave Sketch command,
   and resetEdit as Tasks Close does), after a first leave has made its regions.
2. BUG-3587 (R717): the Line tool's refusal property reaches the Notices history and is cleared. Drive the real
   tool by hand as well: Line, first click, type 0 in Length, Enter -> "Sketch tool: The length of a line can't
   be 0." in the status bar and Notices.
3. BUG-3654 (R718): the ribbon Perspective button is checked in a perspective camera and not in an
   orthographic one.
4. BUG-4089: F5 is FoamCAD's Recompute action (not the stock Std_Refresh); on an up-to-date model it says so,
   on a touched one it recomputes.

Run: python Distribution/gui_evidence.py --script Test/p27ae_rows_gui_check.py
"""
import sys

import FoamApp
import FoamGui
import Part
from PySide import QtCore, QtGui, QtWidgets
from PySide6 import QtTest  # BUG-4121: the PySide shim has no QtTest

failed = []


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)
    if not ok:
        failed.append(label)


def settle(ms=500):
    QtTest.QTest.qWait(ms)
    FoamGui.updateGui()


def window():
    return FoamGui.getMainWindow()


def notices_text():
    from Gui import notices

    return " | ".join(n.text for n in notices.NOTICES.entries())


# every notice recorded from here on, oldest first (NOTICES.entries() is newest first and capped)
heard = []


def _install_recorder():
    from Gui import notices

    record = notices.NOTICES.record

    def hear(text, *args, **kwargs):
        heard.append(" ".join(str(text or "").split()))
        return record(text, *args, **kwargs)

    notices.NOTICES.record = hear


_install_recorder()


def press_key(key):
    """A user's key in the 3D view of the active main window (window-wide shortcuts need the window active)."""
    window().activateWindow()
    window().raise_()
    settle(300)
    if QtWidgets.QApplication.activeWindow() is not window():
        # Windows may refuse the foreground change to a background process; make it active at Qt level
        QtWidgets.QApplication.setActiveWindow(window())
        settle(300)
    mdi = window().findChild(QtWidgets.QMdiArea)
    sub = mdi.activeSubWindow() if mdi is not None else None
    target = sub.widget() if sub is not None else window()
    graphics = target.findChild(QtWidgets.QGraphicsView)
    target = graphics.viewport() if graphics is not None else target
    target.setFocus()
    settle(200)
    QtTest.QTest.keyClick(target, key)


doc = FoamApp.newDocument("P27AE")
settle()

# 1. leaving a sketch with no edit -------------------------------------------------------------------------------
sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
corners = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(40, 0, 0), FoamApp.Vector(40, 20, 0), FoamApp.Vector(0, 20, 0)]
for i in range(4):
    sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]), False)
doc.recompute()
settle()


def enter_leave(how):
    FoamGui.ActiveDocument.setEdit(sketch.Name)
    settle(800)
    if how == "command":
        FoamGui.runCommand("Sketcher_LeaveSketch", 0)
    else:
        FoamGui.ActiveDocument.resetEdit()
    settle(1500)


enter_leave("command")   # the first leave may build the sketch's regions: that is an edit of the model
for how in ("command", "resetEdit", "command"):
    before = (doc.UndoCount, list(doc.UndoNames))
    enter_leave(how)
    after = (doc.UndoCount, list(doc.UndoNames))
    check("BUG-3737/3971: enter + leave (%s) with no edit adds no undo step" % how, after[0] == before[0],
          "undo %d -> %d, top %s" % (before[0], after[0], after[1][:3]))

FoamGui.ActiveDocument.setEdit(sketch.Name)
settle(800)
sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 30, 0), FoamApp.Vector(40, 30, 0)), False)
before = doc.UndoCount
FoamGui.runCommand("Sketcher_LeaveSketch", 0)
settle(1500)
check("BUG-3737: leaving after an edit still recomputes the sketch", "Touched" not in (sketch.State or []),
      "state %s, undo %d -> %d" % (sketch.State, before, doc.UndoCount))

# 2. Line tool refusal --------------------------------------------------------------------------------------------
text = "The length of a line can't be 0."
window().setProperty("foamcadRefusal", text)
settle(600)
check("BUG-3587: the refusal is in Notices", text in notices_text(), notices_text()[-300:])
check("BUG-3587: the property is cleared after it is shown", not window().property("foamcadRefusal"),
      repr(window().property("foamcadRefusal")))

# 3. Perspective button ------------------------------------------------------------------------------------------
button = window().findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_PerspectiveCamera")
check("BUG-3654: the ribbon has the Perspective button", button is not None)
menu = button.menu() if button is not None else None
ortho = next((a for a in (menu.actions() if menu is not None else ())
              if a.text().replace("&", "") == "Orthographic"), None)
check("BUG-3654: the Perspective button's menu has Orthographic", ortho is not None)
if button is not None and ortho is not None:
    # the user's routes: the button turns perspective on, its menu's Orthographic turns it off
    for camera, want, run in (("Perspective", True, button.click), ("Orthographic", False, ortho.trigger),
                              ("Perspective", True, button.click)):
        run()
        settle(2500)
        check("fixture: the camera is %s" % camera, FoamGui.activeView().getCameraType() == camera,
              FoamGui.activeView().getCameraType())
        check("BUG-3654: Perspective button checked=%s in a %s camera" % (want, camera),
              button.isCheckable() and button.isChecked() is want,
              "checkable %s checked %s" % (button.isCheckable(), button.isChecked()))

# 4. F5 -----------------------------------------------------------------------------------------------------------
action = window().findChild(QtGui.QAction, "FoamCADRecomputeShortcut")
check("BUG-4089: F5 is FoamCAD's Recompute action",
      action is not None and action.shortcut().toString() == "F5",
      "" if action is None else action.shortcut().toString())
stock = [a.shortcut().toString() for a in FoamGui.Command.get("Std_Refresh").getAction()]
check("BUG-4089: the stock Refresh gave F5 up", "F5" not in stock, str(stock))
if action is not None:
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    settle()
    count = len(heard)
    fired = []
    action.triggered.connect(lambda *_: fired.append(1))
    print("F5 fixture: mustExecute %s, touched %s, focus %s, active %s" % (
        doc.mustExecute(), [o.Name for o in doc.Objects if "Touched" in (o.State or [])],
        type(QtWidgets.QApplication.focusWidget()).__name__, QtWidgets.QApplication.activeWindow() is window()),
        flush=True)
    press_key(QtCore.Qt.Key_F5)
    settle(800)
    said = " | ".join(heard[count:])
    print("F5 fired %d, said %r" % (len(fired), said), flush=True)
    check("BUG-4089: F5 on an up-to-date model says nothing needs a recompute", "nothing to recompute" in said, said)
    box.Length = 25
    check("fixture: the box is touched", doc.mustExecute() or "Touched" in (box.State or []), str(box.State))
    press_key(QtCore.Qt.Key_F5)
    settle(2500)
    check("BUG-4089: F5 on a touched model recomputes it", abs(box.Shape.BoundBox.XLength - 25.0) < 1e-6
          and "Touched" not in (box.State or []), "%s %s" % (box.Shape.BoundBox.XLength, box.State))

print("RESULT: %d failed" % len(failed), flush=True)
sys.exit(1 if failed else 0)
