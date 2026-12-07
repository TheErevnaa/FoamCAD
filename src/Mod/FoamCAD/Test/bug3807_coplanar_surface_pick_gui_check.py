# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3807: a surface lying in a body face's plane is picked by a plain click on it.

w2-sketch-b / BP1: a surface coplanar with a body face could be picked only through z-fight luck or Alt+click.
Live: a 20 mm box and a 10 x 10 surface (Part::Plane) lying on its top face. In the top and iso views a plain click
(input_pointer, events sent to the view) at points on the shared area selects the surface; a click on the box's
top face beside the surface still selects the box's face, and a click on the box's side still selects the box.

Run: python Distribution/gui_evidence.py --script Test/bug3807_coplanar_surface_pick_gui_check.py
"""
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import input_tools  # noqa: E402

failed = []
V = App.Vector


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms):
    QtTest.QTest.qWait(ms)


def click(doc, world):
    sequence = input_tools._pointer(doc, {"action": "click", "point": [world.x, world.y, world.z]})
    end = time.time() + 10.0
    app = QtWidgets.QApplication.instance()
    while not sequence._done.is_set() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    settle(700)  # past the double-click interval, so the next click is a new single click


def picked():
    return [(e.Object.Name, tuple(e.SubElementNames)) for e in Gui.Selection.getSelectionEx()]


def hits(view, world):
    x, y = view.getPointOnViewport(world)
    return [(i.get("Object"), i.get("Component") or i.get("SubName"), round(float(i.get("z", 0)), 4))
            for i in (view.getObjectsInfo((int(x), int(y))) or ())]


doc = App.newDocument("Bug3807Coplanar")
box = doc.addObject("Part::Box", "Box")
box.Length = box.Width = box.Height = 20
sheet = doc.addObject("Part::Plane", "Sheet")
sheet.Length = sheet.Width = 10
sheet.Placement.Base = V(5, 5, 20)
doc.recompute()
view = Gui.activeDocument().activeView()
inside = [V(5 + 2.5 * i, 5 + 2.5 * j, 20) for i in (1, 2, 3) for j in (1, 2, 3)]
for name in ("viewTop", "viewAxonometric"):
    getattr(view, name)()
    view.fitAll()
    settle(600)
    results = []
    for point in inside:
        Gui.Selection.clearSelection()
        click(doc, point)
        results.append(picked())
    print("   %s: hits at the centre %r" % (name, hits(view, inside[4])), flush=True)
    sheet_hits = sum(1 for r in results if r and r[0][0] == "Sheet")
    check(sheet_hits == len(inside), "%s: a plain click on the shared area selects the surface (%d/%d)"
          % (name, sheet_hits, len(inside)), results)
    Gui.Selection.clearSelection()
    click(doc, V(2, 2, 20))
    check(picked() == [("Box", ("Face6",))], "%s: the box's top face beside the surface is still the box's"
          % name, picked())
    Gui.Selection.clearSelection()
    if name == "viewAxonometric":
        click(doc, V(10, 0, 10))
        check(picked() and picked()[0][0] == "Box", "%s: the box's side is still the box's" % name, picked())
    Gui.Selection.clearSelection()

App.closeDocument(doc.Name)
print("BUG-3807 COPLANAR: %s failures" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
