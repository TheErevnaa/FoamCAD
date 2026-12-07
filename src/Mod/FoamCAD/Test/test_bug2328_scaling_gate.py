# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4517: the BUG-2328 growth gate measures the product's work, not how busy the machine was.

bug2328_scaling_check compares the mean block cost of the last quarter with the first. Timed with the wall
clock, it read 2.06 (bar 2.0) in the full ``run_checks --jobs 4`` run and passed alone: the two ends of one run
saw different load. CPU work alone (``_native.cpu_cost``) read 2.14 at merge 27: a busy spell slows the same
commands in cycles too. The check now divides each quarter's mean block cost by the median cost of a fixed reference
loop timed beside it, runs the workload in three fresh processes and takes each quarter's lowest cost. Same
statistic (means), same bar.
"""
import ast
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from _native import (cpu_cost, load_normalised_quarters, min_of_runs_growth, quarter_growth,  # noqa: E402
                     reference_work)


def _work(n=300000):
    total = 0
    for i in range(n):
        total += i * i
    return total


class CpuCost(unittest.TestCase):
    def test_waiting_for_the_cpu_is_not_counted(self):
        start = cpu_cost()
        _work()
        worked = cpu_cost() - start
        start = cpu_cost()
        time.sleep(0.3)  # a process that is not running: what waiting for a busy core looks like to it
        waited = cpu_cost() - start
        self.assertGreater(worked, 0)
        self.assertLess(waited, worked / 4)

    def test_resolves_less_than_one_command(self):
        """A ~1 ms piece of work registers; a 15.6 ms clock tick (GetProcessTimes) would mostly read 0."""
        readings = []
        for _ in range(20):
            start = cpu_cost()
            _work(10000)
            readings.append(cpu_cost() - start)
        self.assertTrue(all(r >= 0 for r in readings))
        self.assertGreaterEqual(sum(1 for r in readings if r > 0), 18, readings)

    def test_the_same_work_costs_about_the_same(self):
        costs = []
        for _ in range(5):
            start = cpu_cost()
            _work()
            costs.append(cpu_cost() - start)
        costs.sort()
        self.assertLess(costs[2] / costs[0], 2.0, costs)  # the median is within 2x of the cheapest


class QuarterGrowth(unittest.TestCase):
    def test_flat_cost_reads_one(self):
        self.assertEqual(quarter_growth([5.0] * 40), (5.0, 5.0, 1.0))

    def test_linear_growth_is_caught(self):
        blocks = [1.0 + 3.0 * b / 99 for b in range(100)]  # 1 -> 4 over the run
        first, last, ratio = quarter_growth(blocks)
        self.assertGreater(ratio, 2.0)

    def test_an_occasional_expensive_block_still_counts(self):
        """Means, not medians: one block in ten that turns 15x dearer late in the run fails the 2.0 bar."""
        blocks = [1.0] * 100
        for b in range(75, 100, 10):
            blocks[b] = 15.0
        self.assertGreater(quarter_growth(blocks)[2], 2.0)

    def test_short_runs_use_one_block_per_quarter(self):
        self.assertEqual(quarter_growth([2.0, 9.0, 4.0]), (2.0, 4.0, 2.0))


class ReferenceWork(unittest.TestCase):
    def test_the_same_work_costs_about_the_same(self):
        costs = []
        for _ in range(5):
            start = cpu_cost()
            reference_work()
            costs.append(cpu_cost() - start)
        costs.sort()
        self.assertGreater(costs[0], 0)
        self.assertLess(costs[2] / costs[0], 2.0, costs)


def _run(n=100, growth=1.0, clock=None, spell=None, ref=10.0):
    """Block costs growing linearly by *growth* over the run, the reference cost beside each block, and optional
    machine effects: *clock* (from, factor) slows blocks and reference alike, *spell* (from, factor) only the blocks."""
    blocks = [1.0 + (growth - 1.0) * b / (n - 1) for b in range(n)]
    refs = [ref] * n
    for start, factor in [clock] if clock else []:
        for b in range(start, n):
            blocks[b] *= factor
            refs[b] *= factor
    for start, factor in [spell] if spell else []:
        for b in range(start, n):
            blocks[b] *= factor
    return blocks, refs


class LoadNormalisedQuarters(unittest.TestCase):
    def test_a_steady_machine_gives_quarter_growth(self):
        blocks, refs = _run(growth=1.8)
        first, last = load_normalised_quarters(blocks, refs)
        self.assertAlmostEqual(last / first, quarter_growth(blocks)[2])

    def test_a_slower_clock_in_the_last_quarter_cancels(self):
        steady = load_normalised_quarters(*_run(growth=1.5))
        slowed = load_normalised_quarters(*_run(growth=1.5, clock=(75, 1.6)))
        self.assertAlmostEqual(slowed[1] / slowed[0], steady[1] / steady[0])
        self.assertGreater(quarter_growth(_run(growth=1.5, clock=(75, 1.6))[0])[2], 2.0)  # the old judge failed it

    def test_one_slow_reference_does_not_move_the_quarter(self):
        blocks, refs = _run(growth=1.5)
        refs[90] *= 20
        first, last = load_normalised_quarters(blocks, refs)
        self.assertAlmostEqual(last / first, quarter_growth(blocks)[2])


class MinOfRunsGrowth(unittest.TestCase):
    def test_a_load_spell_in_one_run_does_not_reach_the_verdict(self):
        runs = [load_normalised_quarters(*_run(growth=1.6)), load_normalised_quarters(*_run(growth=1.6)),
                load_normalised_quarters(*_run(growth=1.6, spell=(70, 1.5)))]
        self.assertGreater(runs[2][1] / runs[2][0], 2.0)
        self.assertAlmostEqual(min_of_runs_growth(runs)[2], runs[0][1] / runs[0][0])

    def test_growth_in_the_code_fails_in_every_run(self):
        runs = [load_normalised_quarters(*_run(growth=3.0, clock=(c, 1.3))) for c in (0, 50, 99)]
        self.assertGreater(min_of_runs_growth(runs)[2], 2.0)

    def test_an_occasional_expensive_block_in_every_run_still_counts(self):
        """Means within each run: one block in ten that turns 15x dearer late in the run fails the 2.0 bar."""
        runs = []
        for offset in range(3):
            blocks, refs = _run()
            for b in range(75 + offset, 100, 10):
                blocks[b] = 15.0
            runs.append(load_normalised_quarters(blocks, refs))
        self.assertGreater(min_of_runs_growth(runs)[2], 2.0)


class CheckJudgesThisWay(unittest.TestCase):
    def test_the_gate_compares_the_lowest_normalised_quarters_at_the_same_bar(self):
        source = (HERE / "bug2328_scaling_check.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        checks = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                  and getattr(node.func, "id", None) == "check" and isinstance(node.args[0], ast.Compare)]
        self.assertEqual(len(checks), 1)
        self.assertEqual(ast.unparse(checks[0].args[0]), "ratio <= RATIO_MAX")
        self.assertIn('RATIO_MAX = float(os.environ.get("RATIO_MAX", "2.0"))', source)
        self.assertIn('REPS = int(os.environ.get("REPS", "3"))', source)
        self.assertIn("costs.append(cpu_cost() - c)", source)
        self.assertIn("refs.append(cpu_cost() - r)", source)
        self.assertIn('min_of_runs_growth([load_normalised_quarters(r["cost"], r["ref"]) for r in rs])', source)

    def test_judged_warm(self):
        """BUG-4528: the first sketch's one-off cost (about ten blocks) held the first quarter up and hid a 2.2x
        growth; each run builds WARM untimed blocks of both workloads before the timed ones."""
        source = (HERE / "bug2328_scaling_check.py").read_text(encoding="utf-8")
        self.assertIn('WARM = int(os.environ.get("WARM", "3"))', source)
        run_once = next(node for node in ast.walk(ast.parse(source))
                        if isinstance(node, ast.FunctionDef) and node.name == "run_once")
        body = ast.unparse(run_once)
        self.assertLess(body.index("scenario(kind, WARM)"), body.index("json.dump"))


if __name__ == "__main__":
    unittest.main()
