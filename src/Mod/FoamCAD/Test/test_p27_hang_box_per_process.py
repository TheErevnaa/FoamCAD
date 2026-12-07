"""BUG-3591: the "not responding" box belongs to one FoamCAD process.

The vanish clusters of 2026-11-23 (12:48, 14:53, 16:27) each lost as many windows as bare FoamCAD.exe windows started
in the same second from a parent that then exited: the hang watcher's restart. Every watcher's box had one title and
stacked at one place, so a Yes meant for one window ended another, and a recovered window's ``close_box`` dismissed a
different window's box. The watcher also reopened its target by pid number, which Windows reuses.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import native_stacks  # noqa: E402


class BoxNamesItsProcess(unittest.TestCase):
    def test_title_differs_per_process(self):
        self.assertNotEqual(native_stacks.box_title(100), native_stacks.box_title(104))
        self.assertIn("104", native_stacks.box_title(104))

    def test_text_names_process_and_files(self):
        text = native_stacks.box_text(104, 31.7, [os.path.join("d", "wing.foamcad"), "hub.foamcad"])
        self.assertIn("process 104", text)
        self.assertIn("wing.foamcad, hub.foamcad", text)
        self.assertIn("31 seconds", text)
        self.assertIn("no saved document", native_stacks.box_text(104, 31.0))

    def test_close_box_looks_for_its_own_title(self):
        user32 = unittest.mock.MagicMock()
        user32.FindWindowW.return_value = 0
        with unittest.mock.patch.object(native_stacks.ctypes, "windll", unittest.mock.MagicMock(user32=user32),
                                        create=True):
            native_stacks.close_box(104)
        user32.FindWindowW.assert_called_once_with(None, native_stacks.box_title(104))
        user32.PostMessageW.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class WatcherHoldsItsProcess(unittest.TestCase):
    def test_held_handle_sees_the_exit(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            held = native_stacks._hold(child.pid)
            self.assertTrue(held)
            self.assertTrue(native_stacks._alive(child.pid, held))
        finally:
            child.kill()
            child.wait()
        self.assertFalse(native_stacks._alive(child.pid, held))

    def test_question_and_restart_go_to_the_watched_process(self):
        asked, restarted = [], []
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            with tempfile.TemporaryDirectory() as tmp, \
                    unittest.mock.patch.object(native_stacks, "ask_user", lambda *a: asked.append(a) or True), \
                    unittest.mock.patch.object(native_stacks, "restart_target",
                                               lambda *a: restarted.append(a)), \
                    unittest.mock.patch.object(native_stacks, "_episode", lambda *a: None):
                beat = os.path.join(tmp, "b.beat")
                Path(beat).write_text("x", encoding="utf-8")
                saved = os.path.join(tmp, "m.foamcad")
                Path(saved).write_text("", encoding="utf-8")
                Path(beat + ".docs").write_text('["%s"]' % saved.replace("\\", "\\\\"), encoding="utf-8")
                os.utime(beat, (time.time() - 10, time.time() - 10))
                timer = threading.Timer(20.0, child.kill)
                timer.start()
                native_stacks.watch(child.pid, beat, os.path.join(tmp, "out.txt"), 1.0, ask=True, ask_after=1.0)
                timer.cancel()
        finally:
            child.kill()
            child.wait()
        self.assertEqual(len(asked), 1)
        self.assertEqual(asked[0][0], child.pid)
        self.assertEqual(asked[0][2], [saved])
        self.assertEqual(len(restarted), 1)
        self.assertEqual(restarted[0][0], child.pid)
        self.assertTrue(restarted[0][3], "restart ends the held handle, not a reopened pid")


if __name__ == "__main__":
    unittest.main()
