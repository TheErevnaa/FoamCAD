# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3642: a ui_state screenshot taken while a drawing page (any non-3D tab) is in front grabs the window as it
is; it brought the 3D view to the front first, so no capture ever showed the page (offscreen Qt)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class PageScreenshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.main = QtWidgets.QMainWindow()
        self.addCleanup(self.main.deleteLater)
        self.area = QtWidgets.QMdiArea()
        self.main.setCentralWidget(self.area)
        self.main.resize(200, 150)

    def test_no_tab_counts_as_3d(self):
        self.assertTrue(self.tools._front_is_3d(self.main))

    def test_page_in_front_is_grabbed_as_it_is(self):
        page = self.area.addSubWindow(QtWidgets.QGraphicsView())
        self.area.setActiveSubWindow(page)
        self.main.show()
        self.assertFalse(self.tools._front_is_3d(self.main))
        path = os.path.join(tempfile.mkdtemp(), "shot.png")
        with mock.patch.object(self.tools, "_window", return_value=self.main), \
                mock.patch.object(self.tools, "_view_widgets") as swap:
            result = self.tools._screenshot(object(), path, None)
        swap.assert_not_called()   # the 3D view was not brought to the front
        self.assertTrue(os.path.isfile(path))
        self.assertEqual((result["width"], result["height"]), (200, 150))


if __name__ == "__main__":
    unittest.main()
