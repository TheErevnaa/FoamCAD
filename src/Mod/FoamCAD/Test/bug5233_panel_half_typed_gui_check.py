# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5233: a number half typed into a field of the options panel waits while another program is in front.

BUG-5064 did this for the boxes in the view. The panel's own field rewrote "1" as 1.000000 when a message box came in
front, and the next digits were refused, replaced the value or landed behind the decimals: 125 became 1, 5 or 25.
For Create Sphere (6 decimals) and Pull (4): the text and the caret are as they were, typing goes on in it, Enter
commits 125 in one undo step; a value the program sets meanwhile is kept.

Run: python Distribution/gui_evidence.py --script Test/bug5233_panel_half_typed_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from another_program import another_program  # noqa: E402
from Gui import options_host  # noqa: E402

settle, failed, passed = QtTest.QTest.qWait, [], [0]


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)
    return bool(ok)


def wait_for(condition, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        settle(100)
    return False


def front():
    window = Gui.getMainWindow()

    def active():
        if QtWidgets.QApplication.activeWindow() is window:
            return True
        window.raise_()
        window.activateWindow()
        settle(900)
        return False
    return wait_for(active, 30.0)


def case(title, command, field, first, rest, wanted, pick=None, program_sets=None):
    doc = App.newDocument("HalfTyped")
    try:
        body = doc.addObject("Part::Feature", "Body")
        body.Shape = Part.makeBox(30, 20, 10)
        doc.recompute()
        Gui.getDocument(doc.Name).ActiveView.fitAll()
        check(front(), "%s: set-up: FoamCAD is in front" % title)
        if pick:
            Gui.Selection.addSelection(doc.Name, *pick)
        Gui.runCommand(command)
        settle(900)
        dock = options_host._find()
        box = dock._foamcad_fields[field][0]
        line = box.lineEdit()
        box.setFocus(QtCore.Qt.ShortcutFocusReason)
        settle(300)
        QtTest.QTest.keyClicks(box, first)
        settle(200)
        check(line.text() == first, "%s: set-up: '%s' is typed" % (title, first), line.text())
        with another_program(check, settle):
            if program_sets is not None:
                box.setValue(program_sets)
            settle(300)
        front()
        settle(400)
        if program_sets is not None:
            check(abs(box.value() - program_sets) < 1e-6, "%s: a value the program set meanwhile stays" % title, line.text())
            return
        check(options_host._has_keyboard(box) and line.text() == first and line.cursorPosition() == len(first),
              "%s: back in FoamCAD the field has the keyboard and '%s'" % (title, first),
              "%r, caret %d" % (line.text(), line.cursorPosition()))
        QtTest.QTest.keyClicks(box, rest)
        settle(300)
        check(abs(box.value() - wanted) < 1e-6, "%s: typing goes on in it: %g" % (title, wanted), line.text())
        undo0 = doc.UndoCount
        QtTest.QTest.keyClick(box, QtCore.Qt.Key_Return)
        check(wait_for(lambda: doc.UndoCount == undo0 + 1), "%s: Enter commits one step" % title,
              "undo %d -> %d" % (undo0, doc.UndoCount))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "%s: runs to its end" % title, traceback.format_exc()[-300:])
    finally:
        dock = options_host._find()
        if dock is not None and dock.isVisible():
            dock._foamcad_close()
        from Gui import toolmode
        toolmode.disarm("check")
        settle(400)
        App.closeDocument(doc.Name)
        settle(300)


def early(delay_ms):
    """The first digit right after the command, a window in front *delay_ms* later while the tool is still settling."""
    title = "Sphere, a window %d ms after the first digit" % delay_ms
    doc = App.newDocument("HalfTypedEarly")
    other = QtWidgets.QWidget()
    try:
        settle(500)
        front()
        Gui.runCommand("FoamCAD_CreateSphere")
        box = options_host._find()._foamcad_fields["radius"][0]
        QtTest.QTest.keyClicks(box, "1")
        settle(delay_ms)
        other.show()
        other.activateWindow()
        settle(500)
        check(not Gui.getMainWindow().isActiveWindow(), "%s: set-up: it is in front" % title)
        other.close()
        check(front(), "%s: set-up: FoamCAD is back in front" % title)
        QtTest.QTest.keyClicks(box, "25")
        settle(300)
        check(abs(box.value() - 125) < 1e-6, "%s: 125" % title, box.lineEdit().text())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "%s: runs to its end" % title, traceback.format_exc()[-300:])
    finally:
        other.deleteLater()
        dock = options_host._find()
        if dock is not None and dock.isVisible():
            dock._foamcad_close()
        from Gui import toolmode
        toolmode.disarm("check")
        settle(400)
        App.closeDocument(doc.Name)
        settle(300)


for wait_ms in (0, 30, 60, 200):
    early(wait_ms)
case("Sphere", "FoamCAD_CreateSphere", "radius", "1", "25", 125)
case("Sphere, a decimal point", "FoamCAD_CreateSphere", "radius", "3.", "6", 3.6)
case("Sphere, set by the program", "FoamCAD_CreateSphere", "radius", "1", "", 0, program_sets=7.0)
case("Pull", "FoamCAD_Pull", "distance", "12", "5", 125, pick=("Body", "Face6"))
print("BUG-5233: %d passed, %d failed" % (passed[0], len(failed)), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
