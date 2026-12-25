# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4955, 5001: a field for a file asks the drives for their content only once the user types in it.

Each such field had its own model of all drives from the start, and closing a dialog waited for the answers: Options
closed 7 s after OK on a computer with an unreachable network drive, and the paths of the other drives were not offered
before that one had answered (BUG-5001). Only the folder that is typed is read now, and the window goes on meanwhile.
A computer without a network drive that is not there runs all but the last lines.
Run: Distribution/gui_evidence.py --script Test/file_field_drives_gui_check.py
"""
import ctypes
import re
import subprocess
import tempfile
import time
from pathlib import Path

import _qt_live
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

TIMEOUT_S = 420
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def pump(seconds, until=lambda: False):
    """The longest time the window did not answer."""
    end, longest = time.monotonic() + seconds, 0.0
    while time.monotonic() < end and not until():
        start = time.monotonic()
        QtWidgets.QApplication.processEvents()
        longest = max(longest, time.monotonic() - start)
        time.sleep(0.01)
    return longest


def dead_drives():
    """Letters of the network drives Windows has as not connected; none of them is asked."""
    out = subprocess.run(["net", "use"], capture_output=True, text=True, check=False).stdout
    letters = [chr(65 + n) for n in range(26) if ctypes.windll.kernel32.GetDriveTypeW(chr(65 + n) + ":\\") in (1, 4)
               and ctypes.windll.kernel32.GetLogicalDrives() >> n & 1]
    print("net use: " + " | ".join(line.strip() for line in out.splitlines() if ":" in line), flush=True)
    return letters


def models(widget):
    return widget.findChildren(QtWidgets.QFileSystemModel)


def field(drive=""):
    folder = Path(tempfile.mkdtemp(prefix="filefield"))
    for name in ("duct_one.txt", "duct_two.txt", "other.txt"):
        (folder / name).write_text("", encoding="utf-8")
    window = QtWidgets.QDialog(FoamGui.getMainWindow())
    chooser = FoamGui.UiLoader().createWidget("Gui::FileChooser")
    QtWidgets.QVBoxLayout(window).addWidget(chooser)
    other = QtWidgets.QLineEdit()
    window.layout().addWidget(other)
    window.show()
    window.activateWindow()
    line = chooser.findChild(QtWidgets.QLineEdit)
    line.setText(folder.as_posix())
    line.setFocus()
    pump(0.5)
    check(not models(chooser), "4955: a field that nobody typed in has no model of the drives (%d)" % len(models(chooser)))
    line.clear()
    if drive:
        start = time.monotonic()
        QtTest.QTest.keyClicks(line, drive + ":\\ab\\c")
        still = max(time.monotonic() - start, pump(3))
        check(still < 0.5, "5001: the window goes on while drive %s: is asked (longest stop %.2f s)" % (drive, still))
        line.selectAll()
        QtTest.QTest.keyClick(line, QtCore.Qt.Key_Delete)
    typed = str(folder) + "\\du"
    for part in re.split(r"(?<=\\)", typed):  # at a person's pace: each folder is read when its name is complete
        QtTest.QTest.keyClicks(line, part)
        pump(1.5)
    check(line.text().replace("/", "\\") == typed, "4955: the letters are in the field (%s)" % line.text())
    names = lambda: [line.completer().completionModel().index(i, 0).data()  # noqa: E731
                     for i in range(line.completer().completionModel().rowCount())] if line.completer() else []
    start, shown = time.monotonic(), False
    while not (shown and len(names()) == 2) and time.monotonic() - start < 10:
        for key in (QtCore.Qt.Key_Backspace, QtCore.Qt.Key_U):
            QtTest.QTest.keyClick(line, key)
            shown = line.completer() is not None and line.completer().popup().isVisible()  # it goes when the window is not in front
            pump(1)
    check(sorted(names()) == ["duct_one.txt", "duct_two.txt"],
          "4955: typing a path offers the files that fit: %s after %.1f s" % (names(), time.monotonic() - start))
    check(shown, "4955: and shows them under the field")
    check(not models(chooser), "4955: still without a model of the drives (%d)" % len(models(chooser)))
    if drive:
        line.setText(drive + ":/ab/c.txt")
        start = time.monotonic()
        other.setFocus()  # not Return: in a dialog that presses the button of the field too, which opens the file dialog
        still = time.monotonic() - start
        check(still < 0.5, "5001: a path on drive %s: is taken without a stop (%.2f s)" % (drive, still))
    if line.completer():
        line.completer().popup().hide()
    start = time.monotonic()
    window.close()
    window.deleteLater()
    still = max(pump(1), time.monotonic() - start - 1)
    check(still < 0.5, "4955: the window with the field closes at once (%.2f s)" % still)


def options():
    marks = {}

    def drive():
        dialog = next((w for w in _qt_live.top_level_widgets()
                       if w.isVisible() and w.metaObject().className().endswith("DlgPreferencesImp")), None)
        if dialog is None:
            QtCore.QTimer.singleShot(200, drive)
            return
        marks["models"] = len(models(dialog))
        marks["ok"] = time.monotonic()
        dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()

    QtCore.QTimer.singleShot(500, drive)
    FoamGui.runCommand("Std_DlgPreferences")
    seconds = time.monotonic() - marks["ok"]
    check(marks["models"] == 0, "4955: the Options dialog holds no model of the drives (%d)" % marks["models"])
    check(seconds < 2.0, "4955: it is closed %.1f s after OK" % seconds)


pump(5)
network = dead_drives()
if not network:
    print("no network drive on this computer: BUG-5001 is not checked", flush=True)
for case in (options, field, *(lambda letter=letter: field(letter) for letter in network)):
    try:
        case()
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
        check(False, "%s raised %r" % (case.__name__, exc))
print("FILE FIELD: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
