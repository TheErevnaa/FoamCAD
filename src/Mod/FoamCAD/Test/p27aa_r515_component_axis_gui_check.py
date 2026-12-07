# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3883 (owner decision D16, R515): Circular Pattern offers an edge picked on an assembly
component as its axis, and turns about it.

The resolved pick names the part's own object in the part's file ("Shaft.Edge1"), which the assembly document does
not have, so the Axis list held only X/Y/Z. The command now reads the unresolved pick through the component
("Hinge.Edge1" / "Hinge.Shaft.Edge1") and the facade reads the axis through the link in world coordinates. This
check picks the component and its circular edge the way the view does (the assembly as the selected object, the
path in the sub-element), opens Circular Pattern, and checks the Axis list. On 1cdc81ad5e the Axis list is X/Y/Z.

Run: python Distribution/gui_evidence.py --script Test/p27aa_r515_component_axis_gui_check.py
"""
import sys
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=1.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    V = FoamApp.Vector
    part = FoamApp.newDocument("P27AA_R515_Part")
    shaft = part.addObject("Part::Cylinder", "Shaft")
    shaft.Radius, shaft.Height = 5, 20
    part.recompute()
    import os
    import tempfile

    folder = tempfile.mkdtemp(prefix="p27aa-r515-")
    part.saveAs(os.path.join(folder, "P27AA_R515_Part.foamcad"))  # a link to another file needs both saved
    doc = FoamApp.newDocument("P27AA_R515")
    doc.saveAs(os.path.join(folder, "P27AA_R515.foamcad"))
    FoamGui.setActiveDocument(doc.Name)
    try:
        try:
            assembly = doc.addObject("Assembly::AssemblyObject", "A1_Assembly")
        except Exception as exc:  # noqa: BLE001 - a build without the Assembly module
            check("Assembly module available (%s)" % exc, False)
            return 1
        hinge = doc.addObject("App::Link", "Hinge")
        hinge.LinkedObject = shaft
        hinge.Placement.Base = V(100, 0, 0)
        assembly.addObject(hinge)
        doc.recompute()
        settle()
        circle = next(i for i, e in enumerate(shaft.Shape.Edges, 1) if e.Curve.TypeId == "Part::GeomCircle")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, assembly.Name, "Hinge.")
        FoamGui.Selection.addSelection(doc.Name, assembly.Name, "Hinge.Edge%d" % circle)
        settle()
        print("selection:", [(s.Object.Name, s.SubElementNames) for s in FoamGui.Selection.getSelectionEx("", 0)],
              flush=True)
        FoamGui.runCommand("FoamCAD_PatternCircular", 0)
        settle(1.5)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("Circular Pattern opens its options", dock is not None and dock.isVisible())
        if dock is not None and dock.isVisible():
            box = dock._foamcad_fields["axis"][0]
            items = [box.itemText(i) for i in range(box.count())]
            picked = [t for t in items if t not in ("X", "Y", "Z")]
            check("the picked component edge is offered as the Axis (%s)" % items,
                  any(t.endswith("Edge%d" % circle) and t.startswith("Hinge") for t in picked))
            check("and it is the default (%s)" % box.currentText(), box.currentText() in picked)
            try:
                dock.close()
            except Exception:  # noqa: BLE001 - already closed
                pass
    finally:
        FoamGui.Selection.clearSelection()
        for name in (doc.Name, part.Name):
            FoamApp.closeDocument(name)
    print("R515 COMPONENT AXIS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p27aa_r515_component_axis_gui_check"):
    sys.exit(main())
