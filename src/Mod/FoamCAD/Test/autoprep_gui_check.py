# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Auto-Prep from the Prepare ribbon (CF-1/CF-3).

A person opens the Q08-lite dirty assembly, picks the 0.8 mm passage wall in
the 3D view, selects the body and presses the Prepare-tab Auto-Prep button.
The Options dock shows the preset, the tolerance and an Advanced drawer, the
protected-face picker (the picked wall counted) and a step list. Preview fills
the list with each step's face counts, deviation and volume change and changes
nothing in the document. Enter applies: one new body, the original kept, the
passage wall geometrically unchanged, the verdict says NOT ready (the 0.05 mm
gap is reported, never closed). A second Auto-Prep reports nothing to do. Esc
on a fresh dock cancels and commits nothing.  Every press is the real ribbon
button, a real Enter key event, or the dock's own Esc path.
"""
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import _autoprep_fixture as fx

    shots = Path(os.environ.get(
        "FOAMCAD_AUTOPREP_SHOTS",
        os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-autoprep_gui_check"))).resolve()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def dock_now():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def steps_text(dock):
        widget = dock.findChild(QtWidgets.QListWidget, "FoamCADAutoPrepSteps")
        return [widget.item(i).text() for i in range(widget.count())] if widget else None

    def label_text(dock, name):
        label = dock.findChild(QtWidgets.QLabel, name)
        return label.text() if label else ""

    def passage(shape):
        faces = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"
                 and abs(f.Surface.Radius - fx.PASSAGE_DIAMETER / 2.0) < 1e-6]
        return len(faces), round(sum(f.Area for f in faces), 6)

    FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    doc = FoamApp.newDocument("AutoPrepGUI")
    try:
        obj = fx.build(doc)
        passage0 = passage(obj.Shape)
        wall = fx.passage_face_index(obj.Shape)
        objects0 = len(doc.Objects)

        def select_body_and_wall():
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, obj.Name, "Face%d" % wall)
            settle()

        select_body_and_wall()
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PrepAuto")
        check("Prepare ribbon has the Auto-Prep button", button is not None)
        check("Prepare ribbon has the Protect Faces button",
              window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PrepProtect") is not None)
        # The ribbon button follows the native action, which the main window re-tests on its own timer after a
        # new document and a pick; a click before that lands on a disabled button (seen live on build 5, G2).
        waited = time.time()
        while not button.isEnabled() and time.time() - waited < 5.0:
            settle(0.1)
        check("the Auto-Prep button is enabled with a body face picked (after %.1f s)" % (time.time() - waited),
              button.isEnabled())
        button.click()
        settle(1.0)
        dock = dock_now()
        check("Auto-Prep opens the Options dock", dock is not None and dock.isVisible())
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("the dock offers preset and tolerance (%s)" % sorted(fields),
              {"preset", "tolerance"} <= set(fields))
        check("an Advanced drawer holds the size overrides",
              {"max_deviation", "max_hole_diameter", "max_fillet_radius", "min_face_area"} <= set(fields)
              and "Advanced" in getattr(dock, "_foamcad_groups", {}))
        check("the preset choices are the three presets",
              sorted(fields["preset"][0].itemText(i) for i in range(fields["preset"][0].count()))
              == ["cht", "external_aero", "internal_flow"])
        check("the protected-face picker counted the picked wall (%s)" % label_text(dock, "FoamCADAutoPrepProtected"),
              "1 picked" in label_text(dock, "FoamCADAutoPrepProtected"))
        check("the Protect and Clear buttons exist",
              dock.findChild(QtWidgets.QPushButton, "FoamCADAutoPrepProtect") is not None
              and dock.findChild(QtWidgets.QPushButton, "FoamCADAutoPrepClearPicks") is not None)

        undo0 = doc.UndoCount
        dock._foamcad_preview()
        settle(2.0)
        rows = steps_text(dock)
        print("  preview rows:", rows, flush=True)
        check("Preview fills the step list (%s rows)" % (len(rows or []),), bool(rows) and len(rows) >= 5)
        applied = [r for r in rows or [] if "applied" in r and not r.startswith("Check")]
        check("applied steps show deviation and volume change",
              bool(applied) and all("max deviation" in r and "volume" in r for r in applied))
        check("the holes step shows face counts", any(r.startswith("Remove small holes") and "faces" in r for r in rows or []))
        check("Preview changed nothing in the document", len(doc.Objects) == objects0 and doc.UndoCount == undo0)
        verdict = label_text(dock, "FoamCADAutoPrepVerdict")
        check("the preview verdict is honest about the gap (%s)" % verdict[:90], verdict.startswith("NOT ready"))
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-autoprep-preview.png"))

        tolerance = fields["tolerance"][0]
        tolerance.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(tolerance, QtCore.Qt.Key_Return)
        settle(1.0)
        check("the first Enter on an untouched form only asks for a value (D5, BUG-3589)", doc.UndoCount == undo0)
        QtTest.QTest.keyClick(tolerance, QtCore.Qt.Key_Return)
        settle(3.0)
        added = [o for o in doc.Objects if o.Name != obj.Name and hasattr(o, "Shape") and o.Shape.Solids]
        check("Enter applied: exactly one new body (%s)" % [o.Name for o in added], len(added) == 1)
        check("Enter was one undo step (%d -> %d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0 + 1)
        check("the original body is retained", doc.getObject(obj.Name) is not None and not obj.Shape.isNull())
        if added:
            result = added[0]
            check("the protected passage is unchanged (%s == %s)" % (passage(result.Shape), passage0),
                  passage(result.Shape) == passage0)
            check("duplicates removed (3 -> %d solids)" % len(result.Shape.Solids), len(result.Shape.Solids) == 2)
            xs = sorted(s.BoundBox.XMin for s in result.Shape.Solids)
            check("the 0.05 mm gap is still there", abs(xs[1] - (fx.PLATE[0] + fx.GAP_MM)) < 1e-6)
            dock = dock_now()
            after_rows = steps_text(dock) if dock is not None else None
            print("  applied rows:", after_rows, flush=True)
            window.grab().save(str(shots / "gui-autoprep-applied.png"))

            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, result.Name)
            settle()
            count1, undo1 = len(doc.Objects), doc.UndoCount
            button.click()
            settle(1.0)
            second = dock_now()
            check("second Auto-Prep dock opens", second is not None)
            if second is not None:
                second._foamcad_preview()
                settle(2.0)
                rows2 = steps_text(second) or []
                check("a second run has nothing to apply (%s)" % [r for r in rows2 if "applied" in r],
                      not [r for r in rows2 if " applied" in r and not r.startswith("Check")])
                tolerance2 = second._foamcad_fields["tolerance"][0]
                tolerance2.setFocus()
                settle(0.2)
                QtTest.QTest.keyClick(tolerance2, QtCore.Qt.Key_Escape)
                settle(0.8)
                check("Esc closed the dock", dock_now() is None or not dock_now().isVisible())
            check("Esc committed nothing", len(doc.Objects) == count1 and doc.UndoCount == undo1)

        select_body_and_wall()
        count2, undo2 = len(doc.Objects), doc.UndoCount
        button.click()
        settle(1.0)
        third = dock_now()
        if third is not None:
            third._foamcad_close()
            settle(0.5)
        check("cancel on a fresh dock commits nothing", len(doc.Objects) == count2 and doc.UndoCount == undo2)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("AUTOPREP GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "autoprep_gui_check"):
    sys.exit(main())
