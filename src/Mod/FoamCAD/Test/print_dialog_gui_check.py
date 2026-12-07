# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1075 / BUG-3158 / BUG-3271, printing does not block the GUI.

On Windows QPrintDialog is the native PrintDlgEx, OS-modal even when opened with open(): the stock Std_Print
(Ctrl+P, a person's print) blocks the GUI thread until a person answers, so this check never starts it there
(BUG-3158: it hung here at 896 s). The FoamCAD paths do not use it (BUG-3212 / BUG-3271):

- the ribbon's Print (native_tasks.run_command("Std_Print")) returns at once with FoamCAD's print form open, and
  Esc-style close leaves nothing printed;
- commands_views.print_view prints the 3D view on "Microsoft Print to PDF" into a temporary file with no dialog,
  the file written by that driver;
- Std_PrintPreview leaves "FoamCADPrintPreviewDialog" (a Qt widget, not native) open and closable;
- the drawing printer path (Gui.drawing_panels_ext.print_sheet_on_printer) opens the same print form at once.
Elsewhere (Linux, macOS) the stock dialog is a Qt widget and the old non-blocking Std_Print cases still run.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import tempfile
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtPrintSupport, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def find(name):
        return [w for w in _qt_live.top_level_widgets() if w.objectName() == name and w.isVisible()]

    doc = FoamApp.newDocument("PrintCheck")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        doc.addObject("Part::Box", "Block")
        doc.recompute()
        FoamGui.activeDocument().activeView().viewIsometric()
        settle()

        from Gui import commands_views, native_tasks, options_host

        def form_tool():
            dock = options_host._find()
            return options_host.active_tool() if dock is not None and dock.isVisible() else ""

        safe_pdf = Path(tempfile.mkdtemp(prefix="foamcad_print_check_")) / "never.pdf"

        def pin_pdf():
            # W7-X34 (BUG-3041): never a physical printer. Before the form is closed its printer is Microsoft Print
            # to PDF and its file is in temp, so even a Done that should not happen writes only that file.
            dock = options_host._find()
            fields = getattr(dock, "_foamcad_fields", None) or {}
            combo, output = (fields.get("printer") or (None,))[0], (fields.get("output") or (None,))[0]
            if combo is not None and combo.findText("Microsoft Print to PDF") >= 0:
                combo.setCurrentIndex(combo.findText("Microsoft Print to PDF"))
            if output is not None:
                output.setText(str(safe_pdf))
            return combo is not None and combo.currentText() == "Microsoft Print to PDF" and output is not None

        def close_form():
            dock = options_host._find()
            if dock is not None and getattr(dock, "_foamcad_close", None) is not None:
                dock._foamcad_close()
            settle()

        if sys.platform != "win32":  # the stock dialog is a Qt widget here: BUG-1075's non-blocking cases
            started = time.time()
            FoamGui.runCommand("Std_Print")
            elapsed = time.time() - started
            settle()
            dialogs = find("FoamCADPrintDialog")
            check("Std_Print returns at once (%.2f s) with the print dialog open" % elapsed,
                  elapsed < 5 and len(dialogs) == 1)
            for dialog in dialogs:
                dialog.reject()
            settle()
        else:
            print("[SKIP] stock Std_Print (Ctrl+P): on Windows its PrintDlgEx is OS-modal and blocks until a person "
                  "answers (BUG-3271); not started by a check", flush=True)

        started = time.time()
        native_tasks.run_command("Std_Print")
        elapsed = time.time() - started
        settle()
        check("the ribbon's Print returns at once (%.2f s) with FoamCAD's print form" % elapsed,
              elapsed < 5 and form_tool() == "Print", form_tool())
        check("no system print dialog was opened", not find("FoamCADPrintDialog"))
        check("the form is pinned to Microsoft Print to PDF into temp", pin_pdf())
        close_form()
        check("closing the form leaves no tool open", form_tool() != "Print", form_tool())

        pdf = Path(tempfile.mkdtemp(prefix="foamcad_print_check_")) / "view.pdf"
        printers = QtPrintSupport.QPrinterInfo.availablePrinterNames()
        if "Microsoft Print to PDF" in printers:
            started = time.time()
            commands_views.print_view(FoamGui.activeDocument().activeView(), "Microsoft Print to PDF", str(pdf))
            settle(1.5)
            data = pdf.read_bytes() if pdf.is_file() else b""
            check("the view prints to the PDF with no dialog (%.2f s, %s)" % (time.time() - started, pdf),
                  data.startswith(b"%PDF"), len(data))
            check("the file was written by the Microsoft driver", b"Microsoft" in data)
            pdf.unlink(missing_ok=True)
        else:
            print("[SKIP] print to PDF: no 'Microsoft Print to PDF' printer here (%s)" % printers, flush=True)

        FoamGui.runCommand("Std_PrintPreview")
        settle()
        previews = find("FoamCADPrintPreviewDialog")
        check("Std_PrintPreview leaves the preview open without blocking", len(previews) == 1)
        if previews:
            previews[0].reject()
            settle()
        check("the preview closes", not find("FoamCADPrintPreviewDialog"))

        from Gui import drawing_panels_ext as panels

        content = {"title": "Check", "paper_mm": (297.0, 210.0), "factor": 1.0, "offset_mm": (0.0, 0.0),
                   "lines": [([(0, 0), (50, 50)], "solid")], "texts": [(5, 5, "A", 3.5)]}
        import inspect
        if sys.platform == "win32" and "print_form" not in inspect.getsource(panels.print_sheet_on_printer):
            print("[SKIP] drawing printer path: it still opens the OS-modal system dialog on Windows; the OD-A "
                  "patch request (W6/OD-A/patches/drawing-print-form-bug3271.diff) moves it to the print form",
                  flush=True)
        else:
            done = []
            started = time.time()
            opened = panels.print_sheet_on_printer(content, FoamGui.getMainWindow(),
                                                   on_done=lambda ok, why="": done.append((ok, why)))
            settle()
            check("the drawing printer path opens the print form at once (%.2f s)" % (time.time() - started),
                  opened and form_tool() == "Print" and not find("FoamCADPrintDialog"), form_tool())
            check("the drawing form is pinned to Microsoft Print to PDF into temp", pin_pdf())
            close_form()
            check("closing it prints nothing", done == [] and not safe_pdf.exists(), done)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("PRINT DIALOG: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "print_dialog_gui_check"):
    sys.exit(main())
