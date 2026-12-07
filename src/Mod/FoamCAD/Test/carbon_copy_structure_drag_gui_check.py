# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4033, a drag in the Structure dock's tree runs Carbon Copy once.

Upstream 74e02f3d3d stops Carbon Copy from running again for every mouse move of a drag-selection in the model
tree (upstream issue 10325) and tests it against the stock 'Tree view' / 'Model' docks. FoamCAD hosts the native
Gui::TreeWidget in its own Structure dock (objectName FoamCADStructure), so that test finds no tree here. This
check does the same thing against the Structure dock: Sketch2 in edit, Sketcher_CarbonCopy started, then a press,
four moves of the drag distance (down, back, up, back) and a release on Sketch1's row. Sketch1 holds one circle,
so Sketch2 must end with exactly one geometry: 0 means the tree pick did not copy, more means it copied again.

Prints [PASS]/[FAIL] per step.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import sys
import time
import traceback


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtWidgets

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" (%s)" % detail) if detail else ""),
              flush=True)
        return bool(condition)

    def flush(ms=50):
        app.processEvents()
        FoamGui.updateGui()
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def structure_tree():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
        if dock is None:
            return None, None
        trees = [w for w in dock.findChildren(QtWidgets.QTreeWidget) if w.inherits("Gui::TreeWidget")]
        return dock, (trees[0] if trees else None)

    def send(widget, kind, pos, button, buttons):
        event = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(widget.mapToGlobal(pos)),
                                  button, buttons, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(widget, event)
        flush(10)

    doc = None
    try:
        dock, tree = structure_tree()
        check("the Structure dock exists", dock is not None)
        check("it hosts the native Gui::TreeWidget", tree is not None)
        if tree is None:
            return 1
        dock.show()
        dock.raise_()
        tabs = dock.findChild(QtWidgets.QTabWidget, "FoamCADStructureTabs")
        if tabs is not None:
            tabs.setCurrentIndex(0)
        flush(100)
        check("the Structure tree is visible", tree.isVisible())
        check("Sketcher_CarbonCopy is a command", "Sketcher_CarbonCopy" in FoamGui.listCommands())

        doc = FoamApp.newDocument("BUG4033CarbonCopyDrag")
        body = doc.addObject("PartDesign::Body", "Body")
        sketch1 = doc.addObject("Sketcher::SketchObject", "Sketch1")
        sketch2 = doc.addObject("Sketcher::SketchObject", "Sketch2")
        body.addObject(sketch1)
        body.addObject(sketch2)
        xy_plane = next(f for f in body.Origin.OriginFeatures if getattr(f, "Role", "") == "XY_Plane")
        for sketch in (sketch1, sketch2):
            sketch.AttachmentSupport = [(xy_plane, "")]
            sketch.MapMode = "FlatFace"
        sketch1.addGeometry(Part.Circle(FoamApp.Vector(-10, 10, 0), FoamApp.Vector(0, 0, 1), 5), False)
        doc.recompute()
        flush(200)
        check("fixture: Sketch1 holds one circle, Sketch2 none",
              (sketch1.GeometryCount, sketch2.GeometryCount) == (1, 0),
              "%d, %d" % (sketch1.GeometryCount, sketch2.GeometryCount))

        FoamGui.ActiveDocument.setEdit(sketch2.Name)
        flush(300)
        in_edit = FoamGui.ActiveDocument.getInEdit()
        check("Sketch2 is in edit", in_edit is not None and in_edit.Object.Name == sketch2.Name)
        FoamGui.runCommand("Sketcher_CarbonCopy", 0)
        flush(200)

        def sketch1_rows():
            # The native tree deletes and remakes its QTreeWidgetItems in C++ (edit mode, expanding), and
            # QTreeWidgetItem is no QObject, so a Python wrapper of one can point at a deleted item (BUG-4033).
            # The check holds no item: it finds the row's model index again before every use.
            model = _qt_live.view_model(tree)
            return model.match(model.index(0, 0), QtCore.Qt.DisplayRole, sketch1.Label, -1,
                               QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive)

        rows = sketch1_rows()
        check("the Structure tree has one Sketch1 row", len(rows) == 1, "%d rows" % len(rows))
        if len(rows) != 1:
            return 1
        for _attempt in range(10):  # expand every collapsed ancestor; a rebuild may collapse them again
            rows = sketch1_rows()
            collapsed = []
            parent = rows[0].parent() if len(rows) == 1 else QtCore.QModelIndex()
            while parent.isValid():
                if not tree.isExpanded(parent):
                    collapsed.append(parent)
                parent = parent.parent()
            if len(rows) == 1 and not collapsed:
                break
            if collapsed:  # outermost first, one per pass
                tree.expand(collapsed[-1])
            flush(100)
        rows = sketch1_rows()
        if len(rows) != 1:
            check("the Sketch1 row is still in the tree after expanding", False, "%d rows" % len(rows))
            return 1
        tree.scrollTo(rows[0])
        flush(200)
        rows = sketch1_rows()
        rect = tree.visualRect(rows[0]) if len(rows) == 1 else QtCore.QRect()
        check("the Sketch1 row is on screen", rect.isValid() and tree.viewport().rect().contains(rect.center()),
              "%s" % rect)
        pos = rect.center()
        step = max(QtWidgets.QApplication.startDragDistance(), 1)
        viewport = tree.viewport()
        left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
        send(viewport, QtCore.QEvent.MouseButtonPress, pos, left, left)
        for dy in (step, 0, -step, 0):  # a drag-selection over the row, as upstream's test
            send(viewport, QtCore.QEvent.MouseMove, pos + QtCore.QPoint(0, dy), none, left)
        send(viewport, QtCore.QEvent.MouseButtonRelease, pos, left, none)
        flush(300)
        FoamGui.ActiveDocument.resetEdit()
        flush(300)
        doc.recompute()
        check("the drag ran Carbon Copy exactly once: Sketch2 has one geometry", sketch2.GeometryCount == 1,
              "Sketch2 GeometryCount %d" % sketch2.GeometryCount)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        try:
            if FoamGui.ActiveDocument is not None and FoamGui.ActiveDocument.getInEdit() is not None:
                FoamGui.ActiveDocument.resetEdit()
            if FoamGui.Control.activeDialog():
                FoamGui.Control.closeDialog()
        except Exception:  # noqa: BLE001
            pass
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("BUG-4033 carbon copy Structure drag: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "carbon_copy_structure_drag_gui_check"):
    sys.exit(main())
