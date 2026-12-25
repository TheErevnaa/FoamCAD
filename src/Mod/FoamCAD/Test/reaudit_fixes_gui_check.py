# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: ribbon re-audit fixes BUG-390, BUG-391, BUG-393.

    python Distribution/gui_evidence.py --script Test/reaudit_fixes_gui_check.py

BUG-390  Cut with Box.Face6 selected leaves the body and its volume intact and says why
BUG-391  Replace NURBS with two faces selected no longer raises the Quantity/float() error
BUG-393  the file import docks say "then Done", and the dock has Done and Cancel (no Apply)
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))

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

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(1.0)
    doc = FoamApp.newDocument("ReauditFixes")
    FoamApp.setActiveDocument(doc.Name)
    settle(1.0)
    try:
        box = doc.addObject("Part::Box", "Box")
        patch = doc.addObject("Part::Box", "Patch")
        patch.Placement.Base = FoamApp.Vector(30, 0, 0)
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(0.8)

        # ---- BUG-390: Cut with a face selected --------------------------------
        volume = box.Shape.Volume
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box, "Face6")
        settle(0.4)
        before = len(report_text())
        FoamGui.runCommand("FoamCAD_CutToClipboard")
        settle(1.0)
        text = report_text()[before:]
        print("  Cut report: %r" % text.strip()[-260:], flush=True)
        check("Cut with Box.Face6 selected leaves Box in the document", doc.getObject("Box") is not None)
        check("the body's volume is intact (%.1f)" % volume,
              doc.getObject("Box") is not None and abs(doc.getObject("Box").Shape.Volume - volume) < 1e-6)
        check("the report says Cut removes the whole body and nothing was deleted",
              "removes the whole body" in text and "Nothing was copied or deleted" in text)

        FoamGui.Selection.clearSelection()
        settle(0.3)

        # ---- BUG-391: Replace NURBS with two faces ----------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box, "Face6")
        FoamGui.Selection.addSelection(patch, "Face5")
        settle(0.5)
        for dock in options_docks():
            dock._foamcad_close()
        settle(0.4)
        before = len(report_text())
        FoamGui.runCommand("FoamCAD_DirectReplaceFaceNurbs")
        settle(1.5)
        docks = options_docks()
        check("Replace NURBS opened its options dock", len(docks) >= 1)
        status = ""
        if docks:
            dock = docks[-1]
            ref = dock._foamcad_fields["replacement_ref"][0]
            print("  replacement_ref=%r" % ref.text(), flush=True)
            check("the replacement face was taken from the second pick", ref.text() == "Patch.Face5")
            dock._foamcad_apply_button.click()
            settle(2.0)
            status = dock._foamcad_status.text()
        text = report_text()[before:]
        print("  dock status: %r" % status, flush=True)
        print("  report: %r" % text.strip()[-300:], flush=True)
        check("no Quantity/float() error in the dock status",
              "Quantity" not in status and "float()" not in status and "real number" not in status)
        check("no Quantity/float() error in the report",
              "float()" not in text and "not 'Quantity'" not in text)
        check("the operation was actually reached (a facade result, planar face refused or done)",
              # BUG-4915: since BUG-4185 the operation's own refusal is also shown behind "Not applied:"
              "Use Replace face analytic" in status or (bool(status) and not status.startswith(("refused:", "Not applied:"))))
        for dock in options_docks():
            dock._foamcad_close()
        settle(0.4)

        # ---- BUG-393: import dock wording --------------------------------------
        from PySide import QtGui

        stl = Path(tempfile.gettempdir()) / "reaudit_fixes.stl"
        stl.write_text("solid x\nendsolid x\n")
        real_dialog = QtGui.QFileDialog.getOpenFileName
        # BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
        # calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
        os.environ.pop("FOAMCAD_MCP_INPUT", None)
        QtGui.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(stl), ""))
        try:
            for command, label in (("FoamCAD_ImportStl", "STL"), ("FoamCAD_ImportStep", "STEP"),
                                   ("FoamCAD_ImportIges", "IGES"), ("FoamCAD_ImportBrep", "BREP"),
                                   ("FoamCAD_ImportGltf", "glTF")):
                FoamGui.runCommand(command)
                settle(0.8)
                docks = options_docks()
                labels = [w.text() for d in docks[-1:] for w in d.findChildren(QtWidgets.QLabel)]
                buttons = [w.text() for d in docks[-1:] for w in d.findChildren(QtWidgets.QPushButton)]
                print("  %s: notes=%r buttons=%r" % (label, [t for t in labels if "then" in t], buttons), flush=True)
                check("%s dock says 'then Done'" % label, any(t.lower().endswith("then done.") for t in labels))  # glTF: "... None. Then Done."
                check("%s dock has Done and Cancel and no Apply" % label,
                      "Done" in buttons and "Cancel" in buttons and "Apply" not in buttons)
                for dock in docks:
                    dock._foamcad_close()
                settle(0.4)
        finally:
            QtGui.QFileDialog.getOpenFileName = real_dialog
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("REAUDIT FIXES GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "reaudit_fixes_gui_check"):
    sys.exit(main())
