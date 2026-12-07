# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4484 (R29, ERE-3 pid 10248): Std_Print faulted in View3DInventorViewer::imageFromFramebuffer.

Stack: QAbstractScrollArea::viewport <- imageFromFramebuffer <- View3DInventor::print(QPrinter*) <- the accepted
lambda <- QDialog::done <- QPrintDialog::setVisible <- View3DInventor::print(). It followed
"QWin32PrintEngine::begin: StartDoc failed" and "QPainter::begin(): Returned false".

(a) The native dialog runs its own modal loop inside open(), so the view can be closed and deleted before the
    answer: the answer holds a QPointer to the view, the destructor clears _viewer, and printView draws nothing
    without a viewer and a valid GL context.
(b) A StartDoc failure leaves the painter inactive with no output file: printView returns a reason before any
    framebuffer read, and the status line reports it.

Source checks: the C++ is built and replayed by the lead.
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
class PrintGuardTests(unittest.TestCase):
    def setUp(self):
        self.source = _source("View3DInventor.cpp")
        self.render = _body(self.source, "QString View3DInventor::printView(QPrinter* printer)")

    def test_a_the_destructor_clears_the_viewer(self):
        body = _body(self.source, "View3DInventor::~View3DInventor()")
        self.assertLess(body.index("delete _viewer;"), body.index("_viewer = nullptr;"))

    def test_a_the_dialog_answer_checks_the_view_still_exists(self):
        body = _body(self.source, "void View3DInventor::print()")
        self.assertIn("QPointer<View3DInventor> view(this);", body)
        accepted = body[body.index("auto accepted = [view, printer]()"):]
        self.assertIn("[view, printer]", accepted)
        self.assertNotIn("[this, printer]", accepted)
        self.assertLess(accepted.index("if (!view) {"), accepted.index("view->printView(printer.get());"))

    def test_a_nothing_is_read_without_a_viewer_and_a_valid_gl_context(self):
        guard = self.render.index("if (!gl || !gl->isValid()) {")
        self.assertIn("_viewer ? qobject_cast<QOpenGLWidget*>(_viewer->viewport()) : nullptr", self.render)
        self.assertLess(guard, self.render.index("imageFromFramebuffer("))
        self.assertIn('tr("the 3D view is closed")', self.render)

    def test_a_the_view_is_checked_again_after_the_job_starts(self):
        start = self.render.index("QPainter p(printer);")
        self.assertLess(self.render.index("QPointer<View3DInventor> self(this);"), start)
        recheck = self.render.index("if (!self || !_viewer || !gl->isValid()) {", start)
        self.assertLess(recheck, self.render.index("if (!p.isActive()) {"))
        self.assertLess(recheck, self.render.index("imageFromFramebuffer("))
        self.assertIn('tr("the 3D view was closed while printing")', self.render)

    def test_b_an_inactive_painter_returns_before_the_framebuffer_read(self):
        inactive = self.render.index("if (!p.isActive()) {")
        block = _body(self.render[inactive:], "if (!p.isActive())")
        self.assertIn('return tr("the printer did not start the job");', block)
        self.assertLess(inactive, self.render.index("imageFromFramebuffer("))
        self.assertLess(inactive, self.render.index("p.drawImage("))

    def test_b_the_status_line_reports_the_reason(self):
        body = _body(self.source, "void View3DInventor::print()")
        self.assertIn('tr("Printing to %1 failed: %2").arg(printer->printerName(), why)', body)
        slot = _body(self.source, "void View3DInventor::print(QPrinter* printer)")
        self.assertIn("printView(printer)", slot)
        self.assertIn('tr("Printing failed: %1").arg(why)', slot)

    def test_the_helper_is_declared(self):
        self.assertIn("QString printView(QPrinter* printer);", _source("View3DInventor.h"))
        for include in ("#include <QOpenGLWidget>", "#include <QPointer>"):
            self.assertIn(include, self.source)


if __name__ == "__main__":
    unittest.main()
