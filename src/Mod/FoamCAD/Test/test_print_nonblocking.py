# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1075 / BUG-3271 (BUG-3158): printing a sheet must not block the GUI thread.

`print_sheet_on_printer` once called `QPrintDialog.exec()`, then `open()` (BUG-1075). On Windows QPrintDialog is
the native PrintDlgEx, OS-modal even through `open()`: it blocked the GUI thread and an agent could not answer it.
It now opens FoamCAD's print form (`commands_views.print_form`, a stock printer combo and a file field) and prints
when the form's Done calls its job. These tests run it against a stand-in Qt (no QPrintDialog may be made) and a
stand-in print form, so they need neither PySide6 nor a printer. `bug3212_print_form_p24_gui_check.py` runs the
form live with Microsoft Print to PDF.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CONTENT = {"title": "Sheet", "paper_mm": (297.0, 210.0), "factor": 1.0, "offset_mm": (0.0, 0.0),
           "lines": [([(0, 0), (10, 10)], "solid")], "texts": [(1, 1, "A", 3.5)]}


class FakePainter:
    begun = 0
    ok = True

    def begin(self, printer):
        FakePainter.begun += 1
        return FakePainter.ok

    def __getattr__(self, name):
        return lambda *a, **k: None


def fake_qt():
    qt = mock.MagicMock()
    qt.QtPrintSupport.QPrintDialog = mock.Mock(side_effect=AssertionError("the system print dialog blocks on Windows"))
    qt.QtPrintSupport.QPrinter.return_value.resolution.return_value = 600
    qt.QtGui.QPainter = FakePainter
    pkg = types.ModuleType("PySide6")
    pkg.QtCore, pkg.QtGui, pkg.QtPrintSupport = qt.QtCore, qt.QtGui, qt.QtPrintSupport
    return pkg, qt


class FakeForms:
    """Stands in for commands_views.print_form / print_on: records the form and runs a Done on request."""

    def __init__(self, printers=("Microsoft Print to PDF",)):
        self.forms, self.printed, self.printers = [], [], printers
        self.module = types.ModuleType("commands_views")
        self.module.print_form = self.print_form
        self.module.print_on = self.print_on

    def print_form(self, job, what, on_done=None):
        if not self.printers:
            return None
        self.forms.append({"job": job, "what": what, "on_done": on_done})
        return object()

    def print_on(self, name, output, paint, prepare=None):
        printer = mock.MagicMock()
        printer.resolution.return_value = 600
        if prepare is not None:
            prepare(printer)
        if paint(printer) is False:
            raise ValueError("The printer %s could not start." % name)
        self.printed.append((name, output, printer))

    def done(self, name="Microsoft Print to PDF", output=""):
        """The form's Done: the job runs; the on_done report is what print_form would send."""
        form = self.forms[-1]
        try:
            form["job"](name, output)
        except ValueError as exc:
            form["on_done"](False, str(exc))
            return False
        form["on_done"](True, "")
        return True


class NonBlockingPrint(unittest.TestCase):
    def setUp(self):
        FakePainter.begun = 0
        FakePainter.ok = True
        pkg, self.qt = fake_qt()
        self.forms = FakeForms()
        patch = patch_modules({"PySide6": pkg, "PySide6.QtCore": pkg.QtCore, "PySide6.QtGui": pkg.QtGui,
                               "PySide6.QtPrintSupport": pkg.QtPrintSupport,
                               "Gui.commands_views": self.forms.module, "commands_views": self.forms.module})
        patch.start()
        self.addCleanup(patch.stop)
        from Gui import drawing_panels_ext as panels  # noqa: PLC0415

        self.panels = panels
        self.done = []

    def request(self):
        return self.panels.print_sheet_on_printer(CONTENT, None, on_done=lambda ok, why="": self.done.append((ok, why)))

    def test_opens_the_print_form_at_once_and_paints_nothing_yet(self):
        self.assertTrue(self.request())
        self.assertEqual(len(self.forms.forms), 1)
        self.assertEqual(self.forms.forms[0]["what"], "the sheet")
        self.assertEqual(FakePainter.begun, 0)
        self.assertEqual(self.done, [])
        self.qt.QtPrintSupport.QPrintDialog.assert_not_called()

    def test_done_prints_the_sheet_on_its_paper_and_reports(self):
        self.request()
        self.assertTrue(self.forms.done(output="C:/tmp/sheet.pdf"))
        self.assertEqual(FakePainter.begun, 1)
        name, output, printer = self.forms.printed[0]
        self.assertEqual((name, output), ("Microsoft Print to PDF", "C:/tmp/sheet.pdf"))
        printer.setPageSize.assert_called_once()
        printer.setDocName.assert_called_once_with("Sheet")
        self.assertEqual(self.done, [(True, "")])

    def test_no_printer_installed_opens_nothing(self):
        self.forms.printers = ()
        self.assertFalse(self.request())

    def test_a_printer_that_cannot_start_is_reported_not_raised(self):
        FakePainter.ok = False
        self.request()
        self.assertFalse(self.forms.done())
        self.assertEqual(self.done[-1][0], False)
        self.assertIn("could not start", self.done[-1][1])


if __name__ == "__main__":
    unittest.main()
