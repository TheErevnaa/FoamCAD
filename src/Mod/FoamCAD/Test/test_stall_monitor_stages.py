# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gui/stall_monitor.py stage attribution and hang capture (PLAN-015 W3 N9-19), pure logic (no Qt)."""
import faulthandler  # noqa: F401 - the native watchdog is built on it
import os
import sys
import tempfile
import threading
import time
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import stall_monitor  # noqa: E402
from Gui.stall_monitor import StallMonitor  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def monitor_with_clock():
    clock = Clock()
    return StallMonitor(threshold_ms=100, interval_ms=20, clock=clock), clock


class TestStageAttribution(unittest.TestCase):
    def test_stall_event_names_the_stage_and_owner_that_covered_it(self):
        monitor, clock = monitor_with_clock()
        monitor.observe(0.0)
        monitor.observe(0.02)
        clock.t = 0.03
        monitor.begin("serialize", "preview_jobs._save_scoped", "scoped snapshot")
        clock.t = 0.50
        monitor.end()
        event = monitor.observe(0.52)
        self.assertIsNotNone(event)
        self.assertEqual(event["stages"][0]["stage"], "serialize")
        self.assertEqual(event["stages"][0]["owner"], "preview_jobs._save_scoped")
        self.assertAlmostEqual(event["stages"][0]["overlap_ms"], 470.0, delta=1)
        self.assertTrue(event["attributed"])

    def test_stall_with_no_stage_is_marked_unattributed(self):
        monitor, _clock = monitor_with_clock()
        monitor.observe(0.0)
        event = monitor.observe(0.60)
        self.assertEqual(event["stages"], [])
        self.assertFalse(event["attributed"])

    def test_a_stage_with_no_time_in_the_stall_does_not_attribute_it(self):
        # open-190 G-N5: a sub-millisecond save hook inside a 150 s block was the stall's only "stage"
        # (overlap 0.0 ms), so the block read as attributed to preview.clear_for_save
        monitor, clock = monitor_with_clock()
        monitor.observe(0.0)
        clock.t = 0.1
        monitor.begin("serialize", "preview.clear_for_save", "overlay removed for the save")
        monitor.end()                     # same tick: zero width, no time
        event = monitor.observe(150.0)
        self.assertEqual(event["stages"], [])
        self.assertFalse(event["attributed"])
        self.assertEqual([r["stage"] for r in monitor.breakdown(0.0, 150.0)], ["serialize"])  # still counted

    def test_nested_stage_time_is_exclusive(self):
        monitor, clock = monitor_with_clock()
        clock.t = 0.0
        monitor.begin("resolve", "a")
        clock.t = 0.1
        monitor.begin("serialize", "b")
        clock.t = 0.4
        monitor.end()
        clock.t = 0.5
        monitor.end()
        by_stage = {s["stage"]: s for s in monitor.spans}
        self.assertAlmostEqual(by_stage["serialize"]["excl_ms"], 300.0, delta=1)
        self.assertAlmostEqual(by_stage["resolve"]["excl_ms"], 200.0, delta=1)
        self.assertAlmostEqual(by_stage["resolve"]["dur_ms"], 500.0, delta=1)

    def test_window_breakdown_orders_by_exclusive_time(self):
        monitor, clock = monitor_with_clock()
        clock.t = 1.0
        monitor.begin("commit", "facade")
        clock.t = 1.2
        monitor.end()
        clock.t = 1.2
        monitor.begin("display", "preview.display")
        clock.t = 1.9
        monitor.end()
        rows = monitor.breakdown(1.0, 2.0)
        self.assertEqual([r["stage"] for r in rows], ["display", "commit"])
        self.assertAlmostEqual(rows[0]["ms"], 700.0, delta=1)

    def test_worker_side_time_is_recorded_but_flagged_off_gui(self):
        monitor, clock = monitor_with_clock()
        clock.t = 2.0
        monitor.record("compute", "preview worker", 1234.0, off_gui=True)
        row = monitor.breakdown(0.0, 3.0)[0]
        self.assertEqual(row["stage"], "compute")
        self.assertTrue(row["off_gui"])

    def test_module_stage_is_a_no_op_without_a_monitor_and_records_with_one(self):
        self.assertIsNone(stall_monitor.active())
        with stall_monitor.stage("queue", "x"):
            pass
        monitor = StallMonitor()
        stall_monitor._ACTIVE = monitor
        try:
            with stall_monitor.stage("queue", "x", "d"):
                time.sleep(0.01)
        finally:
            stall_monitor._ACTIVE = None
        self.assertEqual([s["stage"] for s in monitor.spans], ["queue"])

    def test_summary_carries_stage_totals(self):
        monitor, clock = monitor_with_clock()
        for k in range(3):
            clock.t = k
            monitor.begin("display", "d")
            clock.t = k + 0.05
            monitor.end()
        stages = monitor.summary()["stages"]["display"]
        self.assertEqual(stages["count"], 3)
        self.assertAlmostEqual(stages["total_ms"], 150.0, delta=1)


