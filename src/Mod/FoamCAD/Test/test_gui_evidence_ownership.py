# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1491: a gui_evidence runner killed from outside must not leave its FoamCAD session running."""
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
import gui_evidence as ge  # noqa: E402

_CHILD = "import time; time.sleep(120)"

#: The runner stand-in: launches a "session" the same way run_gui_session does, prints its pid, then idles.
_RUNNER = """
import subprocess, sys, time
sys.path.insert(0, {dist!r})
import gui_evidence as ge
child = subprocess.Popen([sys.executable, "-c", {child!r}])
print(child.pid, ge._adopt_into_kill_on_close_job(child), flush=True)
ge._guard_session(child)
time.sleep(120)
"""


def _alive(pid):
    import ctypes
    handle = ctypes.windll.kernel32.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


@unittest.skipUnless(os.name == "nt", "job objects are Windows only")
class RunnerOwnsItsSession(unittest.TestCase):
    def test_hard_killed_runner_takes_the_session_with_it(self):
        code = _RUNNER.format(dist=os.path.dirname(ge.__file__), child=_CHILD)
        runner = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            pid, adopted = runner.stdout.readline().split()
            pid = int(pid)
            self.assertEqual(adopted, "True")
            self.assertTrue(_alive(pid))
            runner.kill()  # TerminateProcess: no handler, no atexit (what an outer `timeout` does)
            runner.wait()
            deadline = time.time() + 10
            while _alive(pid) and time.time() < deadline:
                time.sleep(0.1)
            self.assertFalse(_alive(pid), "the session outlived its runner")
        finally:
            runner.kill()

    def test_close_session_ends_a_session_that_ignores_wm_close(self):
        child = subprocess.Popen([sys.executable, "-c", _CHILD])
        self.assertEqual(ge.close_session(child, grace=0.5), "killed")
        self.assertIsNotNone(child.poll())
        self.assertEqual(ge.close_session(child), "already-exited")


if __name__ == "__main__":
    unittest.main()
