# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4481 (R29 item 5, ERE-3): app_quit answered "quitting", the main window hid ("Hide main window" was the last
log line, never "Finish: Event loop left") and FoamCAD.exe lived on with no window and its endpoint serving, until
a key sent through the endpoint 2.5 h later crashed it. `QApplication.quit()` is a request in Qt 6 that a visible
top-level window can refuse; app_quit now ends the loop with `exit(0)`, names the windows that would have refused,
and arms a watchdog for a shutdown that never finishes.

The shutdown path runs here in a child Python with a real offscreen QApplication (no FoamCAD build or window)."""
import io
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from Gui import quit_workers  # noqa: E402  (pure Python)

_CHILD = r"""
import json, os, sys, types
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
import PySide6
from PySide6 import QtCore, QtWidgets
sys.modules["PySide"] = PySide6
warnings = []
console = types.SimpleNamespace(PrintWarning=warnings.append, PrintLog=lambda *_: None, PrintMessage=lambda *_: None,
                                PrintError=lambda *_: None)
sys.modules["FoamApp"] = types.SimpleNamespace(Console=console)
sys.modules["FoamGui"] = types.ModuleType("FoamGui")
from Gui import agent_session, quit_workers
armed = []
quit_workers.exit_watchdog = armed.append
app = QtWidgets.QApplication([])
app.setQuitOnLastWindowClosed(False)  # as FoamCAD: the application outlives its last window (BUG-2265)
window = QtWidgets.QMainWindow()
window.show()

class Stubborn(QtWidgets.QWidget):  # a top-level window that refuses its close
    def closeEvent(self, event):
        event.ignore()

stubborn = Stubborn()
stubborn.setObjectName("FoamCADStubborn")
stubborn.show()
if sys.argv[2] == "old":  # what app_quit did before BUG-4481
    finish = lambda: (window.close(), QtWidgets.QApplication.quit())
else:
    finish = lambda: agent_session.end_application(window, app)
QtCore.QTimer.singleShot(50, finish)
QtCore.QTimer.singleShot(5000, lambda: app.exit(3))  # the loop was still running 5 s later
code = app.exec()
print(json.dumps({"exec": code, "hidden": not window.isVisible(), "warnings": warnings, "armed": armed}))
"""


def _run(variant):
    done = subprocess.run([sys.executable, "-I", "-c", _CHILD, str(HERE.parent), variant],
                          capture_output=True, text=True, timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode or not lines:
        raise AssertionError("child failed (%s): %s %s" % (done.returncode, done.stdout, done.stderr[-2000:]))
    return json.loads(lines[-1])


class AppQuitEndsTheLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PySide6 is not available")

    def test_quit_is_refused_by_a_window_that_stays_open(self):
        """The R29 state: the main window hides, the loop goes on."""
        result = _run("old")
        self.assertTrue(result["hidden"])
        self.assertEqual(result["exec"], 3)

    def test_end_application_ends_the_loop_and_names_the_window(self):
        result = _run("new")
        self.assertTrue(result["hidden"])
        self.assertEqual(result["exec"], 0)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("Stubborn 'FoamCADStubborn'", result["warnings"][0])
        from Gui import agent_session  # noqa: PLC0415
        self.assertEqual(result["armed"], [agent_session.QUIT_DEADLINE_S])

    def test_app_quit_uses_it(self):
        source = (HERE.parent / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        quit_body = source[source.index("    def quit(self)"):source.index("#: BUG-4481: seconds from app_quit")]
        self.assertIn("end_application(FoamGui.getMainWindow(), QtWidgets.QApplication.instance())", quit_body)
        self.assertNotIn("QApplication.quit()", quit_body)


class ExitWatchdog(unittest.TestCase):
    def test_a_process_still_alive_dumps_every_thread_and_exits(self):
        exited, log, slept = [], io.StringIO(), []
        thread = quit_workers.exit_watchdog(120.0, exit_now=exited.append, log=log, sleep=slept.append)
        thread.join(10)
        self.assertTrue(thread.daemon)
        self.assertEqual((slept, exited), ([120.0], [0]))
        text = log.getvalue()
        self.assertIn("still alive 120 s after app_quit ended the event loop", text)
        self.assertIn("FoamCAD-quit-watchdog", text)
        self.assertIn(threading.main_thread().name, text)

    def test_it_waits_before_ending(self):
        gate, exited = threading.Event(), []
        thread = quit_workers.exit_watchdog(1.0, exit_now=exited.append, log=io.StringIO(),
                                            sleep=lambda _s: gate.wait(10))
        self.assertEqual(exited, [])
        gate.set()
        thread.join(10)
        self.assertEqual(exited, [0])


if __name__ == "__main__":
    unittest.main()
