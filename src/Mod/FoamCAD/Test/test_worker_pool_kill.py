# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2245: work sent to a slot between `kill` and the process being reaped goes to the replacement worker, not to
the dying one (which answered `WorkerGone`, a spurious 'crashed' for the next op after a cancel)."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Host import worker_pool as wp  # noqa: E402


class _Transport:
    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)
        return len(self.sent)

    def prepare(self, msg, lane=None):   # BUG-4537: the pool writes on its sender thread
        return len(self.sent) + 1, lambda: self.sent.append(msg)


class KillWindow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pool = wp.WorkerPool(self.tmp.name, sys.executable, Path(self.tmp.name), {}, 1,
                                  memory_bytes=1 << 30, enforce_os_limits=False)
        self.slot = self.pool.slots["p0"]
        self.slot.alive = self.slot.ready = True
        self.slot.transport = _Transport()
        self.slot.cancellation = wp.Cancellation()
        self.spawned = []
        self.pool._spawn = lambda slot: self.spawned.append(slot.name)   # no real process in a unit test

    def test_work_sent_after_kill_survives_the_death(self):
        replies = []
        self.pool.kill("p0")
        self.pool.send("p0", "next-task", replies.append)
        self.assertEqual(self.slot.transport.sent, [])             # never written to the doomed process
        self.pool._ended(self.slot, self.slot.generation, "tok", None, None, {}, 1)
        self.assertEqual(replies, [])                              # not failed with WorkerGone
        self.assertEqual([m for m, _cb, _lane in self.slot.outbox], ["next-task"])
        self.assertEqual(self.spawned, ["p0"])

    def test_pending_work_still_fails_and_normal_send_still_writes(self):
        got = []
        self.pool.send("p0", "a", got.append)
        deadline = time.monotonic() + 5.0
        while not self.slot.transport.sent and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(self.slot.transport.sent, ["a"])
        self.pool.kill("p0")
        self.pool._ended(self.slot, self.slot.generation, "tok", None, None, {}, 1)
        self.assertEqual(len(got), 1)
        self.assertIsInstance(got[0], wp.WorkerGone)

    def test_carried_work_fails_when_no_replacement_comes(self):
        got = []
        self.slot.disabled = True
        self.pool.kill("p0")
        self.pool.send("p0", "x", got.append)
        self.pool._ended(self.slot, self.slot.generation, "tok", None, None, {}, 1)
        self.assertEqual(len(got), 1)
        self.assertIsInstance(got[0], wp.WorkerGone)

    def test_a_worker_stopped_with_the_kernel_says_so_and_is_not_tried_again(self):
        """BUG-5121: a crashed worker's task is sent again, and a thick solid without end would run once more."""
        import types

        from foamcad.sched.pool_executor import PoolExecutor

        for code, again in ((wp.KERNEL_STOP_EXIT, False), (1, True)):
            got, reports = [], []
            self.slot.pending = {1: got.append}
            outcome = types.SimpleNamespace(state="failed", detail="worker exited", returncode=code)
            self.pool._ended(self.slot, self.slot.generation, "tok", outcome, None, {}, 1)
            executor = types.SimpleNamespace(
                busy={}, master=types.SimpleNamespace(replicas={"p0": types.SimpleNamespace(acked_seq=1)}),
                scheduler=types.SimpleNamespace(on_report=lambda _task, report: reports.append(report)))
            PoolExecutor._reply(executor, "t1", "p0", got[0])
            self.assertEqual((reports[0].kind, reports[0].retriable), ("crashed", again))
            self.assertEqual("found no answer for a wall or an offset within 120 s" in reports[0].detail, not again)


if __name__ == "__main__":
    unittest.main()
