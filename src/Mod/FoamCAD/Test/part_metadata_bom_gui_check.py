# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Part properties and the STEP + BOM export (BUG-047/048).

A person selects an occurrence, opens Assembly > Part properties, types the
part number, revision and material, picks a fidelity and applies: the part the
occurrence links carries the metadata. Assembly > Export STEP / BOM then runs
the CAD.ASSEMBLY.EXPORT facade op and the BOM counts both occurrences on one
row with that metadata, and warns about the untagged part.

The OS save-file dialog cannot be driven from Qt, so the check answers it by
patching QFileDialog.getSaveFileName; everything after the path is the real
command.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import csv
import os
import sys
import tempfile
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

    output = Path(os.environ.get("FOAMCAD_PART_META_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-part_metadata_bom_gui_check"))).resolve()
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
    window = FoamGui.getMainWindow()
    doc = FoamApp.newDocument("PartMetaGUI")
    folder = tempfile.mkdtemp(prefix="foamcad-bom-")
    patched = QtWidgets.QFileDialog.getSaveFileName, QtWidgets.QMessageBox.information
    try:
        FoamApp.setActiveDocument(doc.Name)
        arm = run("CAD.PRIMITIVE.CREATE", kind="box", name="Arm", length=mm(40), width=mm(6),
                  height=mm(4)).created[0].identifier
        hub = run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hub", radius=mm(8),
                  height=mm(6)).created[0].identifier
        asm = run("CAD.ASSEMBLY.CREATE", name="Frame").created[0].identifier
        run("CAD.ASSEMBLY.INSERT", assembly=asm, source=hub)
        first = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=arm).created[0].identifier
        run("CAD.ASSEMBLY.INSERT", assembly=asm, source=arm,
            position=[mm(0), mm(20), mm(0)])
        seen = {"dialog": False, "fields": []}

        def drive():
            dialog = next((d for d in window.findChildren(QtWidgets.QDialog)
                           if d.objectName() == "FoamCADPartProperties" and d.isVisible()), None)
            if dialog is None:
                return
            seen["dialog"] = True
            seen["fields"] = sorted(e.objectName() for e in dialog.findChildren(QtWidgets.QWidget)
                                    if e.objectName().startswith("FoamCADPart_"))
            for field, text in (("part_number", "QC-ARM-001"), ("revision", "B"),
                                ("material", "CF-epoxy")):
                edit = dialog.findChild(QtWidgets.QLineEdit, "FoamCADPart_" + field)
                edit.setFocus()
                edit.selectAll()
                QtWidgets.QApplication.sendEvent(edit, _type(QtCore, text))
            combo = dialog.findChild(QtWidgets.QComboBox, "FoamCADPart_fidelity")
            combo.setCurrentIndex(combo.findData("DESIGNED_REFERENCE"))
            dialog.grab().save(str(output / "part-properties-dialog.png"))
            dialog.findChild(QtWidgets.QDialogButtonBox).button(
                QtWidgets.QDialogButtonBox.Ok).click()

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, first)
        # BUG-2795: Part properties is a non-modal card, so runCommand returns
        # with it open; drive it then and let the routed commit finish.
        FoamGui.runCommand("FoamCAD_PartProperties")
        QtWidgets.QApplication.processEvents()
        drive()
        _idle()
        part = doc.getObject(arm)
        check("Part properties dialog opens from the command", seen["dialog"])
        check("dialog shows all six fields (%s)" % seen["fields"], len(seen["fields"]) == 6)
        check("the linked part carries the typed metadata",
              (getattr(part, "FoamCADPartNumber", ""), getattr(part, "FoamCADRevision", ""),
               getattr(part, "FoamCADMaterial", ""), getattr(part, "FoamCADFidelity", ""))
              == ("QC-ARM-001", "B", "CF-epoxy", "DESIGNED_REFERENCE"))
        check("fields left alone were not written", not hasattr(part, "FoamCADMassSource"))

        step = Path(folder) / "frame.step"
        messages = []
        # BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
        # calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
        os.environ.pop("FOAMCAD_MCP_INPUT", None)
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(step), ""))
        QtWidgets.QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[2]))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)
        FoamGui.runCommand("FoamCAD_AssemblyExport")
        _idle()
        bom = step.with_suffix(".bom.csv")
        check("export wrote STEP, manifest and BOM",
              step.is_file() and bom.is_file() and step.with_suffix(".assembly.json").is_file())
        rows = list(csv.DictReader(bom.open(encoding="utf-8"))) if bom.is_file() else []
        arm_row = next((r for r in rows if r["source_object"] == arm), {})
        check("BOM counts both arm occurrences on one row with its metadata (%s)" % arm_row,
              arm_row.get("quantity") == "2" and arm_row.get("part_number") == "QC-ARM-001"
              and arm_row.get("fidelity") == "DESIGNED_REFERENCE")
        check("completion message names the untagged hub (%s)" % messages[-1:],
              bool(messages) and "No part number yet" in messages[-1] and "Hub" in messages[-1])
        window.grab().save(str(output / "part-properties-view.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        QtWidgets.QFileDialog.getSaveFileName, QtWidgets.QMessageBox.information = patched
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("PART METADATA BOM GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


def _type(QtCore, text):
    """Typing, so QLineEdit.isModified() is set the way a person's edit sets it."""
    from PySide6 import QtGui
    return QtGui.QKeyEvent(QtCore.QEvent.KeyPress, 0, QtCore.Qt.NoModifier, text)


if __name__ in ("__main__", "part_metadata_bom_gui_check"):
    sys.exit(main())
