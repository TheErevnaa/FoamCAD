# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-5011: Save onto a file that another program holds shows one box with the file's name and the reason,
the file stays as it was, and Save works once the file is let go.

The other reasons are in save_failure_reason_native_check.py.
Run: Distribution/gui_evidence.py --script Test/save_failure_reason_gui_check.py
"""
import ctypes
import ctypes.wintypes as wt
import sys
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402 - BUG-4533

TIMEOUT_S = 300
failed = []
boxes = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + "5011: " + label, flush=True)
    if not ok:
        failed.append(label)


def pump(seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    return until()


def read_boxes():
    for box in _qt_live.top_level_widgets():
        if isinstance(box, QtWidgets.QMessageBox) and box.isVisible():
            boxes.append(box.text())
            (box.button(QtWidgets.QMessageBox.No) or box.button(QtWidgets.QMessageBox.Ok)).click()


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    target = Path(tempfile.mkdtemp(prefix="held-ß-")) / "Model.foamcad"
    doc = FoamApp.newDocument("Held")
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    doc.saveAs(str(target))
    before, window = target.read_bytes(), FoamGui.getDocument(doc.Name)
    box.Length = 17
    doc.recompute()
    timer = QtCore.QTimer(interval=200)
    timer.timeout.connect(read_boxes)
    timer.start()
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel.CreateFileW(str(target), 0x80000000, 1, None, 3, 0, None)  # reading, others may read
    try:
        FoamGui.runCommand("Std_Save")
        pump(60, lambda: boxes)
        pump(3)
    finally:
        kernel.CloseHandle(handle)
    check(len(boxes) == 1, "one box: %r" % boxes)
    check(boxes and "Another program holds it: close the file there, then save again" in boxes[0], "it says why")
    check(boxes and "ß" in boxes[0] and 'Model.foamcad"' in boxes[0], "and names the file")
    check(target.read_bytes() == before, "the file is as it was")
    check(window.Modified, "the document still counts as changed")
    FoamGui.runCommand("Std_Save")
    check(pump(60, lambda: not window.Modified and target.read_bytes() != before), "saved once the file is let go")
    check(len(boxes) == 1, "without another box")
    from Gui.save_driver import driver  # noqa: PLC0415
    pump(60, lambda: driver().history and driver().history[-1].get("state") != "fallback")
    last = {k: driver().history[-1].get(k) for k in ("state", "reason")} if driver().history else {}
    check(last.get("state") == "finished", "a worker wrote it, in a folder with a letter outside ASCII too %s" % last)
    check(sorted(p.name for p in target.parent.iterdir() if p.name.startswith("Model.foamcad.")) == [],
          "no temporary is left")
    timer.stop()
    FoamApp.closeDocument(doc.Name)


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    check(False, "the check ran to the end")
print("SAVE FAILURE REASON: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
