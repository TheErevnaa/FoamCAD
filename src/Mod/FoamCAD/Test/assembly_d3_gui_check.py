# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py (wave D3): the assembly review tools through the ribbon.

Real selections, real ribbon buttons and menu entries, real cards: joint suppress and multi-edit,
Fix / Float, flexible sub-assembly, isolate (hide / see-through) with restore, the Drag card (live
preview, collision, stop, one undo step), the Mass card, configuration states, an independent copy
without a prompt.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.cad import assembly_configs
    from foamcad.facade import Quantity
    cfgui = sys.modules.get("Gui.commands_assembly_config")
    if cfgui is None:
        import Gui.commands_assembly_config as cfgui

    shots = Path(os.environ.get("FOAMCAD_D3_SHOTS", str(Path(os.environ.get("TEMP", ".")) / "d3shots")))
    shots.mkdir(parents=True, exist_ok=True)
    passed = failed = 0

    def check(label, condition, detail=""):  # round B: the A5-11 line passes a detail
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def select(*objects):
        FoamGui.Selection.clearSelection()
        for obj in objects:
            FoamGui.Selection.addSelection(obj)

    def press(name, menu=False):
        if menu:
            control = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
            check("ribbon menu entry %s exists" % name, control is not None)
            control.parent().aboutToShow.emit()
            control.trigger()
        else:
            control = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
            check("ribbon button %s exists" % name, control is not None)
            control.click()
        settle()

    def card(name):
        return next((w for w in _qt_live.top_level_widgets() if w.objectName() == name and w.isVisible()), None)

    def modal_joint_card(action):
        """Open the joint card from the ribbon; ``action(dialog)`` runs inside it."""
        seen = {}

        def probe():
            dialog = card("FoamCADAssemblyJointCard")  # A5-06: the card is not modal any more
            if dialog is None:
                QtCore.QTimer.singleShot(150, probe)
                return
            try:
                seen["value"] = action(dialog)
            except Exception:
                seen["error"] = traceback.format_exc()
                traceback.print_exc()
                dialog.reject()

        QtCore.QTimer.singleShot(500, probe)
        press("FoamCAD_AssemblyJointEdit", menu=True)
        end = time.time() + 5.0  # A5-06: the card is not modal; wait for the probe to answer
        while not seen and time.time() < end:
            settle(0.1)
        settle(0.3)
        return seen

    def grounded_count(asm):
        return sum(1 for o in asm.Document.Objects if hasattr(o, "ObjectToGround"))

    cf_patched = (cfgui._ask_save, cfgui._ask_overwrite, cfgui._ask_choice)
    doc = FoamApp.newDocument("AssemblyD3GUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        doc.UndoMode = 1
        FoamGui.activateWorkbench("AssemblyWorkbench")
        settle(0.5)
        for name, kind, kw in (("Frame", "box", dict(length=mm(60), width=mm(60), height=mm(6))),
                               ("Motor", "cylinder", dict(radius=mm(6), height=mm(10))),
                               ("Prop", "box", dict(length=mm(50), width=mm(6), height=mm(1))),
                               ("Obstacle", "box", dict(length=mm(10), width=mm(10), height=mm(10)))):
            run("CAD.PRIMITIVE.CREATE", kind=kind, name=name, **kw)
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="D3Asm").created[0].identifier)
        links = {}
        for key in ("Frame", "Motor", "Prop", "Obstacle"):
            links[key] = doc.getObject(run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=key,
                                           name="L_" + key).created[0].identifier)
        run("CAD.ASSEMBLY.PLACE", target="L_Motor", position=[mm(24), mm(24), mm(6)])
        run("CAD.ASSEMBLY.PLACE", target="L_Prop", position=[mm(0), mm(21), mm(16)])
        run("CAD.ASSEMBLY.PLACE", target="L_Obstacle", position=[mm(200), mm(0), mm(0)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm.Name, target="L_Frame")
        j1 = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed", reference1="L_Frame",
                 reference2="L_Motor", keep_position=True).created[0].identifier
        j2 = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed", reference1="L_Motor",
                 reference2="L_Prop", keep_position=True).created[0].identifier
        run("CAD.ASSEMBLY.SOLVE", assembly=asm.Name)
        for key in ("Frame", "Motor", "Prop", "Obstacle"):
            doc.getObject(key).Visibility = False
        FoamGui.activeDocument().activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(0.5)
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == "Assembly":
                    tabs.setCurrentIndex(index)
        settle(0.4)
        lf, lm, lp, lo = (links[k] for k in ("Frame", "Motor", "Prop", "Obstacle"))
        jo1, jo2 = doc.getObject(j1), doc.getObject(j2)

        # ------------------------------------------------------------ Fix / Float
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_AssemblyGround")
        check("the Ground button reads Fix / Float", button is not None and "Fix" in button.text())
        base = grounded_count(asm)
        select(lm)
        before = list(doc.UndoNames)
        press("FoamCAD_AssemblyGround")
        check("Fix / Float fixes a floating component (%d -> %d grounded)" % (base, grounded_count(asm)),
              grounded_count(asm) == base + 1)
        select(lm)
        press("FoamCAD_AssemblyGround")
        check("pressing it again floats it (back to %d grounded)" % base, grounded_count(asm) == base)
        check("each press is one undo step", len(doc.UndoNames) >= len(before) + 2)

        # ------------------------------------- joint card: suppress, multi-edit
        select(jo1)

        def single(dialog):
            box = dialog.findChild(QtWidgets.QCheckBox, "FoamCADJointSuppressed")
            ok = box is not None and not box.isChecked()
            box.setChecked(True)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return ok

        seen = modal_joint_card(single)
        check("joint card shows an unchecked Suppress box and applies (%s)" % seen.get("error"),
              seen.get("value") is True and getattr(jo1, "Suppressed", False) and not jo2.Suppressed)
        select(jo1, jo2)

        def multi(dialog):
            box = dialog.findChild(QtWidgets.QCheckBox, "FoamCADJointSuppressed")
            lines = [w for w in dialog.findChildren(QtWidgets.QComboBox) if w.isVisible()]
            state = (box.isChecked() if box else None, len(lines))
            box.setChecked(True)
            dialog.grab().save(str(shots / "joint-multi-edit.png"))
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return state

        before = list(doc.UndoNames)
        seen = modal_joint_card(multi)
        check("multi-edit card opens on two joints, hiding the type combo (%s)" % (seen,),
              "value" in seen and seen["value"][1] == 0)
        check("multi-edit suppresses both joints in one undo step",
              jo1.Suppressed and jo2.Suppressed and len(doc.UndoNames) == len(before) + 1)
        doc.undo()
        settle(0.3)
        check("undo restores the previous suppression (%s, %s)" % (jo1.Suppressed, jo2.Suppressed),
              jo1.Suppressed and not jo2.Suppressed)
        doc.redo()
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm.Name, joints=[j1, j2], suppressed=False)
        check("joints are re-enabled", not jo1.Suppressed and not jo2.Suppressed)

        # --------------------------------------------- configuration states
        cfgui._ask_save = lambda assembly, names, *_: ("Stated", "joint+colour", False, ["joints", "appearance"])
        cfgui._ask_overwrite = lambda name: True
        select(asm)
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm.Name, joint=j2, suppressed=True)
        run("CAD.APPEARANCE.SET", objects=[lp.Name], color=[1.0, 0.0, 0.0])
        select(asm)
        press("FoamCAD_AssemblyConfigSave", menu=True)  # PLAN-035 A1: under Apply configuration
        check("Save configuration with states stored them (%s)"
              % assembly_configs.configuration_names(asm),
              "Stated" in assembly_configs.configuration_names(asm))
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm.Name, joint=j2, suppressed=False)
        run("CAD.APPEARANCE.SET", objects=[lp.Name], color=[0.0, 1.0, 0.0])
        cfgui._ask_choice = lambda title, label, items, *_: "Stated"
        select(asm)
        press("FoamCAD_AssemblyConfigApply")
        check("Apply configuration restores the joint suppression", jo2.Suppressed and not jo1.Suppressed)
        check("Apply configuration restores the colour",
              tuple(round(c, 2) for c in lp.ViewObject.ShapeColor[:3])[0] > 0.9
              if hasattr(lp.ViewObject, "ShapeColor") else True)
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm.Name, joint=j2, suppressed=False)

        # ------------------------------------------------- flexible sub-assembly
        sub = run("CAD.ASSEMBLY.CREATE", name="Sub").created[0].identifier
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Inner", length=mm(3), width=mm(3), height=mm(3))
        run("CAD.ASSEMBLY.INSERT", assembly=sub, source="Inner", name="L_Inner")
        sub_link = doc.getObject(run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=sub,
                                     name="L_Sub").created[0].identifier)
        def until(cond, seconds=8.0):  # round B: the toggle commits in a worker (2D.2); wait for it
            end = time.time() + seconds
            while not cond() and time.time() < end:
                settle(0.1)
            return cond()

        select(sub_link)
        press("FoamCAD_AssemblyFlexible")
        check("Flexible / Rigid frees a rigid sub-assembly occurrence", until(lambda: sub_link.Rigid is False))
        select(sub_link)
        press("FoamCAD_AssemblyFlexible")
        check("pressing it again makes it rigid", until(lambda: sub_link.Rigid is True))

        # --------------------------------------------------------- isolate modes
        select(lm)
        undo_names = list(doc.UndoNames)
        press("FoamCAD_AssemblyIsolateTransparent", menu=True)
        others = [o for o in (lf, lp, lo) if o.ViewObject.Visibility]
        ghosted = [o for o in others if (hasattr(o.ViewObject, "Transparency") and o.ViewObject.Transparency > 50)
                   or (o.ViewObject.OverrideMaterial and o.ViewObject.ShapeMaterial.Transparency > 0.5)]
        check("see-through isolate keeps the others visible and ghosted (%d of %d)" % (len(ghosted), len(others)),
              len(others) == 3 and len(ghosted) == 3)
        check("the isolated component stays solid",
              not lm.ViewObject.OverrideMaterial or lm.ViewObject.ShapeMaterial.Transparency < 0.5)
        window.grab().save(str(shots / "isolate-see-through.png"))
        press("FoamCAD_AssemblyExitIsolation", menu=True)
        check("Exit isolation restores the looks",
              all(not o.ViewObject.OverrideMaterial or o.ViewObject.ShapeMaterial.Transparency < 0.5
                  for o in (lf, lm, lp, lo)))
        select(lm)
        press("FoamCAD_AssemblyIsolate")
        check("hide-others isolate still hides the rest", lm.ViewObject.Visibility
              and not lf.ViewObject.Visibility and not lo.ViewObject.Visibility)
        press("FoamCAD_AssemblyExitIsolation", menu=True)
        check("exit shows them again", lf.ViewObject.Visibility and lo.ViewObject.Visibility)
        check("PLAN-021 A5-11: isolate and exit add no undo step", list(doc.UndoNames) == undo_names,
              "%s -> %s" % (undo_names[:3], list(doc.UndoNames)[:3]))

        # ------------------------------------------------------------ Drag card
        select(lo)
        press("FoamCAD_AssemblyDrag", menu=True)  # A5-15: an entry of the Move menu
        dialog = card("FoamCADAssemblyDragCard")
        check("Drag card opens from the ribbon", dialog is not None)
        if dialog is not None:
            start = [round(v, 6) for v in lo.Placement.Base]
            dx = dialog.findChild(QtWidgets.QDoubleSpinBox, "FoamCADDragDX")
            status = dialog.findChild(QtWidgets.QLabel, "FoamCADDragStatus")
            okb = dialog.findChild(QtWidgets.QPushButton, "FoamCADCardOk")
            check("Drag card shows all its fields (xyz, rotate, axis, collide, stop)",
                  all(dialog.findChild(t, n) is not None for t, n in (
                      (QtWidgets.QDoubleSpinBox, "FoamCADDragDY"), (QtWidgets.QDoubleSpinBox, "FoamCADDragDZ"),
                      (QtWidgets.QDoubleSpinBox, "FoamCADDragAngle"), (QtWidgets.QComboBox, "FoamCADDragAxis"),
                      (QtWidgets.QCheckBox, "FoamCADDragCollision"), (QtWidgets.QCheckBox, "FoamCADDragStop"))))
            check("Move is disabled until a move is typed", not okb.isEnabled())
            dx.setValue(-190.0)
            settle(0.8)
            check("live preview names the collision (%s)" % status.text(),
                  "COLLIDES" in status.text() and "L_Frame" in status.text())
            check("preview moved nothing", [round(v, 6) for v in lo.Placement.Base] == start)
            dialog.findChild(QtWidgets.QCheckBox, "FoamCADDragStop").setChecked(True)
            settle(0.8)
            check("stop-at-collision reports where it stopped (%s)" % status.text(),
                  "stopped at" in status.text())
            window.grab().save(str(shots / "drag-card.png"))
            okb.click()
            _idle()
            settle(0.8)
            moved = lo.Placement.Base.x
            check("Move commits: obstacle stopped short of the frame (x=%.3f)" % moved,
                  0.0 < moved < 200.0 and abs(moved - 200.0) > 1.0)
            doc.undo()
            settle(0.4)
            check("ONE undo returns the obstacle: the commit is one undo step (UndoNames is capped at 20)",
                  abs(lo.Placement.Base.x - 200.0) < 1e-6)
            check("the card closes after Move", card("FoamCADAssemblyDragCard") is None)
        select(lo)
        press("FoamCAD_AssemblyDrag", menu=True)  # A5-15: an entry of the Move menu
        dialog = card("FoamCADAssemblyDragCard")
        if dialog is not None:
            dialog.findChild(QtWidgets.QDoubleSpinBox, "FoamCADDragDX").setValue(-50.0)
            settle(0.6)
            QtWidgets.QApplication.sendEvent(dialog, QtGui.QKeyEvent(
                QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
            settle(0.4)
            check("Esc cancels the Drag card and commits nothing",
                  card("FoamCADAssemblyDragCard") is None and abs(lo.Placement.Base.x - 200.0) < 1e-6)

        # ------------------------------------------------------------ Mass card
        select(asm)
        press("FoamCAD_AssemblyMass")
        dialog = card("FoamCADAssemblyMassCard")
        check("Mass card opens from the ribbon", dialog is not None)
        if dialog is not None:
            table = dialog.findChild(QtWidgets.QTableWidget, "FoamCADMassTable")
            summary = dialog.findChild(QtWidgets.QLabel, "FoamCADMassSummary")
            check("Mass card lists every part and says which have no density (%s)" % summary.text()[:80],
                  table.rowCount() >= 4 and "No density" in summary.text())
            dialog.findChild(QtWidgets.QDoubleSpinBox, "FoamCADMassDefaultDensity").setValue(7850.0)
            dialog.findChild(QtWidgets.QPushButton, "FoamCADMassCalculate").click()
            settle(0.6)
            check("a default density weighs every part (%s)" % summary.text()[:90],
                  summary.text().startswith("Total") and "No density" not in summary.text()
                  and "centre of mass" in summary.text())
            # PLAN-021 A5-17: type a density in one part's kg/m³ cell, Recalculate: that part alone takes it
            before = summary.text()
            first = table.item(0, 2)
            table.editItem(first)
            settle(0.2)
            editor = table.viewport().focusWidget() or app.focusWidget()
            if isinstance(editor, QtWidgets.QLineEdit):
                editor.setText("1000")
                QtWidgets.QApplication.sendEvent(editor, QtGui.QKeyEvent(
                    QtCore.QEvent.KeyPress, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier))
            else:
                first.setText("1000")
            settle(0.2)
            dialog.findChild(QtWidgets.QPushButton, "FoamCADMassCalculate").click()
            settle(0.6)
            cells = [table.item(i, 2).text() for i in range(table.rowCount())]
            check("a density typed in one part's cell overrides that part only (%s)" % cells,
                  cells[0] == "1000" and "7850" in cells[1:]
                  and summary.text().startswith("Total") and summary.text() != before)
            check("the other columns stay read-only",
                  not (table.item(0, 0).flags() & QtCore.Qt.ItemIsEditable)
                  and bool(table.item(0, 2).flags() & QtCore.Qt.ItemIsEditable))
            dialog.grab().save(str(shots / "mass-card.png"))
            dialog.close()

        # ----------------------------------------- independent copy: a non-modal name form (BUG-2988), Done
        select(lp)
        count = len([o for o in asm.Group if o.TypeId.endswith("Link")])
        seen_modal = []
        timer = QtCore.QTimer()
        timer.setInterval(100)
        timer.timeout.connect(lambda: seen_modal.append(app.activeModalWidget()) if app.activeModalWidget() else None)
        timer.start()
        press("FoamCAD_AssemblyIndependentCopy", menu=True)
        settle(0.6)
        timer.stop()
        check("Independent copy of one occurrence opens no modal question", not seen_modal)
        options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        done = next((b for b in (options.findChildren(QtWidgets.QPushButton) if options else ())
                     if b.text() == "Done" and b.isVisible()), None)
        check("its name form is open with Done", done is not None)
        if done is not None:
            done.click()
        settle(0.8)
        check("it adds one auto-named occurrence",
              len([o for o in asm.Group if o.TypeId.endswith("Link")]) == count + 1)
        FoamGui.activeDocument().activeView().fitAll()
        window.grab().save(str(shots / "assembly-final.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        cfgui._ask_save, cfgui._ask_overwrite, cfgui._ask_choice = cf_patched
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("ASSEMBLY D3 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_d3_gui_check"):
    sys.exit(main())
