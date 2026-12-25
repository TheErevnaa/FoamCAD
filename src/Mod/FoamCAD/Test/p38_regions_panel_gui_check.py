# SPDX-License-Identifier: LGPL-2.1-or-later
"""The open Named Regions panel shows a region as soon as another tool has made, renamed or removed it (F-11-16).
Cap All Openings run a second time from the ribbon keeps one fluid and the names of its openings (F-11-9).

Run: Distribution/gui_evidence.py --script Test/p38_regions_panel_gui_check.py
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

from Gui import options_host, panel  # noqa: E402
from Gui.commands import invoke, session  # noqa: E402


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


def shown():
    """The names in the panel's Surfaces table."""
    table = docks("FoamCADNamedRegions")[0]._foamcad_tables["Surfaces"]
    texts = [table.item(r, c).text() for r in range(table.rowCount()) for c in range(table.columnCount()) if table.item(r, c)]
    return sorted({t for t in texts if t in ("Inlet", "Outlet", "Lid", "Intake")})


def name_with_tool(text, face):
    Gui.Selection.clearSelection()
    options_host.launched(True)
    Gui.runCommand("FoamCAD_NameSurface", 0)
    settle()
    Gui.Selection.addSelection(App.ActiveDocument.Name, "Box", face)
    settle()
    field = next(d for d in docks("FoamCADOptions") if getattr(d, "_foamcad_tool_id", "") == "Name Surface")._foamcad_fields["name"][0]
    field.setFocus()
    field.selectAll()
    QtTest.QTest.keyClicks(field, text)
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
    settle(2)


def made(doc):
    return sorted(row["display_name"] for row in session(doc).named_regions())


def run():
    doc = App.newDocument("Panel")
    doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(30, 20, 10)
    doc.recompute()
    settle()
    panel.show_named_regions_panel()
    settle()
    check("control: the panel is open and empty", shown() == [], shown())
    name_with_tool("Inlet", "Face1")
    check("control: Name Surface made the region", made(doc) == ["Inlet"], made(doc))
    check("F-11-16 the open panel shows it", shown() == ["Inlet"], shown())
    name_with_tool("Outlet", "Face2")
    check("F-11-16 and the second one", shown() == ["Inlet", "Outlet"], shown())
    resolve(invoke("SEM.SURFACE.CREATE", name="Lid", role="wall", members=["Box.Face6"]))
    settle(2)
    check("F-11-16 and one made by another command", "Lid" in shown(), shown())
    doc.undo()
    settle(2)
    check("control: undo takes the last one off the panel", "Lid" not in shown(), shown())
    panel.show_named_regions_panel()
    settle(2)
    check("control: Named Regions run again shows them", shown() == ["Inlet", "Outlet"], shown())


def cap_all():
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(App.ActiveDocument.Name, "Pipe")
    options_host.launched(True)
    Gui.runCommand("FoamCAD_CapAllOpenings", 0)
    settle()
    next(d for d in docks("FoamCADOptions") if getattr(d, "_foamcad_tool_id", "") == "Cap All Openings")._foamcad_apply()
    settle(3)


def state(doc):
    return [round(o.Shape.Volume) for o in doc.Objects if o.Name.startswith("Fluid") and o.Shape.Solids], made(doc)


def twice():
    doc = App.newDocument("Pipe")
    pipe = doc.addObject("Part::Feature", "Pipe")
    pipe.Shape = Part.makeCylinder(20, 100).cut(Part.makeCylinder(15, 100))
    doc.recompute()
    settle()
    panel.show_named_regions_panel()
    cap_all()
    openings = [n for n in made(doc) if "Opening" in n]
    check("control: Cap All made the fluid and named two openings", len(openings) == 2, made(doc))
    region = next(row["sem_id"] for row in session(doc).named_regions() if row["display_name"] == openings[0])
    resolve(invoke("SEM.RENAME.DISPLAY", region=region, name="Intake"))
    settle(2)
    check("F-11-16 the panel shows the new name", shown() == ["Intake"], shown())
    pipe.Shape = Part.makeCylinder(20, 160).cut(Part.makeCylinder(15, 160))
    doc.recompute()
    settle()
    cap_all()
    fluids = [o for o in doc.Objects if o.Name.startswith("Fluid") and o.Shape.Solids]
    check("F-11-9 Cap All again on the longer pipe: one fluid that fills it", len(fluids) == 1 and
          abs(fluids[0].Shape.Volume - 113097.3) < 1, [(o.Name, o.Shape.Volume) for o in fluids])
    check("F-11-9 the openings kept their names, none is there twice",
          [n for n in made(doc) if n != "Fluid"] == sorted(["Intake", openings[1]]), made(doc))
    check("F-11-9 and the panel shows them", shown() == ["Intake"], shown())
    doc.undo()
    settle(2)
    names = sorted(["Fluid", "Intake", openings[1]])
    check("F-11-9 one undo brings the short fluid back", state(doc) == ([70686], names), state(doc))
    doc.redo()
    settle(2)
    check("F-11-9 redo brings the long one", state(doc) == ([113097], names), state(doc))
    path = os.path.join(tempfile.mkdtemp(), "again.foamcad")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    settle()
    doc = App.openDocument(path)
    settle(2)
    check("F-11-9 saved and opened", state(doc) == ([113097], names), state(doc))
    doc.Pipe.Shape = Part.makeCylinder(20, 100).cut(Part.makeCylinder(15, 100))
    doc.recompute()
    settle()
    cap_all()
    check("F-11-9 again in the opened file", state(doc) == ([70686], names), state(doc))


threading.Thread(target=end_itself, daemon=True).start()
try:
    run()
    twice()
except Exception:  # noqa: BLE001
    check("ran to its end", False, traceback.format_exc()[-900:])
for _name in list(App.listDocuments()):
    App.closeDocument(_name)
