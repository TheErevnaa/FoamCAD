# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4529: a view closed under its print preview, print dialog or PDF file dialog must not take what they use.

R31 (merge 28, pid 327820): Std_PrintPreview on a 3D view, the preview's Print, then the view closed while the
native print dialog was open: 0xC0000005 when the preview repainted (QGraphicsView::paintEvent -> PageItem::paint
-> QPainter::drawPicture -> QPicture::play calling through freed memory). The preview's printer was a
shared_ptr whose only owner was a lambda connected with the view as context, so closing the view freed the printer
and its preview pages while the preview (owned by the main window since BUG-4510) still showed them.
MDIView::print() and MDIView::printPreview() kept their printer the same way.

The rule for every print path: what a dialog uses is owned by the dialog (its stack frame, or a connection that
lives as long as the dialog), every dialog in the path is owned by the main window, and after each modal loop the
view is used only through a QPointer check.

Source checks; the GUI side is Test/bug4529_print_view_close_gui_check.py.
"""
import re
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3]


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


_PRINT_FILES = [
    "Gui/MDIView.cpp",
    "Gui/View3DInventor.cpp",
    "Gui/EditorView.cpp",
    "Gui/GraphvizView.cpp",
    "Mod/Spreadsheet/Gui/SpreadsheetView.cpp",
    "Mod/TechDraw/Gui/MDIViewPage.cpp",
]

# (file, class, printPdf signature)
_PDF = [
    ("Gui/MDIView.cpp", "MDIView"),
    ("Gui/View3DInventor.cpp", "View3DInventor"),
    ("Gui/EditorView.cpp", "EditorView"),
    ("Gui/GraphvizView.cpp", "GraphvizView"),
    ("Mod/Spreadsheet/Gui/SpreadsheetView.cpp", "SheetView"),
    ("Mod/TechDraw/Gui/MDIViewPage.cpp", "MDIViewPage"),
]


@unittest.skipUnless((_SRC / "Gui" / "View3DInventor.cpp").is_file(), "the Gui sources are not beside FoamCAD")
class PrintLifetimeTests(unittest.TestCase):
    def test_heap_dialogs_own_their_printer(self):
        for rel, signature in (("Gui/MDIView.cpp", "void MDIView::print()"),
                               ("Gui/MDIView.cpp", "void MDIView::printPreview()"),
                               ("Gui/View3DInventor.cpp", "void View3DInventor::printPreview()")):
            with self.subTest(path=signature):
                body = _body(_source(rel), signature)
                self.assertIn("connect(dlg, &QObject::destroyed, [printer]() {});", body)

    def test_no_printer_owner_ends_with_the_view(self):
        # a lambda that holds the printer must not be the only owner while it lives with the view (context this)
        pattern = re.compile(r"connect\(dlg, &QObject::destroyed, this,")
        for rel in ("Gui/MDIView.cpp", "Gui/View3DInventor.cpp"):
            with self.subTest(file=rel):
                self.assertIsNone(pattern.search(_source(rel)))

    def test_3d_print_answer_lives_with_the_dialog(self):
        body = _body(_source("Gui/View3DInventor.cpp"), "void View3DInventor::print()")
        self.assertIn("connect(dlg, &QDialog::accepted, dlg, accepted);", body)
        self.assertIn('FileDialog::getSaveFileName(getMainWindow(), tr("Print to file")', body)

    def test_pdf_file_dialogs_are_not_view_children_and_the_view_is_checked(self):
        for rel, cls in _PDF:
            with self.subTest(view=cls):
                body = _body(_source(rel), f"void {cls}::printPdf()")
                call = body[body.index("getSaveFileName("):]
                first = call[len("getSaveFileName("):].lstrip().split(",", 1)[0].strip()
                self.assertIn(first, ("getMainWindow()", "Gui::getMainWindow()"))
                self.assertIn(f"QPointer<{cls}> self(this);", body)
                self.assertRegex(body, r"if \(!self\) \{[^}]*return;")

    def test_print_message_boxes_are_not_view_children(self):
        for rel in _PRINT_FILES:
            with self.subTest(file=rel):
                text = _source(rel)
                for signature in re.findall(r"\n(?:void|QString) \w+::print\w*\([^)]*\)", text):
                    body = _body(text, signature.strip())
                    self.assertIsNone(re.search(r"QMessageBox::\w+\(\s*this\s*,", body), signature)

    def test_techdraw_prints_only_if_the_view_survived_its_questions(self):
        body = _body(_source("Mod/TechDraw/Gui/MDIViewPage.cpp"), "void MDIViewPage::print(QPrinter* printer)")
        self.assertIn("QPointer<MDIViewPage> self(this);", body)
        self.assertEqual(body.count("if (ret != QMessageBox::Yes || !self) {"), 2)


if __name__ == "__main__":
    unittest.main()
