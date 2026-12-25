# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2265, plain CPython: quitting stops the scheduler pools and the Save driver's pool."""
import os
import sys
import types
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import quit_workers  # noqa: E402


class Sub:
    def __init__(self, fail=False):
        self.calls, self.fail, self.finished_after = 0, fail, None
        self.host = None

    def finish_saves(self):
        self.finished_after = self.host.calls if self.host else 0

    def shutdown(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")


def mods(host, driver):
    return {"Gui.job_host": types.SimpleNamespace(_HOST=[host]),
            "Gui.save_driver": types.SimpleNamespace(_DRIVER=[driver])}


class QuitWorkersTests(unittest.TestCase):
    def test_every_started_subsystem_is_shut_down_and_released(self):
        host, driver = Sub(), Sub()
        driver.host = host
        m = mods(host, driver)
        self.assertEqual(quit_workers.stop_workers(m), [])
        self.assertEqual((host.calls, driver.calls), (1, 1))
        self.assertEqual(driver.finished_after, 0)     # BUG-5022: a save under way ends before its worker is stopped
        self.assertEqual((m["Gui.job_host"]._HOST[0], m["Gui.save_driver"]._DRIVER[0]), (None, None))

    def test_a_failing_subsystem_does_not_block_the_other(self):
        host, driver = Sub(fail=True), Sub()
        errors = quit_workers.stop_workers(mods(host, driver))
        self.assertEqual(driver.calls, 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("boom", errors[0])

    def test_unstarted_or_unloaded_subsystems_are_skipped(self):
        self.assertEqual(quit_workers.stop_workers(mods(None, None)), [])
        self.assertEqual(quit_workers.stop_workers({}), [])


if __name__ == "__main__":
    unittest.main()