class TestStackAssociation(unittest.TestCase):
    def test_a_sample_from_an_earlier_beat_is_not_credited_to_a_later_stall(self):
        monitor, clock = monitor_with_clock()
        monitor.observe(0.0)
        monitor._pending = (-5.0, "stale stack from another stall")
        clock.t = 0.6
        monitor._tick()
        self.assertEqual(monitor.events[-1]["stack"], "")

    def test_tick_credits_a_sample_taken_after_the_stall_began(self):
        monitor, clock = monitor_with_clock()
        monitor.observe(0.0)
        monitor._pending = (0.0, "File gui.py, line 9 in newDocument")
        clock.t = 0.6
        monitor._tick()
        self.assertIn("newDocument", monitor.events[-1]["stack"])

    def test_a_sample_that_names_no_origin_is_taken_again_later_in_the_block(self):
        # BUG-3220: the one sample of a 465 ms macro block fell in the 60 ms before the macro frame, so the block was
        # tagged unknown; a sample naming no origin is read again at the next interval, up to SAMPLES_PER_STALL
        from unittest import mock
        monitor, clock = monitor_with_clock()
        monitor.observe(0.0)
        monitor.stacks = True
        monitor._gui_ident = 1
        monitor._beat = 0.0
        late = (monitor.interval_ms + monitor.threshold_ms * 0.5) / 1000.0
        stacks = iter(['File "gui.py", line 9, in doCommand\n',
                       'File "C:/t/nonfacade_check.FCMacro", line 5, in slow\n',
                       'File "gui.py", line 9, in later\n'])
        reads = []
        with mock.patch.object(stall_monitor, "snapshot_thread_stack", lambda ident: reads.append(ident) or next(stacks)):
            for k in range(1, 10):
                monitor._sample(late * k * 0.5 + 0.001)
        self.assertEqual(len(reads), 2)  # the macro sample names the origin; no third read
        clock.t = 0.6
        monitor._tick()
        self.assertEqual(monitor.events[-1]["origin"], "macro:nonfacade_check.FCMacro")

    def test_a_block_that_never_names_an_origin_is_read_at_most_three_times(self):
        from unittest import mock
        monitor, clock = monitor_with_clock()
        monitor.observe(0.0)
        monitor.stacks = True
        monitor._gui_ident = 1
        monitor._beat = 0.0
        reads = []
        with mock.patch.object(stall_monitor, "snapshot_thread_stack", lambda ident: reads.append(ident) or 'File "a.py", line 1, in f\n'):
            for k in range(1, 40):
                monitor._sample(k * 0.05)
        self.assertEqual(len(reads), stall_monitor.SAMPLES_PER_STALL)
        clock.t = 2.5
        monitor._tick()
        self.assertIn("a.py", monitor.events[-1]["stack"])

    def test_a_span_below_the_clock_resolution_still_counts(self):
        monitor, clock = monitor_with_clock()
        clock.t = 1.0
        monitor.begin("queue", "PreviewPool.submit")
        monitor.end()                     # same tick: zero width
        rows = monitor.breakdown(0.5, 1.5)
        self.assertEqual([r["stage"] for r in rows], ["queue"])


class TestHangCapture(unittest.TestCase):
    def test_hang_record_has_all_thread_stacks_and_the_open_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hang.jsonl")
            monitor, clock = monitor_with_clock()
            monitor.log_path = path
            monitor.hang_ms = 5000.0
            monitor.stacks = True  # opt in: the in-process sampler is off by default (BUG-1751)
            monitor._gui_ident = threading.get_ident()
            monitor.watcher_starved_ms = 4321.0
            monitor.observe(0.0)
            clock.t = 1.0
            monitor.begin("compute", "native newDocument")
            self.assertIsNone(monitor.check_hang(3.0))      # 3 s: under the hang limit
            record = monitor.check_hang(7.0)
            self.assertIsNotNone(record)
            self.assertEqual(record["kind"], "hang")
            self.assertEqual(record["watcher_starved_ms"], 4321.0)
            self.assertIn("test_hang_record", record["gui_stack"])
            self.assertEqual(record["open_stages"][0]["stage"], "compute")
            self.assertIn("MainThread", record["threads"])
            self.assertIsNone(monitor.check_hang(9.0))      # once per episode
            monitor.observe(10.0)                             # the beat resumes: a new episode may be recorded
            self.assertIsNotNone(monitor.check_hang(20.0))
            self.assertEqual(monitor.summary()["hangs"], 2)
            with open(path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
            # two hang records, plus the stall event the resumed beat ends (it carries the same blocked time)
            self.assertEqual(sum('"kind": "hang"' in line for line in lines), 2)
            self.assertEqual(len(lines), 3)

    @unittest.skipUnless(sys.platform == "win32", "holds the GIL through kernel32.Sleep via ctypes.PyDLL")
    def test_native_watchdog_fires_while_native_code_holds_the_gil(self):
        import ctypes

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "native.txt")
            dog = stall_monitor.NativeHangWatchdog(path, timeout_s=0.4)
            fired = []
            python_watcher = threading.Thread(target=lambda: (time.sleep(0.2), fired.append(time.monotonic())))
            dog.arm()
            python_watcher.start()
            started = time.monotonic()
            ctypes.PyDLL("kernel32").Sleep(1200)      # PyDLL keeps the GIL: no Python thread runs meanwhile
            dog.close()
            python_watcher.join()
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("test_native_watchdog_fires_while_native_code_holds_the_gil", text)
            # the Python thread, which wanted to run at +0.2 s, only ran after the native call returned
            self.assertGreater(fired[0] - started, 1.0)

    def test_a_hang_is_written_even_without_a_log_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            monitor, _clock = monitor_with_clock()
            monitor.hang_path = os.path.join(tmp, "hang.jsonl")
            monitor.hang_ms = 1000.0
            monitor._gui_ident = threading.get_ident()
            monitor.observe(0.0)
            monitor.check_hang(5.0)
            monitor.observe(5.1)                  # a stall event, which has no file without a log path
            with open(monitor.hang_path, encoding="utf-8") as handle:
                self.assertEqual(len(handle.read().splitlines()), 1)

    def test_native_watchdog_dumps_python_stacks_when_not_disarmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "native.txt")
            dog = stall_monitor.NativeHangWatchdog(path, timeout_s=0.3)
            dog.arm()
            time.sleep(0.8)
            dog.close()
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("test_native_watchdog", text)


if __name__ == "__main__":
    unittest.main()
