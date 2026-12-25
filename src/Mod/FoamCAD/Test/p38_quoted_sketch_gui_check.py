# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-18-1, F-18-2 (PLAN-038): sketch tools and lists with names and formulas that hold a quote or a backslash.

    python Distribution/gui_evidence.py --script Test/p38_quoted_sketch_gui_check.py

A constraint gets such a name from Python, from a file or from a transfer. Move and Rotate must do their work and keep it,
a pattern must copy a dimension whose formula uses the foot or the inch sign, and the list of constraints must swap such names
and leave them alone when a new name is refused. Plain names and formulas are the control.
"""
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

boxes = []
NAME = "p38_quoted_sketch_gui_check"
SKETCH = "SQuote"
LIMIT = 700
_guard = threading.Timer(LIMIT, lambda: os._exit(9))
_guard.daemon = True
_guard.start()


def build(doc, name="Width", expression=None):
    import FoamApp
    import Part
    import Sketcher

    if doc.getObject(SKETCH) is not None:
        doc.removeObject(SKETCH)
    v = FoamApp.Vector
    sketch = doc.addObject("Sketcher::SketchObject", SKETCH)
    sketch.addGeometry([Part.LineSegment(v(4, 4, 0), v(12, 4, 0)), Part.Circle(v(8, 9, 0), v(0, 0, 1), 2)], False)
    sketch.addConstraint([Sketcher.Constraint("Distance", 0, 1, 0, 2, 8.0), Sketcher.Constraint("Radius", 1, 2.0)])
    sketch.renameConstraint(0, name)
    sketch.renameConstraint(1, "Rad")
    if expression:
        sketch.setExpression("Constraints[1]", expression)
    doc.recompute()
    return True


def arm(doc):
    import FoamGui

    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()
    FoamGui.Selection.clearSelection()
    g.setEdit(SKETCH)
    view = g.ActiveView
    view.setAnimationEnabled(False)
    view.viewTop()
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(60)
    view.getCameraNode().position.setValue(0, 0, 100)
    for sub in ("Edge1", "Edge2"):
        FoamGui.Selection.addSelection(doc.Name, SKETCH, sub)
    return True


def leave(doc):
    import FoamGui

    FoamGui.getDocument(doc.Name).resetEdit()
    return True


def state(doc):
    sketch = doc.getObject(SKETCH)
    start = sketch.Geometry[0].StartPoint
    return {"curves": len(sketch.Geometry), "start": (round(start.x, 2), round(start.y, 2)),
            "names": [c.Name for c in sketch.Constraints], "values": [round(c.Value, 3) for c in sketch.Constraints],
            "formulas": [e[1] for e in sketch.ExpressionEngine]}


def watch_boxes(doc):
    """From now on a message box nobody expected is closed by itself; its text goes into the record."""
    from PySide import QtCore, QtWidgets

    def look():
        box = QtWidgets.QApplication.activeModalWidget()
        if box is not None:
            boxes.append("%s: %s" % (type(box).__name__, box.text() if hasattr(box, "text") else box.windowTitle()))
            box.reject()

    timer = QtCore.QTimer(QtWidgets.QApplication.instance())
    timer.timeout.connect(look)
    timer.start(1500)
    boxes.clear()
    return True


def scenario(live, lane):
    def tool(label, command, points, **fixture):
        live.gui(lambda doc: build(doc, **fixture))
        live.esc_to_idle()
        before = live.gui(state)
        live.gui(arm)
        time.sleep(0.5)
        undo = live.undo()
        live.open_tool(command, wait_ms=1500)
        time.sleep(1.0)
        for p in points:
            live.ptr(action="move", point=p, wait_ms=250)
            live.ptr(action="click", point=p, wait_ms=700)
        end = time.monotonic() + 8
        while live.undo() == undo and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(0.6)
        live.gui(lambda doc: doc.recompute() and None)
        after, steps = live.gui(state), live.undo() - undo
        lane.note("%s: %s -> %s, %s undo steps" % (label, before, after, steps))
        live.keys("Escape", wait_ms=500)
        if steps:
            live.keys("Ctrl+Z", target="view", wait_ms=1000)
            live.gui(lambda doc: doc.recompute() and None)
            lane.check(live.gui(state) == before, "%s: Undo puts the sketch back" % label, live.gui(state))
        live.gui(leave)
        live.esc_to_idle()
        return before, after, steps

    move = ([4, 4, 0], [4, -4, 0])
    turn = ([0, 0, 0], [10, 0, 0], [0, 10, 0])
    names = ("Width", "Hole's width", 'Bore 3/4"', r"a\nb", "Größe")
    for name in names:
        for label, command, points in (("Move", "Sketcher_Translate", move), ("Rotate", "Sketcher_Rotate", turn)):
            before, after, steps = tool("%s with %r" % (label, name), command, points, name=name)
            lane.check(after["start"] != before["start"] and steps == 1, "%s with %r: the curves moved, one undo step"
                       % (label, name), (after["start"], steps))
            lane.check(after["names"] == before["names"], "%s with %r: the names are kept" % (label, name), after["names"])
    for formula in ("2 mm + 0 mm", "2 mm + 0'", '2 mm + 0"'):
        before, after, steps = tool("Pattern with %s" % formula, "FoamCAD_SketchLinearPattern", move, expression=formula)
        lane.check(after["curves"] == 6 and steps == 1, "Pattern with %s: the copies are there, one undo step" % formula,
                   (after["curves"], steps))
        lane.check(before["formulas"] and set(after["formulas"]) == set(before["formulas"])
                   and len(after["formulas"]) == 3, "Pattern with %s: the copies carry the formula" % formula,
                   after["formulas"])

    def listed(doc):
        import FoamGui
        from PySide import QtWidgets
        return FoamGui.getMainWindow().findChild(QtWidgets.QListWidget, "listWidgetConstraints")

    def swap(doc):
        from PySide import QtCore
        view = listed(doc)
        view.clearSelection()
        for row in range(view.count()):
            view.item(row).setSelected(True)
        count = len(view.selectedItems())
        QtCore.QMetaObject.invokeMethod(view, "swapNamedOfSelectedItems", QtCore.Qt.QueuedConnection)
        return count

    def rename(doc, text):
        from PySide import QtCore
        listed(doc).item(0).setData(QtCore.Qt.EditRole, text)
        return True

    live.gui(watch_boxes)
    for name in names:
        live.gui(lambda doc: build(doc, name=name))
        live.gui(arm)
        time.sleep(1.0)
        undo = live.undo()
        count = live.gui(swap)
        time.sleep(2)
        lane.note("swap with %r: %s rows, box %s" % (name, count, boxes))
        got = live.gui(state)["names"]
        lane.check(got == ["Rad", name] and live.undo() - undo == 1, "Swap names with %r, one undo step" % name,
                   (got, live.undo() - undo))
        live.gui(leave)
        live.gui(lambda doc: build(doc, name=name))
        live.gui(arm)
        time.sleep(1.0)
        live.gui(report)
        live.gui(lambda doc: rename(doc, "not a name"))
        time.sleep(2)
        lane.note("refused name with %r: box %s" % (name, boxes))
        words = live.gui(report)
        lane.check(live.gui(state)["names"] == [name, "Rad"] and "SyntaxError" not in words and "unterminated" not in words,
                   "A refused new name leaves %r, without a Python error" % name, words[-250:])
        live.gui(leave)
        live.esc_to_idle()


def report(doc):
    import FoamGui
    from PySide import QtWidgets
    text = ""
    for view in FoamGui.getMainWindow().findChildren(QtWidgets.QTextEdit, "Report view"):
        text += view.toPlainText()
        view.clear()
    return text


L.run(scenario, NAME, timeout=LIMIT - 60)
