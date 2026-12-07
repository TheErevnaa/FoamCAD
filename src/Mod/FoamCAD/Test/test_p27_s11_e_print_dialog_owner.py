# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4484 step 3 (R30, ERE-3, merge 22): closing the 3D view while the native print dialog is open crashed
FoamCAD when the dialog returned, 3 of 3 times.

Minidumps crash-22424-20261204T040250-264 (answered Print: 0xC0000005 at Qt6Widgets+0x6d5ea, QWidget::setVisible
+0x2aa) and crash-25356-20261204T040833-259 (answered Cancel: a call through 0x6C6F72746E, the bytes "ntrol",
returning to QWidget::setVisible+0x304). Both stacks run up through QPrintDialog::setVisible+0x56 to
FoamCADGui's print() call. On Windows QPrintDialog::setVisible runs PrintDlgEx's modal loop and, when it
returns, calls done() on the dialog. The loop still delivers deferred deletes, so the view closed in it
(MDIView::deleteSelf -> close -> deleteLater) was deleted there, and the dialog, its child, with it: done()
then ran on freed memory.

The fix parents the dialog to the main window, which outlives any view, in View3DInventor::print() and
MDIView::print(). The 3D view's answers are connected with the dialog as context, so a closed view is reported
("Printing cancelled: the 3D view was closed") by the QPointer check from run 2.

Source checks: the C++ is built and replayed by the lead (r30_print_native.py case 4).
"""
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


@unittest.skipUnless((_GUI / "View3DInventor.cpp").is_file(), "the Gui sources are not beside FoamCAD")
class PrintDialogOwnerTests(unittest.TestCase):
    def test_the_3d_view_dialog_is_owned_by_the_main_window(self):
        body = _body(_source("View3DInventor.cpp"), "void View3DInventor::print()")
        self.assertIn("new QPrintDialog(printer.get(), getMainWindow());", body)
        self.assertNotIn("new QPrintDialog(printer.get(), this);", body)

    def test_the_3d_view_answers_live_with_the_dialog(self):
        body = _body(_source("View3DInventor.cpp"), "void View3DInventor::print()")
        self.assertIn("connect(dlg, &QDialog::accepted, dlg, accepted);", body)
        self.assertIn("connect(dlg, &QDialog::rejected, dlg, []() {", body)
        self.assertNotIn("connect(dlg, &QDialog::accepted, this,", body)
        self.assertNotIn("connect(dlg, &QDialog::rejected, this,", body)
        # the answer still checks the view (run 2) before it touches it
        accepted = body[body.index("auto accepted = [view, printer]()"):]
        self.assertLess(accepted.index("if (!view) {"), accepted.index("view->printView(printer.get());"))

    def test_the_mdi_view_dialog_is_owned_by_the_main_window(self):
        body = _body(_source("MDIView.cpp"), "void MDIView::print()")
        self.assertIn("new QPrintDialog(printer.get(), getMainWindow());", body)
        self.assertNotIn("new QPrintDialog(printer.get(), this);", body)
        # the answer calls a member, so it must still end with the view
        self.assertIn("connect(dlg, &QDialog::accepted, this, [this, printer]()", body)


if __name__ == "__main__":
    unittest.main()
