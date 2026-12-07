# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: double-click editors (PLAN-021 A5-06, lane 3A's BUG-2418 ``matches=`` hook).

A person double-clicks rows of the stock model tree:
- a native joint opens FoamCAD's joint card on that joint; Esc closes it and commits nothing;
- a recorded Hole still opens its own (Hole) editor: the creating record wins over any ``matches=`` editor;
- a stock Part::Box (made without the facade, so with no record) opens FoamCAD's primitive editor, the side
  effect of BUG-2418 this check confirms.
The double-click is a real mouse event on the tree's viewport; fixtures are real facade ops, settled through
``job_wait.resolve``.
"""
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

    def joint_card():
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == "FoamCADAssemblyJointCard" and d.isVisible()), None)

    def options_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def fields_of(dock):
        return set(getattr(dock, "_foamcad_fields", {}) or {})

    def close_dock():
        dock = options_dock()
        if dock is not None and hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
        wait(lambda: options_dock() is None, 5000)
        pump(200)

    def tree_double_click(label):
        """A real double-click on the object's row of the stock tree (press/release first, as a user's)."""
        for tree in window.findChildren(QtWidgets.QTreeWidget):
            if not tree.metaObject().className().startswith("Gui::"):
                continue
            flags = QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly
            for item in tree.findItems(label, flags):
                parent = item.parent()
                while parent is not None:  # the joint sits in the collapsed Joints group
                    parent.setExpanded(True)
                    parent = parent.parent()
                pump(200)
                # expanding can rebuild the rows (the stock tree refreshes them): find the row again
                found = tree.findItems(label, flags)
                if not found:
                    continue
                item = found[0]
                tree.scrollToItem(item)
                pump(100)
                pos = QtCore.QPointF(tree.visualItemRect(item).center())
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
        return False

    doc = FoamApp.newDocument("JointDoubleClickGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)

        def box(name, length=10.0):
            return run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(length), width=mm(10),
                       height=mm(10)).created[0].identifier

        a_src, b_src = box("PartA"), box("PartB")
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=a_src, name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=b_src, name="LB").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=lb, position=[mm(30), mm(0), mm(0)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed", reference1=la, reference2=lb,
            keep_position=True)
        joint = next(o for o in doc.Objects if hasattr(o, "JointType") and o.JointType == "Fixed")
        block = box("Block", 40.0)
        hole = doc.getObject(run("CAD.HOLE", base=block, diameter=mm(4),
                                 position=[mm(20), mm(5), mm(10)], name="Hole").created[0].identifier)
        stock = doc.addObject("Part::Box", "StockBox")  # a stock primitive: no creating record
        stock.Label = "StockBox"
        doc.recompute()
        _idle(30.0)
        FoamGui.SendMsgToActiveView("ViewFit")
        pump(300)
        check("fixture: a native joint, a recorded Hole and a stock Part::Box",
              joint is not None and hole is not None and getattr(hole, "Operation", "") == "CAD.HOLE"
              and not getattr(stock, "Operation", ""), "%s / %s" % (joint.Label, getattr(hole, "Operation", None)))

        # ---- a native joint opens the joint card on that joint -------------------------------------------
        undo_before = doc.UndoCount
        check("the joint row is double-clicked in the model tree", tree_double_click(joint.Label), joint.Label)
        wait(lambda: joint_card() is not None, 5000)
        dialog = joint_card()
        check("double-clicking a native joint opens the FoamCAD joint card", dialog is not None)
        if dialog is not None:
            refs = [e.text() for e in dialog.findChildren(QtWidgets.QLineEdit)
                    if e.accessibleName().startswith("Connector ")]
            check("the card edits that joint (Edit joint, its two connectors)",
                  dialog.windowTitle().startswith("Edit joint") and len(refs) >= 2
                  and la in refs[0] and lb in refs[1],
                  "%s %s" % (dialog.windowTitle(), refs))
            dialog.activateWindow()
            dialog.setFocus()
            QtWidgets.QApplication.sendEvent(dialog, QtGui.QKeyEvent(
                QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
            wait(lambda: joint_card() is None, 5000)
            _idle(10.0)
            check("Esc closes the joint card", joint_card() is None)
            check("Esc commits nothing (%d -> %d)" % (undo_before, doc.UndoCount), doc.UndoCount == undo_before)
        if options_dock() is not None:  # the stock edit or another panel must not have opened beside it
            close_dock()

        # ---- a recorded Hole: its record wins -----------------------------------------------------------
        check("the Hole row is double-clicked", tree_double_click(hole.Label), hole.Label)
        wait(lambda: options_dock() is not None, 5000)
        dock = options_dock()
        check("double-clicking a recorded Hole opens the Hole editor (the record wins)",
              dock is not None and "diameter" in fields_of(dock) and joint_card() is None,
              str(sorted(fields_of(dock)) if dock is not None else None))
        close_dock()

        # ---- a stock Part::Box: FoamCAD's primitive editor (BUG-2418 side effect) ------------------------
        undo_before = doc.UndoCount
        check("the StockBox row is double-clicked", tree_double_click(stock.Label), stock.Label)
        wait(lambda: options_dock() is not None, 5000)
        dock = options_dock()
        check("double-clicking a stock Part::Box opens FoamCAD's primitive editor",
              dock is not None and {"length", "width", "height"} <= fields_of(dock),
              str(sorted(fields_of(dock)) if dock is not None else None))
        close_dock()
        _idle(10.0)
        check("closing the editors commits nothing (%d -> %d)" % (undo_before, doc.UndoCount),
              doc.UndoCount == undo_before)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        _idle(30.0)
        dialog = joint_card()
        if dialog is not None:
            dialog.reject()
        if options_dock() is not None:
            close_dock()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("JOINT DOUBLE-CLICK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_joint_double_click_gui_check"):
    sys.exit(main())
