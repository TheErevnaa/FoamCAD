# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-5031, the window says when a new value of a joint does not hold.

A value changed in the property editor is solved by the recompute. With both parts fixed the angle stayed as it was, and
the window said nothing. With a free part a degree or less askew the solver dropped the angle; now it holds."""
import math
import re
import sys


def main():
    import FoamApp
    import FoamGui
    from FoamApp import Placement, Rotation, Vector
    from PySide6 import QtWidgets
    from job_wait import wait_idle
    from foamcad.cad import assembly_operations
    results = []

    def check(label, ok, detail=""):
        results.append(bool(ok))
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + ("" if ok else f"  ({detail})"), flush=True)

    native, _utils = assembly_operations._native_joint_modules()
    window = FoamGui.getMainWindow()
    area = window.findChild(QtWidgets.QWidget, "notificationArea")

    def said():
        """The window's notifications that name the joint: the texts of the list under the bell."""
        wait_idle(20.0)
        area.menu().aboutToShow.emit()
        lines = []
        for tree in area.menu().findChildren(QtWidgets.QTreeWidget):
            for i in range(tree.topLevelItemCount()):
                item = tree.topLevelItem(i)
                lines.append(" ".join(item.text(c) for c in range(tree.columnCount())))
        return [line for line in lines if "held" in line.lower() or "Slope" in line]

    def times(lines):
        """The list shows a text that comes again as one line with "(2 times)"."""
        return sum(int((re.search(r"\((\d+) times\)$", line.strip()) or [0, 1])[1]) for line in lines)

    doc = FoamApp.newDocument("Said")
    try:
        asm = doc.addObject("Assembly::AssemblyObject", "Asm")
        asm.Type = "Assembly"  # as both commands that make one do
        group = asm.newObject("Assembly::JointGroup", "Joints")
        for name in "AB":
            asm.newObject("App::Link", name).LinkedObject = doc.addObject("Part::Box", "Src" + name)
        native.GroundedJoint(group.newObject("App::FeaturePython", "Ground"), doc.A)
        doc.B.Placement = Placement(Vector(14, 3, 13), Rotation(Vector(1, 2, 3), 0.1))
        doc.recompute()
        joint = group.newObject("App::FeaturePython", "Slope")
        native.Joint(joint, native.JointTypes.index("Angle"))
        joint.Angle = 0.1
        joint.Proxy.setJointConnectors(joint, [(doc.A, ["Face6"] * 2), (doc.B, ["Face6"] * 2)])
        joint.Label = "Slope"
        doc.recompute()

        def angle():
            up = Vector(0, 0, 1)
            return math.degrees(doc.B.Placement.Rotation.multVec(up).getAngle(up))

        def edit(value):  # what the property editor does
            doc.openTransaction("Edit Angle")
            joint.Angle = value
            doc.commitTransaction()
            doc.recompute()
            wait_idle(20.0)
        check("the list of notifications is in the status bar", area is not None and area.isVisible())
        edit(60.0)
        check("60 degrees from 0.1 degree askew: the part stands at 60", abs(angle() - 60) < 1e-3, f"{angle():.6g}")
        check("and nothing is said", not said(), said())
        native.GroundedJoint(group.newObject("App::FeaturePython", "Ground2"), doc.B)
        doc.recompute()
        edit(30.0)
        lines = said()
        check("both parts fixed, 30 degrees asked: the part stays", abs(angle() - 60) < 1e-3, f"{angle():.6g}")
        check("and the window says that the joint does not hold", times(lines) == 1, lines)
        print("[INFO]", lines, asm.solve(), flush=True)
        doc.recompute(None, True)
        check("the same is not said again at each recompute", times(said()) == 1, said())
        edit(60.0)
        edit(40.0)
        check("after a value that holds, the next one that does not is said again", times(said()) == 2, said())
    finally:
        FoamApp.closeDocument(doc.Name)
    print(f"[SUMMARY] {sum(results)} pass, {len(results) - sum(results)} fail", flush=True)
    return 0 if all(results) else 1


if __name__ in ("__main__", "assembly_angle_said_gui_check"):
    sys.exit(main())
