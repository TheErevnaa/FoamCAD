# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Cut and Fuse of two bodies held in two moved, turned parts (F-21-1).

The bodies are selected as the view selects them, through their parts. The preview drawn in the view, the result after
Enter, the tree, and the model after Undo and Redo are compared with a shape worked out here in model coordinates.
"""
from job_wait import preview_result  # noqa: E402
import os
import threading
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from pivy import coin
from PySide6 import QtCore, QtTest, QtWidgets

from Gui import options_host, preview
import _qt_live

_stop = threading.Timer(300, lambda: os._exit(3))
_stop.daemon = True
_stop.start()
failed = []
V, R = App.Vector, App.Rotation
FRAMES = {"A": App.Placement(V(500, 0, 50), R(V(0, 0, 1), 90)), "B": App.Placement(V(0, 300, 20), R(V(1, 2, 0), 35))}
SHAPES = {"A": Part.makeBox(100, 50, 40), "B": Part.makeBox(100, 50, 40, V(60, 20, 10))}


def check(ok, label, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)
    if not ok:
        failed.append(label)


def limits(box):
    return [round(v, 3) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]


def near(a, b, tol):
    return a is not None and all(abs(p - q) <= tol for p, q in zip(a, b))


def drawn():
    """The box of the preview in the view, in model coordinates, or None."""
    if preview._OVERLAY[0] is None:
        return None
    action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(800, 600))
    action.apply(preview._OVERLAY[0][1])
    box = action.getBoundingBox()
    return [round(v, 3) for v in (*box.getMin().getValue(), *box.getMax().getValue())]


def shown(doc):
    """{name: (box, volume)} in model coordinates of the bodies the view shows."""
    found = {}
    for o in doc.Objects:
        if o.TypeId != "App::Part" and hasattr(o, "Shape") and o.Shape.Solids and o.ViewObject.Visibility:
            shape = o.Shape.copy()
            shape.transformShape((o.getGlobalPlacement() * o.Placement.inverse()).toMatrix(), True)
            found[o.Name] = (limits(shape.optimalBoundingBox(False)), round(shape.Volume, 2))
    return found


def tree_rows():
    """The texts of every row the model tree shows."""
    found = []
    for tree in Gui.getMainWindow().findChildren(QtWidgets.QTreeView):
        tree.expandAll()
        model, todo = _qt_live.view_model(tree), [QtCore.QModelIndex()]
        while todo and model is not None:
            above = todo.pop()
            for row in range(model.rowCount(above)):
                if not tree.isRowHidden(row, above):
                    found.append(str(model.index(row, 0, above).data()))
                    todo.append(model.index(row, 0, above))
    return found


def scene():
    doc = App.newDocument("TwoParts")
    for name, frame in FRAMES.items():
        part = doc.addObject("App::Part", "Part" + name)
        body = doc.addObject("Part::Feature", name)
        shape = SHAPES[name].copy()
        shape.transformShape(frame.inverse().toMatrix(), True)
        body.Shape = shape
        part.addObject(body)
        part.Placement = frame
    doc.recompute()
    doc.clearUndos()
    return doc


for label, command, want in (("Cut", "FoamCAD_Cut", SHAPES["A"].cut(SHAPES["B"])),
                             ("Fuse", "FoamCAD_Fuse", SHAPES["A"].fuse(SHAPES["B"]))):
    doc = scene()
    try:
        goal = limits(want.optimalBoundingBox(False))
        before, names = shown(doc), {o.Name for o in doc.Objects}
        Gui.activeDocument().activeView().viewAxonometric()
        Gui.activeDocument().activeView().fitAll()
        Gui.Selection.clearSelection()
        for name in "AB":
            Gui.Selection.addSelection(doc.Name, "Part" + name, name + ".")
        options_host.save_options(label, {})
        Gui.runCommand(command)
        QtTest.QTest.qWait(500)
        dock = options_host._find()
        check(dock is not None, label + ": the panel opens", [o.Name for o in Gui.Selection.getSelection()])
        answer = preview_result(dock)
        check(answer is not None and str(answer.status.value) == "PLANNED", label + ": the preview is made",
              getattr(answer, "message", None))
        QtTest.QTest.qWait(500)
        check(near(drawn(), goal, .05), label + ": the preview is drawn where the bodies stand", (drawn(), goal))
        check({o.Name for o in doc.Objects} == names and doc.UndoCount == 0,
              label + ": the preview leaves the model alone", [o.Name for o in doc.Objects])
        editor = dock._foamcad_fields["merge_gap"][0].lineEdit()
        editor.setFocus()
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)  # nothing was typed: the panel asks once
        QtTest.QTest.qWait(300)
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)
        QtTest.QTest.qWait(2000)
        after = shown(doc)
        check(len(after) == 1 and near(next(iter(after.values()))[0], goal, .01)
              and abs(next(iter(after.values()))[1] - want.Volume) < .1,
              label + ": Enter makes the result at its place", (after, goal, round(want.Volume, 2)))
        check(doc.UndoCount == 1, label + ": one undo step", doc.UndoCount)
        stand_ins = [o for o in doc.Objects if hasattr(o, "BoundInput")]
        check(len(stand_ins) == 1 and not stand_ins[0].ViewObject.Visibility
              and not stand_ins[0].ViewObject.ShowInTree, label + ": one stand-in, hidden in the view and the tree",
              [(o.Name, o.ViewObject.Visibility, o.ViewObject.ShowInTree) for o in stand_ins])
        rows = tree_rows()
        check("PartA" in rows and "B" in rows and not any(o.Label in rows for o in stand_ins), label + ": no row for it", rows)
        Gui.runCommand("Std_Undo")
        QtTest.QTest.qWait(1000)
        check(shown(doc) == before and {o.Name for o in doc.Objects} == names,
              label + ": Undo gives the two bodies back and leaves nothing", (shown(doc), before))
        Gui.runCommand("Std_Redo")
        QtTest.QTest.qWait(1500)
        check(shown(doc) == after, label + ": Redo makes the same result", (shown(doc), after))
        rows = tree_rows()
        check(not any(o.Label in rows for o in doc.Objects if hasattr(o, "BoundInput")),
              label + ": no row for the stand-in after Redo", rows)
        doc.getObject("PartB").Placement = App.Placement(V(0, 0, 25), R()).multiply(FRAMES["B"])
        doc.recompute()
        QtTest.QTest.qWait(1000)
        moved = SHAPES["B"].copy()
        moved.translate(V(0, 0, 25))
        want = SHAPES["A"].cut(moved) if label == "Cut" else SHAPES["A"].fuse(moved)
        now = list(shown(doc).values())
        check(len(now) == 1 and near(now[0][0], limits(want.optimalBoundingBox(False)), .01)
              and abs(now[0][1] - want.Volume) < .1, label + ": the result follows the part of the second body",
              (now, round(want.Volume, 2)))
    except Exception:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        traceback.print_exc()
        check(False, label + ": ran without an exception")
    finally:
        form = options_host._find()
        if form is not None and hasattr(form, "_foamcad_close"):
            form._foamcad_close()
        App.closeDocument(doc.Name)
_stop.cancel()
print("MOVED INPUTS PREVIEW: %d failure(s)" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
