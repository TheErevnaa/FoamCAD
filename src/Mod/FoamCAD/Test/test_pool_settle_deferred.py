# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2240: merges 2..N defer their rewind export to the slot's next dispatch (one export covers them all)."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.replica.messages import ChangeSetMsg  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402


class _Master:
    def __init__(self):
        self.replicas = {"p1": types.SimpleNamespace(acked_seq=5, root_digest="")}
        self.exports = 0

    def settle_message(self, name, result, before, after, trust=False):
        self.exports += 1
        return ChangeSetMsg.make(result.base_seq, 9, 1, 0, b"x")

    def root_digest(self):
        return ""


class _Pool:
    def __init__(self):
        self.sent = []

    def send(self, name, msg, cb):
        self.sent.append((name, msg))


class DeferredSettleTests(unittest.TestCase):
    def setUp(self):
        ex = PoolExecutor.__new__(PoolExecutor)
        ex.master, ex.pool, ex.deferred, ex.verify = _Master(), _Pool(), {}, False
        ex.scheduler = types.SimpleNamespace(post=lambda fn: None)
        self.ex = ex
        self.task = types.SimpleNamespace(handle="p1", extra={"merged": (7, 8)})
        self.report = types.SimpleNamespace(committed=True, changeset=types.SimpleNamespace(base_seq=5))

    def test_later_merge_defers_and_flush_exports_once(self):
        self.ex.settled(self.task, self.report)
        self.assertEqual(self.ex.master.exports, 0)
        self.assertIsNone(self.ex.master.replicas["p1"].acked_seq)
        self.ex._flush_settle("p1")
        self.assertEqual((self.ex.master.exports, len(self.ex.pool.sent)), (1, 1))
        self.assertEqual(self.ex.master.replicas["p1"].acked_seq, 9)
        self.ex._flush_settle("p1")
        self.assertEqual(self.ex.master.exports, 1)

    def test_discard_drops_the_deferred_settle(self):
        self.ex.deferred["p1"] = (self.report.changeset, 7, 8)
        self.ex.master.replicas["p1"].acked_seq = None
        self.ex.discard(self.task, self.report)
        self.assertEqual(self.ex.deferred, {})


if __name__ == "__main__":
    unittest.main()
