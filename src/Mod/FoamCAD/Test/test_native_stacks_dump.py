# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P8: Gui/native_stacks.py hang minidump, pruning and the never-ask-in-evidence rule (Windows only)."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import native_stacks, stall_monitor  # noqa: E402

WINDOWS = sys.platform == "win32"


def _sleeper():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL)


@unittest.skipUnless(WINDOWS, "MiniDumpWriteDump")
class TestMinidump(unittest.TestCase):
    def test_minidump_of_a_child_process_under_normal_privileges(self):
        child = _sleeper()
        try:
            time.sleep(0.5)
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "hang-%d-x.dmp" % child.pid)
                self.assertTrue(native_stacks.write_minidump(child.pid, path))
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(4), b"MDMP")
                self.assertGreater(os.path.getsize(path), 10000)
        finally:
            child.kill()
            child.wait()

    def test_dump_type_has_the_crash_dump_flags(self):
        # MainGui.cpp: IndirectlyReferencedMemory | ThreadInfo | HandleData | UnloadedModules
        self.assertEqual(native_stacks.DUMP_TYPE, 0x40 | 0x1000 | 0x4 | 0x20)

    def test_watch_writes_one_dump_per_episode_and_never_asks_when_not_asked(self):
        child = _sleeper()
        asked = []
        real = native_stacks.ask_user
        native_stacks.ask_user = lambda *a: asked.append(a) or False
        try:
            with tempfile.TemporaryDirectory() as tmp:
                beat = os.path.join(tmp, "beat")
                with open(beat, "w") as handle:
                    handle.write("x")
                os.utime(beat, (time.time() - 30, time.time() - 30))  # the GUI stopped beating 30 s ago
                threading.Timer(5.0, child.kill).start()
                native_stacks.watch(child.pid, beat, os.path.join(tmp, "out.txt"), 1.0,
                                    dump_dir=os.path.join(tmp, "D"), ask=False)
                dumps = [n for n in os.listdir(os.path.join(tmp, "D")) if n.endswith(".dmp")]
                self.assertEqual(len(dumps), 1, "one dump per hang episode, not one per second")
                self.assertEqual(asked, [])
                with open(os.path.join(tmp, "out.txt"), encoding="utf-8") as handle:
                    self.assertIn("native stacks of pid", handle.read())
        finally:
            native_stacks.ask_user = real
            child.kill()
            child.wait()


class TestPrune(unittest.TestCase):
    def test_keeps_only_the_newest_n_and_their_stacks(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(8):
                for ext in (".dmp", ".txt"):
                    path = os.path.join(tmp, "hang-1-%02d%s" % (i, ext))
                    open(path, "w").close()
                    os.utime(path, (1000 + i, 1000 + i))
            open(os.path.join(tmp, "fault.log"), "w").close()
            native_stacks.prune(tmp, 3)
            left = sorted(os.listdir(tmp))
            self.assertEqual(left, ["fault.log", "hang-1-05.dmp", "hang-1-05.txt", "hang-1-06.dmp", "hang-1-06.txt",
                                    "hang-1-07.dmp", "hang-1-07.txt"])


class TestCommandLine(unittest.TestCase):
    # diagnostics_dir() would import the real native FoamApp, whose Init installs the process-wide
    # merge observer and leaks it into every later test; the dump folder is not what is asserted.
    @unittest.mock.patch.object(stall_monitor, "diagnostics_dir", return_value=".")
    def test_evidence_context_gets_quiet_and_the_product_gets_ask(self, _dir):
        saved = {k: os.environ.pop(k, None) for k in stall_monitor._EVIDENCE_ENV}
        try:
            self.assertFalse(stall_monitor.evidence_context())
            product = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "o", 5.0)
            self.assertIn("--ask", product)
            self.assertNotIn("--quiet", product)
            os.environ["FOAMCAD_GUI_SESSION_JSON"] = "x.json"
            self.assertTrue(stall_monitor.evidence_context())
            evidence = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "o", 5.0)
            self.assertIn("--quiet", evidence)
            self.assertNotIn("--ask", evidence)
            self.assertIn("--dump-dir", evidence)
        finally:
            os.environ.pop("FOAMCAD_GUI_SESSION_JSON", None)
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v

    def test_main_quiet_overrides_ask(self):
        seen = {}
        real = native_stacks.watch
        native_stacks.watch = lambda *a: seen.update(args=a) or 0
        try:
            native_stacks._main(["x", "--watch", "7", "b", "o", "5", "--dump-dir", "D", "--ask", "--quiet",
                                 "--keep", "2"])
        finally:
            native_stacks.watch = real
        pid, beat, out, hang_s, dump_dir, ask, flag, keep, py_after, py_out, gui_thread, machine_out, ask_after, \
            start_hang_s = seen["args"]
        self.assertEqual((pid, hang_s, dump_dir, ask, keep, py_after, py_out, gui_thread, machine_out, ask_after,
                          start_hang_s), (7, 5.0, "D", False, 2, 0.0, None, None, None, 0.0, 0.0))

    def test_opt_out(self):
        saved = os.environ.get("FOAMCAD_STALL_NATIVE")
        try:
            os.environ["FOAMCAD_STALL_NATIVE"] = "0"
            self.assertFalse(stall_monitor.native_enabled())
            os.environ.pop("FOAMCAD_STALL_NATIVE")
            self.assertTrue(stall_monitor.native_enabled())
        finally:
            if saved is not None:
                os.environ["FOAMCAD_STALL_NATIVE"] = saved


if __name__ == "__main__":
    unittest.main()
