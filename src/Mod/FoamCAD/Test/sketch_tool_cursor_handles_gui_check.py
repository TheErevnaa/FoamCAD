# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4946: starting a sketch tool again uses the Windows cursors it has, it makes no new ones.

Every start drew its cursor anew, and Qt kept a Windows cursor (3 GDI objects) of each until it held about 50. Median
growth per start, so that Qt's own clearing of that store does not count as good.
Run: Distribution/gui_evidence.py --script Test/sketch_tool_cursor_handles_gui_check.py
"""
import ctypes
import statistics
from ctypes import wintypes

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

TIMEOUT_S = 240
STARTS = 8
V = FoamApp.Vector
kernel, user = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
kernel.GetCurrentProcess.restype = wintypes.HANDLE
user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
wait = QtTest.QTest.qWait
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def gdi():
    wait(200)
    return user.GetGuiResources(kernel.GetCurrentProcess(), 0)


wait(3000)
doc = FoamApp.newDocument("Handles")
sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
sketch.addGeometry(Part.LineSegment(V(-30, -15, 0), V(30, -15, 0)), False)
sketch.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 8), False)
doc.recompute()
FoamGui.getDocument(doc.Name).setEdit(sketch.Name)
wait(800)
view = FoamGui.getDocument(doc.Name).ActiveView
view.viewTop()
view.fitAll()
wait(800)
port = view.graphicsView().viewport()
top = FoamGui.getMainWindow()
QtWidgets.QApplication.setActiveWindow(top)


def pointer(at):
    """Through the window itself: Qt then shows the cursor of the widget under the mouse."""
    QtTest.QTest.mouseMove(top.windowHandle(), at)
    wait(60)


def on_sheet(x, y):
    cx, cy = view.getPointOnScreen(V(x, y, 0))
    ratio = port.devicePixelRatioF()
    return port.mapTo(top, QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio)))


def start(command, places):
    pointer(QtCore.QPoint(4, top.height() - 4))
    FoamGui.runCommand(command)
    wait(250)
    for x, y in places:
        pointer(on_sheet(x, y))
    shape = view.graphicsView().cursor()
    key = shape.pixmap().cacheKey() if shape.shape() == QtCore.Qt.BitmapCursor else None
    pointer(QtCore.QPoint(4, top.height() - 4))
    for _ in range(2):
        QtTest.QTest.keyClick(port, QtCore.Qt.Key_Escape)
        wait(150)
    return key


SKETCH = ((-20, 5), (-10, -15), (0, 0), (15, 8), (30, -15), (22, -5))  # free, on the line, centre, free, end, free
for command, places in (("Sketcher_CreatePoint", SKETCH), ("Sketcher_CreateLine", SKETCH),
                        ("Sketcher_Dimension", ((20, 10), (22, 12))), ("Sketcher_ConstrainRadius", ((20, 10), (22, 12)))):
    start(command, places)
    counts, keys = [gdi()], []
    for _ in range(STARTS):
        keys.append(start(command, places))
        counts.append(gdi())
    grown = statistics.median(b - a for a, b in zip(counts, counts[1:]))
    check(grown < 1, "4946: %s started again makes no new cursor (GDI %s)" % (command, counts))
    check(None not in keys and len(set(keys)) == 1, "4946: %s shows the same picture each time (%d)" % (command, len(set(keys))))
FoamGui.getDocument(doc.Name).resetEdit()
FoamApp.closeDocument(doc.Name)
print("TOOL CURSOR HANDLES: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
