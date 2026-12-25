# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a shape that is still drawn after its object is deleted does no harm (PLAN-037 e, BUG-5070).

The nodes of deleted shapes, kept by somebody else, are drawn: no access violation, and the view draws on afterwards.
An object with "On Top When Selected" deleted while the selection tells its observers leaves nothing drawn on top.
Run: Distribution/gui_evidence.py --script Test/bug5070_deleted_shape_gui_check.py --json <out>
"""
import ctypes
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import FoamApp as App  # noqa: E402

COUNT = 1000


def draw(view, frames=3):
    from PySide6 import QtWidgets
    for _ in range(frames):
        view.redraw()
        QtWidgets.QApplication.processEvents()


def report():
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "Report view")
    return "".join(w.toPlainText() for w in dock.findChildren(QtWidgets.QTextEdit))


def red_points(view):
    """Points of the view's picture, every fourth pixel, that are red."""
    image = view.getViewer().grabFramebuffer()
    colours = (image.pixelColor(x, y) for x in range(0, image.width(), 4) for y in range(0, image.height(), 4))
    return sum(c.red() > 100 and c.green() < c.red() // 3 and c.blue() < c.red() // 3 for c in colours)


def deleted_nodes(_doc):
    import FoamGui
    doc = App.newDocument("Bug5070")
    doc.UndoMode = 0  # a deleted object is destroyed at once
    view = FoamGui.getDocument(doc.Name).ActiveView
    names = ["Gone%d" % i for i in range(COUNT)]
    for i, name in enumerate(names):
        box = doc.addObject("Part::Box", name)
        box.Placement.Base = App.Vector(15 * (i % 40), 15 * (i // 40), 0)
        box.ViewObject.ShapeColor = (1.0, 0.0, 0.0)
    doc.recompute()
    view.viewIsometric()
    view.fitAll()
    draw(view)
    held = [doc.getObject(name).ViewObject.RootNode for name in names]
    doc.abortSaveCopy("check")  # the copy for the workers has a fault of its own there (save_copy_deleted_object_native_check)
    for name in names:
        doc.removeObject(name)
    ctypes.CDLL("ucrtbase")._heapmin()  # the memory of the deleted display objects goes back to the system
    draw(view)
    empty = red_points(view)
    scene, before = view.getSceneGraph(), len(report())
    for node in held:
        scene.addChild(node)
    draw(view)
    drawn = red_points(view)
    for node in held:
        scene.removeChild(node)
    box = doc.addObject("Part::Box", "Red")
    box.ViewObject.ShapeColor = (1.0, 0.0, 0.0)
    box.Length = box.Width = box.Height = 100
    doc.recompute()
    view.fitAll()
    draw(view)
    out = report()[before:], empty, drawn, red_points(view)
    App.closeDocument(doc.Name)
    return out


def on_top(_doc):
    import FoamGui
    from pivy import coin
    doc = App.newDocument("Bug5070Top")
    view = FoamGui.getDocument(doc.Name).ActiveView
    out = {}

    def entries():
        search = coin.SoSearchAction()
        search.setName("GroupOnTopSel")
        search.setSearchingAll(True)
        search.apply(view.getSceneGraph())
        return search.getPath().getTail().getNumChildren()

    for name in ("Kept", "Gone"):
        doc.addObject("Part::Box", name)
        doc.recompute()
        doc.getObject(name).ViewObject.OnTopWhenSelected = "Enabled"

    class Deleter:
        def addSelection(self, _doc, name, _sub, _point):
            if name == "Gone" and doc.getObject("Gone"):
                out["both"] = entries()
                doc.removeObject("Gone")

    FoamGui.Selection.addSelection(doc.Name, "Kept", "Edge1")
    out["one"] = entries()
    watcher = Deleter()
    FoamGui.Selection.addObserver(watcher, 0)  # 0: told after the view
    try:
        FoamGui.Selection.addSelection(doc.Name, "Gone", "Edge1")
    finally:
        FoamGui.Selection.removeObserver(watcher)
    out["deleted"] = entries()
    draw(view)
    FoamGui.Selection.clearSelection()
    out["cleared"] = entries()
    App.closeDocument(doc.Name)
    return out


def scenario(live, lane):
    got = live.gui(on_top)
    lane.check(got.get("one") == 1 and got.get("both") == 2, "fixture: both boxes are drawn on top", got)
    lane.check(got.get("deleted") == 1, "the deleted box is not drawn on top, the other one still is", got)
    lane.check(got.get("cleared") == 0, "nothing is on top after the selection is cleared", got)
    said, empty, drawn, count = live.gui(deleted_nodes)
    print("red points: %d with the boxes deleted, %d with their nodes back, %d with a new box" % (empty, drawn, count))
    lane.check(empty < 20, "fixture: the deleted boxes are gone from the view", empty)
    lane.check(not any(word in said for word in ("violation", "could not draw", "Cyclic")),
               "the nodes of %d deleted boxes are drawn without a fault" % COUNT, said[-400:])
    lane.check(drawn > 200, "the nodes were drawn", drawn)
    lane.check(count > 200, "the view draws a new box afterwards", "%d red points" % count)


L.run(scenario, "bug5070_deleted_shape", timeout=300)
