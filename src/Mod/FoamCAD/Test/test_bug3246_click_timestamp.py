# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3246 (lane E2): simulated clicks carry the time they were made.

input_pointer built its mouse events without a time stamp (0). FoamCAD's multi-click gestures count presses that
come within the double-click interval of the one before (gestures.advance_click), so two clicks at one point
seconds apart counted as a double click: the second press and its release were swallowed and the selection was
grown. Live (W6/E2/live/solo, pair): the empty-canvas click on Fill Round came right after the one on Fill Holes
at the same point, never reached the tool, and the tool did not commit.
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ClickTimestampTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False)
        self.main = QtWidgets.QWidget()
        self.main.setObjectName("P24Main")
        self.target = QtWidgets.QPushButton("Target", self.main)
        self.target.setObjectName("P24Target")
        self.presses = []
        test = self

        class Spy(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                if event.type() == QtCore.QEvent.Type.MouseButtonPress:
                    test.presses.append(event.timestamp())
                return False
        self.spy = Spy()
        self.target.installEventFilter(self.spy)
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.main.show()
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.app.processEvents()

    def tearDown(self):
        self.main.close()
        self.main.deleteLater()
        self.app.processEvents()

    def click(self):
        sequence = self.tools._pointer(None, {"widget": "P24Target", "action": "click"})
        end = time.monotonic() + 6.0
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the click was not delivered")
        return sequence.report()

    def test_a_click_carries_the_time_it_was_made(self):
        before = int(time.monotonic() * 1000)
        self.click()
        after = int(time.monotonic() * 1000)
        self.assertEqual(len(self.presses), 1)
        self.assertTrue(before <= self.presses[0] <= after, (before, self.presses, after))

    def test_two_clicks_at_one_point_apart_in_time_are_not_a_double_click(self):
        from gestures import advance_click
        self.click()
        time.sleep((QtWidgets.QApplication.doubleClickInterval() or 500) / 1000.0 + 0.2)
        self.click()
        self.assertEqual(len(self.presses), 2)
        state = advance_click(None, 20, 20, self.presses[0])
        state = advance_click(state, 20, 20, self.presses[1])
        self.assertEqual(state[0], 1, "the second click counted as a double click (time stamps %s)" % self.presses)


if __name__ == "__main__":
    unittest.main()
