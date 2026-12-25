# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-G, live: the Documents rows on the GUI route (gui_evidence.py --script).

BUG-2804  GUI-routed publishing (runs in a worker on a replica) writes the document's name: manifest.json
          document_name, cfd_geometry.json document, IFC IFCPROJECT (Label) and its report; and the same values as
          the in-process API route (route parity of the written fields).
BUG-3001  the DWG / PDF export panels of a never-saved document default beside the last file folder, named after
          the document (was the home folder and "drawing").
BUG-2996  DWG export with the converter field left empty finds the installed converter (the export writes the DXF
          and names the converter command; FoamCAD starts no other program, export_ext.export_dwg).
BUG-2970  Pack and Go and References Query with no source use the saved file (was the worker's scratch copy).
BUG-2977  Where Used refuses a missing folder with its name, and a real search reports a distinct result.
BUG-3002  with Preferences "DontUseNativeDialog" set, the options file dialog is a Qt dialog (findable, closable).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402
from job_wait import wait_idle  # noqa: E402
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from uuid import uuid4

LABEL = "Plant room W4G"
failed = []
passed = [0]


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- %s" % str(detail)[:400]) if detail != "" else ""),
          flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def main():
    import FoamApp as App
    import FoamGui as Gui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import commands, drawing_panels, drawing_panels_ext as ext, options_host, panel_layout
    from Gui import pack_and_go_dialog
    from foamcad.facade import Actor, Command, Source
    from foamcad.facade.envelope import Quantity

    # BUG-2996 needs an installed ODA File Converter. FoamCAD only looks for the file and names it, it never starts it,
    # so where none is installed an empty file at the place its installer uses stands in, for the workers as well.
    from foamcad.cad.dxf_import import find_dwg_converter

    converter = find_dwg_converter()
    program_files = os.environ.get("ProgramFiles")
    if converter is None:
        converter = os.path.join(tempfile.mkdtemp(prefix="w4g_programs_"), "ODA", "ODAFileConverter 0.0.0",
                                 "ODAFileConverter.exe")
        os.makedirs(os.path.dirname(converter))
        open(converter, "wb").close()
        os.environ["ProgramFiles"] = str(Path(converter).parents[2])  # test-hygiene-ok: put back at the end
        from Gui import job_host

        pool = job_host.host().start_pool()  # its workers have the environment of the program's start: new ones
        pool.environment["PROGRAMFILES"] = os.environ["ProgramFiles"]
        for name in pool.slots:
            pool.kill(name)
        assert pool.wait_ready(120.0), "the new workers did not start"
        print("[INFO] no ODA File Converter on this machine: an empty file stands in at %s" % converter, flush=True)

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()
        app.processEvents()

    def run(op, **params):
        result = _settled(commands.invoke(op, **params))
        settle(0.2)
        return result

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def field(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = window.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
        return label.text() if label is not None else None

    def close_panel():
        if option_dock() is not None and option_dock().isVisible():
            option_dock()._foamcad_close()
            settle()

    MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
    out = Path(tempfile.mkdtemp(prefix="w4g-live-"))
    general = App.ParamGet("User parameter:BaseApp/Preferences/General")
    dialog_prefs = App.ParamGet("User parameter:BaseApp/Preferences/Dialog")
    old_folder = general.GetString("FileOpenSavePath", "")
    old_native = dialog_prefs.GetBool("DontUseNativeDialog", False)
    last_folder = out / "last-folder"
    last_folder.mkdir()
    general.SetString("FileOpenSavePath", str(last_folder))
    doc = App.newDocument("W4GLive")
    doc.Label = LABEL
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    settle(1.0)
    try:
        for op, params in (("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50),
                                                          height=MM(20))),
                           ("SEM.SURFACE.CREATE", dict(name="Inlet", role="inlet", members=["Plate.Face1"])),
                           ("SEM.SURFACE.CREATE", dict(name="Housing wall", role="wall",
                                                       members=["Plate.Face%d" % i for i in range(2, 7)])),
                           ("SEM.VOLUME.CREATE", dict(name="Air", role="fluid_volume", members=["Plate"]))):
            result = run(op, **params)
            check(result is not None and result.succeeded, "setup %s commits from the GUI" % op,
                  getattr(result, "message", None))

        # ------------------------------------------------------------ BUG-2804: GUI route publishing
        result = run("PUB.GENERATE_MANIFEST", output_dir=str(out / "manifest"))
        manifest = json.loads((out / "manifest" / "manifest.json").read_text(encoding="utf-8")) \
            if (out / "manifest" / "manifest.json").exists() else {}
        check(manifest.get("document_name") == doc.Name, "BUG-2804 Generate Manifest (GUI route) names the document",
              (manifest.get("document_name"), getattr(result, "message", None)))
        result = run("PUB.CFD_GEOMETRY", output_dir=str(out / "cfd"))
        cfd = json.loads((out / "cfd" / "cfd_geometry.json").read_text(encoding="utf-8")) \
            if (out / "cfd" / "cfd_geometry.json").exists() else {}
        check(cfd.get("document") == doc.Name, "BUG-2804 Publish CFD Geometry (GUI route) names the document",
              (cfd.get("document"), getattr(result, "message", None)))

        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PublishIfc")
        button.click() if button is not None else Gui.runCommand("FoamCAD_PublishIfc")
        settle()
        ifc = out / "gui.ifc"
        option_dock().findChild(QtWidgets.QLineEdit, "FoamCADIfcPath").setText(str(ifc))
        option_dock()._foamcad_apply()
        settle(1.0)
        text = ifc.read_text(encoding="utf-8") if ifc.exists() else ""
        project = next((line for line in text.splitlines() if "IFCPROJECT(" in line), "")
        check("'%s'" % LABEL in project, "BUG-2804 IFC Export (ribbon panel) IFCPROJECT is the document label",
              project[:200])
        report = json.loads(Path(str(ifc) + ".report.json").read_text(encoding="utf-8")) \
            if Path(str(ifc) + ".report.json").exists() else {}
        check(report.get("document") == doc.Name, "BUG-2804 IFC report names the document", report.get("document"))
        close_panel()
        report_dock = window.findChild(QtWidgets.QDockWidget, "FoamCADIfcReport")
        if report_dock is not None:
            report_dock.close()

        # route parity: the attached-MCP route (session_execute submits an AGENT/API command to the same scheduler,
        # agent/session.py) writes the same fields as the GUI route
        facade = commands.session(doc)

        def api(op, **params):
            receipt = facade.submit(Command(op, Actor.AGENT, Source.API, facade.head, uuid4().hex, params))
            deadline = time.time() + 120
            while not receipt.done and time.time() < deadline:
                settle(0.1)
            return receipt
        api("PUB.GENERATE_MANIFEST", output_dir=str(out / "api-manifest"))
        api("PUB.CFD_GEOMETRY", output_dir=str(out / "api-cfd"))
        api("PUB.IFC_EXPORT", path=str(out / "api.ifc"))
        settle()
        a_manifest = json.loads((out / "api-manifest" / "manifest.json").read_text(encoding="utf-8"))
        a_cfd = json.loads((out / "api-cfd" / "cfd_geometry.json").read_text(encoding="utf-8"))
        a_ifc = (out / "api.ifc").read_text(encoding="utf-8")
        a_project = next((line for line in a_ifc.splitlines() if "IFCPROJECT(" in line), "")
        same = {"manifest document_name": (manifest.get("document_name"), a_manifest.get("document_name")),
                "cfd document": (cfd.get("document"), a_cfd.get("document")),
                "IFCPROJECT name": ("'%s'" % LABEL in project, "'%s'" % LABEL in a_project)}
        check(all(g == m for g, m in same.values()), "BUG-2804 route parity: GUI route and API route write the "
              "same document fields", same)

        # ------------------------------------------------------------ BUG-3001 / BUG-2996: drawing exports
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Plate")
        Gui.runCommand("FoamCAD_DrawingMake")
        settle()
        option_dock()._foamcad_apply_button.click()
        settle(1.5)
        sheets = [o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawPage"]
        check(bool(sheets), "setup: Make Drawing made a sheet", status())
        expected = os.path.join(str(last_folder), LABEL)
        ext.open_panel("dwg")
        settle()
        dwg_default = field("path").text()
        check(os.path.normcase(dwg_default) == os.path.normcase(expected + ".dwg"),
              "BUG-3001 the DWG panel of an unsaved document defaults to the last folder, named after it",
              dwg_default)
        dwg = out / "plate.dwg"
        field("path").setText(str(dwg))
        check(field("converter").text() == "", "BUG-2996 the converter field is empty")
        option_dock()._foamcad_apply_button.click()
        settle(1.0)
        deadline = time.time() + 60
        while not dwg.with_suffix(".dxf").exists() and time.time() < deadline:
            settle(0.5)
        check(dwg.with_suffix(".dxf").exists() and "not found" not in str(status()),
              "BUG-2996 DWG panel Done with an empty converter field commits and writes the DXF for the converter",
              status())
        close_panel()
        dwg2 = out / "plate-invoke.dwg"
        result = run("DRAWING.EXPORT.DWG", sheet=sheets[0], path=str(dwg2))
        dwg_art = next((a.payload for a in getattr(result, "artifacts", ()) if a.kind == "drawing_dwg"), {})
        check(result is not None and result.succeeded and str(dwg_art.get("converter", "")).lower().endswith(
              "odafileconverter.exe") and os.path.normcase(dwg_art["converter"]) == os.path.normcase(converter),
              "BUG-2996 DRAWING.EXPORT.DWG (GUI route, worker) with no converter finds the installed ODA converter",
              (getattr(result, "message", None), dwg_art.get("converter"), dwg_art.get("command")))
        drawing_panels.open_export_pdf()
        settle()
        pdf_default = field("path").text() if option_dock() is not None else ""
        check(os.path.normcase(pdf_default) == os.path.normcase(expected + ".pdf"),
              "BUG-3001 the PDF export panel defaults the same way", pdf_default)
        close_panel()

        # ------------------------------------------------------------ BUG-2970: Pack and Go / references
        saved = out / "saved" / "W4GLive.foamcad"
        saved.parent.mkdir()
        result = run("DOC.SAVE_AS", path=str(saved))
        check(result is not None and result.succeeded and saved.exists(), "setup: Save As", getattr(result, "message", None))
        ext.open_panel("dwg")
        settle()
        check(os.path.normcase(field("path").text()) == os.path.normcase(str(saved.with_suffix(".dwg"))),
              "BUG-3001 once saved, the DWG panel defaults beside the file", field("path").text())
        close_panel()
        result = run("DOC.REFERENCES.QUERY")
        payload = next((a.payload for a in getattr(result, "artifacts", ()) if a.kind == "document_references"), {})
        check(result is not None and result.succeeded and os.path.normcase(str(payload.get("document")))
              == os.path.normcase(str(saved)), "BUG-2970 References Query (GUI route) with no source reads the saved "
              "file", (payload.get("document"), getattr(result, "message", None)))
        target = out / "packed"
        result = run("DOC.PACK_AND_GO", target=str(target))
        packed = sorted(os.listdir(target)) if target.exists() else []
        check(result is not None and result.succeeded and "W4GLive.foamcad" in packed,
              "BUG-2970 Pack and Go (GUI route) with no source packs the saved file", (packed,
                                                                                       getattr(result, "message", None)))
        dialog = pack_and_go_dialog.open_pack_dialog(str(out / "packed-dialog"))
        settle()
        go = dialog.findChild(QtWidgets.QPushButton, "FoamCADPackGo") if dialog is not None else None
        if go is not None:
            go.click()
            settle(1.5)
        check((out / "packed-dialog" / "W4GLive.foamcad").exists(), "BUG-2970 the Pack and Go dialog packs the "
              "saved file", sorted(os.listdir(out / "packed-dialog")) if (out / "packed-dialog").exists() else [])
        if dialog is not None:
            dialog.close()
            settle()

        # ------------------------------------------------------------ BUG-2977: Where Used
        missing = str(out / "no-such-folder")
        problem = panel_layout.where_used([missing])
        settle()
        layout_status = window.findChild(QtWidgets.QLabel, "FoamCADLayoutStatus")
        shown = layout_status.text() if layout_status is not None else ""
        check(bool(problem) and missing in shown and "no such folder" in shown,
              "BUG-2977 Where Used refuses a missing folder with its name in the panel", shown)
        panel_layout.where_used([str(saved.parent)])
        settle(1.5)
        shown2 = layout_status.text() if layout_status is not None else ""
        check(shown2 != shown and "interface(s) published" in shown2 and str(saved.parent) in shown2,
              "BUG-2977 a real Where Used search reports a distinct result naming the folder", shown2)

        # ------------------------------------------------------------ BUG-3002: Qt file dialog on preference
        dialog_prefs.SetBool("DontUseNativeDialog", True)
        seen = []

        def close_dialog():
            boxes = [w for w in _qt_live.top_level_widgets()
                     if isinstance(w, QtWidgets.QFileDialog) and w.isVisible()]
            if boxes:
                seen.append(boxes[0].windowTitle())
                boxes[0].reject()
            elif tries[0] < 40:
                tries[0] += 1
                QtCore.QTimer.singleShot(250, close_dialog)
        tries = [0]
        QtCore.QTimer.singleShot(500, close_dialog)
        chosen = options_host.file_dialog("open", window, "W4G Qt dialog")
        check(seen == ["W4G Qt dialog"] and chosen == "",
              "BUG-3002 with DontUseNativeDialog the options file dialog is a Qt QFileDialog the harness finds",
              (seen, chosen))
        tries[0] = 0
        QtCore.QTimer.singleShot(500, close_dialog)
        chosen = options_host.file_dialog("folder", window, "W4G Qt folder")
        check(seen[-1:] == ["W4G Qt folder"] and chosen == "", "BUG-3002 the folder dialog too", (seen, chosen))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "the check completes without exception")
    finally:
        if program_files is not None:
            os.environ["ProgramFiles"] = program_files  # test-hygiene-ok: puts back what was set above
        general.SetString("FileOpenSavePath", old_folder)
        dialog_prefs.SetBool("DontUseNativeDialog", old_native)
        try:
            close_panel()
            App.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("p24_w4g_documents GUI: %d pass, %d fail" % (passed[0], len(failed)), flush=True)
    return 1 if failed else 0


main()
