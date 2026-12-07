# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1594: long OCCT operations get fewer workers on a busy machine."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
