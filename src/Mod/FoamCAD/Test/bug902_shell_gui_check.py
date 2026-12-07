# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-902 remainder, driven from the live GUI.

* Print / Print Preview open their real dialogs (a watcher records the modal
  widget the command raised and closes it). Print to PDF (BUG-3284) is the
  ribbon's FoamCAD form: one path, one Done writes the PDF (the stock command's
  native save dialog ignored a script's accept and wrote nothing).
* A named view saves the viewer's draw style and puts it back through the viewer
  API (View3DInventorViewer.getOverrideMode / setOverrideMode).
* The frame-time chip is remembered per saved document and also reads a non-3D view.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import commands_views, frame_sampler, named_views
    from Gui.commands import invoke
    from foamcad.cad import camera_ops
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    tmp = Path(tempfile.mkdtemp(prefix="foamcad_bug902_"))
    docs = []
    try:
        doc = FoamApp.newDocument("Bug902A")
        docs.append(doc)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="B", length=Quantity(30.0, "mm"),
               width=Quantity(30.0, "mm"), height=Quantity(30.0, "mm"),
               position=(Quantity(0.0, "mm"),) * 3))
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()
        view = FoamGui.ActiveDocument.ActiveView

        # -- print dialogs, driven ------------------------------------------------------------
        print("-- print dialogs", flush=True)
        pdf = tmp / "print_to_pdf.pdf"
        seen = []

        def watcher_factory(fill_path=None):
            def watch():
                modal = QtWidgets.QApplication.activeModalWidget()
                if modal is None or not modal.isVisible():
                    return
                # a dialog shown again (P24-W6OD-A-003: Std_PrintPdf's save dialog comes back after its first
                # accept) is answered again, or the command never returns
                seen.append((type(modal).__name__ + " / " + modal.windowTitle(), modal))
                if len(seen) > 5:
                    modal.reject()
                    return
                if fill_path is not None and isinstance(modal, QtWidgets.QFileDialog):
                    modal.selectFile(str(fill_path))
                    modal.accept()
                else:
                    modal.reject()
            return watch

        # BUG-3158 / BUG-3271: on Windows the stock Std_Print's PrintDlgEx is OS-modal and blocks the GUI thread
        # until a person answers (the watcher below never runs); the ribbon's Print opens FoamCAD's print form.
        # BUG-3284: Print to PDF is the ribbon's form below; its stock native save dialog cannot be answered
        stock = ("Std_Print", "Std_PrintPreview") if sys.platform != "win32" else ("Std_PrintPreview",)
        if sys.platform == "win32":
            from Gui import native_tasks, options_host
            native_tasks.run_command("Std_Print")
            settle(0.5)
            check("the ribbon's Print opens FoamCAD's print form, not a blocking dialog",
                  options_host.active_tool() == "Print" and QtWidgets.QApplication.activeModalWidget() is None,
                  options_host.active_tool())
            dock = options_host._find()
            if dock is not None and getattr(dock, "_foamcad_close", None) is not None:
                dock._foamcad_close()
            settle(0.3)
        for command, fill in ((name, None) for name in stock):
            seen.clear()
            timer = QtCore.QTimer(window)
            timer.timeout.connect(watcher_factory(fill))
            timer.start(100)
            print("   %s" % command, flush=True)
            try:
                FoamGui.runCommand(command)
                settle(0.5)
            finally:
                timer.stop()
            names = [entry[0] for entry in seen]
            check("%s raised a dialog (%s)" % (command, names), bool(names))
        from Gui import native_tasks, options_host
        native_tasks.run_command("Std_PrintPdf")  # what the ribbon's Print to PDF runs
        settle(0.5)
        dock = options_host._find()
        check("the ribbon's Print to PDF opens FoamCAD's form, no modal dialog (BUG-3284)",
              options_host.active_tool() == "Print to PDF" and QtWidgets.QApplication.activeModalWidget() is None
              and dock is not None, options_host.active_tool())
        if dock is not None:
            dock._foamcad_fields["output"][0].setText(str(pdf))
            undo0 = doc.UndoCount
            done = [b for b in dock.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") == "Done"]
            if done:
                done[0].click()
            settle(1.5)
            check("one Done writes the PDF and adds no undo step", doc.UndoCount == undo0 and pdf.exists(),
                  doc.UndoCount)
            if options_host._find() is not None and getattr(options_host._find(), "_foamcad_close", None):
                options_host._find()._foamcad_close()
            settle(0.3)
        data = pdf.read_bytes() if pdf.exists() else b""
        check("Print to PDF wrote a non-empty PDF", data.startswith(b"%PDF") and len(data) > 1000,
              len(data) if pdf.exists() else "missing")

        # -- named view draw style ------------------------------------------------------------
        print("-- named view draw style", flush=True)
        viewer = view.getViewer()
        check("the viewer reports its draw style (getOverrideMode)", viewer.getOverrideMode() in
              named_views.DRAW_STYLES, viewer.getOverrideMode())
        viewer.setOverrideMode("Wireframe")
        _settled(commands_views.save_view("Wire view", doc=doc, view=view))
        # BUG-3285: named views live in the document's camera store (BUG-2779 / BUG-2855), not in a Meta reader
        saved = (camera_ops.load_store(doc).get("Wire view") or {}).get("view") or {}
        check("the saved view records Wireframe", saved.get("style") == "Wireframe", saved.get("style"))
        viewer.setOverrideMode("Flat Lines")
        check("the viewer is now Flat Lines", viewer.getOverrideMode() == "Flat Lines")
        commands_views.restore_view("Wire view", doc=doc, view=view)
        settle(0.3)
        check("restoring the view puts Wireframe back", viewer.getOverrideMode() == "Wireframe",
              viewer.getOverrideMode())
        actions = FoamGui.Command.get("Std_DrawStyle").getAction()
        checked = [i for i, a in enumerate(actions) if a.isChecked()]
        check("Std_DrawStyle shows Wireframe ticked", checked == [2], checked)
        viewer.setOverrideMode("As Is")

        # -- frame chip: per saved document, non-3D view --------------------------------------
        print("-- frame-time chip", flush=True)
        control = frame_sampler._CONTROL
        chip = control["chip"]
        action = control["action"]
        group = FoamApp.ParamGet(frame_sampler.CHIP_PREF)
        saved_path = tmp / "chip_doc.FCStd"
        doc.saveAs(str(saved_path))
        key = frame_sampler.document_key(doc.FileName)
        group.RemBool(key) if hasattr(group, "RemBool") else group.SetBool(key, False)
        action.setChecked(False)
        settle(0.2)
        action.setChecked(True)
        settle(0.3)
        check("ticking the chip on a saved document remembers it", group.GetBool(key, False) is True)
        doc_b = FoamApp.newDocument("Bug902B")
        docs.append(doc_b)
        FoamApp.setActiveDocument(doc_b.Name)
        FoamGui.setActiveDocument(doc_b.Name)
        settle(0.6)
        control["follow_document"]()
        check("another (never-saved) document starts with the chip off", not action.isChecked() and not chip.isVisible())
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(0.6)
        control["follow_document"]()
        check("the saved document brings its chip back", action.isChecked() and chip.isVisible())

        # a non-3D view: a spreadsheet page
        sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
        sheet.set("A1", "1")
        doc.recompute()
        sheet.ViewObject.doubleClicked()
        settle(0.8)
        control["probe"].sampler.reset()
        for i in range(40):
            sheet.set("A%d" % (i + 2), str(i))
            doc.recompute()
            settle(0.03)
        control["refresh"]()
        text = chip.text()
        check("the chip reads a spreadsheet view too (%s)" % text, "fps" in text and "waiting" not in text, text)
        check("a paint probe, not the Coin probe, is attached for it",
              control["paint_probe"].attached and not control["probe"].attached)
        action.setChecked(False)
        settle(0.2)
        check("switching off detaches the paint probe", not control["paint_probe"].attached)
        group.SetBool(key, False)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
    print("BUG902 SHELL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug902_shell_gui_check"):
    sys.exit(main())
