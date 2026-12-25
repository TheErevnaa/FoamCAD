# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2185 (open-r3): the pure parts of bug2185_pavilion_cut_gui_check (per-phase longest GUI turn, turns over the
bar, the verdict with machine-classed turns excused). Plain CPython: the check's GUI imports are inside its `main`."""
import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("bug2185_check_under_test",
                                               Path(__file__).resolve().parent / "bug2185_pavilion_cut_gui_check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

MARKS = [("cut", 0.0), ("undo", 10.0), ("redo", 12.0)]


class PhaseTurnTests(unittest.TestCase):
    def test_longest_turn_per_phase_and_the_running_one(self):
        beats = [0.025, 0.05, 2.55, 2.575, 10.0, 10.3, 12.0, 12.025]
        self.assertEqual(check.phase_turns(beats, MARKS, 13.0), {"cut": 7425.0, "undo": 1700.0, "redo": 975.0})

    def test_a_turn_counts_in_the_phase_it_starts_in(self):
        """2026-12-16: the probe's 1.95 s read started at the last beat of the cut's settle, so it was charged to the
        cut; a beat after the probe mark starts it in the probe phase."""
        marks = [("cut", 0.0), ("probe", 17.0)]
        self.assertEqual(check.phase_turns([16.98, 19.0], marks, 19.1), {"cut": 2020.0, "probe": 100.0})
        self.assertEqual(check.phase_turns([16.98, 17.05, 19.0], marks, 19.1),
                         {"cut": 70.0, "probe": 1950.0})

    def test_turns_over_the_bar(self):
        beats = [0.025, 2.6, 2.625, 10.0]
        self.assertEqual([(ms, phase) for _a, _b, ms, phase in check.turns_over(beats, MARKS, 10.025, 2000.0)],
                         [(2575.0, "cut"), (7375.0, "cut")])


class JudgeTests(unittest.TestCase):
    def row(self, **extra):
        row = {"max_turn_ms": {"cut": 300.0, "undo": 40.0, "redo": 60.0}, "over": [], "status": "COMMITTED",
               "undo_delta": 1, "undone": True, "redone": True, "cut_s": 6.0, "timings": {"worker_total_s": 5.1}}
        row.update(extra)
        return row

    def test_all_pass(self):
        self.assertTrue(all(ok for _l, ok in check.judge(self.row(), 2.0, 8.0)))

    def test_gui_turn_over_the_bar_fails_its_phase(self):
        lines = check.judge(self.row(over=[{"ms": 2350.0, "phase": "cut", "class": "gui"}]), 2.0, 8.0)
        self.assertEqual([ok for _l, ok in lines], [False, True, True, True, True])

    def test_machine_turn_is_excused(self):
        lines = check.judge(self.row(over=[{"ms": 2350.0, "phase": "undo", "class": "machine"}]), 2.0, 8.0)
        self.assertTrue(all(ok for _l, ok in lines))

    def test_the_checks_own_probe_turn_is_not_charged_to_a_phase(self):
        lines = check.judge(self.row(over=[{"ms": 2350.0, "phase": "probe", "class": "gui"}]), 2.0, 8.0)
        self.assertTrue(all(ok for _l, ok in lines))

    def test_phase_bar_and_commit(self):
        lines = dict((label.split(":")[0] + str(i), ok) for i, (label, ok) in
                     enumerate(check.judge(self.row(cut_s=23.6, undo_delta=0), 2.0, 8.0)))
        self.assertFalse(lines["cut3"])   # not committed as one undo step
        self.assertFalse(lines["cut4"])   # 23.6 s against 8 s

    def test_phase_bar_is_the_factor_times_the_kernel(self):
        """Owner decision 2026-12-16: the cut phase is judged against 1.25 x the bare kernel Boolean."""
        self.assertEqual(check.phase_bar(11.6, 1.25), 14.5)
        self.assertIsNone(check.phase_bar(None))
        ok = [ok for _l, ok in check.judge(self.row(cut_s=13.2, kernel_s=11.6, phase_bar_s=14.5))]
        self.assertTrue(all(ok))
        self.assertFalse(check.judge(self.row(cut_s=15.0, kernel_s=11.6, phase_bar_s=14.5))[-1][1])

    def test_no_kernel_measurement_fails_the_bar(self):
        self.assertFalse(check.judge(self.row())[-1][1])

    def test_kernel_output_parsed(self):
        text = "noise\nKERNEL FLOOR {\"runs\": [11.5, 11.8], \"median\": 11.65}\n"
        self.assertEqual(check.parse_kernel(text), 11.65)
        self.assertIsNone(check.parse_kernel("crashed"))

    def test_missing_phase_fails(self):
        lines = check.judge(self.row(max_turn_ms={"cut": 100.0}), 2.0, 8.0)
        self.assertEqual([ok for _l, ok in lines][:3], [True, False, False])


class StallLineTests(unittest.TestCase):
    def test_longest_first_with_stages_and_stack_tail(self):
        events = [{"blocked_ms": 120.0, "at_s": 101.0, "stages": [], "stack": "a\nb"},
                  {"blocked_ms": 2050.0, "at_s": 112.5, "stack": "x\ny\nz",
                   "stages": [{"stage": "adopt.apply", "overlap_ms": 300.0},
                              {"stage": "history_observer._take", "overlap_ms": 1700.0}]}]
        lines = check.stall_lines(events, 100.0, limit=1)
        self.assertEqual(lines, [{"ms": 2050.0, "at_s": 12.5,
                                  "stages": ["history_observer._take 1700.0", "adopt.apply 300.0"],
                                  "stack": ["x", "y", "z"]}])


if __name__ == "__main__":
    unittest.main()
