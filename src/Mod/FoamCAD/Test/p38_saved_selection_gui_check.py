# SPDX-License-Identifier: LGPL-2.1-or-later
"""A selection saved with Save Selection is selected in the view by a click on its row (F-11-23).

Run: Distribution/gui_evidence.py --script Test/p38_saved_selection_gui_check.py
"""
import os
import sys
import tempfile
import threading
import time
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, os.path.join(App.getHomePath(), "Mod", "FoamCAD", "Test"))
from job_wait import resolve, wait_idle  # noqa: E402

from Gui import options_host, panel, structure  # noqa: E402
from Gui.commands import invoke, session  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)


def end_itself():
    time.sleep(240)
    print("[FAIL] ended by itself", flush=True)
    os._exit(9)


def settle(seconds=1.0):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    wait_idle()


def docks(name):
    return [d for d in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget) if d.objectName() == name and d.isVisible()]


def at():
    """Where the faces stand that are selected in the view."""
    return sorted((s.Object.Name, round(face.CenterOfMass.x, 3)) for s in Gui.Selection.getSelectionEx()
                  for face in s.SubObjects)


def clicked():
    """The faces selected by a click on the row "ends" under Selection Sets."""
    panel.show_named_regions_panel()
    settle()
    Gui.Selection.clearSelection()
    dock = docks("FoamCADNamedRegions")[0]
    table = dock._foamcad_tables["Selection Sets"]
    tabs = next(t for t in dock.findChildren(QtWidgets.QTabWidget) if t.indexOf(table) >= 0)
    tabs.setCurrentWidget(table)
    settle()
    table.clearSelection()
    item = next(table.item(r, 0) for r in range(table.rowCount()) if table._foamcad_rows[r]["display_name"] == "ends")
    QtTest.QTest.mouseClick(table.viewport(), QtCore.Qt.LeftButton, pos=table.visualItemRect(item).center())
    settle()
    return at()


def run():
    doc = App.newDocument("Saved")
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(100, 60, 40)
    doc.recompute()
    settle()
    faces = ["Face%d" % i for i, f in enumerate(doc.Block.Shape.Faces, 1) if abs(f.CenterOfMass.x - 50) > 1]
    for face in faces:
        Gui.Selection.addSelection(doc.Name, "Block", face)
    options_host.launched(True)
    Gui.runCommand("FoamCAD_SaveSelection", 0)
    settle()
    form = next(d for d in docks("FoamCADOptions") if getattr(d, "_foamcad_tool_id", "") == "SaveSelection")
    field = form._foamcad_fields["name"][0]
    field.setFocus()
    QtTest.QTest.keyClicks(field, "ends")
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
    settle(2)
    check("control: saved", [r["display_name"] for r in session(doc).selection_sets()] == ["ends"])
    ends = [("Block", 0), ("Block", 100)]
    got = clicked()
    check("a click on the row selects its faces", got == ends, got)

    left = next(i for i, f in enumerate(doc.Block.Shape.Faces, 1) if abs(f.CenterOfMass.x) < 1e-6)
    resolve(invoke("DIRECT.PULL.PLANAR", base="Block", faces=[left], distance=Quantity(10.0, "mm")))
    settle(2)
    got = clicked()
    check("after a pull: the same two faces", [x for _n, x in got] == [-10, 100], got)
    doc.undo()
    settle(2)
    got = clicked()
    check("undone: where they were", got == ends, got)

    Gui.Selection.clearSelection()
    record = next(r for _t, r in structure.group_rows([], session(doc).selection_sets()))
    item = QtWidgets.QListWidgetItem("ends")
    item.setData(QtCore.Qt.UserRole, record)
    structure._group_chosen(item)
    settle()
    check("the Groups list selects them too", at() == ends, at())

    path = os.path.join(tempfile.mkdtemp(), "saved.foamcad")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    settle()
    App.openDocument(path)
    settle(2)
    got = clicked()
    check("saved and reopened: a click selects them", got == ends, got)


threading.Thread(target=end_itself, daemon=True).start()
try:
    run()
except Exception:  # noqa: BLE001
    check("ran to its end", False, traceback.format_exc()[-900:])
for _name in list(App.listDocuments()):
    App.closeDocument(_name)
