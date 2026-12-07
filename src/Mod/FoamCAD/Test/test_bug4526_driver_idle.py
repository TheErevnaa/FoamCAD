# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4526: soak_lifecycle judges the GPU driver's write-combined fill after the driver has had idle time.

On the NVIDIA lead PC the fill grew during a run sampled 60 ms after each cycle, and 20 s of idle returned it below
its start: memory the driver had not yet reclaimed, not memory the closed views hold."""
import ast
import unittest
from pathlib import Path

import q19_stats

SOAK = Path(__file__).with_name("soak_lifecycle_gui_check.py").read_text(encoding="utf-8")


def growing(fit=2.4):
    return {"ok": False, "fit": fit, "late": fit, "disposition": "", "reason": "late slope still grows"}


class DriverFillAfterIdle(unittest.TestCase):
    def test_growth_the_driver_returns_after_idle_passes(self):
        out = q19_stats.driver_fill_after_idle(growing(), 104.0, 64.0, 45)
        self.assertTrue(out["ok"])
        self.assertEqual(out["disposition"], "returned after idle")
        self.assertLess(out["idle_per_round"], 0)

    def test_growth_that_stays_after_idle_still_fails(self):
        # 0.8 MiB per closed view, 3 views per round, still there after the idle: a per-view leak
        out = q19_stats.driver_fill_after_idle(growing(), 100.0, 100.0 + 45 * 2.4, 45)
        self.assertFalse(out["ok"])
        self.assertIn("after 20 s idle still", out["reason"])
        self.assertIn("late slope still grows", out["reason"])

    def test_the_bar_is_per_round(self):
        self.assertTrue(q19_stats.driver_fill_after_idle(growing(), 100.0, 122.0, 45)["ok"])   # +0.49/round
        self.assertFalse(q19_stats.driver_fill_after_idle(growing(), 100.0, 124.0, 45)["ok"])  # +0.53/round

    def test_a_pass_or_a_missing_reading_is_left_alone(self):
        passed = {"ok": True, "fit": 0.1, "late": 0.0, "disposition": "not flagged", "reason": ""}
        self.assertIs(q19_stats.driver_fill_after_idle(passed, 100.0, 300.0, 45), passed)
        fill = growing()
        self.assertIs(q19_stats.driver_fill_after_idle(fill, None, 64.0, 45), fill)
        self.assertIs(q19_stats.driver_fill_after_idle(fill, 104.0, None, 45), fill)
        self.assertIsNone(q19_stats.driver_fill_after_idle(None, 1.0, 1.0, 45))

    def test_the_soak_idles_before_its_first_and_after_its_last_sample(self):
        tree = ast.parse(SOAK)
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        src = ast.get_source_segment(SOAK, main)
        start = src.index('wc_idle["start"] = driver_idle_wc(idle_s)')
        self.assertLess(start, src.index("prev = sample()"))
        self.assertGreater(src.index('wc_idle["end"] = driver_idle_wc(idle_s)'), src.index("for i in range(n):"))
        self.assertIn('driver_fill_after_idle(fill, wc_idle["start"], wc_idle["end"], len(wc_rounds))', src)
        self.assertIn("limit_s - 2 * idle_s", src)


if __name__ == "__main__":
    unittest.main()
