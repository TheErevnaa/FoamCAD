# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3137: the core MDIView must not take the keyboard from a panel field when the main window is re-activated.

``MDIView::changeEvent`` makes the view the active view on ``ActivationChange``; ``MainWindow::setActiveWindow``
then gives it the focus. Both activation paths (``MainWindow::changeEvent``, BUG-2937, and ``MDIView::changeEvent``,
BUG-3137) skip that while the window's focus widget is outside the views and the MDI area. The live side is
``Test/bug3137_mdiview_activation_p24_gui_check.py``; this reads the source, so it runs without a build.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
MDIVIEW = SRC / "Gui" / "MDIView.cpp"


def _body(text, signature):
    start = text.index(signature)
    open_at = text.index("{", start)
    depth = 0
    for i in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[open_at:i + 1]
    raise AssertionError("unbalanced body of %s" % signature)


@unittest.skipUnless(MDIVIEW.is_file(), "the core sources are not beside this tree (build copy)")
class MdiViewActivation(unittest.TestCase):
    def setUp(self):
        self.text = MDIVIEW.read_text(encoding="utf-8")

    def test_activation_change_is_guarded_by_the_focus_widget(self):
        body = _body(self.text, "void MDIView::changeEvent(QEvent* e)")
        case = body[body.index("case QEvent::ActivationChange"):body.index("break;")]
        self.assertIn("setActiveWindow(this)", case)
        self.assertRegex(case, r"if \(isActiveWindow\(\) && !focusOutsideViews\(window\(\)->focusWidget\(\)\)\)")

    def test_focus_outside_views_walks_up_to_a_view_or_the_mdi_area(self):
        body = _body(self.text, "bool focusOutsideViews(const QWidget* focus)")
        self.assertRegex(body, r"if \(!focus\) \{\s*return false;")  # no focus: the view may take it
        self.assertIn("parentWidget()", body)
        self.assertIn("qobject_cast<const MDIView*>(w)", body)
        self.assertIn("qobject_cast<const QMdiArea*>(w)", body)
        self.assertTrue(re.search(r"return true;\s*\}\s*$", body))


if __name__ == "__main__":
    unittest.main()
