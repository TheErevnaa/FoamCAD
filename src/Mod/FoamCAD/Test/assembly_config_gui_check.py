# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Assembly > Configurations from the ribbon.

A person hides the frame, clicks Save configuration…, names it; shows
everything and saves a second one; applies the first from Apply
configuration…; opens Explode…, sees the cyan preview of the exploded
positions, presses Done, and goes back with Apply configuration… → Assembled.
The name/choice dialogs are answered by patching the module's ``_ask_*``
helpers; every button press is the real ribbon action and every change the
real facade op.
"""
from job_wait import resolve as _settled, wait_idle  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import tempfile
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
    ui = sys.modules.get("Gui.commands_assembly_config")
    if ui is None:
        import Gui.commands_assembly_config as ui

    shots = Path(os.environ.get(
        "FOAMCAD_CONFIG_SHOTS",
        os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-assembly_config_gui_check"))).resolve()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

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
        """Trigger the ribbon control, not FoamGui.runCommand."""
        if menu:
            control = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
            check("ribbon menu entry %s exists" % name, control is not None)
            control.parent().aboutToShow.emit()  # what opening the drop-down does
            check("ribbon menu entry %s is enabled once the menu opens" % name,
                  control.isEnabled())
            control.trigger()
        else:
            control = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
            check("ribbon button %s exists" % name, control is not None)
            control.click()
        settle()
        for _step in range(2):  # BUG-4924: a command lists in one job and applies in the next; 0.4 s was not always enough
            wait_idle(60.0)
            settle(0.1)

    def same(a, b, tol=1e-9):
        probe = (FoamApp.Vector(1, 2, 3), FoamApp.Vector(-4, 0.5, 7))
        return all((a.multVec(p) - b.multVec(p)).Length < tol for p in probe)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    patched = (ui._ask_save, ui._ask_overwrite, ui._ask_choice)
    doc = FoamApp.newDocument("AssemblyConfigGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activateWorkbench("AssemblyWorkbench")
        settle(0.5)
        frame = run("CAD.PRIMITIVE.CREATE", kind="box", name="Frame", length=mm(60),
                    width=mm(60), height=mm(6)).created[0].identifier
        motor = run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Motor", radius=mm(6),
                    height=mm(10)).created[0].identifier
        prop = run("CAD.PRIMITIVE.CREATE", kind="box", name="Prop", length=mm(50),
                   width=mm(6), height=mm(1)).created[0].identifier
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="Quad").created[0].identifier)
        links = [doc.getObject(c.identifier) for c in run(
            "CAD.ASSEMBLY.INSERT", assembly=asm.Name,
            sources=[{"object": frame, "name": "L_Frame"}, {"object": motor, "name": "L_Motor"},
                     {"object": prop, "name": "L_Prop"}], fix_first=False).created]  # OD-10: grounded below
        l_frame, l_motor, l_prop = links
        run("CAD.ASSEMBLY.PLACE", target=l_motor.Name, position=[mm(24), mm(24), mm(6)])
        run("CAD.ASSEMBLY.PLACE", target=l_prop.Name, position=[mm(0), mm(21), mm(16)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm.Name, target=l_frame.Name)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed",
            reference1=l_frame.Name, reference2=l_motor.Name, keep_position=True)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed",
            reference1=l_motor.Name, reference2=l_prop.Name, keep_position=True)
        run("CAD.ASSEMBLY.SOLVE", assembly=asm.Name)
        for obj in (frame, motor, prop):  # sources hidden: the assembly shows its links
            doc.getObject(obj).Visibility = False
        FoamGui.SendMsgToActiveView("ViewFit")
        FoamGui.activeDocument().activeView().viewIsometric()
        assembled = {o.Name: FoamApp.Placement(o.Placement) for o in links}

        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == "Assembly":
                    tabs.setCurrentIndex(index)
        settle(0.5)
        # PLAN-035 A1: the configuration commands sit in the Present group, Save/Delete in Apply's menu
        check("Assembly ribbon has the Present group", window.findChild(
            QtWidgets.QWidget, "FoamCADRibbonGroup_Assembly_Present") is not None)

        # Save configuration… twice: frame hidden, then everything.
        asked = []
        ui._ask_save = lambda assembly, names, *_: asked.append(list(names)) or (
            "No frame" if not asked[1:] else "All", "motors and props", False)
        ui._ask_overwrite = lambda name: True
        l_frame.Visibility = False
        select(asm)
        press("FoamCAD_AssemblyConfigSave", menu=True)
        l_frame.Visibility = True
        select(asm)
        press("FoamCAD_AssemblyConfigSave", menu=True)
        check("Save configuration… stored both (%s)" % assembly_configs.configuration_names(asm),
              assembly_configs.configuration_names(asm) == ["No frame", "All"])
        # PLAN-021 A5-17: "Only the selected components" (visible) and Notes (metadata) from the Save form
        ui._ask_save = lambda assembly, names, *_: ui.save_answer(
            {"name": "Motor only", "visible": ui.SELECTED_ONLY, "metadata": "revision=B; finish=anodised"})
        select(l_motor)
        press("FoamCAD_AssemblyConfigSave", menu=True)
        row = assembly_configs._find(assembly_configs.stored(asm), "Motor only") or {}
        check("Save with 'Only the selected components' records just the motor as shown (%s)" % row.get("visible"),
              row.get("explicit") == [l_motor.Name] and l_motor.Name in row.get("visible", ())
              and l_frame.Name not in row.get("visible", ()))
        check("its notes are stored as metadata (%s)" % row.get("metadata"),
              row.get("metadata") == {"revision": "B", "finish": "anodised"})

        offered = []
        ui._ask_choice = lambda title, label, items, *_: offered.append(list(items)) or "No frame"
        select(asm)
        press("FoamCAD_AssemblyConfigApply")
        check("Apply configuration… offers the stored names (%s)" % offered[-1:],
              # BUG-2867: the PLAN-021 A5-17 step above stored 'Motor only' as a third configuration
              offered and offered[-1] == ["No frame", "All", "Motor only"])
        check("applying 'No frame' hides the frame and keeps the rest shown",
              not l_frame.Visibility and l_motor.Visibility and l_prop.Visibility)
        ui._ask_choice = lambda title, label, items, *_: offered.append(list(items)) or "All"
        press("FoamCAD_AssemblyConfigApply")
        check("applying 'All' shows the frame again", l_frame.Visibility)

        # Explode… : options dock, live preview, Done.
        select(l_motor, l_prop)
        press("FoamCAD_AssemblyExplode")
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("Explode… opens the Options dock", dock is not None and dock.isVisible())
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("Explode options show name, mode, factor, X/Y/Z offset and show-now (%s)"
              % sorted(fields),
              {"name", "mode", "factor", "position_x", "position_y", "position_z", "show"} <= set(fields))
        if {"mode", "position_z"} <= set(fields):
            fields["mode"][0].setCurrentText(ui.OFFSET)
            fields["position_z"][0].setValue(30.0)
        chooser = next((box for box in dock.findChildren(QtWidgets.QComboBox)
                        if box.accessibleName() == "Dimension to drag"), None)
        drag = chooser.findData("position_z") if chooser is not None else -1
        check("the in-canvas handle can drag Offset Z", drag >= 0)
        if drag >= 0:
            chooser.setCurrentIndex(drag)
        settle(1.5)
        from Gui import preview as preview_module
        overlay = preview_module._OVERLAY[0]
        check("live preview draws the exploded ghosts", overlay is not None)
        check("preview leaves the model assembled",
              all(same(o.Placement, assembled[o.Name]) for o in links))
        shots.mkdir(parents=True, exist_ok=True)
        shot = shots / "gui-assembly-configs.png"
        window.grab().save(str(shot))
        dock._foamcad_apply_button.click()
        settle(0.8)
        row = [r for r in assembly_configs.stored(asm)["configurations"] if r["name"] == "Exploded"]
        check("Done saved the 'Exploded' configuration", bool(row))
        lift = l_prop.Placement.Base - assembled[l_prop.Name].Base
        check("Done shows it: selected motor and prop lifted +30 Z, frame unmoved",
              abs(lift.z - 30) < 1e-9 and same(l_frame.Placement, assembled[l_frame.Name]))
        settle(0.5)
        exploded_shot = shots / "gui-assembly-configs-exploded.png"
        window.grab().save(str(exploded_shot))

        # BUG-067: the exploded pose survives re-solves until it is collapsed.
        lifted = {o.Name: FoamApp.Placement(o.Placement) for o in links}

        def still_exploded():
            return all(same(o.Placement, lifted[o.Name], 1e-6) for o in links)

        asm.touch()
        settle(0.5)
        press("Std_Refresh")
        check("BUG-067: ribbon Recompute (Assembly re-solves) keeps the exploded pose",
              still_exploded() and "Touched" not in asm.State)
        run("CAD.FEATURE.SET", object=frame, property="Height", value=mm(8))
        settle(0.5)
        check("BUG-067: an unrelated edit (frame height) keeps the exploded pose",
              still_exploded() and abs(doc.getObject(frame).Height.Value - 8) < 1e-9)
        press("Std_Undo")
        settle(0.8)
        check("BUG-067: one ribbon Undo reverts that edit and the pose stays exploded",
              abs(doc.getObject(frame).Height.Value - 6) < 1e-9 and still_exploded())
        select(asm)
        press("FoamCAD_AssemblySolve", menu=True)  # PLAN-035 A1: in a menu
        check("BUG-067: ribbon Solve while exploded collapses to the exact assembled pose",
              all(same(o.Placement, assembled[o.Name], 1e-6) for o in links)
              and assembly_configs.stored(asm)["assembled"] is None)
        press("Std_Undo")
        settle(0.8)
        check("BUG-067: one Undo of that Solve returns to the exploded state",
              still_exploded() and assembly_configs.exploded_target(asm) is not None)

        ui._ask_choice = lambda title, label, items, *_: offered.append(list(items)) or items[0]
        select(asm)
        press("FoamCAD_AssemblyConfigApply")
        check("Apply offers 'Assembled' first while exploded (%s)" % offered[-1:],
              offered[-1][0] == ui.ASSEMBLED)
        check("Assembled restores the exact solved placements",
              all(same(o.Placement, assembled[o.Name]) for o in links))

        ui._ask_choice = lambda title, label, items, *_: "No frame"
        press("FoamCAD_AssemblyConfigDelete", menu=True)
        check("Delete configuration… forgets it (%s)" % assembly_configs.configuration_names(asm),
              # BUG-2867: 'Motor only' (PLAN-021 A5-17, above) stays; only 'No frame' is deleted
              assembly_configs.configuration_names(asm) == ["All", "Motor only", "Exploded"])
        solve = _settled(invoke("CAD.ASSEMBLY.SOLVE", assembly=asm.Name))
        check("assembly still solves after the configuration round trip",
              solve is not None and solve.succeeded
              and all(same(o.Placement, assembled[o.Name], 1e-6) for o in links))
        check("screenshot saved: %s" % shot, shot.is_file())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        ui._ask_save, ui._ask_overwrite, ui._ask_choice = patched
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("ASSEMBLY CONFIG GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_config_gui_check"):
    sys.exit(main())
