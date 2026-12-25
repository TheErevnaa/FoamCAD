# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5065: the desktop's pointer moves over the view while the input tools drag a handle of an open tool.

The move carries no button. Before the fix it ended the drag, the tools' release became a click on the model and the
tool was applied at the half-way value. The stray moves go through the platform layer, as the system sends them. A
person who clicks during such a drag still ends it, and nothing the tools send after that is a click; a person's Esc
still puts the size back.
    python Distribution/gui_evidence.py --script Test/bug5065_stray_move_gui_check.py
"""
import sys
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _edge_surface_live as live  # noqa: E402
from _edge_surface_live import SIZE, check, frame, input_tools, invoke, keys, new_document, panel, settle, until  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

GUI_EVIDENCE_REAL_MOVES = True  # BUG-5106: the product must keep them from the drag here, not the evidence runner
V, Qt = App.Vector, QtCore.Qt
doc = new_document("StrayMove")
sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
sketch.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 15), False)
doc.recompute()
invoke("DIRECT.PULL.SKETCH_REGION", base="Sketch", distance=Quantity(20.0, "mm"))
until(lambda: any(o.isDerivedFrom("Part::Feature") and o.Shape.Solids for o in doc.Objects), 20.0)
settle(800)
frame()
at = 15 * 0.5 ** 0.5
_view, vp = input_tools._view_widgets(doc, front=False)
turn = [0]


class Seen(QtCore.QObject):
    """Counts the system's moves without a button that the application is given for the view."""
    n = 0

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if obj is vp.window().windowHandle() and event.type() == QtCore.QEvent.Type.MouseMove and not event.buttons():
            self.n += 1
        return False


seen = Seen()
QtCore.QCoreApplication.instance().installEventFilter(seen)


def corner():
    turn[0] += 1  # Qt drops a move to the place the pointer already has
    top = vp.window()
    return top.windowHandle(), vp.mapTo(top, QtCore.QPoint(20 + 7 * turn[0], 20))


def stray_move():
    QtTest.QTest.mouseMove(*corner())


def real_click():
    window, point = corner()
    QtTest.QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)


def real_escape():
    QtTest.QTest.keyClick(vp.window().windowHandle(), Qt.Key.Key_Escape)


def tool(**args):
    sequence = input_tools._pointer(doc, args)
    live.run(sequence)
    return sequence


def held_drag(label, happens):
    """Pull's Surface arrow dragged with press, move, move, release; *happens* comes between the two moves."""
    while panel() is not None:
        keys("Escape")
    Gui.Selection.clearSelection()
    tool(action="click", point=[at, -at, 20])
    until(lambda: Gui.Selection.getSelectionEx(), 5.0)
    Gui.runCommand("FoamCAD_Pull")
    until(panel, 10.0)
    settle(600)
    live.choose("mode", "Surface")
    settle(600)
    row, form, undo = live.handle(SIZE), panel(), doc.UndoCount
    a, b = row["drag_path"][0], row["drag_path"][-1]
    way = [[a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k] for k in (0.5, 1.0)]
    tool(action="press", point=a)
    tool(action="move", point=way[0])
    check(form._foamcad_handle.moving, "%s: the tools hold the arrow" % label)
    before = seen.n
    happens()
    settle(200)
    came = seen.n - before
    held = panel() is form and bool(form._foamcad_handle.moving)
    tool(action="move", point=way[1])
    last = tool(action="release", point=way[1])
    settle(900)
    value = live.field(SIZE).value() if panel() is form else None
    print("   %s: %s -> %s, held after it %s, undo +%d, moves without a button %d" % (
        label, row["value"], value, held, doc.UndoCount - undo, came), flush=True)
    steps, still = doc.UndoCount - undo, input_tools._HELD["button"]
    moving = panel() is form and bool(form._foamcad_handle.moving)
    while panel() is not None:
        keys("Escape")
    while doc.UndoCount > undo:  # each case starts from the same model
        doc.undo()
    settle(300)
    return value, held, steps, last, came, moving or still is not None, row["value"]


want, _held, steps, *_rest = held_drag("nothing happens", lambda: None)
check(want is not None and want > 0.5 and steps == 0, "undisturbed: the form is open at the dragged value", (want, steps))
for turn_no in (1, 2):
    value, held, steps, _last, came, _left, _first = held_drag("stray move %d" % turn_no, stray_move)
    check(came >= 1, "stray move %d: the application got a move without a button" % turn_no, came)
    check(held, "stray move %d: the arrow is still held after it" % turn_no)
    check(steps == 0, "stray move %d: the tool is not applied half-way" % turn_no, "undo +%d" % steps)
    check(value is not None and want is not None and abs(value - want) < 1e-6,
          "stray move %d: the drag ends at the same value" % turn_no, (value, want))

_value, held, steps, last, _came, left, _first = held_drag("a real click", real_click)
check(not held and not left, "a real click ends the drag")
check(getattr(last.failure, "details", None) and last.failure.details.get("reason") == "pointer_taken",
      "a real click: the tools' release is refused, not sent as a click", last.failure)
check(steps == 0, "a real click: the tool is not applied", "undo +%d" % steps)

value, _held, steps, last, _came, left, first = held_drag("a real Esc", real_escape)
check(value == first and steps == 0, "a real Esc puts the size back and applies nothing", (value, first, steps))
check(not left and not last.failure, "a real Esc: the tools' release ends the drag", last.failure)

row = input_tools._HELD
check(row["button"] is None and not input_tools._GUARD[0].installed, "nothing is held or guarded at the end", dict(row))
QtCore.QCoreApplication.instance().removeEventFilter(seen)
live.finish("bug5065_stray_move")
