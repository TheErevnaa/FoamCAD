# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-6 / F-10-8 / F-10-16 (Distribution/gui_evidence.py): the filled caps of a section and the live Measure reading
follow the model after a resize, undo, redo, move, hide, new body and delete; a plane of the Section Planes dialog cuts the caps too."""
import faulthandler
import os
import sys
import tempfile
import time

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtWidgets

WATCHDOG = open(os.path.join(tempfile.gettempdir(), "p38_display_follows_model_gui_check.watchdog.txt"), "w")  # noqa: SIM115
faulthandler.dump_traceback_later(200, exit=True, file=WATCHDOG)  # ends this FoamCAD only
FAILED = []


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def check(label, ok, detail=""):
    if not ok:
        FAILED.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def box(doc, name, x, y=0, size=20):
    o = doc.addObject("Part::Box", name)
    o.Length = o.Width = o.Height = size
    o.Placement.Base = FoamApp.Vector(x, y, 0)
    return o


def edit(doc, change):
    doc.openTransaction("edit")
    change()
    doc.recompute()
    doc.commitTransaction()


def put(obj, x, y):
    return lambda: setattr(obj, "Placement", FoamApp.Placement(FoamApp.Vector(x, y, 0), FoamApp.Rotation()))


def section(window):
    doc = FoamApp.newDocument("Caps38")
    doc.UndoMode = 1
    a, b = box(doc, "A", 0), box(doc, "B", 60)
    doc.recompute()
    FoamGui.Selection.clearSelection()
    FoamGui.runCommand("FoamCAD_SectionPanel")
    wait(2)
    dock = next(d for d in window.findChildren(QtWidgets.QDockWidget) if hasattr(d, "_foamcad_cap"))
    axis = dock._foamcad_axis
    axis.setCurrentIndex(next(i for i in range(axis.count()) if "Z" in axis.itemText(i)))
    dock._foamcad_offset.setValue(10)

    def spans(points):
        return tuple(round(f(p[k] for p in points)) for k in (0, 1) for f in (min, max))

    def follows(label):
        wait(1.5)
        end = time.monotonic() + 15
        while getattr(dock, "_foamcad_cap_job", False) and time.monotonic() < end:
            wait(0.1)
        shown = sorted(spans(n.getChild(2).point.getValues()) for n in dock._foamcad_cap_nodes)
        want = sorted((round(q.XMin), round(q.XMax), round(q.YMin), round(q.YMax))
                      for q in (o.Shape.BoundBox for o in doc.Objects if o.ViewObject.Visibility and hasattr(o, "Shape")
                                and o.Shape.Solids) if q.ZMin < 10 < q.ZMax)
        check("caps: " + label, shown == want, "shown %s want %s" % (shown, want))

    follows("control, a new section")
    edit(doc, lambda: setattr(a, "Length", 40))
    follows("a body is resized")
    FoamGui.runCommand("Std_Undo")
    follows("undo")
    FoamGui.runCommand("Std_Redo")
    follows("redo")
    edit(doc, put(b, 60, 40))
    follows("a body is moved")
    b.ViewObject.Visibility = False
    follows("a body is hidden")
    b.ViewObject.Visibility = True
    follows("it is shown again")
    edit(doc, lambda: box(doc, "C", 0, 60))
    follows("a body is added")
    edit(doc, lambda: doc.removeObject("B"))
    follows("a body is deleted")
    other = FoamApp.newDocument("Other38")
    box(other, "X", 100, 0, 30)
    other.recompute()
    wait(1)
    dock._foamcad_offset.setValue(12)
    wait(2.5)
    shown = [spans(n.getChild(2).point.getValues()) for n in dock._foamcad_cap_nodes]
    check("caps: a body of another document is not capped in this section", (100, 130, 0, 30) not in shown, shown)
    dock.close()
    wait(0.5)
    graph = FoamGui.ActiveDocument.ActiveView.getSceneGraph()

    def clipped():
        return "ClipPlaneManip" in [graph.getChild(i).getTypeId().getName().getString()
                                    for i in range(graph.getNumChildren())]

    check("panel: control, closed, nothing is clipped", not clipped())
    FoamGui.runCommand("FoamCAD_SectionPanel")
    wait(1)
    check("panel: it comes back with the clipping on", dock.isVisible() and clipped())
    dock.close()
    wait(0.5)
    for d in (other, doc):
        FoamApp.closeDocument(d.Name)


def second_plane(window):
    """Seen from above, half of a cap is gone when a plane of the Section Planes dialog cuts the body in halves."""
    from pivy import coin

    from Gui.view_tools import _clipping_dialogs

    doc = FoamApp.newDocument("Planes38")
    box(doc, "A", 0, 0, 40)
    doc.recompute()
    FoamGui.runCommand("FoamCAD_SectionPanel")
    wait(2)
    dock = next(d for d in window.findChildren(QtWidgets.QDockWidget) if hasattr(d, "_foamcad_cap"))
    dock._foamcad_offset.setValue(20)
    view = FoamGui.ActiveDocument.ActiveView
    view.viewTop()
    wait(1)
    view.fitAll()
    wait(3)

    def drawn():
        path = os.path.join(tempfile.mkdtemp(prefix="p38-planes-"), "x.png")
        view.saveImage(path, 300, 300, "White")
        image = QtGui.QImage(path)
        return sum(image.pixelColor(x, y).lightness() < 235 for x in range(0, 300, 5) for y in range(0, 300, 5))

    whole = drawn()
    FoamGui.Command.get("Std_ToggleClipPlane").getAction()[0].trigger()
    wait(4)
    graph = view.getSceneGraph()
    planes = [n for n in (graph.getChild(i) for i in range(graph.getNumChildren()))
              if n.getTypeId() == coin.SoClipPlane.getClassTypeId()]
    check("second plane: control, the cap is drawn, the dialog has its planes", whole > 100 and len(planes) == 4,
          "%s %s" % (whole, len(planes)))
    planes[0].plane.setValue(coin.SbPlane(coin.SbVec3f(1, 0, 0), 20.0))
    planes[0].on.setValue(True)
    wait(1)
    half = drawn()
    check("second plane: the cap is cut like the body", 0.4 * whole < half < 0.6 * whole, "%s of %s" % (half, whole))
    for dialog in _clipping_dialogs(window, QtWidgets):
        dialog.reject()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)  # a script's loop leaves them
    wait(4)
    check("second plane: the dialog closed, the cap is whole", drawn() == whole, drawn())
    dock.close()
    FoamApp.closeDocument(doc.Name)


def measure(window):
    doc = FoamApp.newDocument("Live38")
    doc.UndoMode = 1
    a, b = box(doc, "A", 0, 0, 10), box(doc, "B", 30, 0, 10)
    doc.recompute()
    wait(1)
    FoamGui.runCommand("FoamCAD_Measure")
    wait(2)
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, "A")
    FoamGui.Selection.addSelection(doc.Name, "B")

    def follows(label):
        wait(1.5)
        shown = [w.text() for g in window.findChildren(QtWidgets.QGroupBox, "FoamCADMeasureReading") if g.isVisible()
                 for w in g.findChildren(QtWidgets.QLabel) if w.isVisible()
                 and w.objectName().startswith("FoamCADMeasureValue")]
        want = "%.2f mm" % a.Shape.distToShape(b.Shape)[0]
        check("reading: " + label, bool(shown) and shown[0] == want, "shown %s want %s" % (shown[:1], want))

    follows("control, two new picks")
    edit(doc, put(b, 100, 0))
    follows("a body is moved")
    FoamGui.runCommand("Std_Undo")
    follows("undo")
    FoamGui.runCommand("Std_Redo")
    follows("redo")
    edit(doc, lambda: setattr(a, "Length", 25))
    follows("a body is resized")
    FoamApp.closeDocument(doc.Name)


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    section(FoamGui.getMainWindow())
    second_plane(FoamGui.getMainWindow())
    measure(FoamGui.getMainWindow())
    faulthandler.cancel_dump_traceback_later()
    print("P38 DISPLAY FOLLOWS MODEL: %d failed" % len(FAILED), flush=True)
    return 1 if FAILED else 0


sys.exit(main())
