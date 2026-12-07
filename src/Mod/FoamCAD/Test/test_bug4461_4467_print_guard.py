# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4461 / BUG-4467: Std_Print on Windows (OWNER-ITEMS-20261203, ERE-3).

BUG-4461: the print dialog is the native PrintDlgEx; its modal loop runs inside the print() call
(QPrintDialog::open() -> setVisible) and still dispatches Qt events. A second Ctrl+P re-entered
View3DInventor::print, opened a nested dialog, and when the inner job ended the outer QPrintDialog::done() crashed
(0xC0000005). Std_Print, Std_PrintPreview and Std_PrintPdf now refuse, with a status message, while one of them runs.

BUG-4467: the dialog's own load (first QPrinter: driver load; PrintDlgEx) and the driver's write both run on the GUI
thread for seconds. The status line is painted at once (repaint, not only set) before each wait and says how it
ended. R29 (ERE-3) saw no "Printed to ..." and no PDF: Microsoft Print to PDF's own Save box picks a file FoamCAD
never learns. For a printer that asks for its file (port PORTPROMPT:) FoamCAD now asks for it, has the driver write
there, and says "Printed to <file>" once the file is written. Source checks here; the live proof is
Test/print_to_pdf_gui_check.py (FOAMCAD_PRINT_WITHOUT_DIALOG runs the path after the system dialog's Print).
"""
import re
import unittest
from pathlib import Path

_GUI = Path(__file__).resolve().parents[3] / "Gui"


def _source(name):
    return (_GUI / name).read_text(encoding="utf-8")


def _body(source, signature):
    at = source.index(signature)
    open_at = source.index("{", at)
    depth = 0
    for index in range(open_at, len(source)):
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        if depth == 0:
            return source[open_at:index + 1]
    raise AssertionError(f"unbalanced body after {signature!r}")


@unittest.skipUnless((_GUI / "CommandDoc.cpp").is_file(), "the Gui sources are not beside FoamCAD")
class PrintReentryTests(unittest.TestCase):
    def test_bug4461_each_print_command_refuses_while_a_print_call_runs(self):
        source = _source("CommandDoc.cpp")
        for command, call in (("StdCmdPrint", "print()"), ("StdCmdPrintPreview", "printPreview()"),
                              ("StdCmdPrintPdf", "printPdf()")):
            body = _body(source, f"void {command}::activated(int iMsg)")
            self.assertIn("!refusePrintReentry()", body, command)
            guard, invoke = body.index("PrintCall call;"), body.index(f"activeWindow()->{call}")
            self.assertLess(guard, invoke, f"{command}: the call must run inside the guard")

    def test_bug4461_the_guard_is_cleared_by_its_destructor_and_the_refusal_says_why(self):
        source = _source("CommandDoc.cpp")
        guard = _body(source, "struct PrintCall")
        self.assertRegex(guard, r"PrintCall\(\)\s*\{\s*printCallRunning = true;")
        self.assertRegex(guard, r"~PrintCall\(\)\s*\{\s*printCallRunning = false;")
        refusal = _body(source, "bool refusePrintReentry()")
        self.assertIn("A print dialog is already open; finish or cancel it first.", refusal)


@unittest.skipUnless((_GUI / "View3DInventor.cpp").is_file(), "the Gui sources are not beside FoamCAD")
class PrintProgressTests(unittest.TestCase):
    def test_bug4467_the_status_line_is_painted_before_the_dialog_loads(self):
        body = _body(_source("CommandDoc.cpp"), "void StdCmdPrint::activated(int iMsg)")
        self.assertLess(body.index("showPrintProgress("), body.index("activeWindow()->print()"))
        helper = _body(_source("CommandDoc.cpp"), "void showPrintProgress(const QString& message)")
        self.assertIn("statusBar()->repaint();", helper)

    def accepted(self):
        body = _body(_source("View3DInventor.cpp"), "void View3DInventor::print()")
        return body, body[body.index("auto accepted = [view, printer]()"):body.index("FOAMCAD_PRINT_WITHOUT_DIALOG")]

    def test_bug4467_the_status_line_is_painted_before_the_driver_writes_and_says_how_it_ended(self):
        body, accepted = self.accepted()
        write = accepted.index("printView(printer.get());")
        self.assertLess(accepted.index("statusBar()->repaint();"), write)
        self.assertLess(write, accepted.index('tr("Printed to %1")'))
        self.assertIn('tr("Printing to %1 failed")', accepted)
        self.assertIn("connect(dlg, &QDialog::accepted, dlg, accepted);", body)
        self.assertTrue(re.search(r"&QDialog::rejected.*Printing cancelled", body, re.S))

    def test_bug4467_a_printer_that_asks_for_its_file_gets_it_from_foamcad(self):
        """R29: no "Printed to ..." and no PDF. Microsoft Print to PDF's own Save box picked a file FoamCAD never
        learned; FoamCAD now asks for it and has the driver write there (on the engine, not setOutputFileName,
        which would switch a .pdf name to Qt's own writer)."""
        source = _source("View3DInventor.cpp")
        probe = _body(source, "bool printerPromptsForFile(const QString& name)")
        self.assertIn('QStringLiteral("PORTPROMPT:")', probe)
        self.assertIn("GetPrinterW(handle, 5,", probe)
        self.assertIn("ClosePrinter(handle);", probe)
        _body_, accepted = self.accepted()
        ask = accepted.index("printerPromptsForFile(printer->printerName())")
        dialog = accepted.index("FileDialog::getSaveFileName(")
        engine = accepted.index("setProperty(QPrintEngine::PPK_OutputFileName, file)")
        self.assertLess(ask, dialog)
        self.assertLess(dialog, engine)
        self.assertLess(engine, accepted.index("printView(printer.get());"))
        self.assertNotIn("setOutputFileName(", accepted)
        self.assertRegex(accepted, r"if \(file\.isEmpty\(\)\) \{\s*getMainWindow\(\)->showMessage\(tr\(\"Printing cancelled\"\)")

    def test_bug4467_printed_to_names_the_file_only_once_it_is_written(self):
        _body_, accepted = self.accepted()
        self.assertIn("reportPrintedFile(file, before);", accepted)
        self.assertLess(accepted.index("QFileInfo(file).lastModified()"), accepted.index("printView(printer.get());"))
        report = _body(_source("View3DInventor.cpp"), "void reportPrintedFile(const QString& file, const QDateTime& before)")
        self.assertIn("new QTimer(getMainWindow())", report, "polled from the event loop, never a wait on the GUI thread")
        self.assertIn("info.lastModified() != before", report, "an older file of that name is not the print")
        self.assertIn('tr("Printed to %1").arg(file)', report)
        self.assertIn('tr("Printing to %1 failed: the printer wrote no file")', report)
        self.assertNotIn("processEvents", report)
        self.assertNotIn("sleep", report.lower())

    def test_bug4467_a_check_runs_the_same_path_without_the_system_dialog(self):
        body, _accepted = self.accepted()
        hook = body[body.index("FOAMCAD_PRINT_WITHOUT_DIALOG"):body.index("new QPrintDialog")]
        self.assertIn("printer->setPrinterName(chosen);", hook)
        self.assertIn("accepted();", hook)

if __name__ == "__main__":
    unittest.main()
