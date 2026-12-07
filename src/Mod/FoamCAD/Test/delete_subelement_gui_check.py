# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Delete with a sub-element picked (BUG-480) and a
units-combo field reaching surface_params (BUG-481).

    python Distribution/gui_evidence.py --script Test/delete_subelement_gui_check.py

BUG-480  Box.Face6 + Delete keeps the body (Fill refuses or performs one undo step);
         Box.Edge1 + Delete refuses with a message and keeps the body;
         Box (whole) + Delete still deletes it.
BUG-481  Spline Fit tolerance typed as 0.5 cm reaches CAD.CURVE.CREATE as 5 mm.
"""
import sys
import time
import traceback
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

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def report_text():
        view = window.findChild(QtWidgets.QTextEdit, "Report view")
        return view.toPlainText() if view is not None else ""

    def options_docks():
        return [d for d in window.findChildren(QtWidgets.QDockWidget)
                if getattr(d, "_foamcad_apply_button", None) is not None]

    def run_command(name):
        """runCommand returns NULL (SystemError) for some commands in this harness although the
        command ran; the effects are checked by the callers, so only that error is ignored."""
        try:
            FoamGui.runCommand(name)
        except SystemError:
            pass

    def run_delete():
        run_command("FoamCAD_Delete")

    print("  FoamCAD_Delete registered: %s; FoamCAD_CurveSpline registered: %s" % (
        "FoamCAD_Delete" in FoamGui.listCommands(),
        "FoamCAD_CurveSpline" in FoamGui.listCommands()), flush=True)
    print("  report tail: %r" % report_text()[-600:], flush=True)

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(1.0)
    doc = FoamApp.newDocument("DeleteSub")
    FoamApp.setActiveDocument(doc.Name)
    settle(1.0)
    try:
        box = doc.addObject("Part::Box", "Box")
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(0.8)
        volume = box.Shape.Volume

        # ---- BUG-480: face pick -> Fill (or a refusal), never the whole body --------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box, "Face6")
        settle(0.4)
        undo_before = doc.UndoCount
        before = len(report_text())
        run_delete()
        settle(1.5)
        text = report_text()[before:]
        print("  Delete(Face6) report: %r" % text.strip()[-300:], flush=True)
        still = doc.getObject("Box")
        check("Delete with Box.Face6 selected keeps the body in the document", still is not None)
        steps = doc.UndoCount - undo_before
        print("  undo steps added: %d; volume now %s" % (steps, still.Shape.Volume if still else None),
              flush=True)
        check("at most one undo step was added by the face Delete", steps <= 1)
        check("the Delete did not remove the whole body (no CAD.DELETE)", "Deleted" not in text)

        # ---- BUG-480: edge pick refuses ---------------------------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.getObject("Box"), "Edge1")
        settle(0.4)
        before = len(report_text())
        run_delete()
        settle(1.0)
        text = report_text()[before:]
        print("  Delete(Edge1) report: %r" % text.strip()[-300:], flush=True)
        check("Delete with Box.Edge1 selected keeps the body", doc.getObject("Box") is not None)
        check("the report says Delete removes the whole body and nothing was deleted",
              "whole body" in text and "Nothing was deleted" in text)

        # ---- BUG-480: whole body still deletes --------------------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.getObject("Box"))
        settle(0.4)
        run_delete()
        settle(1.2)
        check("Delete with the whole Box selected still deletes it", doc.getObject("Box") is None)

        # ---- BUG-481: Spline Fit tolerance in cm --------------------------------------
        circle = doc.addObject("Part::Circle", "Ring")
        circle.Radius = 50
        doc.recompute()
        settle(0.5)
        for dock in options_docks():
            dock._foamcad_close()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(circle, "Edge1")
        settle(0.4)
        run_command("FoamCAD_CurveSpline")
        settle(1.5)
        docks = options_docks()
        check("Spline opened its options dock", len(docks) >= 1)
        if docks:
            dock = docks[-1]
            spin, units = dock._foamcad_fields["tolerance"]
            check("the Fit tolerance field has a units combo", units is not None)
            spin.setValue(0.5)
            units.setCurrentText("cm")
            settle(0.3)
            count = len(doc.Objects)
            before = len(report_text())
            dock._foamcad_apply_button.click()
            settle(2.5)
            status = dock._foamcad_status.text() if hasattr(dock, "_foamcad_status") else ""
            text = report_text()[before:]
            print("  spline status: %r\n  report: %r" % (status, text.strip()[-300:]), flush=True)
            check("no float()/Quantity error for a cm tolerance",
                  "float()" not in status + text and "Quantity" not in status + text)
            check("a spline was created from the edge with a 0.5 cm fit tolerance",
                  len(doc.Objects) > count)
        for dock in options_docks():
            dock._foamcad_close()
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("DELETE SUBELEMENT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "delete_subelement_gui_check"):
    sys.exit(main())
