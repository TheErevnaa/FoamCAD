# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2640: a block-check row left in a native dialog lost the whole sweep with no session record.

sweep1's FoamCAD_Export|box sat 6.5 min in the Windows Save dialog (QFileDialog.reject had not reached it) until the
gui_evidence watchdog ended the process and wrote nothing. The harness now closes this process's native dialogs
(`native_dialogs` / `close_native`: WM_CLOSE to a visible `#32770`), and the evidence driver's watchdog writes the
session it has, with the running script's output so far, before it exits. Plain CPython on Windows.
"""
import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402

_HERE = Path(__file__).resolve().parent
# Loaded under another name: as `gui_block_by_tool_check` (FoamCADCmd's module name) it would run its GUI `main`.
_spec = importlib.util.spec_from_file_location("blockcheck_2640_under_test", _HERE / "gui_block_by_tool_check.py")
check = importlib.util.module_from_spec(_spec)
with mock.patch.dict(os.environ):  # BUG-2452: gui_evidence / run_checks set FOAMCAD_VERIFY_INCREMENTAL as they import
    _spec.loader.exec_module(check)
_espec = importlib.util.spec_from_file_location("gui_evidence_2640_under_test",
                                                _HERE.parent / "Distribution" / "gui_evidence.py")
evidence = importlib.util.module_from_spec(_espec)
with patch_modules({_espec.name: evidence}), mock.patch.dict(os.environ):   # dataclasses look the module up while
    _espec.loader.exec_module(evidence)                                         # the class is built; BUG-2452


@unittest.skipUnless(os.name == "nt", "Windows dialogs")
class NativeDialogTests(unittest.TestCase):
    def test_a_native_dialog_of_this_process_is_found_and_cancelled(self):
        title = "bug2640-%d" % os.getpid()
        answer = []
        box = threading.Thread(target=lambda: answer.append(
            ctypes.windll.user32.MessageBoxW(None, "harness test", title, 0x1)))   # MB_OKCANCEL
        box.start()
        found = []
        end = time.monotonic() + 10.0
        while not found and time.monotonic() < end:
            found = [hwnd for hwnd, text in check.native_dialogs() if text == title]
            time.sleep(0.05)
        self.assertEqual(len(found), 1, check.native_dialogs())
        check.close_native(found[0])
        box.join(10.0)
        self.assertFalse(box.is_alive(), "WM_CLOSE did not end the dialog")
        self.assertEqual(answer, [2])   # IDCANCEL
        self.assertEqual([h for h, text in check.native_dialogs() if text == title], [])

    def test_another_process_dialogs_are_not_ours(self):
        self.assertEqual(check.native_dialogs(pid=0), [])


_FAKES = r'''
import sys, types
timers = []
qtcore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda ms, fn: timers.append((ms, fn))),
                               qVersion=lambda: "6.test")
qtwidgets = types.SimpleNamespace(QApplication=types.SimpleNamespace(instance=lambda: object()))
sys.modules["PySide6"] = types.SimpleNamespace(QtCore=qtcore, QtWidgets=qtwidgets, timers=timers)
sys.modules["PySide6.QtCore"], sys.modules["PySide6.QtWidgets"] = qtcore, qtwidgets
sys.modules["FoamApp"] = types.SimpleNamespace(GuiUp=True, ConfigGet=lambda key: "", Version=lambda: ["1", "0", "0"])
sys.modules["FoamGui"] = types.SimpleNamespace(getMainWindow=lambda: None)
exec(compile(DRIVER, "InitGui.py", "exec"), {})
assert [ms for ms, _fn in timers] == [0, 0 + WATCHDOG], timers
timers[0][1]()   # _main: runs the scripts; the hanging one fires the watchdog itself
raise SystemExit(3)   # not reached: the watchdog ends the process
'''

_HANGING = r'''
print("[PASS] before the hang")
import PySide6
PySide6.timers[1][1]()   # the watchdog, as Qt would fire it while this script waits in a native dialog
'''


class WatchdogRecordTests(unittest.TestCase):
    def test_the_watchdog_writes_the_running_script_output_before_the_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, hanging = Path(tmp, "first_check.py"), Path(tmp, "hanging_check.py")
            first.write_text('print("[PASS] first script")\n', encoding="utf-8")
            hanging.write_text(_HANGING, encoding="utf-8")
            session = Path(tmp, "session.json")
            child = Path(tmp, "child.py")
            child.write_text("DRIVER = %r\nWATCHDOG = 5000\n%s" % (evidence._DRIVER, _FAKES), encoding="utf-8")
            env = dict(os.environ, FOAMCAD_GUI_SESSION_JSON=str(session), FOAMCAD_GUI_SETTLE_MS="0",
                       FOAMCAD_GUI_WATCHDOG_MS="5000", FOAMCAD_GUI_STALL="0", FOAMCAD_GUI_WORKBENCH="",
                       FOAMCAD_GUI_SCRIPTS=os.pathsep.join([str(first), str(hanging)]))
            done = subprocess.run([sys.executable, "-I", str(child)], env=env, capture_output=True, text=True,
                                  timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)   # TerminateProcess(0), not the SystemExit(3)
            self.assertTrue(session.exists(), "no session record: " + done.stderr)
            record = json.loads(session.read_text("utf-8"))
        self.assertFalse(record["overall_ok"])
        self.assertIn("watchdog", record["driver_error"])
        self.assertTrue(record["finished_at"])
        self.assertEqual([r["script"] for r in record["records"]], ["first_check.py", "hanging_check.py"])
        self.assertTrue(record["records"][0]["ok"])
        hung = record["records"][1]
        self.assertFalse(hung["ok"])
        self.assertIn("[PASS] before the hang", hung["output"])
        self.assertIn("watchdog: still running after 5000 ms", hung["error"])


if __name__ == "__main__":
    unittest.main()
