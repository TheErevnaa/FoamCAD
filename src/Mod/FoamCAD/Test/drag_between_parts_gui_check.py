# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-21-3 live: a body dragged in the model tree out of a moved part, into one, or into a folder outside.

The stock tree makes one native step ("Move object" / "Drop object") that takes everything linked with the body along
and converts no Placement. The guard (`history_observer.RelationDragGuard`) makes it again as CAD.GROUP.ASSIGN: only
the dragged body moves, it and all others stay where the model shows them, and it is one step to undo. The steps are
made as Tree.cpp makes them (a transaction, the view providers' dragObject and dropObject, then the selection).
Also: the tree names no stand-in, before and after the file is saved and opened again.

Run: python Distribution/gui_evidence.py --script Test/drag_between_parts_gui_check.py
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
import _qt_live


def main():
    watchdog = threading.Timer(600, os._exit, (3,))  # a dialog nobody answers must not hold the machine
    watchdog.daemon = True
    watchdog.start()
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from job_wait import resolve
    from foamcad.cad.partdesign import world_shape

    V = FoamApp.Vector
    passed = failed = 0
    app = QtWidgets.QApplication.instance()

    def check(label, ok, detail=""):
        nonlocal passed, failed
        passed += int(bool(ok))
        failed += int(not ok)
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)

    def settle(seconds=1.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def seen(doc):
        found = {}
        for name in ("A", "B", "F"):
            box = world_shape(doc.getObject(name)).optimalBoundingBox(False)
            found[name] = [round(v, 2) + 0.0 for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]
        return found

    def close(a, b):
        return all(abs(p - q) < 0.05 for n in a for p, q in zip(a[n], b[n]))

    def rows(doc):
        """Every name in the model tree."""
        names = []
        for tree in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView):
            tree.expandAll()
            model, todo = _qt_live.view_model(tree), [QtCore.QModelIndex()]
            while todo and model is not None:
                above = todo.pop()
                for row in range(model.rowCount(above)):
                    if not tree.isRowHidden(row, above):
                        names.append(str(model.index(row, 0, above).data()))
                        todo.append(model.index(row, 0, above))
        return names

    def drag(doc, name, source, target, step):
        obj = doc.getObject(name)
        FoamGui.Selection.clearSelection()
        doc.openTransaction(step)
        if source:
            doc.getObject(source).ViewObject.dragObject(obj)
        if target:
            doc.getObject(target).ViewObject.dropObject(obj)
        FoamGui.Selection.addSelection(doc.Name, name)
        doc.commitTransaction()
        settle(3.0)

    def owner(doc, name):
        part = doc.getObject(name).getParentGeoFeatureGroup()
        return part.Name if part else ""

    doc = FoamApp.newDocument("DragParts")
    FoamGui.setActiveDocument(doc.Name)
    path = str(Path(tempfile.mkdtemp()) / "drag.foamcad")
    try:
        import Part
        for name, at in (("A", V(0, 0, 0)), ("B", V(30, 10, 5))):
            doc.addObject("Part::Feature", name).Shape = Part.makeBox(50, 40, 20, at)
        for name in ("P", "Q"):
            doc.addObject("App::Part", name)
        doc.P.Group = doc.P.Group + [doc.A, doc.B]
        doc.P.Placement = FoamApp.Placement(V(100, 50, 20), FoamApp.Rotation(V(1, 1, 0), 35))
        doc.Q.Placement = FoamApp.Placement(V(-80, 10, 0), FoamApp.Rotation(V(0, 0, 1), 60))
        folder = doc.addObject("App::DocumentObjectGroup", "Shelf")
        doc.recompute()
        settle()
        answer = resolve(invoke("CAD.BOOLEAN.FUSE", base="A", tool="B", name="F"))
        check("a fuse in the moved part", answer is not None and answer.succeeded, getattr(answer, "message", None))
        settle()
        at = seen(doc)

        for label, name, source, target, step, want in (
                ("an input out of the part", "A", "P", None, "Move object", {"A": "", "B": "P", "F": "P"}),
                ("the input back into the part", "A", None, "P", "Drop object", {"A": "P", "B": "P", "F": "P"}),
                ("the fuse into another part", "F", "P", "Q", "Drop object", {"A": "P", "B": "P", "F": "Q"}),
                ("the fuse on to a folder outside", "F", "Q", folder.Name, "Drop object",
                 {"A": "P", "B": "P", "F": ""})):
            before, steps = {n: owner(doc, n) for n in want}, doc.UndoCount
            drag(doc, name, source, target, step)
            now = {n: owner(doc, n) for n in want}
            check("%s: only it moved" % label, now == want, now)
            check("%s: all stand where they stood" % label, close(at, seen(doc)), (at, seen(doc)))
            check("%s: one step to undo" % label, doc.UndoCount == steps + 1, (steps, list(doc.UndoNames)[:3]))
            FoamGui.runCommand("Std_Undo")
            settle(2.0)
            check("%s: Undo" % label, {n: owner(doc, n) for n in want} == before and close(at, seen(doc)),
                  ({n: owner(doc, n) for n in want}, seen(doc)))
            FoamGui.runCommand("Std_Redo")
            settle(2.0)
            check("%s: Redo" % label, {n: owner(doc, n) for n in want} == want and close(at, seen(doc)),
                  ({n: owner(doc, n) for n in want}, seen(doc)))
        check("the fuse is in the folder", doc.F in folder.Group, [o.Name for o in folder.Group])

        drag(doc, "A", "P", None, "Move object")  # the fuse left; now its input
        drag(doc, "F", folder.Name, "Q", "Drop object")
        made = resolve(invoke("CAD.BOOLEAN.FUSE", base="F", tool="B", name="G"))
        settle()
        hidden = [o for o in doc.Objects if hasattr(o, "BoundInput")]
        check("a fuse of bodies in two parts has a stand-in", made.succeeded and hidden, made.message)
        labels = {o.Label for o in hidden}
        check("the tree does not show it", "B" in rows(doc) and not labels & set(rows(doc)), labels & set(rows(doc)))
        FoamGui.runCommand("Std_Undo")
        settle(2.0)
        check("Undo takes the stand-in away", doc.getObject("G") is None
              and not [o for o in doc.Objects if hasattr(o, "BoundInput") and o.Label in labels - {"A (in place)"}],
              [o.Name for o in doc.Objects])
        FoamGui.runCommand("Std_Redo")
        settle(2.0)
        check("Redo: the tree does not show it", doc.getObject("G") is not None and "B" in rows(doc)
              and not labels & set(rows(doc)), labels & set(rows(doc)))
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        settle(3.0)
        labels = {o.Label for o in doc.Objects if hasattr(o, "BoundInput")}
        check("opened again: the tree does not show it", labels and "B" in rows(doc) and not labels & set(rows(doc)),
              (labels, labels & set(rows(doc))))
        check("opened again: all stand where they stood", close(at, seen(doc)), seen(doc))
    finally:
        doc.saveAs(path)  # nothing unsaved is asked about
        FoamApp.closeDocument(doc.Name)
    watchdog.cancel()
    print("DRAG BETWEEN PARTS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "drag_between_parts_gui_check"):
    sys.exit(main())
