# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: DR-7 / CR-22, the IFC Export route from the GUI.

Drives Publish > IFC Export... through the ribbon button: the options dock (file,
object table, schema, units, storeys), Done writing the file in one undo step, and
the "IFC Export Report" dock listing every object with what was lost. The written
file is then read by the independent reader (foamcad.publish.ifc_inspect).
File > Export > IFC is checked through the export format table.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import commands_export
    from foamcad.facade import Quantity
    from foamcad.publish import ifc_inspect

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

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    folder = Path(tempfile.mkdtemp(prefix="foamcad-ifc-gui-"))
    doc = None
    try:
        doc = FoamApp.newDocument("IfcGui")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(1.0)
        names = []
        for i, nm in enumerate(("Wall1", "Wall2", "Pad")):
            r = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name=nm, length=mm(4000 if nm != "Pad" else 800),
                       width=mm(200 if nm != "Pad" else 800), height=mm(2700 if nm != "Pad" else 100)))
            names.append(r.created[0].identifier)
        doc.recompute()
        settle()

        check("File > Export lists the IFC format", any(op == "PUB.IFC_EXPORT" for op, _n, _e in commands_export.FORMATS))
        check("the extension .ifc routes to PUB.IFC_EXPORT",
              commands_export.operation_for(str(folder / "x.ifc"))[0] == "PUB.IFC_EXPORT")

        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PublishIfc")
        check("ribbon button IFC Export exists", button is not None)
        if button is not None:
            button.click()
        else:
            FoamGui.runCommand("FoamCAD_PublishIfc")
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("options dock opens", dock is not None and dock.isVisible())
        table = dock.findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        check("object table lists the three solids (%s)" % (table.rowCount() if table else None),
              table is not None and table.rowCount() == 3)
        combos = dock.findChildren(QtWidgets.QComboBox)
        texts = [[c.itemText(i) for i in range(c.count())] for c in combos]
        check("schema, units and storey mode choices are on the panel",
              any("IFC4X3" in t for t in texts) and any(t[:2] == ["mm", "m"] for t in texts)
              and any("by_elevation" in t for t in texts))
        path = folder / "gui.ifc"
        dock.findChild(QtWidgets.QLineEdit, "FoamCADIfcPath").setText(str(path))
        for c in combos:
            if "IFC4X3" in [c.itemText(i) for i in range(c.count())]:
                c.setCurrentText("IFC4X3")
        # Pad becomes a slab, Wall1 and Wall2 walls, by the class column
        for r in range(table.rowCount()):
            label = table.item(r, 1).text()
            combo = table.cellWidget(r, 2)
            if label.startswith("Pad"):
                combo.setCurrentText("IfcSlab")
        undo_before = len(doc.UndoNames) if hasattr(doc, "UndoNames") else None
        dock._foamcad_apply()
        wait_idle()
        settle(1.0)
        check("Done wrote the .ifc file", path.exists())
        check("Done wrote the .report.json beside it", Path(str(path) + ".report.json").exists())
        if undo_before is not None:
            check("one undo step for the export", len(doc.UndoNames) - undo_before == 1)
        report_dock = window.findChild(QtWidgets.QDockWidget, "FoamCADIfcReport")
        check("report dock shown after the export", report_dock is not None and report_dock.isVisible())
        rt = report_dock.findChild(QtWidgets.QTableWidget, "FoamCADIfcReportTable") if report_dock else None
        check("report table lists the three objects (%s)" % ([rt.item(r, 0) and [rt.item(r, c).text() for c in range(rt.columnCount()) if rt.item(r, c)] for r in range(rt.rowCount())] if rt else None),
              rt is not None and rt.rowCount() == 3)
        summary = report_dock.findChild(QtWidgets.QLabel, "FoamCADIfcSummary").text() if report_dock else ""
        check("loss summary names proxies/classified (%r)" % summary[:90], "classified" in summary.lower())
        check("global losses listed", bool(report_dock and report_dock.findChild(
            QtWidgets.QPlainTextEdit, "FoamCADIfcGlobalLosses").toPlainText().strip()))
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        r = ifc_inspect.inspect_ifc(text) if text else {"elements": {}, "schema": ""}
        check("independent reader: schema IFC4X3_ADD2 (%s)" % r.get("schema"), "IFC4X3" in str(r.get("schema")))
        classes = sorted(e["class"] for e in r["elements"].values())
        check("independent reader: 3 elements, Pad is IfcSlab %s" % classes,
              len(classes) == 3 and "IFCSLAB" in [c.upper() for c in classes])
        rep = json.loads(Path(str(path) + ".report.json").read_text(encoding="utf-8")) if path.exists() else {}
        check("report.json counts agree with the reader", rep.get("counts", {}).get("objects") == 3)
        pad = doc.getObject(names[2])
        check("the stable GlobalId is stored on the object", bool(pad is not None and getattr(pad, "IfcGlobalId", "")))
        check("Esc/closing the options dock after Done leaves no stray options dock",
              window.findChild(QtWidgets.QDockWidget, "FoamCADOptions") is None
              or not window.findChild(QtWidgets.QDockWidget, "FoamCADOptions").isVisible())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            if doc is not None:
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("IFC GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "ifc_gui_check"):
    sys.exit(main())
