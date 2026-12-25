# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1594: long OCCT operations get fewer workers on a busy machine."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import occt_threads as ot  # noqa: E402


class ThreadsForLoad(unittest.TestCase):
    def test_idle_or_unknown_keeps_the_budget(self):
        self.assertEqual(ot.threads_for_load(None, 8), 8)
        self.assertEqual(ot.threads_for_load(0.1, 8), 8)

    def test_busy_halves_then_floors_at_two(self):
        self.assertEqual(ot.threads_for_load(0.6, 8), 4)
        self.assertEqual(ot.threads_for_load(0.95, 8), 2)
        self.assertEqual(ot.threads_for_load(0.95, 4), 2)

    def test_small_budgets_are_not_raised(self):
        self.assertEqual(ot.threads_for_load(0.95, 2), 2)
        self.assertEqual(ot.threads_for_load(0.95, 1), 1)

    def test_load_limited_restores_the_pool(self):
        calls = []
        real = ot.cap_occt_threads
        ot.cap_occt_threads = lambda n=None: calls.append(n) or n
        try:
            with ot.load_limited(busy=0.95):
                calls.append("inside")
            self.assertEqual(calls[1], "inside") if len(calls) > 1 else None
            self.assertEqual(len(calls), 3)  # cap, inside, restore
            with ot.load_limited(busy=0.0):
                pass
            self.assertEqual(len(calls), 3)  # idle: the pool is left alone
        finally:
            ot.cap_occt_threads = real

    def test_a_loaded_thicken_leaves_the_worker_count_as_it_was(self):
        """BUG-4775: 32 logical processors, a share of 4 (or none applied): never raised, and the same count after."""
        calls = []

        def cap(count=None):
            calls.append(count)
            ot._APPLIED = count
            return count

        with mock.patch.object(ot.os, "cpu_count", lambda: 32), mock.patch.object(ot, "cap_occt_threads", cap), \
                mock.patch.dict(ot.os.environ), mock.patch.object(ot, "_APPLIED", None):
            ot.os.environ.pop(ot.ENV, None)
            for applied, in_use in ((None, 8), (4, 4)):
                for busy in (0.6, 0.95):
                    ot._APPLIED = applied
                    calls.clear()
                    self.assertEqual(ot.worker_count(), in_use)
                    with ot.load_limited(busy=busy):
                        self.assertLess(ot.worker_count(), in_use)
                    self.assertEqual(ot.worker_count(), in_use)
                    self.assertLessEqual(max(calls), in_use)

    def test_the_override_wins_over_a_tasks_share(self):
        """BUG-4774: FOAMCAD_OCCT_THREADS reaches a pool worker and beats the share its task came with."""
        with mock.patch.object(ot, "cap_occt_threads", lambda count=None: count), mock.patch.dict(ot.os.environ):
            ot.os.environ.pop(ot.ENV, None)
            self.assertEqual(ot.cap_for_task(4), 4)
            ot.os.environ[ot.ENV] = "6"
            self.assertIsNone(ot.cap_for_task(4))    # None: `requested_threads` reads the override
            self.assertEqual(ot.requested_threads(None), 6)


if __name__ == "__main__":
    unittest.main()
