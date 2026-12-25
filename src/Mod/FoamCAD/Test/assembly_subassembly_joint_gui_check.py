# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: joints picked inside sub-assemblies (BUG-060).

A person picks two sub-assemblies of a nested module (Root/Mod/{Static,
Rotating}) and creates a Revolute from the joint card: the joint must go into
Mod, ground its base (Static) in Mod's frame, and driving it must turn the
whole Rotating group about the motor axis while Static stays.  Then a face
picked on a part inside another sub-assembly, joined to a part in the root:
the joint goes into Root and is rooted at that sub-assembly.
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

    output = Path(os.environ.get("FOAMCAD_SUBASM_JOINT_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-assembly_subassembly_joint_gui_check"))).resolve()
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

    def world(obj):
        placement = obj.Placement
        parent = obj.getParentGeoFeatureGroup()
        while parent is not None:
            placement = parent.Placement * placement
            parent = parent.getParentGeoFeatureGroup()
        return placement

    def same(a, b, tol=1e-6):
        probe = (FoamApp.Vector(1, 2, 3), FoamApp.Vector(-4, 0.5, 7))
        return all((a.multVec(p) - b.multVec(p)).Length < tol for p in probe)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
    window = FoamGui.getMainWindow()
    doc = FoamApp.newDocument("SubAsmJointGUI")

    def through_card(picks, joint_type, shot):
        """Pick, run Create joint, choose the type, tick keep, apply."""
        seen = {"card": False, "refs": None, "error": ""}

        def drive():
            card = next((d for d in window.findChildren(QtWidgets.QDialog)
                         if d.objectName() == "FoamCADAssemblyJointCard" and d.isVisible()), None)
            if card is None:
                return
            timer.stop()
            seen["card"] = True
            card.findChild(QtWidgets.QComboBox).setCurrentText(joint_type)
            seen["refs"] = [e.text() for e in card.findChildren(QtWidgets.QLineEdit)
                            if e.accessibleName().startswith("Connector")]
            box = card.findChild(QtWidgets.QCheckBox, "FoamCADJointKeepPosition")
            if box is not None:
                box.setChecked(True)
            card.grab().save(str(output / shot))
            closed = []
            card.finished.connect(lambda *_args: closed.append(True))
            card.findChild(QtWidgets.QDialogButtonBox).button(
                QtWidgets.QDialogButtonBox.Ok).click()
            # BUG-4976: the card closes when the joint is made, and stays open with the reason when it is refused
            pump_until(lambda: closed or card._foamcad_invalid_text(), 5.0)
            if not closed:
                seen["error"] = " | ".join(l.text() for l in card.findChildren(QtWidgets.QLabel)
                                           if l.text())
                card.reject()

        FoamGui.Selection.clearSelection()
        for obj_name, sub in picks:
            FoamGui.Selection.addSelection(doc.Name, obj_name, sub)
        timer = QtCore.QTimer(window)
        timer.timeout.connect(drive)
        timer.start(50)
        watchdog = QtCore.QTimer(window)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: [d.reject() for d in window.findChildren(QtWidgets.QDialog)
                                          if d.objectName() in ("FoamCADAssemblyJointCard",)
                                          or (d.isModal() and d.isVisible())])
        watchdog.start(10000)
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
        return seen

    try:
        FoamApp.setActiveDocument(doc.Name)
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Bulk", length=mm(10), width=mm(10), height=mm(10))
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Carrier", radius=mm(5), height=mm(4))
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Blade", length=mm(40), width=mm(4), height=mm(2))
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hub", radius=mm(3), height=mm(8))
        run("CAD.ASSEMBLY.CREATE", name="Root")
        run("CAD.ASSEMBLY.INSERT", assembly="Root", source="Bulk", name="L_Bulk")
        run("CAD.ASSEMBLY.GROUND", assembly="Root", target="L_Bulk")
        run("CAD.ASSEMBLY.CREATE", name="Mod", parent="Root")
        for sub in ("Static", "Rotating"):
            run("CAD.ASSEMBLY.CREATE", name=sub, parent="Mod")
            run("CAD.ASSEMBLY.PLACE", target=sub, position=[mm(-75), mm(100), mm(100)],
                rotation=deg(-90), axis="Y")
            run("CAD.ASSEMBLY.PLACE", target=sub, rotation=deg(-45), axis="X", relative_rotation=True)
        run("CAD.ASSEMBLY.INSERT", assembly="Static", source="Carrier", name="L_Carrier")
        run("CAD.ASSEMBLY.INSERT", assembly="Rotating", source="Blade", name="L_Blade",
            position=[mm(0), mm(-2), mm(30)])
        run("CAD.ASSEMBLY.CREATE", name="Sub2", parent="Root")
        run("CAD.ASSEMBLY.INSERT", assembly="Sub2", source="Hub", name="L_Hub",
            position=[mm(30), mm(0), mm(0)])
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        sta, rot, mod, sub2 = (doc.getObject(n) for n in ("Static", "Rotating", "Mod", "Sub2"))
        w_sta, w_rot = world(sta), world(rot)

        # 1. Two sub-assemblies picked in the tree (full paths from Root).
        seen = through_card([("Root", "Mod.Static."), ("Root", "Mod.Rotating.")],
                            "Revolute", "subassembly-joint-card.png")
        check("Create joint card opens on two sub-assembly picks", seen["card"])
        check("card applied without error (%s)" % seen["error"], not seen["error"])
        revs = [o for o in doc.Objects if getattr(o, "JointType", "") == "Revolute"]
        rev = revs[0] if len(revs) == 1 else None
        check("one Revolute was created (connectors %s)" % seen["refs"], rev is not None)
        if rev is not None:
            check("it lives in Mod, between Static and Rotating",
                  rev.getParentGeoFeatureGroup() is mod
                  and rev.Reference1[0] is sta and rev.Reference2[0] is rot)
            grounds = [o for o in doc.Objects if getattr(o, "ObjectToGround", None) is sta]
            check("Static is grounded in Mod's own frame",
                  len(grounds) == 1 and grounds[0].getParentGeoFeatureGroup() is mod)
            run("CAD.ASSEMBLY.SOLVE", assembly="Root")
            check("keep position: nothing moved on creation",
                  same(world(sta), w_sta) and same(world(rot), w_rot))
            run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Mod", joint=rev.Name, rotation=deg(90))
            run("CAD.ASSEMBLY.SOLVE", assembly="Root")
            rel = w_rot.inverse() * world(rot)
            check("driving 90 deg: Static stays, Rotating turns 90 deg about the motor axis "
                  "(%.6f deg about local %s)" % (rel.Rotation.Angle * 57.29577951308232,
                                                 rel.Rotation.Axis),
                  same(world(sta), w_sta) and rel.Base.Length < 1e-6
                  and abs(abs(rel.Rotation.Axis.z) - 1) < 1e-6
                  and abs(rel.Rotation.Angle * 57.29577951308232 % 180 - 90) < 1e-6)
            window.grab().save(str(output / "subassembly-joint-view.png"))

        # 2. A part in Root and a face on a part inside a sub-assembly.
        seen = through_card([("Root", "L_Bulk."), ("Root", "Sub2.L_Hub.Face2")],
                            "Revolute", "subassembly-face-joint-card.png")
        check("card applied on a face inside a sub-assembly (%s)" % seen["error"],
              seen["card"] and not seen["error"])
        revs = [o for o in doc.Objects if getattr(o, "JointType", "") == "Revolute"
                and o.getParentGeoFeatureGroup() is doc.getObject("Root")]
        ref = revs[0].Reference2 if len(revs) == 1 else None
        check("the joint is in Root, rooted at Sub2 (%s)" % (ref and (ref[0].Name, ref[1]),),
              ref is not None and ref[0] is sub2 and ref[1][0] == "L_Hub.Face2")
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("SUBASSEMBLY JOINT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_subassembly_joint_gui_check"):
    sys.exit(main())
