# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2219 (b): keep-warm forwards the worker's change set instead of re-exporting it on the owner thread.

After a merge that the master applied on top of the task's own base (`before == base_seq`), a replica still at that
base is brought in step with the producing worker's bytes plus a seq handover (`Hello(adopt, expect_seq)`), with no
`exportChangeSet`. Any later master change, or a replica elsewhere, falls back to the export. Fakes: replica_fakes.
"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.replica import LoopbackTransport, ReplicaMaster, ReplicaWorker, messages  # noqa: E402
from replica_fakes import FakeApi, FakeDoc, content  # noqa: E402


class KeepWarmForwardTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.doc = FakeDoc()
        rng = random.Random(7)
        for i in range(30):
            self.doc.random_op(rng, i)
        self.master = ReplicaMaster(self.doc, self.api, verify=True)
        self.producer = ReplicaWorker(self.api, verify_digest=True)
        self.other = ReplicaWorker(self.api, verify_digest=True)
        self.master.attach("p", LoopbackTransport(self.producer))
        self.master.attach("o", LoopbackTransport(self.other))
        self.base = self.doc.seq

    def _merge_a_task(self):
        """What a routed task does: the producer edits its replica, exports from the base, the master merges it."""
        rng = random.Random(11)
        for i in range(5):
            self.producer.doc.random_op(rng, 500 + i)
        payload, _info = self.api.export(self.producer.doc, self.base)
        result = messages.TaskResult.make(self.base, payload, 1, 0)
        _info, before, after = self.master.apply_result("p", result)
        self.assertEqual(before, self.base)
        return after

    def _send(self, plan):
        reply = None
        for msg in plan.messages:
            reply = self.other.handle(messages.from_wire(*messages.to_wire(msg)))
        return reply

    def test_a_replica_at_the_base_is_warmed_without_an_export(self):
        after = self._merge_a_task()
        exports = self.api.exports
        plan = self.master.plan_sync("o")
        self.assertEqual(plan.kind, "forward")
        self.assertEqual(self.api.exports, exports, "keep-warm re-exported on the owner thread")
        self.assertTrue(self.master.note_ack("o", plan, self._send(plan)))
        self.assertEqual(self.other.seq(), after)
        self.assertEqual(content(self.other.doc), content(self.doc))
        self.assertEqual(self.other.root_digest(), self.master.root_digest())

    def test_a_master_change_after_the_merge_falls_back_to_the_export(self):
        self._merge_a_task()
        self.doc.random_op(random.Random(3), 900)      # e.g. rebind_proxies, or the next commit
        exports = self.api.exports
        plan = self.master.plan_sync("o")
        self.assertEqual(plan.kind, "delta")
        self.assertEqual(self.api.exports, exports + 1)
        self.assertTrue(self.master.note_ack("o", plan, self._send(plan)))
        self.assertEqual(content(self.other.doc), content(self.doc))

    def test_the_seq_handover_refuses_a_replica_the_change_set_did_not_reach(self):
        self._merge_a_task()
        plan = self.master.plan_sync("o")
        hello = plan.messages[-1]
        self.assertGreaterEqual(hello.expect_seq, 0)
        reply = self.other.handle(hello)                 # the change set never arrived
        self.assertIsInstance(reply, messages.ResyncRequest)
        self.assertEqual(self.other.seq(), self.base)
        self.assertFalse(self.master.note_ack("o", plan, reply))


if __name__ == "__main__":
    unittest.main()
