# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4968: Save a Copy onto the file of another open model asks before it replaces it, as Save As does.

The real command and the stock dialogs, answered by mouse. No keeps the file, Yes replaces it; a free name asks nothing.
Run: Distribution/gui_evidence.py --script Test/save_copy_over_open_gui_check.py
"""
import hashlib
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
from Gui.native_tasks import run_command
from PySide6 import QtCore, QtTest, QtWidgets

TIMEOUT_S = 180
WORK = Path(tempfile.mkdtemp(prefix="copyover"))
FoamApp.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
failed = []
Box = QtWidgets.QMessageBox


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def model(name, length):
    doc = FoamApp.newDocument(name)
    doc.addObject("Part::Box", "Box").Length = length
    doc.recompute()
    doc.saveAs(str(WORK / (name + ".foamcad")))
    return doc


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def copy_to(path, answer):
    """Save a Copy of the active model; the question about the open file gets ``answer``. The words of the boxes."""
    said, names = [], [str(path)]

    def look():
        dialog = QtWidgets.QApplication.activeModalWidget()
        if isinstance(dialog, QtWidgets.QFileDialog):
            if names:
                dialog.findChild(QtWidgets.QLineEdit, "fileNameEdit").setText(names.pop())
                QtCore.QTimer.singleShot(0, dialog.accept)
        elif isinstance(dialog, Box):
            said.append(dialog.text())
            button = dialog.button(answer if "is open in the tab" in dialog.text() else Box.Yes)
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)

    timer = QtCore.QTimer(interval=300)
    timer.timeout.connect(look)
    timer.start()
    run_command("Std_SaveCopy")
    QtTest.QTest.qWait(1000)
    timer.stop()
    return said


def asked(said):
    return [s for s in said if "'Fan One'" in s and "is open in the tab" in s]


one, two = model("Fan One", 11), model("Duct Two", 22)
one.Label = "Fan One"
target = one.FileName
FoamApp.setActiveDocument(two.Name)
FoamGui.setActiveDocument(two.Name)
QtTest.QTest.qWait(3000)
before = digest(target)
said = copy_to(target, Box.No)
check(len(asked(said)) == 1, "4968: onto the open file it asks, with the tab's name (%s)" % said)
check(digest(target) == before, "4968: after No the file is as it was")
said = copy_to(target, Box.Yes)
check(len(asked(said)) == 1 and digest(target) != before, "4968: after Yes the copy is there (%s)" % said)
free = WORK / "Free.foamcad"
said = copy_to(free, Box.No)
check(free.is_file() and not said, "4968: a free name is written without a question (%s)" % said)
again = digest(free)
two.Box.Length = 33
two.recompute()
said = copy_to(free, Box.No)
check(digest(free) != again and not asked(said), "4968: a file nobody has open asks only whether to replace it (%s)" % said)
check(Path(two.FileName).name == "Duct Two.foamcad" and Path(one.FileName).name == "Fan One.foamcad",
      "4968: both models keep their files")
for name in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(name)
print("SAVE COPY OVER OPEN: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
