# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2530, plain CPython: a pending worker-pool sync ack does not keep a closed document's executor alive.

The application pool keeps every request's callback until the worker answers. A sync ack callback that held the
executor kept its scheduler and the document's Facade alive for up to about 5 s after the document closed (SOAK r1
`held_probe5.txt`: "PoolExecutor._send_plan.<locals>.<lambda>" pending, "live facades 1" 0.5 s after close)."""
import gc
import os
import sys
import tempfile
import types
import unittest
import weakref

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)
if os.path.join(_MODULE, "Test") not in sys.path:
    sys.path.insert(0, os.path.join(_MODULE, "Test"))

from test_prime_preview import _Plan, executor  # noqa: E402


class WeakSyncAck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.held = []          # the application pool: it outlives every document's executor

    def make(self):
        ex = executor(self.tmp.name)
        ex.pool.send = lambda name, msg, callback, *a: self.held.append(callback)
        return ex

    def test_a_pending_sync_ack_does_not_keep_the_executor_alive(self):
        ex = self.make()
        ex._send_plan("p0", _Plan())
        self.assertTrue(callable(self.held[-1]))
        ref = weakref.ref(ex)
        del ex
        gc.collect()
        self.assertIsNone(ref(), "the pool's pending ack callback keeps the closed document's executor alive")
        self.held[-1]({"kind": "ok"})          # the late reply is dropped quietly

    def test_a_pending_settle_ack_does_not_keep_the_executor_alive(self):
        ex = self.make()
        ex.master.root_digest = lambda: "r"
        ex.send_settle(types.SimpleNamespace(handle="p0"), types.SimpleNamespace(to_seq=5), 5)
        ref = weakref.ref(ex)
        del ex
        gc.collect()
        self.assertIsNone(ref())
        self.held[-1]({"kind": "ok"})

    def test_an_ack_waiting_in_the_event_queue_does_not_keep_the_executor_alive(self):
        """BUG-5052: it was posted while the document closed and waited behind the close's one collection."""
        ex = self.make()
        queue = []
        ex.scheduler.post = queue.append
        ex._send_plan("p0", _Plan())
        self.held[-1]({"kind": "ok"})
        self.assertEqual(len(queue), 1)
        ref = weakref.ref(ex)
        del ex
        gc.collect()
        self.assertIsNone(ref(), "the queued ack keeps the closed document's executor alive")
        queue[0]()                              # its turn comes: dropped quietly

    def test_an_ack_for_a_live_executor_is_still_posted_and_handled(self):
        ex = self.make()
        seen = []
        ex._ack = lambda name, plan, reply: seen.append((name, reply))
        ex._send_plan("p0", _Plan())
        self.held[-1]("reply")
        for fn in ex.admits:
            fn()
        self.assertEqual(seen, [("p0", "reply")])


if __name__ == "__main__":
    unittest.main()
