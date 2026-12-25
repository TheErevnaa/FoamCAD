# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-029 lane D rows from the GUI.

- P29-029: double-clicking an Assembly link whose assembly lives in a document opened without a view opens a view
  of that document (before the port nothing happened). Run this row on the baseline build first: it must FAIL there.
- P29-195: leaving and re-entering the edit of an assembly twice keeps the application alive (unsetDragger guard).
- P29-194: the joint card's Rotate 90 button adds a quarter turn to the Rotation field; Esc commits nothing; Apply
  commits one undo step and the joint reads the new rotation.
- P29-171: the link-array tools (after the port note is applied): the options panel shows every key, carries an
  on-view handle for the spacing, Esc cancels, Done commits one undo step; instances picked in the view are
  suppressed in one undo step; Edit Link Array changes the count; a double-click on the array opens it and Esc
  closes it with nothing committed (BUG-4038).

Prints [PASS]/[FAIL] per row.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - a routed command's result, once it ended
import os
import sys
import tempfile
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _qt_live  # BUG-4533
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

    def joint_card():
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == "FoamCADAssemblyJointCard" and d.isVisible()), None)

    def escape(widget):
        widget.activateWindow()
        widget.setFocus()
        QtWidgets.QApplication.sendEvent(widget, QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))

    def listed(label):
        models = [_qt_live.view_model(tree) for tree in window.findChildren(QtWidgets.QTreeWidget)
                  if tree.metaObject().className().startswith("Gui::")]
        return any(model.match(model.index(0, 0), QtCore.Qt.DisplayRole, label, 1,
                               QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly)
                   for model in models if model is not None)

    def tree_double_click(label):
        """A real double-click on the object's row of the stock tree (press/release first, as a user's)."""
        wait(lambda: listed(label), 5000)  # BUG-4994: the stock tree lists a new object with its next update
        for tree in window.findChildren(QtWidgets.QTreeWidget):
            if not tree.metaObject().className().startswith("Gui::"):
                continue
            flags = QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly
            for item in tree.findItems(label, flags):
                parent = item.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
                pump(200)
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

    def views_of(name):
        gui_doc = FoamGui.getDocument(name)
        return len(gui_doc.mdiViewsOfType("Gui::View3DInventor")) if gui_doc is not None else -1

    tmp = Path(tempfile.mkdtemp(prefix="p29d_gui_"))
    opened = []

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        opened.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        return doc

    # ---------------------------------------------------------------- P29-029 + P29-195
    try:
        sub = new_doc("P29DSub")
        run("CAD.PRIMITIVE.CREATE", kind="box", name="SubPart", length=mm(10), width=mm(10), height=mm(10))
        sub_asm = run("CAD.ASSEMBLY.CREATE", name="SubAsm").created[0].identifier
        run("CAD.ASSEMBLY.INSERT", assembly=sub_asm, sources=[{"object": "SubPart", "name": "L_SubPart"}])
        _idle(20.0)
        sub_path = str(tmp / "p29d_sub.FCStd")
        sub.saveAs(sub_path)
        sub_name = sub.Name  # the document object is gone once it is closed
        FoamApp.closeDocument(sub_name)
        opened.remove(sub_name)
        pump(300)
        sub = FoamApp.openDocument(sub_path, True)  # hidden: loaded, no 3D view
        opened.append(sub.Name)
        main_doc = new_doc("P29DMain")
        top = run("CAD.ASSEMBLY.CREATE", name="TopAsm").created[0].identifier
        main_doc.saveAs(str(tmp / "p29d_main.FCStd"))  # a link into another document needs a saved owner
        link =main_doc.getObject(top).newObject("Assembly::AssemblyLink", "SubLink")
        link.LinkedObject = sub.getObject(sub_asm)
        link.Label = "SubLink"
        main_doc.recompute()
        _idle(20.0)
        pump(300)
        check("P29-029 fixture: the linked assembly's document is open without a view", views_of(sub.Name) == 0,
              "views=%d" % views_of(sub.Name))
        check("P29-029: the SubLink row is double-clicked", tree_double_click("SubLink"))
        wait(lambda: views_of(sub.Name) > 0, 6000)
        check("P29-029: double-clicking the Assembly link opens a view of the linked document",
              views_of(sub.Name) > 0, "views=%d" % views_of(sub.Name))
        pump(500)
        gui_sub = FoamGui.getDocument(sub.Name)
        for attempt in (1, 2):
            if gui_sub.getInEdit() is not None:
                gui_sub.resetEdit()
                pump(400)
            gui_sub.setEdit(sub.getObject(sub_asm).Name)
            pump(400)
            gui_sub.resetEdit()
            pump(400)
        check("P29-195: entering and leaving the assembly edit twice keeps the application alive",
              FoamGui.getMainWindow() is not None and FoamApp.getDocument(sub.Name) is not None)
    except Exception:
        traceback.print_exc()
        check("P29-029 / P29-195 fixture completes without exception", False)

    # ---------------------------------------------------------------- P29-194
    try:
        doc = new_doc("P29DJoint")
        for name in ("PartA", "PartB"):
            run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(10), width=mm(10), height=mm(10))
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source="PartA", name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source="PartB", name="LB").created[0].identifier
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed", reference1=la + ".Face6",
            reference2=lb + ".Face5")
        _idle(20.0)
        joint = next(o for o in doc.Objects if hasattr(o, "JointType"))
        from Gui.assembly_ui import _joint_value_text

        def card_parts():
            dialog = joint_card()
            if dialog is None:
                return None, None, None
            button = dialog.findChild(QtWidgets.QPushButton, "FoamCADJointRotate90")
            field = next((e for e in dialog.findChildren(QtWidgets.QLineEdit)
                          if e.accessibleName() == "Joint Rotation about axis"), None)
            return dialog, button, field

        undo_before = doc.UndoCount
        tree_double_click(joint.Label)
        wait(lambda: joint_card() is not None, 5000)
        dialog, button, field = card_parts()
        check("P29-194: the joint card shows a Rotate 90° button by the Rotation field",
              button is not None and button.isVisible() and field is not None,
              "card=%s button=%s field=%s label=%r" % (dialog is not None, button is not None, field is not None,
                                                       joint.Label))
        if button is not None and field is not None:
            start = field.text()
            button.click()
            pump(100)
            first = field.text()
            button.click()
            pump(100)
            check("P29-194: each click adds 90° to the Rotation field", (first, field.text()) == ("90 deg", "180 deg"),
                  "%r -> %r -> %r" % (start, first, field.text()))
            escape(dialog)
            wait(lambda: joint_card() is None, 5000)
            _idle(10.0)
            check("P29-194: Esc closes the card and commits nothing (%d -> %d)" % (undo_before, doc.UndoCount),
                  joint_card() is None and doc.UndoCount == undo_before)
            tree_double_click(joint.Label)
            wait(lambda: joint_card() is not None, 5000)
            dialog, button, field = card_parts()
            if button is not None:
                button.click()
                pump(100)
                ok = dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
                ok.click()
                wait(lambda: joint_card() is None, 8000)
                _idle(20.0)
                check("P29-194: Apply commits one undo step and the joint reads 90°",
                      doc.UndoCount == undo_before + 1
                      and _joint_value_text(doc.getObject(joint.Name), "rotation", "deg") in ("90 deg", "90.0 deg"),
                      "%d -> %d, %r" % (undo_before, doc.UndoCount,
                                        _joint_value_text(doc.getObject(joint.Name), "rotation", "deg")))
    except Exception:
        traceback.print_exc()
        check("P29-194 fixture completes without exception", False)
    finally:
        if joint_card() is not None:
            joint_card().reject()

    # ---------------------------------------------------------------- P29-171
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    if registry is None or "CAD.PATTERN.LINK_LINEAR" not in registry:
        check("P29-171: the link-array operations are registered (apply the lane-D port note, rebuild)", False)
    else:
        try:
            try:
                from Gui import commands_link_array as tools
            except ImportError:
                from Gui import link_array_tool as tools
            from foamcad.cad import link_array

            doc = new_doc("P29DLinkGUI")
            run("CAD.PRIMITIVE.CREATE", kind="box", name="Seed", length=mm(5), width=mm(5), height=mm(5))
            _idle(20.0)
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Seed")
            undo_before, names_before = doc.UndoCount, {o.Name for o in doc.Objects}
            tools.LinkLinearArray().Activated()
            wait(lambda: options_dock() is not None, 5000)
            dock = options_dock()
            fields = set(getattr(dock, "_foamcad_fields", {}) or {}) if dock is not None else set()
            check("P29-171: Link Linear Array opens the Pattern options panel with every key",
                  dock is not None and dock._foamcad_tool_id == "Pattern"
                  and {"count", "spacing", "axis", "axis2", "count2", "spacing2", "skip", "expand", "name"} <= fields,
                  sorted(fields))
            handle = getattr(dock, "_foamcad_handle", None) if dock is not None else None
            chooser = [handle.chooser.itemData(i) for i in range(handle.chooser.count())] if handle else []
            check("P29-171: the panel carries an on-view handle for the spacing", "spacing" in chooser, chooser)
            if dock is not None:
                dock._foamcad_fields["count"][0].setValue(4)
                pump(1500)
                state = dock._foamcad_preview_state() if hasattr(dock, "_foamcad_preview_state") else None
                check("P29-171: the preview runs on a change", state not in (None, "", "failed"), repr(state))
                escape(dock)
                wait(lambda: options_dock() is None, 5000)
                _idle(10.0)
                check("P29-171: Esc cancels: no object, no undo step",
                      {o.Name for o in doc.Objects} == names_before and doc.UndoCount == undo_before,
                      "%d -> %d" % (undo_before, doc.UndoCount))
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Seed")
            tools.LinkLinearArray().Activated()
            wait(lambda: options_dock() is not None, 5000)
            dock = options_dock()
            dock._foamcad_fields["count"][0].setValue(4)
            pump(300)
            dock._foamcad_apply()
            _idle(20.0)
            close_dock()
            made = [o for o in doc.Objects if link_array.kind_of(o) == "linear"]
            check("P29-171: Done commits one undo step and a 4-instance link array",
                  len(made) == 1 and len(made[0].Shape.Solids) == 4 and doc.UndoCount == undo_before + 1,
                  "%s, %d -> %d" % ([o.Name for o in made], undo_before, doc.UndoCount))
            if made:
                array = made[0]
                undo_before = doc.UndoCount
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, array.Name, "%d.Face1" % link_array.element_index(
                    "linear", 2, 4, 1))
                tools.LinkArraySuppress().Activated()
                wait(lambda: options_dock() is not None, 5000)
                dock = options_dock()
                text = dock._foamcad_fields["instances"][0].text() if dock is not None else None
                check("P29-171: picking an instance in the view fills Suppress Instances", text == "2", repr(text))
                if dock is not None:
                    dock._foamcad_apply()
                    _idle(20.0)
                    close_dock()
                check("P29-171: the picked instance is suppressed in one undo step",
                      link_array.suppressed_of(array) == [2] and len(array.Shape.Solids) == 3
                      and doc.UndoCount == undo_before + 1, "%s undo=%d solids=%d" % (link_array.suppressed_of(array),
                                                                        doc.UndoCount - undo_before, len(array.Shape.Solids)))
                FoamGui.runCommand("Std_Undo")
                _idle(20.0)
                check("P29-171: one Undo restores the instance", link_array.suppressed_of(array) == [],
                      link_array.suppressed_of(array))
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, array.Name)
                tools.LinkArrayEdit().Activated()
                wait(lambda: options_dock() is not None, 5000)
                dock = options_dock()
                if dock is not None:
                    check("P29-171: Edit Link Array opens at the current count",
                          dock._foamcad_fields["count"][0].value() == 4)
                    dock._foamcad_fields["count"][0].setValue(5)
                    pump(300)
                    dock._foamcad_apply()
                    _idle(20.0)
                    close_dock()
                check("P29-171: Edit Link Array commits the new count", int(array.NumberX) == 5
                      and len(array.Shape.Solids) == 5, "%s %s" % (array.NumberX, len(array.Shape.Solids)))
                FoamGui.Selection.clearSelection()
                undo_before = doc.UndoCount
                tree_double_click(array.Label)
                wait(lambda: options_dock() is not None, 5000)
                dock = options_dock()
                check("BUG-4038: a double-click on the link array's tree row opens Edit Link Array at its count",
                      dock is not None and dock._foamcad_fields["count"][0].value() == 5)
                if dock is not None:
                    escape(dock)
                    wait(lambda: options_dock() is None, 3000)
                check("BUG-4038: Esc closes the double-click form and commits nothing",
                      options_dock() is None and doc.UndoCount == undo_before and int(array.NumberX) == 5,
                      "%s %s %s" % (doc.UndoCount, undo_before, array.NumberX))
        except Exception:
            traceback.print_exc()
            check("P29-171 fixture completes without exception", False)
        finally:
            if options_dock() is not None:
                close_dock()

    _idle(30.0)
    for name in reversed(opened):
        if name in FoamApp.listDocuments():
            FoamApp.closeDocument(name)
    for path in tmp.glob("*"):
        try:
            os.remove(path)
        except OSError:
            pass
    print("P29-D GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p29_d_link_assembly_gui_check"):
    sys.exit(main())
