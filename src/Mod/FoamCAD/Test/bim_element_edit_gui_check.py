# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: a committed BIM wall edited from its double-click form (PLAN-021 A5-35).

A person double-clicks a wall made on level L1 in the stock model tree: the form shows its sizes and its Level and
IFC class; they move it to L2, pick another IFC class and change its height; Done commits all of it as one undo
step (one CAD.BATCH of CAD.FEATURE.SET + CAD.BIM.ELEMENT.SET); Std_Undo puts the wall back on L1. Fixtures are
real facade ops, settled through ``job_wait.resolve``.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def wait(cond, timeout=8000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def pump(ms=100):
        wait(lambda: False, ms)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def options_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def close_dock():
        dock = options_dock()
        if dock is not None and hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
        wait(lambda: options_dock() is None, 5000)
        pump(200)

    def find_rows(label):
        """(tree, QModelIndex) for every row of the stock tree showing *label*, found afresh through the model.

        BUG-3162: QTreeWidgetItem wrappers of the stock tree go stale (the tree deletes and recreates its rows on
        its own update timer and when a row is expanded); a model index is a value, read again before each use."""
        rows = []
        for tree in window.findChildren(QtWidgets.QTreeWidget):
            if not tree.metaObject().className().startswith("Gui::") or not tree.isVisible():
                continue
            model = _qt_live.view_model(tree)
            hits = model.match(model.index(0, 0), QtCore.Qt.DisplayRole, label, -1,
                               QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly)
            rows += [(tree, index) for index in hits]
        return rows

    def tree_double_click(label):
        """A real double-click on the object's row of the stock tree (press/release first, as a user's)."""
        pump(300)  # let the tree's own update timer rebuild the rows after the fixture's commands
        for _ in range(8):  # the wall sits inside its level: open its parents (outermost first), one per round
            rows = find_rows(label)
            if not rows:
                return False
            tree, index = rows[0]
            chain, parent = [], index.parent()
            while parent.isValid():
                chain.append(parent)
                parent = parent.parent()
            closed = [p for p in chain if not tree.isExpanded(p)]
            if not closed:
                break
            tree.expand(closed[-1])
            pump(200)
        rows = find_rows(label)
        if not rows:
            return False
        tree, index = rows[0]
        tree.scrollTo(index)
        pump(100)
        tree, index = find_rows(label)[0]
        rect = tree.visualRect(index)
        if not rect.isValid():
            return False
        pos = QtCore.QPointF(rect.center())
        vp = tree.viewport()
        glob = QtCore.QPointF(vp.mapToGlobal(pos.toPoint()))
        for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
            QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
                kind, pos, glob, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
        pump(100)
        QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonDblClick, pos, glob, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier))
        pump(800)
        return True

    doc = FoamApp.newDocument("BimElementEditGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        l1 = doc.getObject(run("CAD.BIM.LEVEL", label="L1").created[0].identifier)
        l2 = doc.getObject(run("CAD.BIM.LEVEL", label="L2", elevation=mm(3000)).created[0].identifier)
        wall = doc.getObject(run("CAD.BIM.WALL", start=[mm(0), mm(0), mm(0)], end=[mm(4000), mm(0), mm(0)],
                                 height=mm(2500), level=l1.Name, label="EditWall").created[0].identifier)
        _idle(30.0)
        FoamGui.SendMsgToActiveView("ViewFit")
        pump(300)
        check("fixture: a wall on L1, an empty L2", wall in l1.Group and wall not in l2.Group,
              "%s / %s" % ([o.Name for o in l1.Group], [o.Name for o in l2.Group]))
        old_ifc = str(wall.IfcType)

        check("the wall row is double-clicked in the model tree", tree_double_click(wall.Label), wall.Label)
        wait(lambda: options_dock() is not None, 5000)
        dock = options_dock()
        fields = dict(getattr(dock, "_foamcad_fields", {}) or {}) if dock is not None else {}
        # the options host keeps (widget, extra) per field now; the widget is the control a person uses
        fields = {k: (v[0] if isinstance(v, tuple) else v) for k, v in fields.items()}
        check("the wall's edit form offers Height, Level and IFC class",
              {"Height", "level", "ifc_type"} <= set(fields), str(sorted(fields)))
        level_box, ifc_box = fields.get("level"), fields.get("ifc_type")
        if dock is not None and isinstance(level_box, QtWidgets.QComboBox) and isinstance(ifc_box, QtWidgets.QComboBox):
            # D-B086-2: the list shows the labels a person gave the levels, not the object names
            check("Level shows the wall's level", level_box.currentText() == l1.Label, level_box.currentText())
            level_box.setCurrentIndex(level_box.findText(l2.Label))
            other = next((ifc_box.itemText(i) for i in range(ifc_box.count()) if ifc_box.itemText(i) != old_ifc), "")
            ifc_box.setCurrentIndex(ifc_box.findText(other))
            height = fields["Height"]
            if hasattr(height, "setText"):
                height.setText("2.8 m")
            elif hasattr(height, "setValue"):
                height.setValue(2800.0)
            pump(200)
            undo_before = doc.UndoCount
            result = _settled(dock._foamcad_apply())
            _idle(30.0)
            check("Done commits the edit", result is not None and result.succeeded,
                  getattr(result, "message", "no result"))
            check("the wall moved to L2", wall in l2.Group and wall not in l1.Group,
                  "%s / %s" % ([o.Name for o in l1.Group], [o.Name for o in l2.Group]))
            check("its IFC class changed", other and str(wall.IfcType) == other, "%s -> %s" % (old_ifc, wall.IfcType))
            check("its height changed", abs(float(wall.Height) - 2800.0) < 1e-6, str(wall.Height))
            check("one undo step (%d -> %d)" % (undo_before, doc.UndoCount), doc.UndoCount == undo_before + 1)
            close_dock()
            FoamGui.runCommand("Std_Undo")
            _idle(30.0)
            pump(300)
            check("Std_Undo puts the wall back on L1 with its class and height",
                  wall in l1.Group and wall not in l2.Group and str(wall.IfcType) == old_ifc
                  and abs(float(wall.Height) - 2500.0) < 1e-6, "%s %s" % (wall.IfcType, wall.Height))
        else:
            check("the form's Level and IFC class are choice boxes", False, "%r %r" % (level_box, ifc_box))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        _idle(30.0)
        if options_dock() is not None:
            close_dock()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("BIM ELEMENT EDIT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bim_element_edit_gui_check"):
    sys.exit(main())
