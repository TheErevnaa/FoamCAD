# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-11-29: the Move tool in the window on a body that was pulled: a typed value, a dragged arrow, a turn, undo.

    python Distribution/gui_evidence.py --script Test/move_direct_result_gui_check.py
"""
import sys
from pathlib import Path

import FoamApp as App
import FoamGui as Gui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _edge_surface_live as live  # noqa: E402
import _qt_live  # noqa: E402
from _edge_surface_live import check, field, frame, input_tools, invoke, keys, new_document, panel, settle, until  # noqa: E402
from Gui import ribbon  # noqa: E402
from Gui.notices import NOTICES  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

doc = new_document("MovePulled")
box = doc.addObject("Part::Box", "Block")
box.Length, box.Width, box.Height = 40, 30, 20
doc.recompute()
top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.99)
invoke("DIRECT.PULL.PLANAR", base="Block", seed=top, distance=Quantity(5.0, "mm"))
until(lambda: any("EditKind" in o.PropertiesList for o in doc.Objects), 20.0)
name = next(o.Name for o in doc.Objects if "EditKind" in o.PropertiesList)
settle(800)
frame()


def low():
    return [round(v, 3) for v in (lambda b: (b.XMin, b.YMin, b.ZMin))(doc.getObject(name).Shape.BoundBox)]


def open_move():
    while panel() is not None:
        keys("Escape")
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, name)
    if panel() is None:
        Gui.runCommand("FoamCAD_DirectMoveBody")
    until(panel, 10.0)
    settle(800)
    return panel()


def commit(undo):
    keys("Return")
    until(lambda: doc.UndoCount > undo, 15.0)
    settle(800)


form = open_move()
check(form is not None, "Move opens on the pulled body")
print("   fields", sorted(form._foamcad_fields), "handles", [r.get("id") for r in input_tools._state(doc, {}).get("handles", [])], flush=True)
undo, start = doc.UndoCount, low()
field("position_x").setValue(field("position_x").value() + 100)
settle(600)
commit(undo)
check(low() == [start[0] + 100, start[1], start[2]], "100 typed for X: the body moves by 100", (start, low()))
check(doc.UndoCount == undo + 1, "it is one undo step", doc.UndoCount - undo)
check(abs(doc.getObject(name).Shape.Volume - 30000) < 1e-3, "it is still the pulled body", doc.getObject(name).Shape.Volume)
doc.recompute()
check(low()[0] == start[0] + 100, "a rebuild leaves it there", low())
doc.undo()
settle(500)
check(low() == start, "undo brings it back", low())

form = open_move()
undo, before = doc.UndoCount, field("position_x").value()
print("   drag", live.drag("position_x"), flush=True)
value = field("position_x").value() if panel() is not None else None
check(value is not None and abs(value - before) > 0.5, "the X arrow changes the value", (before, value))
commit(undo)
check(value is not None and abs(low()[0] - start[0] - (value - before)) < 1e-2 and low()[1:] == start[1:],
      "the body stands where the arrow was let go", (start, low(), value))
while doc.UndoCount > undo:
    doc.undo()
settle(500)

open_move()
undo = doc.UndoCount
field("rotation").setValue(90)
settle(600)
commit(undo)
b = doc.getObject(name).Shape.BoundBox
check(abs(b.XLength - 30) < 1e-3 and abs(b.YLength - 40) < 1e-3, "a turn of 90 about Z turns it", (b.XLength, b.YLength))
keys("Escape")
while doc.UndoCount > undo:
    doc.undo()
settle(500)


# F-24-7: the property editor writes the Placement itself (the stock transform tool opens the pull's own handles here)
def widgets(name):
    return [w for w in live.QtWidgets.QApplication.allWidgets() if w.objectName() == name]


def in_property_editor(value):
    """Type `value` for Placement > Position > x of the body in the property editor and press Return."""
    ribbon.show_property_view()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, name)
    settle(1500)
    editor = widgets("propertyEditorData")[0]
    tabs = editor.parent()
    while not isinstance(tabs, live.QtWidgets.QTabWidget):
        tabs = tabs.parent()
    tabs.setCurrentWidget(editor)
    model = _qt_live.view_model(editor)

    def rows(parent, title):
        for row in range(model.rowCount(parent)):
            index = model.index(row, 0, parent)
            if model.data(index, live.QtCore.Qt.DisplayRole) == title:
                yield index
            yield from rows(index, title)

    cell = live.QtCore.QModelIndex()
    for title in ("Placement", "Position", "x"):
        cell = next(rows(cell, title))
        editor.expand(cell)
    cell = cell.siblingAtColumn(1)
    editor.setCurrentIndex(cell)
    editor.activated.emit(cell)
    settle(300)
    spin = editor.indexWidget(cell)
    spin = spin if hasattr(spin, "selectAll") else spin.findChild(live.QtWidgets.QAbstractSpinBox)
    spin.setFocus()
    spin.selectAll()
    live.QtTest.QTest.keyClicks(spin, "%g mm" % value)
    live.QtTest.QTest.keyClick(spin, live.QtCore.Qt.Key_Return)
    settle(1500)


start, undo = low(), doc.UndoCount
in_property_editor(100.0)
check(low()[0] == start[0] + 100, "100 for X in the property editor: the body moves", low())
box.touch()
doc.recompute()
check(low()[0] == start[0] + 100, "it stays there after a rebuild", low())
check(doc.UndoCount == undo + 1, "one undo step", doc.UndoCount - undo)
doc.undo()
settle(500)
check(low() == start, "undo brings it back", low())

other = doc.addObject("Part::Mirroring", "Other")
other.Source, other.Normal = box, App.Vector(1, 0, 0)
doc.recompute()
start = low()
in_property_editor(300.0)
said = NOTICES.items[-1].text if NOTICES.items else ""
check(low() == start and "Other" in said, "a shared original: put back at once and said in the notices", (low(), said))
live.finish("move_direct_result")
