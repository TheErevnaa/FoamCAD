# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3715: a Draft angle handle drag applies about one degree per ANGLE_DRAG_PX_PER_DEGREE pixels of pointer travel.

The audit (CP9-3) dragged the angle ring 14-17 px along ui_state's drag_path and read 2 -> 36..44 degrees, then a
further 40 px gave 89.999. Live: Draft on a box's side face; in four camera orientations the ring is dragged with
input_pointer (events sent to the view) along ui_state's drag_path, and straight up 40 px from its press pixel.
Oracles: the angle grows on the path, by about the path's pixel length / ANGLE_DRAG_PX_PER_DEGREE (0.5x..1.6x),
and the 40 px drag moves it by at most 1.6 x 40 / ANGLE_DRAG_PX_PER_DEGREE, never to the 89.999 limit.

Run: python Distribution/gui_evidence.py --script Test/bug3715_draft_angle_drag_gui_check.py
"""
import sys
import time
from math import hypot
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import input_tools, manipulator, options_host  # noqa: E402

failed = []
GAIN = getattr(manipulator, "ANGLE_DRAG_PX_PER_DEGREE", 2.5)


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms):
    QtTest.QTest.qWait(ms)


def pointer(doc, path):
    sequence = input_tools._pointer(doc, {"action": "drag", "path": path, "steps": 4})
    end = time.time() + 10.0
    app = QtWidgets.QApplication.instance()
    while not sequence._done.is_set() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    if sequence.error or sequence.failure:
        print("   pointer: %s %s" % (sequence.error, sequence.failure), flush=True)
    settle(300)


def angle_row(doc):
    rows = input_tools._state(doc, {}).get("handles", [])
    return next((r for r in rows if r.get("role") == "angle"), None)


def length(path):
    return sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:]))


doc = App.newDocument("Bug3715Ring")
box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 30, 20, 10
doc.recompute()
view = Gui.activeDocument().activeView()
view.viewAxonometric()
view.fitAll()
settle(300)
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, box.Name, "Face1")
options_host.save_options("Draft", {})
Gui.runCommand("FoamCAD_Draft")
settle(800)
dock = options_host._find()
widget = dock._foamcad_fields["angle"][0] if dock is not None and "angle" in dock._foamcad_fields else None
check(widget is not None, "Draft opens with a Draft angle field")

for name in ("viewAxonometric", "viewFront", "viewRight", "viewTop") if widget is not None else ():
    getattr(view, name)()
    view.fitAll()
    settle(500)
    widget.setValue(2.0)
    settle(400)
    row = angle_row(doc)
    if not check(row is not None and row.get("inside"), "%s: an angle handle is on screen" % name, row):
        continue
    path = row["drag_path"]
    before = widget.value()
    pointer(doc, path)
    after = widget.value()
    travel = length(path)
    expected = travel / GAIN
    print("   %s: path %r (%.1f px, grabbable %s) %g -> %g (expected about +%.1f)"
          % (name, [path[0], path[-1]], travel, row.get("grabbable"), before, after, expected), flush=True)
    check(after > before and .5 * expected <= after - before <= 1.6 * expected,
          "%s: the drag along the ring adds about its pixel travel / %g" % (name, GAIN),
          "%.1f px -> %+.2f deg" % (travel, after - before))
    widget.setValue(2.0)
    settle(400)
    row = angle_row(doc)
    if row is None:
        continue
    x, y = row["pixel"]
    pointer(doc, [[x, y], [x, y - 40]])
    moved = widget.value() - 2.0
    print("   %s: 40 px up from %r: 2 -> %g" % (name, [x, y], widget.value()), flush=True)
    check(abs(moved) <= 1.6 * 40 / GAIN and widget.value() < 89.9,
          "%s: a 40 px drag moves the angle by at most %.0f deg" % (name, 1.6 * 40 / GAIN), "%+.2f" % moved)

if options_host._find() is not None:
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    settle(300)
App.closeDocument(doc.Name)
print("BUG-3715 RING: %s failures" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
