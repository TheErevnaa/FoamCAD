# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-01 reproducer for BUG-1251, BUG-1252 and BUG-1290 (run through Distribution/gui_evidence.py).

Each check states the DESIRED behaviour, so a [FAIL] line means the register row reproduces.
Input route: API selection (Selection.addSelection) + FoamGui.runCommand, direct property reads.
No model mutation other than CAD.APPEARANCE.SET on a throwaway fixture document.
"""
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    here = Path(r"N:\FoamCAD\foamcad-src\src\Mod\FoamCAD\Test")
    sys.path.insert(0, str(here)); sys.path.insert(0, str(here.parent))
    from viewport_fixture import Counter, Fixture
    counts = Counter("N9-01 OPEN ROWS")
    ck = counts.check
    fx = Fixture("n901_open_rows")
    V = FoamApp.Vector
    try:
        doc = fx.doc
        top = None
        for i, f in enumerate(fx.box.Shape.Faces, 1):
            if abs(f.normalAt(0, 0).z - 1) < 1e-6 and abs(f.CenterOfMass.z - 20) < 1e-6:
                top = i
        ck("fixture: Box top face found (Face%s)" % top, top is not None)

        # ---- BUG-1251: Section view from a face selection
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Box", "Face%d" % top)
        fx.settle(20)
        FoamGui.runCommand("FoamCAD_SectionPanel"); fx.wait(600)
        dock = next((d for d in fx.window.findChildren(QtWidgets.QDockWidget) if d.objectName() == "FoamCADSectionEdit"), None)
        ck("Section dock opened", dock is not None)
        if dock is not None:
            combos = dock.findChildren(QtWidgets.QComboBox)
            spins = dock.findChildren(QtWidgets.QDoubleSpinBox)
            normal = combos[0].currentText() if combos else None
            offset = spins[0].value() if spins else None
            print("[INFO] Section dock with Box top face (normal +Z, z=20) selected: Normal=%r Offset=%r" % (normal, offset), flush=True)
            ck("BUG-1251 Section view seeded with the face plane (Normal Z, offset 20): Normal=%r Offset=%r" % (normal, offset),
               normal is not None and "Z" in normal and offset is not None and abs(offset - 20) < 1e-6)
            dock.close(); fx.wait(200)

        # ---- BUG-1252: Plane from face runs the Datum tool; is it attached to the picked face?
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Box", "Face%d" % top)
        fx.settle(20)
        before = len(doc.Objects)
        from Gui.viewport_menu import activate
        activate("@plane_from_face"); fx.wait(800)  # the context-menu row itself
        od = next((d for d in fx.window.findChildren(QtWidgets.QDockWidget)
                   if getattr(d, "_foamcad_tool_id", "") == "Datum" and d.isVisible()), None)
        ck("Datum options dock opened", od is not None)
        if od is not None:
            ref = od._foamcad_fields["reference"][0]; kind = od._foamcad_fields["kind"][0]
            items = [ref.itemText(i) for i in range(ref.count())]
            print("[INFO] Datum tool: kind=%r reference=%r choices=%r" % (kind.currentText(), ref.currentText(), items), flush=True)
            refs = od._foamcad_fields["references"][0].text()  # PLAN-021 3A (A2-02): the picks are a box
            ck("BUG-1252 Plane from face: reference defaults to the picked face, not World: %r %r"
               % (ref.currentText(), refs), ref.currentText() != "World" and "Box" in refs)
            ck("BUG-1252 Plane from face: Kind is Plane: %r" % kind.currentText(), kind.currentText() == "Plane")
            ck("... and the model is unchanged until Enter (no object added)", len(doc.Objects) == before)
            FoamGui.Selection.clearSelection()
            from PySide6 import QtTest, QtCore
            QtTest.QTest.keyClick(fx.window, QtCore.Qt.Key_Escape); fx.wait(300)

        # ---- BUG-1290: per-face colours drawn?
        from Gui.commands import invoke
        r = invoke("CAD.APPEARANCE.SET", objects=["Box"], color="#ff0000", faces=[1, 3])
        ck("CAD.APPEARANCE.SET faces [1,3] red committed: %s" % (getattr(r, "message", r),), bool(r and r.succeeded))
        fx.wait(500)
        vo = fx.box.ViewObject
        has_dc = hasattr(vo, "DiffuseColor")
        mats = list(vo.ShapeAppearance)
        diffuse = [tuple(round(c, 3) for c in tuple(m.DiffuseColor)[:3]) for m in mats]
        print("[INFO] store=%r hasattr(DiffuseColor)=%s ShapeAppearance len=%d diffuse=%r" %
              (list(fx.box.FoamCADFaceColors), has_dc, len(mats), diffuse), flush=True)
        ck("BUG-1290 stored per-face colours reach the view provider: 2 red entries among %d materials" % len(mats),
           len(mats) >= 3 and diffuse[0] == (1.0, 0.0, 0.0) and diffuse[2] == (1.0, 0.0, 0.0))
    except Exception:
        traceback.print_exc()
        ck("probe ran without an exception", False)
    finally:
        fx.close()
    return counts.finish()


if __name__ in ("__main__", "w1_n901_open_rows_gui_check"):
    sys.exit(main())
