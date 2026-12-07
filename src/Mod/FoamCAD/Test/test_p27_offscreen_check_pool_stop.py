# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4004: options_offscreen_check stops the JobHost worker pool its cases started (plain CPython).

Under FoamCADCmd a tool with a preview primes the scheduler's preview lane, which starts the real application pool
(four FoamCADCmd workers and a 250 ms warmer). The GUI stops it from QApplication.aboutToQuit; the check never quits
a QApplication, so the pool outlived the cases and the check process hung at exit until the runner's 600 s timeout."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import patch_modules  # noqa: E402
try:
    import options_offscreen_check as check
except ImportError:  # pragma: no cover - no PySide6
    check = None


class _Host:
    def __init__(self, pool):
        self.pool, self.stopped = pool, 0

    def shutdown(self):
        self.stopped += 1


@unittest.skipIf(check is None, "PySide6 not available")
class OffscreenCheckPoolStopTest(unittest.TestCase):
    def job_host(self, host):
        module = types.ModuleType("Gui.job_host")
        module._HOST = [host]
        return patch_modules({"Gui.job_host": module}), module

    def test_a_started_pool_is_shut_down(self):
        host = _Host(pool=object())
        patcher, module = self.job_host(host)
        with patcher:
            check._stop_job_host()
        self.assertEqual((host.stopped, module._HOST[0]), (1, None))

    def test_no_pool_nothing_to_stop(self):
        host = _Host(pool=None)
        patcher, module = self.job_host(host)
        with patcher:
            check._stop_job_host()
        self.assertEqual((host.stopped, module._HOST[0]), (0, host))

    def test_main_stops_even_when_the_cases_raise(self):
        with mock.patch.object(check, "start"), mock.patch.object(check, "stop") as stop, \
                mock.patch.object(check.unittest.TextTestRunner, "run", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                check.main()
        stop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
