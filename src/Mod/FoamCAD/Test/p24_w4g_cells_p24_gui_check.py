# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-G, live: the lane's File-tab ledger cells, driven from the ribbon through the real dialogs.

With Preferences "DontUseNativeDialog" set (BUG-3002), every file dialog is a Qt QFileDialog, so the harness answers
it as a user would (types the path, accepts) instead of replacing the dialog call:

T002 Std_Open, T004 Std_SaveAs, T007 Std_PrintPdf, T009 Pack and Go (dialog), T010 Missing References (panel),
T014 IGES, T017 OBJ, T018 glTF (import options, Done), T019 Image Underlay, T020 Edit Underlay, T023 Mark Revision
(name dialog), T024 Compare Revisions (panel), T025 FoamCAD Options (preferences page), T001 DOC.CREATE on the
attached-MCP route (AGENT/API submit, as session_execute does).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402
from job_wait import wait_idle  # noqa: E402
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from uuid import uuid4

failed = []
passed = [0]
CELLS = {}


def _alive(widget):
    """False once Qt has deleted the widget (the dialog closed on Esc before the fallback ran)."""
    import shiboken6
    return shiboken6.isValid(widget)


def check(ok, cell, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + "%s %s" % (cell, label)
          + ((" -- %s" % str(detail)[:400]) if detail != "" else ""), flush=True)
    CELLS.setdefault(cell, []).append(bool(ok))
    if ok:
        passed[0] += 1
    else:
        failed.append("%s %s" % (cell, label))


