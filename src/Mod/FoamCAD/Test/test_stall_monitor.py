# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gui/stall_monitor.py: the pure stall logic (no Qt)."""
import os
import sys
import tempfile
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui.stall_monitor import StallMonitor  # noqa: E402


class TestStallLogic(unittest.TestCase):
    def test_steady_heartbeat_is_not_a_stall(self):
        monitor = StallMonitor(threshold_ms=100, interval_ms=20)
        for i in range(50):
            self.assertIsNone(monitor.observe(i * 0.02))
        self.assertEqual(monitor.summary()["stalls"], 0)

    def test_late_tick_is_one_stall_with_its_duration_and_stack(self):
        monitor = StallMonitor(threshold_ms=100, interval_ms=20)
        monitor.observe(0.0)
        monitor.observe(0.02)
        event = monitor.observe(0.52, stack="File x.py, line 3 in cut")
        self.assertIsNotNone(event)
        self.assertAlmostEqual(event["blocked_ms"], 480.0, delta=1)
        self.assertIn("cut", event["stack"])
        self.assertIsNone(monitor.observe(0.54))
        self.assertEqual(monitor.summary()["stalls"], 1)

    def test_below_threshold_is_ignored_and_log_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "stalls.jsonl")
            monitor = StallMonitor(threshold_ms=100, interval_ms=20, log_path=path)
            monitor.observe(0.0)
            self.assertIsNone(monitor.observe(0.10))      # 80 ms late: under the threshold
            monitor.observe(0.90)                          # 780 ms late
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(len(handle.read().splitlines()), 1)

    def test_stall_carries_the_gui_threads_cpu_time_over_the_gap(self):
        # W7-X30b: CPU over the gap tells real work (about the gap) from load (far less)
        monitor = StallMonitor(threshold_ms=16, interval_ms=20)
        monitor.observe(0.0, cpu_ms=100.0)
        self.assertIsNone(monitor.observe(0.02, cpu_ms=101.0))
        work = monitor.observe(0.10, cpu_ms=178.0)       # 60 ms late, 77 ms of CPU
        self.assertEqual(work["cpu_ms"], 77.0)
        load = monitor.observe(0.20, cpu_ms=190.0)       # 80 ms late, 12 ms of CPU
        self.assertEqual(load["cpu_ms"], 12.0)
        bare = StallMonitor(threshold_ms=16, interval_ms=20)
        bare.observe(0.0)
        self.assertNotIn("cpu_ms", bare.observe(0.2))   # no clock: no field

    def test_thread_cpu_clock_counts_this_threads_work(self):
        import time
        from Gui.stall_monitor import thread_cpu_clock
        clock = thread_cpu_clock()
        if clock is None:
            self.skipTest("no thread CPU clock on this machine")
        start = clock()
        end = time.perf_counter() + 0.05
        while time.perf_counter() < end:
            pass
        spent = clock() - start
        self.assertGreater(spent, 20.0)   # 50 ms busy; the rated clock may differ from the running one
        self.assertLess(spent, 200.0)


if __name__ == "__main__":
    unittest.main()
