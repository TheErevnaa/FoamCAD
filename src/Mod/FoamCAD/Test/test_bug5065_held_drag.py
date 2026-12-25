# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5065: the desktop's own pointer moves while the input tools hold a button. Its move without a button stays away
from the widget that holds it; the hold ends with the release, a stop half-way, the session, the widget or the person.
"""
import os
import time
import unittest
from unittest import mock

try:
    import PySide6  # noqa: F401
    from PySide6 import QtCore, QtTest, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class HeldDragTests(unittest.TestCase):
    at = 10

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False, at=0.0, taken=False)
        seen = self.seen = []

        class Pad(QtWidgets.QWidget):
            def note(self, event):
                seen.append((event.type(), bool(event.buttons()), event.spontaneous()))
            mousePressEvent = mouseReleaseEvent = mouseMoveEvent = note

        self.main = QtWidgets.QWidget()
        self.main.resize(400, 300)
        self.pad = Pad(self.main)
        self.pad.setObjectName("B5065Pad")
        self.pad.setMouseTracking(True)
        self.pad.setGeometry(0, 0, 400, 300)
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.main.show()
        self.addCleanup(self.main.close)
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.app.processEvents()

    def tearDown(self):
        self.tools._HELD.update(receiver=None, button=None, down=False, at=0.0, taken=False)
        if self.tools._GUARD:
            self.tools._GUARD[0].release()

    def tool(self, action, *point):
        sequence = self.tools._pointer(None, {"widget": "B5065Pad", "action": action, "point": list(point)})
        end = time.monotonic() + 6.0
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.002)
        return sequence

    def real_move(self):
        """A move from the platform, without a button; returns how many of them the pad was given."""
        before = len([s for s in self.seen if s[2] and not s[1]])
        type(self).at += 7  # Qt drops a move to the place the pointer already has, also from the test before
        QtTest.QTest.mouseMove(self.main.windowHandle(), QtCore.QPoint(self.at, 200))
        self.app.processEvents()
        return len([s for s in self.seen if s[2] and not s[1]]) - before

    def test_a_real_move_reaches_the_widget_when_nothing_is_held(self):
        self.assertEqual(self.real_move(), 1)
        self.tool("click", 50, 50)
        self.assertEqual(self.real_move(), 1, "after a click of the tools")
        self.assertFalse(self.tools._GUARD[0].installed)

    def test_a_real_move_stays_away_from_the_widget_that_holds_the_button(self):
        self.tool("press", 50, 50)
        self.assertEqual(self.real_move(), 0)
        self.tool("move", 80, 50)
        self.assertIn((QtCore.QEvent.Type.MouseMove, True, False), self.seen, "the tools' own move did not arrive")
        self.assertEqual(self.real_move(), 0)
        self.tool("release", 80, 50)
        self.assertEqual(self.real_move(), 1, "the hold outlived the release")
        self.assertFalse(self.tools._GUARD[0].installed)

    def test_the_end_of_the_session_ends_the_hold(self):
        from Gui.agent_session import LiveAgentSession
        self.tool("press", 50, 50)
        session = mock.Mock(started=True)
        LiveAgentSession.stop(session)
        self.assertFalse(session.started)
        self.assertEqual(self.real_move(), 1)

    def test_events_that_stop_half_way_end_the_hold(self):
        for how in ("cancelled", "error", "failure"):
            with self.subTest(how):
                self.tool("press", 50, 50)
                self.assertEqual(self.real_move(), 0)
                sequence = self.tools.Sequence([], {}, lambda: None)
                setattr(sequence, how, True)
                sequence._finish()
                self.assertEqual(self.real_move(), 1)
                self.tool("release", 50, 50)

    def test_a_press_nobody_releases_is_let_go_after_a_while(self):
        self.tool("press", 50, 50)
        self.tools._HELD["at"] -= self.tools.HOLD_S
        self.assertEqual(self.real_move(), 1)
        self.assertFalse(self.tools._GUARD[0].installed)

    def test_a_widget_that_is_gone_holds_nothing(self):
        import shiboken6
        self.tool("press", 50, 50)
        shiboken6.delete(self.pad)
        self.assertFalse(self.tools._holding())
        self.real_move()
        self.assertFalse(self.tools._GUARD[0].installed)

    def test_the_person_takes_over_with_a_click(self):
        self.tool("press", 50, 50)
        QtTest.QTest.mouseClick(self.main.windowHandle(), QtCore.Qt.MouseButton.LeftButton,
                                QtCore.Qt.KeyboardModifier.NoModifier, QtCore.QPoint(300, 200))
        self.app.processEvents()
        self.assertIn((QtCore.QEvent.Type.MouseButtonPress, True, True), self.seen, "the real press was kept out")
        self.assertEqual(self.real_move(), 1)
        sent = len(self.seen)
        sequence = self.tool("release", 50, 50)
        with self.assertRaises(Exception) as caught:
            sequence.report()
        self.assertEqual(caught.exception.details["reason"], "pointer_taken")
        self.assertEqual(len(self.seen), sent, "the tools' release arrived as a click where the pointer was")
        self.assertTrue(self.tool("click", 50, 50).report()["completed"], "the next click works again")

    def test_after_a_real_esc_the_release_still_ends_the_gesture(self):
        self.tool("press", 50, 50)
        QtTest.QTest.keyClick(self.main.windowHandle(), QtCore.Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertTrue(self.tool("release", 50, 50).report()["completed"])
        self.assertIn((QtCore.QEvent.Type.MouseButtonRelease, False, False), self.seen)
        self.assertEqual(self.real_move(), 1)


if __name__ == "__main__":
    unittest.main()
