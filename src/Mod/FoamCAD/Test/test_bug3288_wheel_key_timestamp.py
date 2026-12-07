# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3288 (lane E3): simulated wheel notches and key strokes carry the time they were made.

BUG-3246 gave input_pointer's mouse events the system tick count; its wheel events and input_keys' key events
(built by QTest) still carried 0, so anything that times wheel notches or key repeats, as gestures.advance_click
times clicks, would read every one as coming at once.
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
class WheelKeyTimestampTests(unittest.TestCase):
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
        self.edit = QtWidgets.QLineEdit(self.main)
        self.edit.setObjectName("P24Edit")
        self.edit.move(0, 40)
        self.seen = []
        test = self
        E = QtCore.QEvent.Type
        watched = {E.Wheel: "wheel", E.KeyPress: "press", E.KeyRelease: "release", E.ShortcutOverride: "override"}

        class Spy(QtCore.QObject):
            def eventFilter(self, obj, event):  # noqa: N802 - Qt API
                if event.type() in watched:
                    test.seen.append((watched[event.type()], event.timestamp()))
                return False
        self.spy = Spy()
        self.target.installEventFilter(self.spy)
        self.edit.installEventFilter(self.spy)
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.main.show()
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.edit.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.main.close()
        self.main.deleteLater()
        self.app.processEvents()

    def run_sequence(self, sequence):
        end = time.monotonic() + 6.0
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the input was not delivered")
        return sequence.report()

    def assert_stamped(self, kinds, before, after):
        got = {k for k, _t in self.seen}
        self.assertTrue(kinds <= got, (kinds, self.seen))
        late = [(k, t) for k, t in self.seen if not before <= t <= after]
        self.assertEqual(late, [], "events without the time they were made (%d..%d)" % (before, after))

    def test_wheel_notches_carry_the_time_they_were_made(self):
        before = int(time.monotonic() * 1000)
        self.run_sequence(self.tools._pointer(None, {"widget": "P24Target", "action": "scroll", "delta": 3}))
        after = int(time.monotonic() * 1000)
        self.assertEqual([k for k, _t in self.seen], ["wheel"] * 3)
        self.assert_stamped({"wheel"}, before, after)
        stamps = [t for _k, t in self.seen]
        self.assertEqual(stamps, sorted(stamps), "notches in the order they were sent")

    def test_typed_text_and_keys_carry_the_time_they_were_made(self):
        before = int(time.monotonic() * 1000)
        self.run_sequence(self.tools._keys(None, {"widget": "P24Edit", "text": "ab", "keys": ["Return", "Ctrl+A"]}))
        after = int(time.monotonic() * 1000)
        self.assertEqual(self.edit.text(), "ab")
        # a, b, Return, then Ctrl+A as QTest sends it: Control, then A
        self.assertEqual(sum(1 for k, _t in self.seen if k == "press"), 5, self.seen)
        self.assert_stamped({"press", "release", "override"}, before, after)

    def test_a_character_outside_ascii_carries_the_time_it_was_made(self):
        before = int(time.monotonic() * 1000)
        self.run_sequence(self.tools._keys(None, {"widget": "P24Edit", "text": "é"}))
        after = int(time.monotonic() * 1000)
        self.assertEqual(self.edit.text(), "é")
        self.assert_stamped({"press", "release"}, before, after)


if __name__ == "__main__":
    unittest.main()
