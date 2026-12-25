# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the Sweep panel's per-axis scale law (BUG-2472), live Qt.

A 40 x 20 ellipse sketch on the YZ plane and a spline path are picked and Sweep is opened from the
ribbon. The panel shows the Scale law field; the per-axis table 0: 1, 1; 0.5: 0.5, 1.5; 1: 1, 1 is
typed into it with Orientation Binormal (Y). The preview plans and commits nothing; Esc closes the
tool and leaves the model and undo stack alone; reopened, Enter in the field commits one undo step,
a valid solid whose ScaleS / ScaleX / ScaleY hold the table, and the dock closes.

Judged by [PASS]/[FAIL] lines; the session record is the result.
"""
from job_wait import preview_result, wait_idle  # noqa: E402
import sys
import time
import traceback
from pathlib import Path

TABLE = "0: 1, 1; 0.5: 0.5, 1.5; 1: 1, 1"
SPLINE = ((0, 0, 0), (40, 0, 10), (80, 0, 40), (100, 0, 90))


def main():
    import FoamApp
    import FoamGui
    import Part
    import Sketcher  # noqa: F401 - registers Sketcher::SketchObject
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            app.processEvents()
            time.sleep(0.05)
        return condition()

    def find_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def dock_open():
        d = find_dock()
        return d is not None and d.isVisible()

    def open_sweep(doc):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.getObject("Ellipse"))
        FoamGui.Selection.addSelection(doc.getObject("Path"))
        settle(0.5)
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Sweep")
        check("the Sweep ribbon button exists and is enabled", button is not None and button.isEnabled())
        button.click()
        settle()
        dock = find_dock()
        check("the Options dock opens", dock is not None and dock.isVisible())
        fields = dock._foamcad_fields
        fields["mode"][0].setCurrentText("Binormal")
        settle(0.3)
        fields["binormal"][0].setCurrentText("Y")
        for toggle, content, _form in dock._foamcad_groups.values():  # BUG-3607: the law fields open on demand
            if content.isAncestorOf(fields["scale_law"][0]) and content.isHidden():
                toggle.click()
                settle(0.3)
        fields["scale_law"][0].setText(TABLE)
        settle(0.5)
        return dock, fields

    doc = FoamApp.newDocument("SweepScaleLawGUI")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    try:
        sketch = doc.addObject("Sketcher::SketchObject", "Ellipse")
        sketch.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 1, 1), 120))  # the YZ plane
        sketch.addGeometry(Part.Ellipse(V(20, 0, 0), V(0, 10, 0), V(0, 0, 0)), False)
        spline = Part.BSplineCurve()
        spline.interpolate([V(*p) for p in SPLINE])
        path = doc.addObject("Part::Feature", "Path")
        path.Shape = spline.toShape()
        doc.recompute()
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        settle()

        dock, fields = open_sweep(doc)
        check("the panel offers the Scale law field", "scale_law" in fields)
        check("Scale law and Law tolerance are visible with a table typed",
              fields["scale_law"][0].isVisibleTo(dock.widget()) and fields["tolerance"][0].isVisibleTo(dock.widget()))
        objects, undo_before = len(doc.Objects), len(doc.UndoNames)
        result = preview_result(dock)
        check("the per-axis preview plans (%s)" % (getattr(result, "message", None) if result is not None else None),
              result is not None and str(result.status.value) == "PLANNED")
        check("the preview commits nothing", len(doc.Objects) == objects and len(doc.UndoNames) == undo_before)
        field = fields["scale_law"][0]
        field.setFocus()
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
        settle(0.8)
        if dock_open():
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
            settle(0.8)
        check("Esc closes the tool", not dock_open())
        check("Esc leaves the model and undo stack alone",
              len(doc.Objects) == objects and len(doc.UndoNames) == undo_before)

        dock, fields = open_sweep(doc)
        field = fields["scale_law"][0]
        field.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        wait_for(lambda: len(doc.Objects) > objects, 120)
        settle(1.0)
        made = doc.Objects[-1] if len(doc.Objects) > objects else None
        check("Enter commits and closes the dock", made is not None and not dock_open())
        check("one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)), len(doc.UndoNames) == undo_before + 1)
        check("a valid solid (%s)" % (made.Shape.isValid() if made is not None else None),
              made is not None and made.Shape.isValid() and len(made.Shape.Solids) == 1)
        check("its law is the typed table: ScaleS %s, ScaleX %s, ScaleY %s" % (
            list(getattr(made, "ScaleS", [])), list(getattr(made, "ScaleX", [])), list(getattr(made, "ScaleY", []))),
            made is not None and list(made.ScaleS) == [0.0, 0.5, 1.0] and list(made.ScaleX) == [1.0, 0.5, 1.0]
            and list(made.ScaleY) == [1.0, 1.5, 1.0])
        name = made.Name if made is not None else ""
        doc.undo()
        doc.recompute()
        check("one undo removes it", bool(name) and doc.getObject(name) is None)
        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-sweep-scale-law.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        d = find_dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            try:
                d._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("SWEEP SCALE LAW GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "sweep_scale_law_gui_check"):
    sys.exit(main())
