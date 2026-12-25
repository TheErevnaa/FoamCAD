# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4809: a worker that is old or holds much memory is replaced between tasks, never during one (plain CPython)."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Host import worker_pool as wp  # noqa: E402


class WornWorker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pool = wp.WorkerPool(self.tmp.name, sys.executable, Path(self.tmp.name), {}, 2,
                                  memory_bytes=1 << 30, enforce_os_limits=False)
        for slot in self.pool.slots.values():
            slot.alive = slot.ready = True
            slot.started = time.monotonic()
            slot.cancellation = wp.Cancellation()
        self.old = self.pool.slots["p0"]
        self.use = (0.0, 0)
        self.reader = wp.process_use
        self.addCleanup(setattr, wp, "process_use", self.reader)
        wp.process_use = lambda _pid: self.use

    def age(self, hours):
        self.old.started = time.monotonic() - hours * 3600.0

    def test_a_fresh_worker_stays(self):
        self.use = (1e9, 1 << 40)          # not even looked at
        self.assertIsNone(self.pool.replace_worn())

    def test_an_old_worker_is_replaced_once_its_task_has_ended(self):
        self.age(13)
        self.pool.busy["p0"] = "t1"
        self.assertIsNone(self.pool.replace_worn())
        self.assertFalse(self.old.killed)
        self.pool.busy.clear()
        self.old.pending = {4: None}       # a copy on its way
        self.assertIsNone(self.pool.replace_worn())
        self.old.pending = {}
        self.assertIsNone(self.pool.replace_worn(held={"p0"}))
        self.assertEqual(self.pool.replace_worn(), "p0")
        self.assertTrue(self.old.killed)
        self.assertIsNone(self.pool.replace_worn())     # one at a time: it is being replaced

    def test_memory_and_processor_time_count_too(self):
        self.age(1)
        self.use = (100.0, 100 << 20)
        self.assertIsNone(self.pool.replace_worn())
        self.use = (100.0, 600 << 20)
        self.assertEqual(self.pool.replace_worn(), "p0")
        self.old.killed = False
        self.use = (50000.0, 0)
        self.assertEqual(self.pool.replace_worn(), "p0")

    def test_the_only_ready_worker_stays(self):
        self.age(13)
        self.pool.slots["p1"].ready = False
        self.assertIsNone(self.pool.replace_worn())

    def test_the_use_of_a_process_is_read(self):
        cpu, committed = self.reader(os.getpid())
        if os.name == "nt":
            self.assertGreater(cpu, 0.0)
            self.assertGreater(committed, 1 << 20)


if __name__ == "__main__":
    unittest.main()
