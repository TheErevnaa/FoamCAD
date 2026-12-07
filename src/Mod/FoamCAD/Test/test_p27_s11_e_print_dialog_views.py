# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4510: BUG-4484 step 3's crash class in every other view's print and print preview.

On Windows QPrintDialog::exec() and setVisible() run the native PrintDlgEx loop, and that loop still delivers
deferred deletes, so a view closed in it is deleted there (MDIView::deleteSelf -> close -> deleteLater). A print
dialog parented to the view went with it: a heap dialog then had done() called on freed memory (R30 minidumps
crash-22424 / crash-25356, BUG-4484), and a stack dialog (`QPrintDialog dlg(&printer, this)`) was deleted through
its parent and then used again. A print preview's own Print button opens the native dialog as the preview's
child, so a preview parented to the view had the same fault.

Every print dialog and print preview of a closable view is now owned by the main window. After exec() the answer
is dropped when the view is gone (a QPointer), and the preview's page request is connected with the view as
context, so it ends with the view.

Source checks: the C++ is built and replayed by the lead.
"""
import re
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3]

# dialogs owned by something other than a closable view: the Customize dialog's Spaceball page prints its own table
_NOT_A_VIEW = {"Gui/Dialogs/DlgCustomizeSpaceball.cpp"}


def _source(rel):
    return (_SRC / rel).read_text(encoding="utf-8")


def _body(source, signature):
    at = source.index(signature)
    open_at = source.index("{", at)
    depth = 0
    for index in range(open_at, len(source)):
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        if depth == 0:
            return source[open_at:index + 1]
    raise AssertionError(f"unbalanced body after {signature!r}")


# (file, class, main window spelling)
_STACK_VIEWS = [
    ("Gui/EditorView.cpp", "EditorView", "getMainWindow()"),
    ("Gui/GraphvizView.cpp", "GraphvizView", "getMainWindow()"),
    ("Mod/Spreadsheet/Gui/SpreadsheetView.cpp", "SheetView", "Gui::getMainWindow()"),
    ("Mod/TechDraw/Gui/MDIViewPage.cpp", "MDIViewPage", "Gui::getMainWindow()"),
]


@unittest.skipUnless((_SRC / "Gui" / "EditorView.cpp").is_file(), "the Gui sources are not beside FoamCAD")
class PrintDialogViewsTests(unittest.TestCase):
    def test_print_dialogs_are_owned_by_the_main_window_and_drop_the_answer(self):
        for rel, cls, main in _STACK_VIEWS:
            with self.subTest(view=cls):
                body = _body(_source(rel), f"void {cls}::print()")
                self.assertIn(f"QPointer<{cls}> self(this);", body)
                self.assertIn(f"QPrintDialog dlg(&printer, {main});", body)
                self.assertIn("if (dlg.exec() == QDialog::Accepted && self) {", body)
                self.assertNotIn("QPrintDialog dlg(&printer, this);", body)

    def test_print_previews_are_owned_by_the_main_window(self):
        for rel, cls, main in _STACK_VIEWS:
            with self.subTest(view=cls):
                body = _body(_source(rel), f"void {cls}::printPreview()")
                self.assertIn(f"QPrintPreviewDialog dlg(&printer, {main});", body)
                self.assertIn(f"&QPrintPreviewDialog::paintRequested, this, qOverload<QPrinter*>(&{cls}::print)", body)
                self.assertNotIn("QPrintPreviewDialog dlg(&printer, this);", body)

    def test_techdraw_preview_touches_the_view_only_if_it_is_still_there(self):
        body = _body(_source("Mod/TechDraw/Gui/MDIViewPage.cpp"), "void MDIViewPage::printPreview()")
        after = body[body.index("dlg.exec();"):]
        self.assertRegex(after, r"if \(self\) \{\s*m_previewState = false;\s*\}")

    def test_heap_previews_are_owned_by_the_main_window(self):
        for rel, signature in (("Gui/MDIView.cpp", "void MDIView::printPreview()"),
                               ("Gui/View3DInventor.cpp", "void View3DInventor::printPreview()")):
            with self.subTest(view=signature):
                body = _body(_source(rel), signature)
                self.assertIn("new QPrintPreviewDialog(printer.get(), getMainWindow());", body)
                self.assertNotIn("new QPrintPreviewDialog(printer.get(), this);", body)

    def test_no_view_parents_a_print_dialog_to_itself(self):
        pattern = re.compile(r"QPrint(?:Preview)?Dialog(?:\s+\w+\s*\(|\s*\()\s*[&\w.>()-]*printer[\w.()]*\s*,\s*this\s*\)")
        found = []
        for path in list((_SRC / "Gui").rglob("*.cpp")) + list((_SRC / "Mod").glob("*/Gui/**/*.cpp")):
            rel = path.relative_to(_SRC).as_posix()
            if rel in _NOT_A_VIEW:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            found += [f"{rel}: {m.group(0)}" for m in pattern.finditer(text)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
