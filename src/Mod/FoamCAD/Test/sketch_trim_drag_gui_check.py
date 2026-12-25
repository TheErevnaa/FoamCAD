# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-12: one undo step per Trim drag (live GUI, real mouse events).

    python Distribution/gui_evidence.py --script Test/sketch_trim_drag_gui_check.py --json <out>

A sketch has a horizontal line crossed by three vertical lines. With Sketcher_Trimming armed, one press on the
top piece of the first vertical line, a drag over the top pieces of the other two, and a release trim all three:
that is one undo step named "Trim edges", and one Undo restores the sketch. A plain click on one more piece is
one step too, and a click on nothing leaves no empty step. Before A3-12 every edge was its own "Trim edge" step.

A3-11 (b): a line drawn from the end of the horizontal line with Shift held adds no automatic constraint; the
same line drawn without Shift gets its coincident (and vertical) constraints.
"""

import importlib.util
from pathlib import Path

import FoamApp
import FoamGui
import Part
import Sketcher  # noqa: F401 - registers the Sketcher types
from FoamApp import Vector as V
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
_failures = []


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if not condition:
        _failures.append(text)
    return condition


def wait(ms=200):
    QtTest.QTest.qWait(ms)


def _live():
    spec = importlib.util.spec_from_file_location("a3_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def shape(sk):
    # The geometry, not sk.Shape: in sketch edit the Shape waits for a recompute (seen live on build 2).
    return (sk.GeometryCount, round(sum(g.toShape().Length for g in sk.Geometry), 4))


def glide(live, view, vp, start, end, steps=12, trace=None, doc=None):
    """Move with the button held from ``start`` to ``end`` (world points), so the handler preselects on the way.
    *trace* (BUG-3277): after each move, the undo steps and whether a transaction is open, so an intermittent
    second step shows where the drag's transaction closed."""
    for i in range(1, steps + 1):
        t = i / steps
        live.move(vp, live.to_qt(view, vp, tuple(start[k] + (end[k] - start[k]) * t for k in range(3))))
        wait(60)
        if trace is not None:
            trace.append((len(doc.UndoNames), bool(doc.HasPendingTransaction), doc.UndoNames[:1]))


