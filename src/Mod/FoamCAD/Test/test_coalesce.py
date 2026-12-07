# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673: a burst of selection notifications refreshes the status bar once."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.coalesce import Coalescer  # noqa: E402


class CoalescerTests(unittest.TestCase):
    def setUp(self):
        self.queue = []
        self.calls = []
        self.c = Coalescer(lambda: self.calls.append(1), self.queue.append)

    def drain(self):
        while self.queue:
            self.queue.pop(0)()

    def test_burst_runs_once(self):
        for _ in range(5):
            self.c.request()
        self.assertEqual(len(self.queue), 1)
        self.drain()
        self.assertEqual((len(self.calls), self.c.requests), (1, 5))

    def test_later_burst_runs_again(self):
        self.c.request(); self.drain(); self.c.request(); self.drain()
        self.assertEqual(len(self.calls), 2)

    def test_flush_runs_now_and_the_scheduled_call_is_a_no_op(self):
        self.c.request(); self.c.flush()
        self.assertEqual(len(self.calls), 1)
        self.drain()
        self.assertEqual(len(self.calls), 1)

    def test_flush_without_request_does_nothing(self):
        self.c.flush()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
