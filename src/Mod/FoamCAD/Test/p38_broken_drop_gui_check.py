# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-9: a file that is no model, opened together with a file that is imported, is reported as it is alone.

    python Distribution/gui_evidence.py --script Test/p38_broken_drop_gui_check.py

A drop with a file to import goes through ``open_router.open_paths``. The message box is closed with Esc here. Control:
a good model in place of the broken one opens and says nothing.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import FoamApp
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from Gui import open_router  # noqa: E402

failed, boxes = [], []


def check(ok, label):
    print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        failed.append(label)


def look():
    box = QtWidgets.QApplication.activeModalWidget()
    if box is not None:
        boxes.append(box.text() if isinstance(box, QtWidgets.QMessageBox) else box.windowTitle())
        box.reject()


def drop(*paths):
    """(the message boxes, the labels of the open documents) after *paths* were dropped."""
    boxes.clear()
    open_router.open_paths([str(p) for p in paths])
    end = time.monotonic() + 15
    while time.monotonic() < end:
        QtTest.QTest.qWait(50)
    labels = sorted(d.Label for d in FoamApp.listDocuments().values())
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    return list(boxes), labels


watchdog = threading.Timer(200, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
watchdog.daemon = True
watchdog.start()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(200)
root = Path(tempfile.mkdtemp(prefix="broken drop "))
try:
    (root / "bad.foamcad").write_text("no model")
    Part.makeBox(1, 2, 3).exportStep(str(root / "imp.step"))
    good = FoamApp.newDocument("good")
    good.addObject("Part::Box", "Box")
    good.recompute()
    good.saveAs(str(root / "good.foamcad"))
    FoamApp.closeDocument(good.Name)
    said, labels = drop(root / "good.foamcad", root / "imp.step")
    check(not said and "good" in labels, "control: a good model and an import, no message (%s, %s)" % (said, labels))
    said, labels = drop(root / "bad.foamcad", root / "imp.step")
    check(len(said) == 1 and "bad.foamcad" in said[0], "a broken model and an import: one message names the model (%s, %s)"
          % ([text.replace(str(root), "") for text in said], labels))
finally:
    timer.stop()
    watchdog.cancel()
    shutil.rmtree(root, ignore_errors=True)
print("P38 BROKEN DROP: %d fail" % len(failed), flush=True)
