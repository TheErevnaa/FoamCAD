# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Pull with Both sides and Pull along X on a body in a moved, turned part (F-2-14).

The face is selected as the view selects it (through the part), the distance typed into the panel. The preview drawn
in the view, the body after Enter and the model after one undo are compared with a box worked out here.
"""
from job_wait import preview_result, resolve  # noqa: E402
import threading
import os
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from pivy import coin
from PySide6 import QtCore, QtTest

from Gui import options_host, preview

_stop = threading.Timer(240, lambda: os._exit(3))
_stop.daemon = True
_stop.start()
failed = []
FRAME = App.Placement(App.Vector(100, 20, 30), App.Rotation(App.Vector(1, 2, 3), 50))


def check(ok, label, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)
    if not ok:
        failed.append(label)


def limits(box):
    return [round(v, 3) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]


def drawn():
    """The world box of the preview in the view, or None."""
    if preview._OVERLAY[0] is None:
        return None
    action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(800, 600))
    action.apply(preview._OVERLAY[0][1])
    box = action.getBoundingBox()
    return [round(v, 3) for v in (*box.getMin().getValue(), *box.getMax().getValue())]


def near(a, b, tol):
    return a is not None and all(abs(p - q) <= tol for p, q in zip(a, b))


def shown(doc):
    """World shapes of the bodies the view shows."""
    found = []
    for o in doc.Objects:
        if o.TypeId == "App::Part" or not hasattr(o, "Shape") or not o.Shape.Solids or not o.ViewObject.Visibility:
            continue
        shape = o.Shape.copy()
        shape.transformShape((o.getGlobalPlacement() * o.Placement.inverse()).toMatrix(), True)
        found.append(shape)
    return found


def world(shape):
    shape.transformShape(FRAME.toMatrix(), True)
    return shape


def along_x():
    box = world(Part.makeBox(30, 10, 10))
    return box.fuse(box.Faces[5].extrude(App.Vector(4, 0, 0)))


CASES = [("Both sides", lambda f: f["symmetric"][0].setChecked(True),
          lambda: world(Part.makeBox(30, 10, 18, App.Vector(0, 0, -4)))),
         ("Direction X", lambda f: f["direction"][0].setCurrentText("X"), along_x)]
for label, choose, truth in CASES:
    doc = App.newDocument("PullMovedPart")
    try:
        part = doc.addObject("App::Part", "Moved")
        box = doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 30, 10, 10
        part.addObject(box)
        part.Placement = FRAME
        doc.recompute()
        doc.clearUndos()
        start, want = shown(doc)[0], truth()
        Gui.activeDocument().activeView().viewAxonometric()
        Gui.activeDocument().activeView().fitAll()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, part.Name, "Block.Face6")
        options_host.save_options("Pull", {})
        Gui.runCommand("FoamCAD_Pull")
        QtTest.QTest.qWait(300)
        dock = options_host._find()
        fields = dock._foamcad_fields
        choose(fields)
        editor = fields["distance"][0].lineEdit()
        editor.setFocus()
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(editor, "4")
        QtTest.QTest.qWait(500)
        answer = preview_result(dock)
        check(answer is not None and str(answer.status.value) == "PLANNED", label + ": the preview is made",
              getattr(answer, "message", None))
        QtTest.QTest.qWait(300)
        # the drawn mesh may show only the changed material: it must lie inside the wanted body and reach a side of it
        seen, goal = drawn(), limits(want.optimalBoundingBox(False))
        check(seen is not None and all(a >= b - .05 for a, b in zip(seen[:3], goal[:3]))
              and all(a <= b + .05 for a, b in zip(seen[3:], goal[3:]))
              and any(abs(a - b) < .05 for a, b in zip(seen, goal)),
              label + ": the preview is drawn where the body stands", (seen, goal))
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)
        QtTest.QTest.qWait(1500)
        bodies = shown(doc)
        got = [(limits(b.optimalBoundingBox(False)), round(b.Volume, 2)) for b in bodies]
        check(len(bodies) == 1 and near(got[0][0], goal, .01) and abs(got[0][1] - want.Volume) < .01,
              label + ": Enter makes the body at its place", (got, goal, round(want.Volume, 2)))
        check(doc.UndoCount == 1, label + ": one undo step", doc.UndoCount)
        Gui.runCommand("Std_Undo")
        QtTest.QTest.qWait(500)
        bodies = shown(doc)
        check(len(bodies) == 1 and near(limits(bodies[0].BoundBox), limits(start.BoundBox), 1e-6)
              and doc.Objects.__len__() == len([part, box]) + len(part.Origin.OriginFeatures) + 1,
              label + ": undo leaves the first body and nothing else", [o.Name for o in doc.Objects])
    except Exception:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        traceback.print_exc()
        check(False, label + ": ran without an exception")
    finally:
        form = options_host._find()
        if form is not None and hasattr(form, "_foamcad_close"):
            form._foamcad_close()
        App.closeDocument(doc.Name)
print("PULL IN A MOVED PART: %d failure(s)" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
