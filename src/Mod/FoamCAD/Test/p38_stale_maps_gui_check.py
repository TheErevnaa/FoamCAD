# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-14 / F-10-17 / F-10-18 (Distribution/gui_evidence.py): a Curvature Map, Draft Analysis, Deviation map or Clearance
line left on screen never shows the values of an older shape: after an edit it is that of a fresh analysis, is marked out of date,
or is gone. Focus on faces holds after an edit of its part, and deleting the part brings the other bodies back."""
import faulthandler
import os
import sys
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtGui, QtWidgets

WATCHDOG = open(os.path.join(tempfile.gettempdir(), "p38_stale_maps_gui_check.watchdog.txt"), "w")  # noqa: SIM115
faulthandler.dump_traceback_later(220, exit=True, file=WATCHDOG)  # ends this FoamCAD only
FAILED = []
WORK = tempfile.mkdtemp(prefix="p38-maps-")


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def check(label, ok, detail=""):
    if not ok:
        FAILED.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def picture(doc, name):
    path = os.path.join(WORK, name + ".png")
    FoamGui.getDocument(doc.Name).activeView().saveImage(path, 300, 300, "White")
    return QtGui.QImage(path)


def differing(one, two):
    """Share in percent of sampled pixels that differ clearly."""
    count = total = 0
    for x in range(0, 300, 5):
        for y in range(0, 300, 5):
            a, b = one.pixelColor(x, y), two.pixelColor(x, y)
            total += 1
            count += max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue())) > 60
    return 100.0 * count / total


def analyse(command, doc, *names):
    FoamGui.Selection.clearSelection()
    for name in names or ("C",):
        FoamGui.Selection.addSelection(doc.Name, name)
    wait(0.5)
    FoamGui.runCommand(command)
    wait(3)
    for button in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractButton):
        if button.isVisible() and button.text().replace("&", "") == "Done":
            button.click()
            break
    FoamGui.Selection.clearSelection()
    wait(2)


def cone(name, top):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    c = doc.addObject("Part::Cone", "C")
    c.Radius1, c.Radius2, c.Height = 10, top, 30
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).activeView()
    view.viewFront()
    wait(1)
    view.fitAll()
    wait(1)
    return doc


def one(command):
    title = command[8:]
    fresh_doc = cone("Fresh" + title, 1)
    plain = picture(fresh_doc, title + "plain")
    analyse(command, fresh_doc)
    fresh = picture(fresh_doc, title + "fresh")
    check(title + ": control, the map is on the picture", differing(plain, fresh) > 3, "%.1f %%" % differing(plain, fresh))
    FoamApp.closeDocument(fresh_doc.Name)
    doc = cone("Edit" + title, 9.99)
    analyse(command, doc)
    doc.openTransaction("edit")
    doc.C.Radius2 = 1
    doc.recompute()
    doc.commitTransaction()
    wait(6)
    now = picture(doc, title + "edited")
    # a mark in words is allowed instead: any visible label that says so
    marked = any("out of date" in w.text().lower() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QLabel)
                 if w.isVisible())
    FoamGui.Selection.clearSelection()
    analyse(command, doc)
    again = picture(doc, title + "again")
    if differing(again, plain) < 1.5:  # the command took the old map off: once more
        analyse(command, doc)
        again = picture(doc, title + "again")
    check(title + ": control, analysed again it is the fresh map", differing(again, fresh) < 1.5,
          "%.1f %%" % differing(again, fresh))
    old = min(differing(now, fresh), differing(now, plain))
    check(title + ": after an edit no old values without a mark", old < 1.5 or marked,
          "%.1f %% differ from a fresh map, %.1f %% from no map" % (differing(now, fresh), differing(now, plain)))
    FoamApp.closeDocument(doc.Name)


def deviation():
    from pivy import coin

    from Gui import deviation_map

    doc = FoamApp.newDocument("EditDeviation")
    doc.UndoMode = 1
    box, ref = doc.addObject("Part::Box", "B"), doc.addObject("Part::Feature", "R")
    box.Length, box.Width, box.Height = 40, 30, 20
    import Part

    points = [(-5, -5, 20.0), (45, -5, 20.5), (45, 35, 20.5), (-5, 35, 20.0), (-5, -5, 20.0)]
    ref.Shape = Part.Face(Part.makePolygon([FoamApp.Vector(*p) for p in points]))
    doc.recompute()
    wait(1)

    def colours():
        if not deviation_map.shown(doc.Name):
            return []
        node = deviation_map._SHOWN.get(doc.Name)[0][1]
        found = [node.getChild(i) for i in range(node.getNumChildren())]
        return [tuple(round(c, 2) for c in v.getValue()) for n in found if n.isOfType(coin.SoMaterial.getClassTypeId())
                for v in n.diffuseColor.getValues()]

    def start():
        FoamGui.Selection.clearSelection()
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.BoundBox.ZMin > box.Height.Value - 1e-6)
        FoamGui.Selection.addSelection(doc.Name, "B", "Face%d" % top)
        FoamGui.Selection.addSelection(doc.Name, "R", "Face1")
        wait(0.5)
        FoamGui.runCommand("FoamCAD_SurfaceDeviation", 0)
        end = time.monotonic() + 20
        while not colours() and time.monotonic() < end:
            wait(0.1)
        wait(1)

    start()
    first = colours()
    check("Deviation: control, the map is shown", bool(first), sorted(set(first)))
    doc.openTransaction("edit")
    box.Height = 22  # now above the reference
    doc.recompute()
    doc.commitTransaction()
    wait(5)
    now = colours()
    marked = any("out of date" in w.text().lower() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QLabel)
                 if w.isVisible())
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if dock is not None:
        dock.close()
    wait(1)
    deviation_map.clear(doc.Name)
    start()
    fresh = colours()
    check("Deviation: control, a fresh map differs from the first", bool(fresh) and fresh != first, sorted(set(fresh)))
    check("Deviation: after an edit no old values without a mark", not now or now == fresh or marked,
          "the same as before the edit" if now == first else "changed")
    FoamApp.closeDocument(doc.Name)


def clearance():
    from pivy import coin

    doc = FoamApp.newDocument("Clear38")
    doc.UndoMode = 1
    for name, x in (("C", 0), ("D", 60)):
        doc.addObject("Part::Box", name).Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    wait(1)

    def line():
        """The x values between which the clearance line is drawn, or None."""
        search = coin.SoSearchAction()
        search.setName("FoamCADAnalysisLines")
        search.setSearchingAll(True)
        search.apply(FoamGui.getDocument(doc.Name).activeView().getSceneGraph())
        if search.getPath() is None:
            return None
        group = search.getPath().getTail()
        points = [q for i in range(group.getNumChildren()) for n in [group.getChild(i)]
                  if n.isOfType(coin.SoCoordinate3.getClassTypeId()) for q in n.point.getValues()]
        return (round(min(q[0] for q in points)), round(max(q[0] for q in points))) if points else None

    analyse("FoamCAD_Clearance", doc, "C", "D")
    check("Clearance: control, the line runs from body to body", line() == (10, 60), line())
    doc.openTransaction("move")
    doc.D.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation())
    doc.recompute()
    doc.commitTransaction()
    wait(5)
    marked = any("out of date" in w.text().lower() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QLabel)
                 if w.isVisible())
    check("Clearance: after a move no old line without a mark", line() in (None, (10, 100)) or marked, line())
    FoamApp.closeDocument(doc.Name)


def focus():
    from Gui import face_focus

    doc = FoamApp.newDocument("Focus38")
    doc.UndoMode = 1
    for name, x in (("A", 0), ("B", 50)):
        o = doc.addObject("Part::Box", name)
        o.Length = o.Width = o.Height = 30
        o.Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).activeView()
    view.viewIsometric()
    wait(1)
    view.fitAll()
    wait(1)

    def start():
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "A", "Face6")
        FoamGui.runCommand("FoamCAD_FocusFaces")
        wait(2)
        FoamGui.Selection.clearSelection()
        wait(0.5)

    plain = picture(doc, "focus-plain")
    start()
    check("Focus: control, the view shows less", differing(plain, picture(doc, "focus-on")) > 5)
    doc.openTransaction("edit")
    doc.A.Length = 45
    doc.recompute()
    doc.commitTransaction()
    wait(3)
    now, still = picture(doc, "focus-edited"), face_focus.active()
    FoamGui.runCommand("FoamCAD_ExitFocus")
    wait(2)
    whole = picture(doc, "focus-exit")
    start()
    want = picture(doc, "focus-again") if still else whole
    check("Focus: after an edit the view is what the focus says", differing(now, want) < 1.5,
          "%.1f %% differ, focus %s" % (differing(now, want), "on" if still else "off"))
    doc.openTransaction("delete")
    doc.removeObject("A")
    doc.commitTransaction()
    wait(3)
    now = picture(doc, "focus-deleted")
    face_focus._STATE.exit_focus()
    doc.B.touch()
    doc.recompute()
    wait(2)
    want = picture(doc, "focus-b")
    check("Focus: its part deleted, the other body is shown", differing(now, want) < 1.5,
          "%.1f %% differ" % differing(now, want))
    FoamApp.closeDocument(doc.Name)


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    for command in ("FoamCAD_CurvatureMap", "FoamCAD_DraftAnalysis"):
        try:
            one(command)
        except Exception:
            check(command + " runs to its end", False, traceback.format_exc()[-600:])
    for part in (deviation, clearance, focus):
        try:
            part()
        except Exception:
            check(part.__name__ + " runs to its end", False, traceback.format_exc()[-600:])
    faulthandler.cancel_dump_traceback_later()
    print("P38 STALE MAPS: %d failed" % len(FAILED), flush=True)
    return 1 if FAILED else 0


sys.exit(main())
