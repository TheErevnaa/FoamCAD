# SPDX-License-Identifier: LGPL-2.1-or-later
"""Which 3D views a picture of the window draws anew (offscreen Qt, plain widgets in place of the 3D views).

BUG-3553: with FoamCAD not the active application ``QMdiArea.activeSubWindow()`` is None, and the view kept the
garbage ``QWidget.grab()`` reads back from a QOpenGLWidget. BUG-5073: only the view in front was drawn anew, the other
tiled ones kept the garbage. Every view that is seen counts now, active or not, each with the part of it that is seen.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules

try:
    import PySide6
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None

from Gui import agent_session  # noqa: E402


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ShownViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])

    def setUp(self):
        self.main = QtWidgets.QMainWindow()
        self.addCleanup(self.main.deleteLater)
        self.area = QtWidgets.QMdiArea()
        self.main.setCentralWidget(self.area)
        self.main.resize(600, 400)
        self.views = {"One": [], "Two": []}
        self.gls = {}
        for document, tag in (("One", "a"), ("One", "b"), ("Two", "c")):
            graphics = QtWidgets.QGraphicsView()
            self.area.addSubWindow(graphics)
            self.gls[tag] = graphics.viewport()
            self.views[document].append(SimpleNamespace(tag=tag, graphicsView=lambda g=graphics: g))
        self.main.show()
        gui = SimpleNamespace(getMainWindow=lambda: self.main, getDocument=lambda name: SimpleNamespace(
            mdiViewsOfType=lambda _type: self.views[name]))
        stubs = patch_modules({"FoamApp": SimpleNamespace(listDocuments=lambda: dict(self.views)), "FoamGui": gui,
                               "PySide": PySide6, "PySide.QtCore": QtCore, "PySide.QtGui": QtGui,
                               "PySide.QtWidgets": QtWidgets})
        stubs.start()
        self.addCleanup(stubs.stop)

    def shown(self, root=None):
        self.app.processEvents()
        root = root or self.main
        found = {}
        for view, gl, seen in agent_session._shown_views(root):
            self.assertIs(gl, self.gls[view.tag])
            pixels = sum(r.width() * r.height() for r in seen)
            found[view.tag] = pixels / (gl.width() * gl.height())
        return found

    def test_every_tiled_view_whole_also_with_none_active(self):
        self.area.tileSubWindows()
        self.area.setActiveSubWindow(None)
        self.assertEqual(self.shown(), {"a": 1, "b": 1, "c": 1})

    def test_one_view_in_front_of_the_others(self):
        self.area.subWindowList()[1].showMaximized()
        self.assertEqual(self.shown(), {"b": 1})

    def test_a_partly_covered_view_counts_with_the_rest_of_it(self):
        subs = self.area.subWindowList()
        for number, sub in enumerate(subs):
            sub.showNormal()
            sub.setGeometry(100 * number, 0, 200, 200)
        self.area.setActiveSubWindow(subs[1])
        found = self.shown()
        self.assertEqual(found["b"], 1)
        self.assertTrue(0.2 < found["a"] < 0.8 and 0.2 < found["c"] < 0.8, found)

    def test_a_hidden_window_and_another_widget_have_none(self):
        self.area.tileSubWindows()
        self.area.subWindowList()[0].hide()
        self.assertEqual(self.shown(), {"b": 1, "c": 1})
        other = QtWidgets.QWidget()
        self.addCleanup(other.deleteLater)
        self.assertEqual(self.shown(other), {})
        self.assertEqual(self.shown(self.gls["c"]), {"c": 1})

    def test_no_picture_of_a_minimised_window(self):
        self.main.showMinimized()
        with self.assertRaises(Exception) as caught:
            agent_session.grab_widget(self.main)
        self.assertIn("minimised", str(caught.exception))

    def test_no_picture_of_a_window_that_is_not_shown(self):  # H118: its 3D view came out blank
        self.main.hide()
        with self.assertRaises(Exception) as caught:
            agent_session.grab_widget(self.main)
        self.assertIn("not shown", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
