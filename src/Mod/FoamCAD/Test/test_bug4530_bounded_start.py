# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4530: a child process start that never returns fails test_resource_scheduler's test instead of hanging
the whole unit run (seen once inside _winapi.CreateProcess during a 0xC0000142 burst)."""
import ast
import threading
import time
import unittest
from pathlib import Path

import test_resource_scheduler as trs

SOURCE = Path(trs.__file__).read_text(encoding="utf-8")


class _StuckProcess:
    """Stands in for a multiprocessing Process whose start() blocks in CreateProcess."""
    name = "stuck"

    def __init__(self):
        self.release = threading.Event()
        self._popen = None

    def start(self):
        self.release.wait(30)


class _FailingProcess:
    name = "failing"
    _popen = None

    def start(self):
        raise OSError("[WinError 1450] stand-in start failure")


class BoundedStart(unittest.TestCase):
    def test_a_stuck_start_fails_within_its_bound(self):
        process = _StuckProcess()
        self.addCleanup(process.release.set)
        began = time.monotonic()
        with self.assertRaisesRegex(AssertionError, "did not return"):
            trs._start_bounded(process, 0.3)
        self.assertLess(time.monotonic() - began, 5)

    def test_the_stuck_starter_thread_cannot_block_exit(self):
        process = _StuckProcess()
        self.addCleanup(process.release.set)
        with self.assertRaises(AssertionError):
            trs._start_bounded(process, 0.1)
        stuck = [t for t in threading.enumerate() if t.name == "start stuck" and t.is_alive()]
        self.assertTrue(stuck)
        self.assertTrue(all(t.daemon for t in stuck))

    def test_a_start_error_is_raised_on_the_test_thread(self):
        with self.assertRaisesRegex(OSError, "stand-in"):
            trs._start_bounded(_FailingProcess(), 5)

    def test_reap_skips_a_process_that_never_started(self):
        trs._reap(_StuckProcess())  # must not raise "can only join a started process"

    def test_started_uses_the_bounded_start(self):
        tree = ast.parse(SOURCE)
        started = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_started")
        calls = {c.func.id for c in ast.walk(started) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
        self.assertIn("_start_bounded", calls)
        direct = [c for c in ast.walk(started) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                  and c.func.attr == "start"]
        self.assertFalse(direct, "_started must not call process.start() unbounded")

    def test_every_helper_thread_is_a_daemon(self):
        # A thread that starts a build or worker process could block in CreateProcess too; a non-daemon thread
        # would then keep the unit run from exiting after its test had already failed.
        tree = ast.parse(SOURCE)
        threads = [c for c in ast.walk(tree) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                   and c.func.attr == "Thread"]
        self.assertTrue(threads)
        for call in threads:
            daemon = [k for k in call.keywords if k.arg == "daemon"]
            self.assertTrue(daemon and getattr(daemon[0].value, "value", None) is True,
                            "threading.Thread at line %d is not daemon=True" % call.lineno)


if __name__ == "__main__":
    unittest.main()
