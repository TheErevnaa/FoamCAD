# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3040: QTest's key and mouse functions abort the whole process (0xC0000409, no session record) when their
target is None and no window is active. The gui_evidence driver wraps them (`gui_evidence._QTEST_GUARD`) so such a
call raises and fails the running check instead.
"""
import os
import subprocess
import sys
import textwrap
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
import gui_evidence as ge  # noqa: E402

GUARD = {}
exec(compile(ge._QTEST_GUARD, "_QTEST_GUARD", "exec"), GUARD)  # noqa: S102 - the driver's own source


def _fake_qtest():
    """A fresh stand-in for QTest (the guard wraps a class in place)."""
    calls = []

    class FakeQTest:
        @staticmethod
        def keyClicks(widget, text):
            calls.append(("keyClicks", widget, text))

        @staticmethod
        def sendKeyEvent(action, widget, key, text, modifiers):
            calls.append(("sendKeyEvent", widget))

        @staticmethod
        def mouseClick(widget, button):
            calls.append(("mouseClick", widget))

    FakeQTest.calls = calls
    return FakeQTest


class Guard(unittest.TestCase):
    def setUp(self):
        self.qtest = _fake_qtest()
        self.seen = []
        self.wrapped = GUARD["guard_qtest"](self.qtest, self.seen)

    def test_a_none_target_raises_and_is_recorded(self):
        with self.assertRaises(GUARD["QTestNoTarget"]):
            self.qtest.keyClicks(None, "box")
        with self.assertRaises(GUARD["QTestNoTarget"]):
            self.qtest.sendKeyEvent("press", None, 0, "x", 0)  # the target is the second argument
        with self.assertRaises(GUARD["QTestNoTarget"]):
            self.qtest.mouseClick(widget=None, button=1)
        self.assertEqual(self.seen, ["keyClicks", "sendKeyEvent", "mouseClick"])
        self.assertEqual(self.qtest.calls, [])

    def test_a_real_target_passes_through(self):
        self.qtest.keyClicks("w", "box")
        self.qtest.sendKeyEvent(None, "w", 0, "x", 0)  # a None action is not the target
        self.assertEqual(self.qtest.calls, [("keyClicks", "w", "box"), ("sendKeyEvent", "w")])
        self.assertEqual(self.seen, [])

    def test_wrapping_twice_is_a_no_op(self):
        self.assertEqual(sorted(self.wrapped), ["keyClicks", "mouseClick", "sendKeyEvent"])
        self.assertEqual(GUARD["guard_qtest"](self.qtest, self.seen), [])

    def test_the_driver_installs_it_and_fails_the_check(self):
        self.assertNotIn("@QTEST_GUARD@", ge._DRIVER)
        self.assertIn("def guard_qtest(qtest, seen):", ge._DRIVER)
        self.assertIn('session["qtest_guard"] = _install_qtest_guard()', ge._DRIVER)
        self.assertIn('record["qtest_no_target"]', ge._DRIVER)
        compile(ge._DRIVER, "InitGui.py", "exec")


class DeclaredTimeout(unittest.TestCase):
    """BUG-3041: a check's measured budget (``--timeout N`` in its Run line) raises a shorter --timeout."""

    def test_the_first_declaration_is_the_budget(self):
        self.assertEqual(ge.declared_timeout('"""Run: gui_evidence.py --script Test/x.py --timeout 480"""'), 480)
        self.assertEqual(ge.declared_timeout("no budget here"), 0)
        self.assertEqual(ge.declared_timeout(None), 0)

    def test_main_uses_it_capped(self):
        import inspect

        source = inspect.getsource(ge.main)
        self.assertIn("timeout = session_timeout(args.timeout, sources)", source)
        self.assertEqual(ge.session_timeout(300, ['"""--timeout 480"""']), 480)
        self.assertEqual(ge.session_timeout(300, ['"""--timeout 4800"""']), ge.MAX_TIMEOUT_S)
        self.assertIn("timeout=timeout,", source)


class RealQTest(unittest.TestCase):
    """The real PySide6 QTest, offscreen, in a child process: unguarded it would end with 0xC0000409."""

    def test_keys_and_clicks_to_none_raise_instead_of_aborting(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("PySide6 is not installed")
        script = textwrap.dedent("""
            import sys
            from PySide6 import QtCore, QtTest, QtWidgets
            app = QtWidgets.QApplication([])
            guard = {}
            exec(sys.stdin.read(), guard)
            seen = []
            guard["guard_qtest"](QtTest.QTest, seen)
            for call in (lambda: QtTest.QTest.keyClicks(None, "box"),
                         lambda: QtTest.QTest.keyClick(None, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier),
                         lambda: QtTest.QTest.mouseClick(None, QtCore.Qt.LeftButton)):
                try:
                    call()
                except guard["QTestNoTarget"]:
                    pass
            print("refused", ",".join(seen))
        """)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-c", script], input=ge._QTEST_GUARD, capture_output=True, text=True,
                              env=env, timeout=120)
        self.assertEqual(done.returncode, 0, (hex(done.returncode & 0xFFFFFFFF), done.stderr[-2000:]))
        self.assertIn("refused keyClicks,keyClick,mouseClick", done.stdout)


if __name__ == "__main__":
    unittest.main()
