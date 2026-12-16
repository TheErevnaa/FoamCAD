# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check (BUG-2892): Select All leaves origins, axes, planes and datums out.

A PartDesign Body with one AdditiveBox, a Part box and a top-level datum plane. Select All is run from the Design
ribbon button and with Ctrl+A in the 3D view. Native select-all maps the Body's children to sub paths of the Body
("Origin.X_Axis."); none of them may stay selected, the box and the Part box must.

    python Distribution/gui_evidence.py --script Test/d1_select_all_gui_check.py
"""
import os
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

from Gui.selection_tools import is_datum_type

out = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "d1_select_all"
out.mkdir(parents=True, exist_ok=True)


def object_path(subname):
    """The object part of a sub path ("Origin.X_Axis." of "Origin.X_Axis.Edge1")."""
    text = str(subname or "")
    return text[:text.rfind(".") + 1] if "." in text else ""


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)


def selected_paths():
    """(object name, sub path, resolved type) for everything selected."""
    rows = []
    for entry in Gui.Selection.getSelectionEx("", 0):
        subs = tuple(entry.SubElementNames or ()) or ("",)
        for sub in subs:
            path = object_path(sub)
            target = entry.Object
            if path:
                found = entry.Object.getSubObject(path, retType=1)
                target = found[0] if isinstance(found, tuple) else found
            rows.append((entry.Object.Name, sub, getattr(target, "TypeId", "?")))
    return rows


def report(label, rows):
    datums = [r for r in rows if is_datum_type(r[2])]
    print("  %s: %d selected: %s" % (label, len(rows), ", ".join("%s/%s(%s)" % r for r in rows)), flush=True)
    check(not datums, "%s: no origin, axis, plane or datum stays selected (%d found: %s)"
          % (label, len(datums), ", ".join("%s/%s" % r[:2] for r in datums)))
    names = {r[0] + "/" + r[1] for r in rows}
    check(any(r[2] == "PartDesign::AdditiveBox" for r in rows), "%s: the Body's box is selected" % label)
    check(any(r[0] == "Block" for r in rows), "%s: the Part box is selected (%s)" % (label, sorted(names)))
    check(not any(r[0] == "TopPlane" for r in rows), "%s: the top-level datum plane is not selected" % label)


def main():
    doc = App.newDocument("SelectAllDatums")
    body = doc.addObject("PartDesign::Body", "Body")
    box = body.newObject("PartDesign::AdditiveBox", "Box")
    block = doc.addObject("Part::Box", "Block")
    block.Placement.Base = App.Vector(30, 0, 0)
    plane = doc.addObject("Part::Plane", "Plane")  # a face, not a datum: it stays selectable
    plane.Placement.Base = App.Vector(-40, 0, 0)
    datum = doc.addObject("PartDesign::Plane", "TopPlane")
    doc.recompute()
    view = Gui.activeDocument().activeView()
    view.viewIsometric()
    view.fitAll()
    QtTest.QTest.qWait(300)
    check(datum is not None and is_datum_type(datum.TypeId), "fixture: a top-level datum plane exists")

    window = Gui.getMainWindow()
    button = window.findChild(QtWidgets.QAbstractButton, "FoamCADRibbon_FoamCAD_SelectAll")
    check(button is not None and button.isEnabled(), "the Design ribbon's Select All button is there and enabled")
    Gui.Selection.clearSelection()
    if button is not None:
        button.click()
    QtTest.QTest.qWait(400)
    report("ribbon Select All", selected_paths())
    window.grab().save(str(out / "select_all_ribbon.png"))

    Gui.Selection.clearSelection()
    QtTest.QTest.qWait(200)
    canvas = view.graphicsView().viewport()  # the widget the viewport keys are read on
    check(canvas is not None and canvas.isVisible(), "a 3D view canvas is shown")
    if canvas is not None:
        canvas.setFocus(QtCore.Qt.OtherFocusReason)
        QtTest.QTest.qWait(100)
        QtTest.QTest.keyClick(canvas, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.qWait(400)
        report("Ctrl+A in the 3D view", selected_paths())
        window.grab().save(str(out / "select_all_ctrl_a.png"))
    Gui.Selection.clearSelection()
    App.closeDocument(doc.Name)
    print("screenshots: %s" % out, flush=True)


if __name__ in ("__main__", "d1_select_all_gui_check") or globals().get("__spec__") is None:
    main()
