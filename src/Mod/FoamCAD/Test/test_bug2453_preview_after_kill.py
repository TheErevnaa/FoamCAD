# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2453, plain CPython: after a slow preview's worker is killed for a newer value, the newer value's preview
starts at once on another free worker that holds a copy. It does not wait for the killed worker to be reaped,
respawned and re-copied (which took longer than the p5_slow budget live). Fakes only, no processes."""
import os
import sys
import tempfile
import types
import unittest

_TEST = os.path.dirname(os.path.abspath(__file__))
if _TEST not in sys.path:
    sys.path.insert(0, _TEST)

from test_prime_preview import Later, executor  # noqa: E402


class PreviewAfterKillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()

    def pool_after_a_slow_preview(self):
        """p0 served the previews and is computing a slow one; p1 is idle and holds a current copy (the warmer)."""
        ex = executor(self.tmp.name, names=("p0", "p1"))
        ex.schedule = self.later
        ex.killed = []
        for name in ("p0", "p1"):
            ex.pool.slots[name].killed = False
            ex.master.replicas[name].acked_seq = 4
        ex.pool.kill = lambda name: setattr(ex.pool.slots[name], "killed", True)
        ex.preview_slots = ["p0"]
        ex.busy["p0"] = "t1"
        return ex

    def kill_the_slow_one(self, ex):
        ex.cancel(types.SimpleNamespace(kind="preview", handle="p0", task_id="t1"))
        self.assertTrue(ex.pool.slots["p0"].killed)

    def assert_second_preview_starts_on_p1_now(self, ex):
        second = types.SimpleNamespace(kind="preview")
        self.assertTrue(ex.can_start(second), "the second preview waits (priming %r)" % (list(ex.priming),))
        self.assertEqual(ex.priming, {})                  # no copy of the document is being made for it
        self.assertEqual(ex._free_slot(second), "p1")     # the free worker that holds a copy

    def test_right_after_the_kill(self):
        ex = self.pool_after_a_slow_preview()
        self.kill_the_slow_one(ex)
        self.assert_second_preview_starts_on_p1_now(ex)

    def test_while_the_killed_worker_is_respawning(self):
        ex = self.pool_after_a_slow_preview()
        self.kill_the_slow_one(ex)
        slot = ex.pool.slots["p0"]
        slot.generation, slot.killed, slot.ready = slot.generation + 1, False, False   # reaped, new process starting
        self.assert_second_preview_starts_on_p1_now(ex)

    def test_the_next_preview_stays_on_the_worker_it_used(self):
        ex = self.pool_after_a_slow_preview()
        self.kill_the_slow_one(ex)
        second = types.SimpleNamespace(kind="preview", task_id="t2")
        ex.make_request = lambda task, plan, threads: {"task": task.task_id}   # the request's content is not tested
        ex.start(second, 1)
        self.assertEqual((second.handle, ex.preview_slots[0]), ("p1", "p1"))
        del ex.busy["p1"]                                 # it reported
        self.assertEqual(ex._free_slot(types.SimpleNamespace(kind="preview")), "p1")

    def test_a_busy_warmed_slot_still_holds_previews_back(self):
        """Unchanged (PoolSlotTests): a live warmed slot that is busy makes a preview wait rather than copy elsewhere."""
        ex = self.pool_after_a_slow_preview()
        self.assertFalse(ex.can_start(types.SimpleNamespace(kind="preview")))


if __name__ == "__main__":
    unittest.main()
