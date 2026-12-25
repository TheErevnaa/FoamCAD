"""PLAN-019 D1: the core budget formula, the thread split and the per-worker memory cap (plain CPython)."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.compute import budget  # noqa: E402

GIB = 1024 ** 3


class BudgetFormula(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop(budget.ENV, None)

    def tearDown(self):
        os.environ.pop(budget.ENV, None)
        if self._saved is not None:
            os.environ[budget.ENV] = self._saved

    def test_default_is_logical_minus_two_clamped_to_4_8(self):
        self.assertEqual(budget.default_budget(4), 4)
        self.assertEqual(budget.default_budget(6), 4)
        self.assertEqual(budget.default_budget(8), 6)
        self.assertEqual(budget.default_budget(16), 8)
        self.assertEqual(budget.default_budget(32), 8)
        self.assertEqual(budget.default_budget(1), 4)

    def test_explicit_value_is_held_to_4_and_the_machine(self):
        self.assertEqual(budget.clamp_budget(2, 32), 4)
        self.assertEqual(budget.clamp_budget(6, 32), 6)
        self.assertEqual(budget.clamp_budget(24, 32), 24)      # more is allowed on a big machine
        self.assertEqual(budget.clamp_budget(64, 32), 32)
        self.assertEqual(budget.clamp_budget(64, 4), 8)        # but never below the 8 of the default range

    def test_environment_wins_and_zero_means_automatic(self):
        os.environ[budget.ENV] = "6"
        self.assertEqual(budget.core_budget(32), 6)
        os.environ[budget.ENV] = "0"
        self.assertEqual(budget.core_budget(32), 8)
        os.environ[budget.ENV] = "x"
        self.assertEqual(budget.core_budget(6), 4)

    def test_preference_is_used_when_no_environment_value_is_set(self):
        budget.set_preference_reader(lambda: 6)
        try:
            self.assertEqual(budget.core_budget(32), 6)
            budget.set_preference_reader(lambda: 0)
            self.assertEqual(budget.core_budget(32), 8)
            budget.set_preference_reader(lambda: 1 / 0)         # an unreadable store means automatic
            self.assertEqual(budget.core_budget(32), 8)
        finally:
            budget.set_preference_reader(None)

    def test_threads_split_across_running_tasks(self):
        self.assertEqual(budget.threads_for(1, 8), 8)          # alone: the whole budget
        self.assertEqual(budget.threads_for(2, 8), 4)
        self.assertEqual(budget.threads_for(4, 8), 2)
        self.assertEqual(budget.threads_for(64, 8), 1)
        self.assertEqual(budget.threads_for(0, 4), 4)

    def test_shares_of_pool_tasks_add_up_to_the_budget(self):
        """BUG-4808: the count ignored previews and other documents, so two heavy tasks got 8 + 8 threads of 8."""
        for total in (4, 6, 8, 14, 32):
            given = []
            while sum(given) < total:
                given.append(budget.share_beside(sum(given), total))
            self.assertEqual(sum(given), total, given)
            self.assertGreaterEqual(given[0], 4)
        self.assertEqual([budget.share_beside(0, 8), budget.share_beside(4, 8), budget.share_beside(8, 8)], [4, 4, 1])


class MemoryCap(unittest.TestCase):
    def test_base_follows_the_budget_with_a_floor(self):
        self.assertEqual(budget.memory_base(8), 12 * GIB)       # the ring perforation commits at 12 GiB
        self.assertEqual(budget.memory_base(4), 6 * GIB)
        self.assertEqual(budget.memory_base(1), 4 * GIB)

    def test_ring_case_is_no_longer_capped_at_4_25_gib(self):
        # 8 cores on a 128 GiB machine: ~4.25 GiB before (BUG-371), 12 GiB + staged bytes now
        cap = budget.worker_memory_cap(int(0.25 * GIB / 200), budget=8, physical=128 * GIB)
        self.assertGreaterEqual(cap, 12 * GIB)

    def test_cap_grows_with_staged_bytes_and_stops_at_the_ceiling(self):
        small = budget.worker_memory_cap(1 << 20, budget=8, physical=128 * GIB)
        large = budget.worker_memory_cap(64 << 20, budget=8, physical=128 * GIB)
        self.assertLess(small, large)
        self.assertEqual(budget.worker_memory_cap(1 << 40, budget=8, physical=128 * GIB),
                         budget.worker_memory_ceiling(1, 128 * GIB))

    def test_small_machine_is_held_to_a_share_of_physical_memory(self):
        cap = budget.worker_memory_cap(0, budget=4, physical=8 * GIB)
        self.assertLessEqual(cap, int(8 * GIB * budget.WORKER_FRACTION))
        self.assertLess(budget.worker_memory_ceiling(1, 8 * GIB), budget.memory_pool(8 * GIB))

    def test_ceiling_is_shared_by_concurrent_workers(self):
        self.assertEqual(budget.worker_memory_ceiling(2, 64 * GIB), budget.worker_memory_ceiling(1, 64 * GIB) // 2)

    def test_pool_has_a_floor(self):
        self.assertEqual(budget.memory_pool(2 * GIB), 4 * GIB)


class MemoryRefusal(unittest.TestCase):
    def test_hitting_the_cap_is_a_memory_limit_not_a_null_shape(self):
        from Host.offload_launcher import hit_memory_cap, memory_limit_detail
        self.assertTrue(hit_memory_cap(4 * GIB, int(3.9 * GIB), True))
        self.assertFalse(hit_memory_cap(4 * GIB, 1 * GIB, True))          # a Null shape far from the cap stays one
        self.assertFalse(hit_memory_cap(4 * GIB, int(3.9 * GIB), False))  # a successful big job is fine
        text = memory_limit_detail(4 * GIB, int(3.9 * GIB))
        self.assertTrue(text.startswith("Memory limit"))
        self.assertNotIn("Null shape", text)

    def test_a_pool_worker_is_advised_the_setting_that_gives_it_more(self):
        """BUG-4776: more cores start more pool workers on the same memory; the advice said to raise them."""
        from Host.worker_pool import memory_limit_detail
        small = {"physical": 16 * GIB, "logical": 8}
        cap8 = budget.worker_memory_cap(budget=8, running_tasks=4, **{"physical": 16 * GIB})
        cap4 = budget.worker_memory_cap(budget=4, running_tasks=2, **{"physical": 16 * GIB})
        self.assertAlmostEqual(cap8 / GIB, 2.4, 1)
        self.assertAlmostEqual(cap4 / GIB, 4.8, 1)
        at8 = memory_limit_detail(cap8, cap8, **small)
        self.assertIn("computing to 4 ", at8)
        self.assertIn("4.8 GiB", at8)
        self.assertNotIn("Raise the core budget", at8)
        at4 = memory_limit_detail(cap4, cap4, **small)       # nothing gives more: only smaller parts help
        self.assertNotIn("Preferences", at4)
        self.assertIn("smaller parts", at4)
        large = memory_limit_detail(6 * GIB, 6 * GIB, physical=128 * GIB, logical=16)   # here more cores do give more
        self.assertRegex(large, r"computing to (1\d|[89]) ")
        from Host.offload_launcher import memory_limit_detail as offload
        self.assertIn("Raise the core budget", offload(4 * GIB, 4 * GIB))    # one worker at a time: still right


if __name__ == "__main__":
    unittest.main()
