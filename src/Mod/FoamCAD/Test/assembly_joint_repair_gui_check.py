# SPDX-License-Identifier: LGPL-2.1-or-later
"""Replayable GUI repair card and native joint persistence check.

Run with Distribution/gui_evidence.py. This script never starts another GUI.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle as _wait_idle  # noqa: E402 - BUG-2868: the card's scheduled repair

import json
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    from Gui.commands import invoke

    output = Path(os.environ.get("FOAMCAD_JOINT_REPAIR_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-assembly_joint_repair_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    passed = failed = 0

    def check(label, good):
        nonlocal passed, failed
        passed += bool(good)
        failed += not bool(good)
        print("[%s] %s" % ("PASS" if good else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        check(operation + " commits", result is not None and result.succeeded)
        if result is None or not result.succeeded:
            raise RuntimeError(getattr(result, "message", "No result"))
        return result

    doc = FoamApp.newDocument("JointRepairGUI")
    try:
        first = doc.addObject("Part::Box", "First")
        second = doc.addObject("Part::Box", "Second")
        second.Placement.Base = FoamApp.Vector(30, 0, 0)
        doc.recompute()
        assembly = run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
        x = run("CAD.ASSEMBLY.INSERT", assembly=assembly, source=first.Name).created[0].identifier
        y = run("CAD.ASSEMBLY.INSERT", assembly=assembly, source=second.Name).created[0].identifier
        run("CAD.ASSEMBLY.GROUND", assembly=assembly, target=x)
        name = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=assembly, joint_type="Fixed",
                   reference1=x + ".Face1", reference2=y + ".Face1").created[0].identifier
        joint = doc.getObject(name)
        window = FoamGui.getMainWindow()
        app = QtWidgets.QApplication.instance()
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()

        def card_repair(*, explicit=False):
            before = getattr(joint, "Reference1", None)
            observed = {"card": False, "preview_unchanged": False,
                        "image": False, "error": ""}

            def inspect_and_apply():
                card = next((item for item in window.findChildren(QtWidgets.QDialog)
                             if item.objectName() == "FoamCADAssemblyJointRepairCard"
                             and item.isVisible()), None)
                observed["card"] = card is not None
                if card is None:
                    return
                inspect_timer.stop()
                fields = card.findChildren(QtWidgets.QLineEdit)
                if explicit:
                    fields[0].setText(x + ".Face1")
                    card.findChild(QtWidgets.QCheckBox,
                                   "FoamCADJointRepairExplicit1").setChecked(True)
                observed["preview_unchanged"] = (joint.Reference1 == before)
                image = output / ("joint-repair-explicit.png" if explicit
                                  else "joint-repair-auto.png")
                observed["image"] = window.grab().save(str(image)) and image.exists()
                card.grab().save(str(output / ("joint-repair-explicit-card.png" if explicit
                                               else "joint-repair-auto-card.png")))
                button = card.findChild(QtWidgets.QDialogButtonBox)
                button.button(QtWidgets.QDialogButtonBox.Ok).click()
                if card.isVisible():
                    labels = [label.text() for label in card.findChildren(QtWidgets.QLabel)]
                    observed["error"] = " | ".join(labels)
                    card.reject()

            def reject_stuck_card():
                card = next((item for item in window.findChildren(QtWidgets.QDialog)
                             if item.objectName() == "FoamCADAssemblyJointRepairCard"
                             and item.isVisible()), None)
                if card is not None and card.isVisible():
                    observed["error"] = "repair card did not complete within five seconds"
                    card.reject()

            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, name)
            inspect_timer = QtCore.QTimer(window)
            inspect_timer.timeout.connect(inspect_and_apply)
            inspect_timer.start(50)
            watchdog = QtCore.QTimer(window)
            watchdog.setSingleShot(True)
            watchdog.timeout.connect(reject_stuck_card)
            watchdog.start(5000)
            def card_open():
                return any(item.objectName() == "FoamCADAssemblyJointRepairCard" and item.isVisible()
                           for item in window.findChildren(QtWidgets.QDialog))

            try:
                FoamGui.runCommand("FoamCAD_AssemblyJointRepair")
                # BUG-2868: the card is non-modal since PLAN-021 A5-06 (assembly_ui._exec), so runCommand returns
                # at once: pump until the card was found and answered (or the watchdog closed it), then until the
                # repair it scheduled has settled, before Reference1 is read
                end = time.time() + 8.0
                while (inspect_timer.isActive() or card_open()) and time.time() < end:
                    app.processEvents()
                    time.sleep(0.02)
                _wait_idle(30.0)
            finally:
                inspect_timer.stop()
                watchdog.stop()
                inspect_timer.deleteLater()
                watchdog.deleteLater()
            check("repair card opens", observed["card"])
            check("repair preview leaves joint unchanged", observed["preview_unchanged"])
            check("full-window screenshot saved", observed["image"])
            check("repair card applied", not observed["error"])
            if observed["error"]:
                print("[DIAG] " + observed["error"], flush=True)

        joint.Reference1 = None
        card_repair()
        check("GUI auto repair restores native reference", joint.Reference1[0] is doc.getObject(x))
        doc.undo()
        check("one undo restores broken reference", doc.getObject(name).Reference1 is None)
        doc.redo()
        joint = doc.getObject(name)
        check("one redo restores repaired reference", joint.Reference1[0] is doc.getObject(x))

        joint.Reference1 = None
        joint.FoamCADConnector1 = json.dumps({"document": doc.Name, "object": x,
                                               "subelements": ["Face999", "Face999"]})
        card_repair(explicit=True)
        check("GUI explicit replacement restores reference", joint.Reference1[0] is doc.getObject(x))
        path = output / "joint-repair.FCStd"
        doc.saveAs(str(path))
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(str(path))
        restored = doc.getObject(name)
        check("save/reopen retains repaired joint", restored.Reference1[0] is doc.getObject(x)
              and restored.FoamCADConnector1)
    except Exception:
        traceback.print_exc()
        check("GUI repair replay completes", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("JOINT REPAIR GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_joint_repair_gui_check"):
    sys.exit(main())
