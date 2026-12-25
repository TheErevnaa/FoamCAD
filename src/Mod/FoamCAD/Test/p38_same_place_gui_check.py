# SPDX-License-Identifier: LGPL-2.1-or-later
"""A mapping accepted in the Named Regions panel stays accepted when the next face is named, with a second body in the
same place in the model (F-11-25).

Run: Distribution/gui_evidence.py --script Test/p38_same_place_gui_check.py
"""
import os
import sys
import threading
import time
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, os.path.join(App.getHomePath(), "Mod", "FoamCAD", "Test"))
from job_wait import wait_idle  # noqa: E402

from Gui import options_host, panel  # noqa: E402
from Gui.commands import session  # noqa: E402
from foamcad.semantic.region import ReviewState  # noqa: E402


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)


def end_itself():
    time.sleep(120)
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


def name_with_tool(text, face):
    Gui.Selection.clearSelection()
    options_host.launched(True)
    Gui.runCommand("FoamCAD_NameSurface", 0)
    settle()
    Gui.Selection.addSelection(App.ActiveDocument.Name, "Block", face)
    settle()
    field = next(d for d in docks("FoamCADOptions") if getattr(d, "_foamcad_tool_id", "") == "Name Surface")._foamcad_fields["name"][0]
    field.setFocus()
    field.selectAll()
    QtTest.QTest.keyClicks(field, text)
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
    settle(2)


def rows():
    """{name: review state} of the panel's Surfaces table, read anew."""
    panel.show_named_regions_panel()
    settle()
    table = docks("FoamCADNamedRegions")[0]._foamcad_tables["Surfaces"]
    return {row["display_name"]: row["review_state"] for row in table._foamcad_rows}


def run():
    doc = App.newDocument("Same")
    shape = Part.makeBox(200, 100, 100).cut(Part.makeCylinder(15, 200, App.Vector(50, -50, 50), App.Vector(0, 1, 0)))
    doc.addObject("Part::Feature", "Block").Shape = shape
    doc.addObject("Part::Feature", "Variant").Shape = Part.makeBox(300, 100, 100)
    doc.Variant.ViewObject.hide()
    doc.recompute()
    settle()
    panel.show_named_regions_panel()
    settle()
    inlet = next("Face%d" % i for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.x) < 1e-6)
    top = next("Face%d" % i for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.z - 100) < 1e-6)
    floor = next("Face%d" % i for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.z) < 1e-6)
    name_with_tool("Inlet", inlet)
    name_with_tool("Lid", top)
    check("a second face named: nothing goes to review", rows() == {"Inlet": "unreviewed", "Lid": "unreviewed"}, rows())
    table_of = session(doc)._regions
    region = next(r for r in table_of.regions.values() if r.export_name.lower() == "inlet")
    region.review_state = ReviewState.PENDING_REVIEW  # as a file of 1.1.6 has it
    panel.show_named_regions_panel()
    settle()
    dock = docks("FoamCADNamedRegions")[0]
    tables = dock._foamcad_tables
    table = tables["Surfaces"]
    tabs = next(t for t in dock.findChildren(QtWidgets.QTabWidget) if t.indexOf(table) >= 0)
    tabs.setCurrentWidget(table)
    check("control: Inlet waits for a review", rows().get("Inlet") == "pending_review", rows())
    table.selectRow(next(i for i, row in enumerate(table._foamcad_rows) if row["display_name"] == "Inlet"))
    settle()
    dock.findChild(QtWidgets.QPushButton, "FoamCADRegionsAcceptMapping").click()
    settle(2)
    check("Accept Mapping accepts it", rows().get("Inlet") == "reviewed_ok", rows())
    name_with_tool("Outlet", floor)
    check("one more face named: still accepted, nothing to review",
          rows() == {"Inlet": "reviewed_ok", "Lid": "unreviewed", "Outlet": "unreviewed"}, rows())
    doc.undo()
    settle(2)
    check("undone: still accepted", rows() == {"Inlet": "reviewed_ok", "Lid": "unreviewed"}, rows())


threading.Thread(target=end_itself, daemon=True).start()
try:
    run()
except Exception:  # noqa: BLE001
    check("ran to its end", False, traceback.format_exc()[-900:])
for _name in list(App.listDocuments()):
    App.closeDocument(_name)