def main():
    import FoamApp as App
    import FoamGui as Gui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import commands, pack_and_go_dialog
    from foamcad.facade import Actor, Command, Source
    from foamcad.facade.envelope import Quantity

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    stacks = os.environ.get("FOAMCAD_W4G_STACKS")
    if stacks:  # a hang leaves every thread's stack behind before the session watchdog ends the run
        import faulthandler
        stacks_file = open(stacks, "w")
        faulthandler.dump_traceback_later(200, repeat=False, file=stacks_file)
    MM = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        if not wait_idle(45.0):  # name a job that never ends instead of running into the session watchdog
            from Gui import job_host
            print("settle: jobs still open after 45 s: %r" % (job_host.host().jobs(),), flush=True)
        app.processEvents()

    def run(op, **params):
        result = _settled(commands.invoke(op, **params))
        settle(0.2)
        return result

    def option_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def status():
        label = window.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
        return label.text() if label is not None else None

    def answer(kind, value, seen):
        """Answer the next modal of ``kind`` (QFileDialog: type the path and accept; QInputDialog: the text)."""
        tries = [0]

        def poll():
            boxes = [w for w in _qt_live.top_level_widgets() if isinstance(w, kind) and w.isVisible()]
            if boxes:
                box = boxes[0]
                seen.append(box.windowTitle())
                if value is None:
                    box.reject()
                elif kind is QtWidgets.QFileDialog:
                    box.selectFile(str(value))
                    edit = box.findChild(QtWidgets.QLineEdit, "fileNameEdit")
                    if edit is not None:
                        edit.setText(str(value))
                    box.accept()
                else:
                    box.setTextValue(str(value))
                    box.accept()
            elif tries[0] < 60:
                tries[0] += 1
                QtCore.QTimer.singleShot(250, poll)
        QtCore.QTimer.singleShot(400, poll)

    def ribbon(command, kind=None, value=None):
        seen = []
        if kind is not None:
            answer(kind, value, seen)
        Gui.runCommand(command)
        settle(0.6)
        return seen

    out = Path(tempfile.mkdtemp(prefix="w4g-cells-"))
    prefs = App.ParamGet("User parameter:BaseApp/Preferences/Dialog")
    old_native = prefs.GetBool("DontUseNativeDialog", False)
    prefs.SetBool("DontUseNativeDialog", True)
    docs = []
    try:
        doc = App.newDocument("W4GCells")
        docs.append(doc.Name)
        App.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        settle(1.0)
        result = run("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=MM(40), width=MM(30), height=MM(10))
        check(result is not None and result.succeeded, "setup", "a box", getattr(result, "message", None))

        # T004 Save As through the Qt dialog
        saved = out / "cells.foamcad"
        seen = ribbon("Std_SaveAs", QtWidgets.QFileDialog, saved)
        check(saved.exists() and os.path.normcase(doc.FileName) == os.path.normcase(str(saved)), "T004",
              "Std_SaveAs through the Qt file dialog writes the file and moves FileName", (seen, doc.FileName))

        # T007 Print to PDF
        pdf = out / "view.pdf"
        seen = ribbon("Std_PrintPdf", QtWidgets.QFileDialog, pdf)
        settle(1.0)
        check(pdf.exists() and pdf.read_bytes()[:4] == b"%PDF", "T007",
              "Std_PrintPdf through the Qt file dialog writes a PDF", (seen, pdf.exists()))

        # T009 Pack and Go: ribbon button, dialog, Go
        target = out / "packed"
        seen = []
        Gui.runCommand("FoamCAD_PackAndGo")
        settle(0.8)
        # the dialog itself, never the main window that parents it (closing that would ask to quit)
        dialog = next((w for w in QtWidgets.QApplication.allWidgets()
                       if w.objectName() == "FoamCADPackAndGoDialog" and w.isVisible()), None)
        if dialog is not None:
            dialog.findChild(QtWidgets.QLineEdit, "FoamCADPackTarget").setText(str(target))
            settle()
            dialog.findChild(QtWidgets.QPushButton, "FoamCADPackGo").click()
            settle(1.5)
        check(dialog is not None and (target / "cells.foamcad").exists() and (target / "pack_and_go_manifest.json")
              .exists(), "T009", "Pack and Go (ribbon) packs the document and its manifest",
              sorted(os.listdir(target)) if target.exists() else None)
        if dialog is not None:
            print("T009 closing the dialog with its Close button", flush=True)
            dialog.close_button.click()
            print("T009 closed", flush=True)
            settle()

        print("T010 start", flush=True)
        # T010 Missing References: the panel opens, lists nothing to repair for a self-contained document, Esc closes
        Gui.runCommand("FoamCAD_MissingReferences")
        settle(1.0)
        # the dialog itself, never the main window that parents it (closing that would ask to quit)
        panel = next((w for w in QtWidgets.QApplication.allWidgets()
                      if w.objectName() == "FoamCADMissingRefsDialog" and w.isVisible()), None)
        table = panel.findChild(QtWidgets.QTreeWidget, "FoamCADMissingRefsTable") if panel is not None else None
        info = panel.findChild(QtWidgets.QLabel, "FoamCADMissingRefsInfo") if panel is not None else None
        check(table is not None and table.topLevelItemCount() == 0 and info is not None and info.text().strip() != "",
              "T010", "Missing References opens and says there is nothing unresolved", info.text() if info else None)
        if panel is not None:
            panel.close()
            settle()

        # T002 Open through the Qt dialog (a second saved document)
        print("T002 start", flush=True)
        other = App.newDocument("W4GOther")
        other.addObject("Part::Box", "B")
        other.recompute()
        other_path = out / "other.FCStd"
        other.saveAs(str(other_path))
        App.closeDocument(other.Name)
        settle()
        print("T002 saved %s; running Std_Open" % other_path, flush=True)
        guard_seen = []
        guard_on = [True]

        def guard(left=[120]):
            """Report (and reject) any other modal that blocks the open, so a hang names its dialog."""
            if not guard_on[0]:
                return
            modal = QtWidgets.QApplication.activeModalWidget()
            if modal is not None and not isinstance(modal, QtWidgets.QFileDialog) and modal.isVisible():
                text = modal.findChild(QtWidgets.QLabel)
                guard_seen.append((type(modal).__name__, modal.windowTitle(), text.text()[:200] if text else ""))
                print("T002 modal: %s" % (guard_seen[-1],), flush=True)
                modal.reject() if hasattr(modal, "reject") else modal.close()
            left[0] -= 1
            if left[0] > 0:
                QtCore.QTimer.singleShot(500, guard)
        QtCore.QTimer.singleShot(500, guard)
        seen = ribbon("Std_Open", QtWidgets.QFileDialog, other_path)
        guard_on[0] = False
        print("T002 Std_Open returned; dialogs %s, other modals %s" % (seen, guard_seen), flush=True)
        opened = []
        deadline = time.time() + 30
        while not opened and time.time() < deadline:  # the stepped open finishes on later event-loop turns
            settle(0.5)
            opened = [App.getDocument(n) for n in App.listDocuments()
                      if os.path.normcase(App.getDocument(n).FileName) == os.path.normcase(str(other_path))]
        check(bool(opened), "T002", "Std_Open through the Qt file dialog opens the typed file", seen)
        for d in opened:
            App.closeDocument(d.Name)
        App.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        settle()

        # T014 / T017 / T018 imports: export the box, then import it from the ribbon through the dialog
        facade = commands.session(doc)

        def api(op, **params):
            receipt = facade.submit(Command(op, Actor.AGENT, Source.API, facade.head, uuid4().hex, params))
            deadline = time.time() + 120
            while not receipt.done and time.time() < deadline:
                settle(0.1)
            return receipt
        for cell, command, op, suffix in (("T014", "FoamCAD_ImportIges", "DOC.EXPORT.IGES", ".iges"),
                                          ("T017", "FoamCAD_ImportObj", "DOC.EXPORT.OBJ", ".obj"),
                                          ("T018", "FoamCAD_ImportGltf", "DOC.EXPORT.GLTF", ".glb")):
            path = out / ("plate" + suffix)
            api(op, path=str(path), objects=["Plate"])
            settle()
            before = {o.Name for o in doc.Objects}
            undo = doc.UndoCount
            seen = ribbon(command, QtWidgets.QFileDialog, path)
            dock = option_dock()
            if dock is not None:
                dock._foamcad_apply_button.click()
                settle(2.0)
            new = [o.Name for o in doc.Objects if o.Name not in before]
            check(path.exists() and bool(new) and doc.UndoCount >= undo + 1, cell,
                  "%s: file dialog, Import options, Done imports the file" % command,
                  (seen, new, status()))
            if option_dock() is not None:
                option_dock()._foamcad_close()
                settle()

        # T019 / T020 underlay
        png = out / "blueprint.png"
        image = QtGui.QImage(80, 40, QtGui.QImage.Format_RGB32)
        image.fill(QtGui.QColor(200, 220, 255))
        image.save(str(png))
        before = {o.Name for o in doc.Objects}
        seen = ribbon("FoamCAD_ReferenceImage", QtWidgets.QFileDialog, png)
        dock = option_dock()
        if dock is not None:
            dock._foamcad_apply_button.click()
            settle(1.0)
        underlays = [o for o in doc.Objects if o.Name not in before]
        check(bool(underlays), "T019", "Image Underlay: file dialog, panel, Done places the image",
              (seen, [o.Name for o in underlays], status()))
        if option_dock() is not None:
            option_dock()._foamcad_close()
            settle()
        if underlays:
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, underlays[0].Name)
            undo = doc.UndoCount
            Gui.runCommand("FoamCAD_EditUnderlay")
            settle(0.6)
            dock = option_dock()
            fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
            opacity = fields.get("opacity", (None,))[0]
            if opacity is not None and hasattr(opacity, "setValue"):
                opacity.setValue(40)
                settle()
            if dock is not None:
                dock._foamcad_apply_button.click()
                settle(1.0)
            check(dock is not None and opacity is not None and doc.UndoCount == undo + 1, "T020",
                  "Edit Underlay opens on the selected image and Done is one undo step",
                  (sorted(fields), doc.UndoCount - undo, status()))
            if option_dock() is not None:
                option_dock()._foamcad_close()
                settle()

        # T023 Mark Revision
        seen = ribbon("FoamCAD_RevisionCreate", QtWidgets.QInputDialog, "W4G checkpoint")
        settle(0.8)
        marks = [e for e in facade.journal if e.command_id == "DOC.REVISION.CREATE"]
        check(seen and bool(marks) and marks[-1].params.get("label") == "W4G checkpoint", "T023",
              "Mark Revision asks for the label and records it", (seen, [m.params for m in marks[-1:]]))

        # T024 Compare Revisions
        Gui.runCommand("FoamCAD_RevisionCompare")
        settle(0.8)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADRevisionCompare")
        ok = dock is not None and dock.isVisible() and dock._foamcad_baseline.count() >= 2
        if ok:
            dock._foamcad_baseline.setCurrentIndex(0)
            dock._foamcad_against.setCurrentIndex(dock._foamcad_against.count() - 1)
            compare = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() == "Compare")
            compare.click()
            settle(1.0)
        rows = dock._foamcad_tree.topLevelItemCount() if dock is not None else 0
        check(ok and rows >= 1, "T024", "Compare Revisions lists the revisions and Compare shows the changes",
              (dock._foamcad_baseline.count() if dock else None, rows,
               dock._foamcad_status.text() if dock else None))
        if dock is not None:
            dock.close()
            settle()

        # T025 FoamCAD Options: one dialog, on the FoamCAD page, Esc closes
        seen_pages = []

        def preferences():
            boxes = [w for w in _qt_live.top_level_widgets()
                     if isinstance(w, QtWidgets.QDialog) and w.isVisible() and w.findChildren(QtWidgets.QStackedWidget)]
            if not boxes:
                tries[0] += 1
                if tries[0] < 40:
                    QtCore.QTimer.singleShot(250, preferences)
                return
            box = boxes[0]
            stacks = box.findChildren(QtWidgets.QStackedWidget)
            current = [s.currentWidget() for s in stacks if s.currentWidget() is not None]
            spins = [w for page in current for w in page.findChildren(QtWidgets.QAbstractSpinBox) if w.isVisible()]
            seen_pages.append((len(boxes), box.windowTitle(), len(spins),
                               [p.objectName() or type(p).__name__ for p in current][:4]))
            QtWidgets.QApplication.sendEvent(box, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                                 QtCore.Qt.NoModifier))
            QtCore.QTimer.singleShot(300, lambda: _alive(box) and box.isVisible() and box.reject())
        tries = [0]
        QtCore.QTimer.singleShot(500, preferences)
        from Gui import ribbon as ribbon_module
        ribbon_module._run("ui:preferences")
        settle(0.6)
        still = [w for w in _qt_live.top_level_widgets()
                 if isinstance(w, QtWidgets.QDialog) and w.isVisible() and w.findChildren(QtWidgets.QStackedWidget)]
        check(len(seen_pages) == 1 and seen_pages[0][0] == 1 and seen_pages[0][2] > 0 and not still, "T025",
              "FoamCAD Options opens one Preferences dialog on a page of FoamCAD options; Esc closes it", seen_pages)

        # T009 / T010 mcp: the same ops on the attached-MCP route (AGENT/API submit) as the ribbon dialogs above
        listed = api("DOC.REFERENCES.QUERY")
        refs = next((a.payload for a in getattr(listed.result, "artifacts", ()) if a.kind == "document_references"), {})
        check(str(listed.outcome).upper() == "COMMITTED"
              and os.path.normcase(str(refs.get("document"))) == os.path.normcase(str(saved)), "T010",
              "DOC.REFERENCES.QUERY over the session route reads the saved file, like the panel",
              (str(listed.outcome), refs.get("document")))
        api_target = out / "packed-api"
        packed = api("DOC.PACK_AND_GO", target=str(api_target))
        files = sorted(os.listdir(api_target)) if api_target.exists() else []
        check(str(packed.outcome).upper() == "COMMITTED" and files == sorted(os.listdir(target)), "T009",
              "DOC.PACK_AND_GO over the session route packs the same files as the dialog", (str(packed.outcome), files))

        # T001 DOC.CREATE on the attached-MCP route (AGENT/API submit): records the document, never renames it
        label = doc.Label
        refused = api("DOC.CREATE", name="SomethingElse")
        accepted = api("DOC.CREATE", name=label)
        check(str(refused.outcome).upper() != "COMMITTED" and doc.Label == label
              and str(accepted.outcome).upper() == "COMMITTED" and len(App.listDocuments()) == 1, "T001",
              "DOC.CREATE over the session route refuses another name (label unchanged) and records its document",
              (str(refused.outcome), getattr(refused.result, "message", "")[:160], str(accepted.outcome), doc.Label))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "run", "the check completes without exception")
    finally:
        prefs.SetBool("DontUseNativeDialog", old_native)
        for name in list(App.listDocuments()):
            try:
                App.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
    if stacks:
        faulthandler.cancel_dump_traceback_later()
        stacks_file.close()
    print("CELLS %s" % {cell: all(v) for cell, v in sorted(CELLS.items())}, flush=True)
    print("p24_w4g_cells GUI: %d pass, %d fail" % (passed[0], len(failed)), flush=True)
    return 1 if failed else 0


main()
