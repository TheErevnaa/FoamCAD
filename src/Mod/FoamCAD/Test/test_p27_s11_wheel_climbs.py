# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4309 (step 12 R12-C2b): input_pointer's wheel over an options panel's radio or pick list scrolled nothing.

The Sweep panel opens scrolled to its first value field (BUG-3336), the Profiles radio 300-450 px above the top. A
real wheel over the radio, a label or a pick list climbs to the scroll area (Qt passes a spontaneous wheel the
widget ignores to its parents). input_pointer sends its wheel with sendEvent, and Qt never climbs a sent wheel, so
the replay's wheel stopped at the widget under the pointer and the radio stayed out of reach. The wheel now climbs
as Qt does for a real one; a widget that takes the wheel (a list with rows to scroll) still keeps it.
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
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class WheelClimbsTests(unittest.TestCase):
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
        self.main.resize(300, 200)
        self.scroll = QtWidgets.QScrollArea(self.main)
        self.scroll.resize(300, 200)
        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        self.radio = QtWidgets.QRadioButton("Profiles (1)", body)
        self.radio.setObjectName("S11WheelRadio")
        self.short = QtWidgets.QListWidget(body)  # one row: nothing of its own to scroll
        self.short.setObjectName("S11WheelShort")
        self.short.addItem("1  K06_sweep_prof_sk.Edge1")
        self.short.setMaximumHeight(120)
        self.long = QtWidgets.QListWidget(body)  # many rows: takes the wheel itself
        self.long.setObjectName("S11WheelLong")
        self.long.addItems(["row %d" % i for i in range(40)])
        self.long.setFixedHeight(80)
        layout.addWidget(self.radio)
        layout.addWidget(self.short)
        layout.addWidget(self.long)
        layout.addSpacing(900)
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(body)
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.main.show()
        self.app.processEvents()
        self.bar = self.scroll.verticalScrollBar()

    def tearDown(self):
        self.main.close()
        self.main.deleteLater()
        self.app.processEvents()

    def wheel_up(self, name, delta=3):
        sequence = self.tools._pointer(None, {"widget": name, "action": "scroll", "delta": delta})
        end = time.monotonic() + 6.0
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the input was not delivered")
        return sequence.report()

    def scrolled_to(self, widget):
        self.scroll.ensureWidgetVisible(widget)
        self.app.processEvents()
        return self.bar.value()

    def test_wheel_over_the_radio_scrolls_the_panel(self):
        self.bar.setValue(self.bar.maximum())
        self.app.processEvents()
        before = self.bar.value()
        self.assertGreater(before, 0)
        self.wheel_up("S11WheelRadio", delta=20)
        self.assertLess(self.bar.value(), before)

    def test_wheel_over_a_short_pick_list_scrolls_the_panel(self):
        self.bar.setValue(30)  # the list's middle stays in view
        self.app.processEvents()
        before = self.bar.value()
        self.assertGreater(before, 0)
        self.wheel_up("S11WheelShort")
        self.assertLess(self.bar.value(), before)

    def test_a_list_with_rows_to_scroll_keeps_the_wheel(self):
        before = self.scrolled_to(self.long)
        inner = self.long.verticalScrollBar()
        inner.setValue(inner.maximum())
        self.app.processEvents()
        self.wheel_up("S11WheelLong", delta=1)
        self.assertLess(inner.value(), inner.maximum())
        self.assertEqual(self.bar.value(), before)


if __name__ == "__main__":
    unittest.main()
