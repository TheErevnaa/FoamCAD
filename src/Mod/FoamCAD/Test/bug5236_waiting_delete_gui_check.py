# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5236 / BUG-5237: a Delete that waits behind a running command says so and is done after it; a button's menu
arrow does not cover the end of its text.

Run with FOAMCAD_TASK_DELAY_S=8 (each command of the worker then takes that long):
python Distribution/gui_evidence.py --script Test/bug5236_waiting_delete_gui_check.py
"""
import os
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
from foamcad.facade.envelope import Quantity  # noqa: E402

failed = []


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failed.append(label)


def wait_for(condition, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        QtTest.QTest.qWait(100)
    return False


def shown(text):
    return [label.text() for label in main.findChildren(QtWidgets.QLabel) if label.isVisible() and text in label.text()]


def mm(value):
    return Quantity(float(value), "mm")


main = Gui.getMainWindow()
from Gui.commands import invoke  # noqa: E402

check(float(os.environ.get("FOAMCAD_TASK_DELAY_S", 0)) >= 6, "each worker command is slowed down")
doc = App.newDocument("Waiting")
QtTest.QTest.qWait(1500)

# the buttons: room for icon, text and arrow
QtWidgets.QApplication.processEvents()
buttons = [b for b in main.findChildren(QtWidgets.QToolButton)
           if b.isVisible() and b.menu() is not None and b.text()
           and not (b.toolButtonStyle() == QtCore.Qt.ToolButtonTextUnderIcon)
           and not (b.toolButtonStyle() == QtCore.Qt.ToolButtonIconOnly and not b.icon().isNull())
           and (b.property("foamcadMenuRoom") or "padding-right" in b.styleSheet())]
check(len(buttons) >= 4, "text buttons with a menu are on screen", [b.text() for b in buttons])
for button in buttons:
    icon = 0 if button.icon().isNull() else button.iconSize().width() + 4
    text = button.fontMetrics().horizontalAdvance(button.text())
    need = icon + text + 3 + 14
    check(button.width() >= need, "room for the arrow: %s" % button.text(), "%d of %d px" % (button.width(), need))
out = os.environ.get("BUG5236_OUT")
if out:
    os.makedirs(out, exist_ok=True)
    main.grab().save(os.path.join(out, "window.png"))

made = []
invoke("CAD.PRIMITIVE.CREATE", then=made.append, kind="box", name="Slab", length=mm(40), width=mm(30), height=mm(10))
check(wait_for(lambda: made, 60) and doc.getObject("Slab") is not None, "a box is made")
undo = doc.UndoCount
pulled = []
invoke("DIRECT.PULL.PLANAR", then=pulled.append, base="Slab", face=6, distance=mm(5))
QtTest.QTest.qWait(300)
check(not pulled, "the pull is still running")
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.getObject("Slab"))
Gui.runCommand("FoamCAD_Delete")
check(wait_for(lambda: shown("waits:"), 6), "the window says what the Delete waits for", shown("waits:"))
if out:
    main.grab().save(os.path.join(out, "waiting.png"))
check(wait_for(lambda: pulled, 60), "the pull ends")
check(wait_for(lambda: doc.getObject("Slab") is None or doc.UndoCount >= undo + 2, 60), "the Delete is then done",
      [o.Name for o in doc.Objects])
print("RESULT %s" % ("FAIL" if failed else "PASS"), flush=True)
App.closeDocument(doc.Name)
