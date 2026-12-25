# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the joint card's "Keep parts where they are" box.

A person picks two placed occurrences, opens Create joint, ticks the box and
applies: the tilted part must stay where it was placed instead of snapping
onto the grounded part's origin. The box shows only for joint types that can
lock their connectors.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import _pump_until as pump_until, wait_idle  # noqa: E402
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_JOINT_KEEP_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-assembly_joint_keep_position_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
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

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
    window = FoamGui.getMainWindow()
    doc = FoamApp.newDocument("JointKeepGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        base = run("CAD.PRIMITIVE.CREATE", kind="box", name="Base", length=mm(20), width=mm(20),
                   height=mm(5)).created[0].identifier
        arm = run("CAD.PRIMITIVE.CREATE", kind="box", name="Arm", length=mm(10), width=mm(4),
                  height=mm(2)).created[0].identifier
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=base).created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=arm).created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=la, position=[mm(30), mm(5), mm(7)],
            rotation=deg(-90), axis="Y")
        run("CAD.ASSEMBLY.PLACE", target=la, rotation=deg(-45), axis="X", relative_rotation=True)
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=lb)
        link = doc.getObject(la)
        pose = FoamApp.Placement(link.Placement)
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        seen = {"card": False, "hidden_for_distance": None, "error": ""}

        def drive():
            card = next((d for d in window.findChildren(QtWidgets.QDialog)
                         if d.objectName() == "FoamCADAssemblyJointCard" and d.isVisible()), None)
            if card is None:
                return
            timer.stop()
            seen["card"] = True
            kind = card.findChild(QtWidgets.QComboBox)
            box = card.findChild(QtWidgets.QCheckBox, "FoamCADJointKeepPosition")
            kind.setCurrentText("Distance")
            seen["hidden_for_distance"] = box is not None and not box.isVisible()
            kind.setCurrentText("Fixed")
            seen["shown_for_fixed"] = box is not None and box.isVisible()
            edits = [e for e in card.findChildren(QtWidgets.QLineEdit)
                     if e.accessibleName().startswith("Connector")]
            edits[0].setText(lb)
            edits[1].setText(la)
            if box is not None:
                box.setChecked(True)
            card.grab().save(str(output / "joint-keep-position-card.png"))
            closed = []
            card.finished.connect(lambda *_args: closed.append(True))
            card.findChild(QtWidgets.QDialogButtonBox).button(
                QtWidgets.QDialogButtonBox.Ok).click()
            # BUG-4976: the card closes when the joint is made, and stays open with the reason when it is refused
            pump_until(lambda: closed or card._foamcad_invalid_text(), 5.0)
            if not closed:
                seen["error"] = " | ".join(l.text() for l in card.findChildren(QtWidgets.QLabel))
                card.reject()

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lb)
        FoamGui.Selection.addSelection(doc.Name, la)
        timer = QtCore.QTimer(window)
        timer.timeout.connect(drive)
        timer.start(50)
        watchdog = QtCore.QTimer(window)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: [d.reject() for d in window.findChildren(QtWidgets.QDialog)
                                          if d.objectName() == "FoamCADAssemblyJointCard"
                                          and d.isVisible()])
        watchdog.start(8000)
        try:
            FoamGui.runCommand("FoamCAD_AssemblyJointCreate")
            # BUG-3045: the card is non-modal since PLAN-021 A5-06, so runCommand returns with it still open; the
            # timer drives it while events are pumped here, and the joint it applies is a scheduled command
            pump_until(lambda: seen["card"] and not any(d.isVisible() for d in window.findChildren(QtWidgets.QDialog)
                                                        if d.objectName() == "FoamCADAssemblyJointCard"), 15.0)
            wait_idle()
        finally:
            timer.stop()
            watchdog.stop()
        check("Create joint card opens from the command", seen["card"])
        check("keep box hidden for a Distance joint", seen["hidden_for_distance"])
        check("keep box shown for a Fixed joint", seen.get("shown_for_fixed"))
        check("card applied without error (%s)" % seen["error"], not seen["error"])
        joints = [o for o in doc.Objects if getattr(o, "JointType", "") == "Fixed"]
        check("one Fixed joint was created", len(joints) == 1)
        run("CAD.ASSEMBLY.SOLVE", assembly=asm)
        moved = (link.Placement.Base - pose.Base).Length
        turned = (link.Placement.Rotation.multVec(FoamApp.Vector(1, 2, 3))
                  - pose.Rotation.multVec(FoamApp.Vector(1, 2, 3))).Length
        check("the arm stays where it was placed (moved %.2g mm, turn %.2g)" % (moved, turned),
              moved < 1e-6 and turned < 1e-6)
        window.grab().save(str(output / "joint-keep-position-view.png"))

        # BUG-089: the Rename command (ribbon / assembly tree) relabels a joint
        # through CAD.ASSEMBLY.RENAME, and a later JointType change keeps the name.
        joint = joints[0] if joints else None
        wanted = "J_M1_MOT_BearingBall_01"
        prompt = {"title": ""}

        def answer():
            dialog = next((d for d in window.findChildren(QtWidgets.QInputDialog)
                           if d.isVisible()), None)
            if dialog is None:
                return
            rename_timer.stop()
            prompt["title"] = dialog.windowTitle()
            dialog.setTextValue(wanted)
            dialog.accept()

        FoamGui.Selection.clearSelection()
        if joint is not None:
            FoamGui.Selection.addSelection(doc.Name, joint.Name)
        undos = doc.UndoCount
        rename_timer = QtCore.QTimer(window)
        rename_timer.timeout.connect(answer)
        rename_timer.start(50)
        try:
            FoamGui.runCommand("FoamCAD_AssemblyRename")
        finally:
            rename_timer.stop()
        check("Rename opens a joint prompt (%r)" % prompt["title"], prompt["title"] == "Rename joint")
        check("Rename relabels the joint in one undo step (%s)" % getattr(joint, "Label", None),
              joint is not None and joint.Label == wanted and doc.UndoCount == undos + 1)
        if joint is not None:
            joint.JointType = "Ball"
            check("a JointType change keeps the renamed label (%s)" % joint.Label,
                  joint.Label == wanted)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("JOINT KEEP POSITION GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_joint_keep_position_gui_check"):
    sys.exit(main())
