# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q07 live GUI half (CR-19, AS-3): DOF summary in the assembly panel, offending
mates painted in the tree, the Solve failure naming the mates, Activate leaving a
visible result.  Run with Distribution/gui_evidence.py.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

import sys
import traceback


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui.commands import invoke
    from Gui import commands_assembly as ca

    passed = failed = 0

    def check(label, good, detail=""):
        nonlocal passed, failed
        passed += bool(good)
        failed += not bool(good)
        print("[%s] %s%s" % ("PASS" if good else "FAIL", label, (" -- %s" % detail) if detail else ""),
              flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def settle(seconds=0.5):
        import time
        end = time.time() + seconds
        app = QtWidgets.QApplication.instance()
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def poke():
        # a real native tree emits this when the selection changes; the stand-in tree does not
        tree = window_tree()
        if tree is not None:
            tree.itemSelectionChanged.emit()

    def window_tree():
        import Gui.assembly_tree as panels
        return panels._PANELS[0][0] if panels._PANELS else None

    doc = FoamApp.newDocument("Q07Gui")
    warned = []
    real_warn = ca.assembly_ui.warn
    ca.assembly_ui.warn = lambda message: warned.append(message)
    try:
        x = doc.addObject("Part::Box", "X")
        y = doc.addObject("Part::Box", "Y")
        y.Placement.Base = FoamApp.Vector(0, 0, 50)
        doc.recompute()
        asm = run("CAD.ASSEMBLY.CREATE", name="Conflict").created[0].identifier
        lx = run("CAD.ASSEMBLY.INSERT", assembly=asm, source="X", name="LX").created[0].identifier
        ly = run("CAD.ASSEMBLY.INSERT", assembly=asm, source="Y", name="LY").created[0].identifier
        doc.getObject(ly).Placement = y.Placement
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=lx)
        from foamcad.facade.envelope import Quantity
        for name in ("D1", "D2"):
            run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name=name, joint_type="Distance",
                reference1=lx + ".Face6", reference2=ly + ".Face5", distance=Quantity(10, "mm"))
        doc.getObjectsByLabel("D2")[0].Distance = 20  # JOINT.CREATE refuses the contradiction (BUG-4991); a file can hold one
        window = FoamGui.getMainWindow()
        # The evidence session has no docked native Model tree: stand one in, populated from the
        # document, so the real Structure-panel code path (install_toolbar) is exercised.
        if window.findChild(QtWidgets.QDockWidget, "Model") is None:
            model = QtWidgets.QDockWidget("Model", window)
            model.setObjectName("Model")
            holder = QtWidgets.QWidget(model)
            QtWidgets.QVBoxLayout(holder).addWidget(QtWidgets.QTreeWidget())
            model.setWidget(holder)
            window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, model)
            stand_in = model.findChild(QtWidgets.QTreeWidget)
            stand_in.setColumnCount(3)
            for obj in doc.Objects:
                stand_in.addTopLevelItem(QtWidgets.QTreeWidgetItem([obj.Label, "", obj.Name]))
        __import__("Gui.structure", fromlist=["x"]).install_structure()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)
        settle(1.0)
        label = window.findChild(QtWidgets.QLabel, "FoamCADAssemblyTreeDof")
        check("the assembly panel has a DOF summary label", label is not None)
        if label is None:
            return 1
        check("panel names the conflicting mates", "D1" in label.text() and "D2" in label.text(),
              label.text())
        check("tooltip carries the full message", "D1" in label.toolTip(), label.toolTip()[:120])
        tree = next((t for t, _l in __import__("Gui.assembly_tree", fromlist=["x"])._PANELS), None)
        red = []
        if tree is not None:
            it = QtWidgets.QTreeWidgetItemIterator(tree)
            while it.value():
                item = it.value()
                if item.foreground(0).color().name() == "#d62728":
                    red.append(item.text(0))
                it += 1
        check("offending joints are painted red in the tree", len(red) >= 2, str(red))
        warned.clear()
        FoamGui.runCommand("FoamCAD_AssemblySolve")
        settle(1.0)
        check("Solve failure message names the mates",
              any("D1" in m and "D2" in m for m in warned), str(warned[-1:]))
        sel = [o.Name for o in FoamGui.Selection.getSelection()]
        check("failing mates are selected for highlighting", {"D1", "D2"} <= set(sel), str(sel))
        # remove the conflict: the label returns to a DOF count and the paint is cleared
        run("CAD.ASSEMBLY.JOINT.REMOVE", assembly=asm, joint="D2")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)
        poke()
        settle(1.0)
        check("after removing D2 the panel shows 3 DOF", "3 DOF" in label.text(), label.text())
        left = []
        _tree = window_tree()
        _it = QtWidgets.QTreeWidgetItemIterator(_tree)
        while _it.value():
            if _it.value().foreground(0).color().name() == "#d62728":
                left.append(_it.value().text(0))
            _it += 1
        check("red marks are cleared", not left, str(left))
        # Activate leaves a visible result on the panel
        label.setText("stale")
        FoamGui.Selection.clearSelection()
        FoamGui.activateWorkbench("AssemblyWorkbench")
        settle(1.0)
        FoamGui.runCommand("Assembly_ActivateAssembly")
        settle(1.5)
        check("Activate puts the assembly's DOF summary on the panel",
              "Active" in label.text() and "DOF" in label.text(), label.text())
        # Esc in the Structure tree leaves the active assembly, and the panel says so
        assembly = doc.getObject(asm)
        check("the assembly is in edit after Activate", assembly.ViewObject.isInEditMode())
        QtTest.QTest.keyClick(window_tree(), QtCore.Qt.Key_Escape)
        settle(1.0)
        check("Esc in the Structure tree leaves the active assembly", not assembly.ViewObject.isInEditMode())
        check("the panel drops the word Active then", "Active" not in label.text() and "DOF" in label.text(), label.text())
        FoamGui.ActiveDocument.resetEdit()
        # Joint diagnostics button
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)
        FoamGui.runCommand("FoamCAD_AssemblyJointQuery")
        settle(1.0)
        check("Joint diagnostics runs without a warning", not any("failed" in m.lower() for m in warned[-1:]))
    except Exception:
        traceback.print_exc()
        failed += 1
    finally:
        ca.assembly_ui.warn = real_warn
        FoamApp.closeDocument(doc.Name)
    print("Q07 GUI CHECK: %d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
