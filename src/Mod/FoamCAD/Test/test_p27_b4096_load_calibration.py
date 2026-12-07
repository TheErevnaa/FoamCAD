"""BUG-4096: the thicken budget test simulates a saturated machine instead of loading it, and its oracle tells a
wall-clock budget (a regression) from a CPU-time one (the product rule) without busy processes.

Plain CPython: the stretched clock of test_thicken_budget_native and the product's Deadline rule."""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_thicken_budget_native import SLOWDOWN, _stretched_wall_clock  # noqa: E402


class StretchedClockTests(unittest.TestCase):
    def test_wall_clocks_run_faster_and_cpu_clocks_do_not(self):
        real_perf, real_cpu = time.perf_counter, time.process_time
        with _stretched_wall_clock(SLOWDOWN):
            # thread_time, not process_time: other threads a full suite leaves running add process CPU time
            # during the sleep (seen 0.19-0.20 s), which says nothing about the stretch.
            w0, m0, t0, c0 = time.perf_counter(), time.monotonic(), time.time(), time.thread_time()
            began = real_perf()
            time.sleep(0.2)  # wall time without CPU time: no load
            real = real_perf() - began
            seen = time.perf_counter() - w0
            self.assertAlmostEqual(seen, SLOWDOWN * real, delta=0.05 * SLOWDOWN)
            self.assertGreater(time.monotonic() - m0, 0.8 * SLOWDOWN * 0.2)
            self.assertGreater(time.time() - t0, 0.8 * SLOWDOWN * 0.2)
            self.assertLess(time.thread_time() - c0, 0.15)
            self.assertIs(time.process_time, real_cpu)
        self.assertIs(time.perf_counter, real_perf)

    def test_a_wall_clock_budget_is_caught_and_the_cpu_budget_is_not(self):
        """The oracle's two sides: a budget read from the wall clock runs out under the stretch, the product's
        CPU-time rule (Deadline: budget clock, wall cap 10x) does not, for the same work."""
        from foamcad.cad import thicken_robust as R

        budget = 0.5
        with _stretched_wall_clock(SLOWDOWN):
            wall_end = time.perf_counter() + budget       # the BUG-331 regression: a wall-clock budget
            deadline = R.Deadline(budget)
            time.sleep(0.2)                               # 1 s of stretched wall time, ~0 CPU time
            self.assertGreater(time.perf_counter(), wall_end)
            self.assertFalse(deadline.expired())


if __name__ == "__main__":
    unittest.main()
