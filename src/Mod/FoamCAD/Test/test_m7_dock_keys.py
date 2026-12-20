# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B093-4: input_keys for a dock that holds a text field (the Python console) types into the field."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_input_tools_activation as _activation  # noqa: E402

QtCore, QtGui, QtWidgets = ((_activation.QtCore, _activation.QtGui, _activation.QtWidgets)
                            if _activation.QtWidgets else (None, None, None))


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class DockKeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _activation.ActivationTests.setUpClass.__func__(cls)

    show = _activation.ActivationTests.show
    run_sequence = _activation.ActivationTests.run_sequence

    def setUp(self):
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.app.processEvents()

    def test_keys_for_the_console_dock_reach_its_text(self):
        main = QtWidgets.QMainWindow()
        main.setCentralWidget(QtWidgets.QWidget())
        views = []
        shortcut = QtGui.QShortcut(QtGui.QKeySequence("2"), main)  # a view shortcut of the main window
        shortcut.activated.connect(lambda: views.append("top"))
        dock = QtWidgets.QDockWidget("Python console", main)
        dock.setObjectName("Python console")
        console = QtWidgets.QPlainTextEdit()
        dock.setWidget(console)
        main.addDockWidget(QtCore.Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.show(main)
        patcher = mock.patch.object(self.tools, "_window", return_value=main)
        patcher.start()
        self.addCleanup(patcher.stop)
        report = self.run_sequence(self.tools._keys(None, {"widget": "Python console", "text": "2+3"}))
        self.assertEqual(console.toPlainText(), "2+3", report)
        self.assertEqual(views, [])


if __name__ == "__main__":
    unittest.main()
