# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2253, plain CPython: `PoolExecutor` slot claims (the save driver writes from a scheduler slot, no private
worker process) on a fake pool."""
import os
import sys
import types
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402

ROUTED = types.SimpleNamespace(kind="routed")
PREVIEW = types.SimpleNamespace(kind="preview")


class _Plan:
    kind, bytes, cleanup, messages, to_seq = "delta", 0, False, [], 3


class _Master:
    def __init__(self, names):
        self.replicas = {n: types.SimpleNamespace(acked_seq=3) for n in names}
        self.asked = []

    def plan_sync(self, name, allow_snapshot=True):
        self.asked.append((name, allow_snapshot))
        return _Plan() if allow_snapshot or name != "none" else None

    def optimistic(self, name, plan):
        pass


def executor(names=("p0", "p1"), busy=()):
    ex = object.__new__(PoolExecutor)
    slots = {n: types.SimpleNamespace(ready=True, generation=1) for n in names}
    ex.pool = types.SimpleNamespace(usable=lambda: list(names), slots=slots, sent=[], killed=[],
                                    send=lambda *a: ex.pool.sent.append(a), kill=lambda n: ex.pool.killed.append(n))
    ex.busy, ex.preview_slots, ex.claimed, ex.deferred = {n: "t" for n in busy}, [], {}, {}
    ex.seen = {n: 1 for n in names}
    ex.file_synced, ex.sync_log = set(), []
    ex.master = _Master(names)
    admits = []
    ex.scheduler = types.SimpleNamespace(post=lambda fn: admits.append(fn), _admit=lambda: None)
    ex.admits = admits
    return ex


class ClaimTests(unittest.TestCase):
    def test_a_claimed_slot_is_never_given_to_a_task(self):
        ex = executor()
        self.assertEqual(ex.claim_slot("save"), "p0")
        self.assertEqual(ex._free_slot(ROUTED), "p1")
        ex.busy["p1"] = "t"
        self.assertIsNone(ex._free_slot(ROUTED))
        self.assertFalse(ex.can_start(ROUTED))          # waits for the claim, does not crash

    def test_claim_needs_an_idle_ready_unclaimed_slot(self):
        ex = executor(busy=("p0", "p1"))
        self.assertIsNone(ex.claim_slot("save"))
        ex = executor()
        ex.pool.slots["p0"].ready = False
        self.assertEqual(ex.claim_slot("save"), "p1")
        self.assertIsNone(ex.claim_slot("save"))        # p0 is still warming

    def test_claim_avoids_the_preview_warmed_slot(self):
        ex = executor()
        ex.preview_slots = ["p0"]
        self.assertEqual(ex.claim_slot("save"), "p1")

    def test_release_lets_waiting_tasks_go_again(self):
        ex = executor(names=("p0",))
        ex.claim_slot("save")
        self.assertFalse(ex.can_start(ROUTED))
        ex.release_slot("p0")
        self.assertTrue(ex.can_start(ROUTED))
        self.assertEqual(len(ex.admits), 1)             # the scheduler is asked to admit again
        ex.release_slot("p0")                           # idempotent
        self.assertEqual(len(ex.admits), 1)

    def test_every_worker_busy_waits(self):
        # 2D.2a: the busy record is shared by every document's executor, so a full pool means wait, not crash
        ex = executor(busy=("p0", "p1"))
        self.assertFalse(ex.can_start(ROUTED))
        ex.pool.usable = lambda: []
        self.assertTrue(ex.can_start(ROUTED))           # no worker alive: start() reports "no worker available"

    def test_sync_and_abort_need_the_claim(self):
        ex = executor()
        with self.assertRaises(RuntimeError):
            ex.sync_claimed("p0")
        name = ex.claim_slot("save")
        plan = ex.sync_claimed(name)
        self.assertIsNotNone(plan)
        self.assertEqual(ex.master.asked, [("p0", False)])      # a save never snapshots through saveCopy
        ex.abort_claimed("p1")                                   # not ours: ignored
        self.assertEqual(ex.pool.killed, [])
        ex.abort_claimed(name)
        self.assertEqual((ex.pool.killed, ex.master.replicas["p0"].acked_seq), (["p0"], None))

    def test_a_replaced_worker_is_resynced_before_the_save(self):
        ex = executor()
        name = ex.claim_slot("save")
        ex.pool.slots[name].generation = 2
        ex.sync_claimed(name)
        self.assertEqual(ex.seen[name], 2)


class KilledSlotTests(unittest.TestCase):
    """BUG-2267: a slot killed but not yet reaped must not plan a delta/noop from its stale record."""

    def test_sync_of_a_killed_slot_forgets_the_replica_and_expects_the_next_generation(self):
        ex = executor()
        ex.pool.slots["p0"].killed = True
        ex.deferred["p0"] = ("r", 1, 2)
        ex._sync_slot("p0")
        self.assertIsNone(ex.master.replicas["p0"].acked_seq)
        self.assertEqual((ex.seen["p0"], ex.deferred), (2, {}))

    def test_a_killed_slot_cannot_be_claimed(self):
        ex = executor(names=("p0",))
        ex.pool.slots["p0"].killed = True
        self.assertIsNone(ex.claim_slot("save"))

    def test_wait_ready_does_not_count_a_killed_worker(self):
        from Host.worker_pool import WorkerPool
        pool = object.__new__(WorkerPool)
        pool.slots = {"p0": types.SimpleNamespace(ready=True, killed=True, disabled=False)}
        self.assertFalse(pool.wait_ready(0.05))
        pool.slots["p0"].killed = False
        self.assertTrue(pool.wait_ready(0.05))


if __name__ == "__main__":
    unittest.main()