def main():
    live = _live()
    FoamGui.getMainWindow().resize(1600, 1000)
    wait(400)
    record = {}
    doc = FoamApp.newDocument("A3TrimDrag")
    try:
        sk = doc.addObject("Sketcher::SketchObject", "Sketch")
        sk.addGeometry(Part.LineSegment(V(0, 0, 0), V(60, 0, 0)))
        for x in (15, 30, 45):
            sk.addGeometry(Part.LineSegment(V(x, -20, 0), V(x, 20, 0)))
        doc.recompute()
        FoamGui.getDocument(doc.Name).setEdit(sk.Name)
        wait(800)
        view = FoamGui.activeDocument().activeView()
        view.fitAll()
        wait(500)
        _gv, vp = live.viewport()
        if not check(vp is not None, "3D viewport is available in sketch edit"):
            return 1
        FoamGui.runCommand("Sketcher_Trimming", 0)
        wait(400)

        # one drag over three pieces
        before, undo0 = shape(sk), len(doc.UndoNames)
        start, end = (15.0, 12.0, 0.0), (45.0, 12.0, 0.0)
        live.send(vp, QtCore.QEvent.MouseMove, live.to_qt(view, vp, start), QtCore.Qt.NoButton)
        wait(200)
        live.press(vp, live.to_qt(view, vp, start))
        wait(150)
        trace = [("press", len(doc.UndoNames), bool(doc.HasPendingTransaction))]
        glide(live, view, vp, start, (30.0, 12.0, 0.0), trace=trace, doc=doc)
        glide(live, view, vp, (30.0, 12.0, 0.0), end, trace=trace, doc=doc)
        live.release(vp, live.to_qt(view, vp, end))
        trace.append(("release", len(doc.UndoNames), bool(doc.HasPendingTransaction), doc.UndoNames[:2]))
        wait(500)
        trace.append(("settled", len(doc.UndoNames), bool(doc.HasPendingTransaction), doc.UndoNames[:3]))
        after = shape(sk)
        record["drag"] = {"before": before, "after": after, "undo": list(doc.UndoNames[:4])}
        print("  drag trace (undo steps, transaction open, newest step): %s" % trace, flush=True)
        check(after[1] < before[1] - 30.0, "the drag trimmed the three top pieces (length %s -> %s)" % (before[1], after[1]))
        check(len(doc.UndoNames) - undo0 == 1, "the drag is one undo step (%s)" % doc.UndoNames[:4])
        check(doc.UndoNames[:1] == ["Trim edges"], "the step is named 'Trim edges' (%s)" % doc.UndoNames[:1])

        # a click on one more piece is one step; a click on empty space is none. BUG-4862: a tool started by its
        # command works once, so Trim starts again for each
        FoamGui.runCommand("Sketcher_Trimming", 0)
        wait(400)
        undo1 = len(doc.UndoNames)
        piece = live.to_qt(view, vp, (15.0, -12.0, 0.0))
        live.send(vp, QtCore.QEvent.MouseMove, piece, QtCore.Qt.NoButton)
        wait(200)
        live.press(vp, piece)
        live.release(vp, piece)
        wait(500)
        check(len(doc.UndoNames) - undo1 == 1, "a click trims one piece in one step (%s)" % doc.UndoNames[:3])
        FoamGui.runCommand("Sketcher_Trimming", 0)
        wait(400)
        undo2 = len(doc.UndoNames)
        empty = live.to_qt(view, vp, (52.0, 15.0, 0.0))
        live.send(vp, QtCore.QEvent.MouseMove, empty, QtCore.Qt.NoButton)
        wait(200)
        live.press(vp, empty)
        live.release(vp, empty)
        wait(400)
        check(len(doc.UndoNames) == undo2, "a click on nothing leaves no empty step (%s)" % doc.UndoNames[:3])
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
        wait(300)

        # one Undo takes back the click, the next the whole drag
        doc.undo()
        doc.recompute()
        wait(300)
        doc.undo()
        doc.recompute()
        wait(300)
        record["undone"] = shape(sk)
        check(shape(sk) == before, "two Undos restore the sketch (%s, was %s)" % (shape(sk), before))

        # A3-11 (b): Shift held while placing points suppresses the automatic constraints
        handle = FoamGui.getMainWindow().windowHandle()

        def shift_seen():
            return bool(QtGui.QGuiApplication.keyboardModifiers() & QtCore.Qt.ShiftModifier)

        def hold_shift(pos):
            """BUG-3232: the Sketcher reads QGuiApplication::keyboardModifiers(), which only an event through the
            window system sets. W7-X35: a Shift key press no longer holds it while a draw tool runs: the tool's
            on-view value box has the focus, the Sketcher's DrawSketchKeyboardManager forwards the press to the 3D
            viewer, and Qt sends a forwarded (non-spontaneous) press a shortcut override with
            QKeyEvent::modifiers(), which leaves Shift out for the Shift key itself, so the state drops back to none
            (probe/probe_shift_sketch_gui_check.py). A person holding Shift is unaffected: every native mouse move
            carries the held keys. So Shift rides on a window-system mouse move at the event's own point, as the
            person's own move does, right before each mouse event."""
            QtTest.QTest.mouseEvent(QtTest.QTest.MouseAction.MouseMove, handle, QtCore.Qt.NoButton,
                                    QtCore.Qt.ShiftModifier, vp.mapTo(FoamGui.getMainWindow(), pos.toPoint()))
            return shift_seen()

        def draw_line(start, end, modifiers):
            for world in (start, end):
                pos = QtCore.QPointF(live.to_qt(view, vp, world))
                seen = []
                for kind, button, buttons in ((QtCore.QEvent.MouseMove, QtCore.Qt.NoButton, QtCore.Qt.NoButton),
                                              (QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton,
                                               QtCore.Qt.LeftButton),
                                              (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.LeftButton,
                                               QtCore.Qt.NoButton)):
                    if modifiers:
                        seen.append(hold_shift(pos))
                    QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
                        kind, pos, QtCore.QPointF(vp.mapToGlobal(pos.toPoint())), button, buttons, modifiers))
                    wait(120)
                held.append(all(seen) if modifiers else shift_seen())
            if modifiers:
                QtTest.QTest.keyRelease(handle, QtCore.Qt.Key_Shift)
            QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
            wait(300)

        held = []
        geometry0, constraints0 = sk.GeometryCount, sk.ConstraintCount
        FoamGui.runCommand("Sketcher_CreateLine", 0)
        wait(300)
        draw_line((60.0, 0.0, 0.0), (60.0, -15.0, 0.0), QtCore.Qt.ShiftModifier)
        record["shift"] = {"held": list(held), "geometry": sk.GeometryCount - geometry0,
                           "constraints": sk.ConstraintCount - constraints0}
        if check(held and all(held), "the harness held Shift while placing (%s)" % held):
            check(record["shift"]["geometry"] == 1 and record["shift"]["constraints"] == 0,
                  "a line drawn with Shift held has no automatic constraint (%s)" % record["shift"])
        held = []
        geometry1, constraints1 = sk.GeometryCount, sk.ConstraintCount
        FoamGui.runCommand("Sketcher_CreateLine", 0)
        wait(300)
        draw_line((0.0, 0.0, 0.0), (0.0, -15.0, 0.0), QtCore.Qt.NoModifier)
        record["no_shift"] = {"held": list(held), "geometry": sk.GeometryCount - geometry1,
                              "constraints": sk.ConstraintCount - constraints1}
        check(record["no_shift"]["geometry"] == 1 and record["no_shift"]["constraints"] >= 1,
              "the same line without Shift gets its automatic constraints (%s)" % record["no_shift"])

        # A3-13: the stock tool settings widget shows in the Options dock while a draw tool runs
        from Gui import sketch_tool_settings as host

        def options():
            return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")

        FoamGui.runCommand("Sketcher_CreateRectangle", 0)
        wait(800)
        dock = options()
        shown = dock.widget() if dock is not None and dock.isVisible() else None
        if isinstance(shown, QtWidgets.QScrollArea):  # M7 D-B081-1: a hosted widget scrolls
            shown = shown.widget()
        box, _group = host._find_box()
        record["tool_settings"] = {
            "dock": getattr(dock, "_foamcad_tool_id", None) if dock is not None else None,
            "widget": shown.metaObject().className() if shown is not None else None,
            "box_hidden": box.isHidden() if box is not None else None,
            "box_max_height": box.maximumHeight() if box is not None else None}
        check(record["tool_settings"]["dock"] == host.TOOL_ID and shown is not None,
              "the rectangle tool's settings are in the Options dock (%s)" % record["tool_settings"])
        check(record["tool_settings"]["widget"] == "SketcherGui::SketcherToolDefaultWidget",
              "it is the stock Sketcher tool widget (%s)" % record["tool_settings"]["widget"])
        # BUG-3231: the box is collapsed, not hidden, so the Sketcher hiding it at the tool's end is seen
        check(box is not None and (box.isHidden() or box.maximumHeight() == 0), "the emptied task box is out of view")
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
        wait(600)
        dock = options()
        check(dock is None or not dock.isVisible(), "Esc ends the tool and releases the Options dock")
        check(FoamGui.getDocument(doc.Name).getInEdit() is not None, "the sketch stays open")
        FoamGui.runCommand("Sketcher_CreateRectangle", 0)
        wait(800)
        dock = options()
        if check(dock is not None and dock.isVisible(), "the next tool start hosts the widget again"):
            dock.close()  # the dock's own close button
            wait(600)
            box, group = host._find_box()
            back = [w for w in group.findChildren(QtWidgets.QWidget)
                    if w.metaObject().className() == "SketcherGui::SketcherToolDefaultWidget"] if group else []
            check(box is not None and not box.isHidden() and box.maximumHeight() > 0 and bool(back),
                  "closing the dock gives the widget back to the task box (%d)" % len(back))
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
        wait(400)
    finally:
        try:
            FoamGui.getDocument(doc.Name).resetEdit()
        except Exception:  # noqa: BLE001
            pass
        wait(300)
        FoamApp.closeDocument(doc.Name)
        wait(300)
    print("  record: %s" % record, flush=True)
    print("\n  %d checks failed" % len(_failures), flush=True)
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
