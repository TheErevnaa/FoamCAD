# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-319: the 450-cycle THICKEN MCP soak, ported to this tree (Test/thicken_mcp_soak.py). These tests cover its
verdict (a server death or a short run always fails; the old green / red growth rates fall on either side of the
bar), its process and commit readings, and that run_checks never picks it up. Plain CPython."""
import importlib.util
import os
import sys
import unittest
from pathlib import Path

SOAK = Path(__file__).resolve().parent / "thicken_mcp_soak.py"


def _load():
    spec = importlib.util.spec_from_file_location("bug319_soak_under_test", SOAK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not the run name: main() does not run
    return module


def _readings(start_mb, per_cycle, cycles=300, handles=207, every=10):
    rows = [{"cycle": c, "private_mb": start_mb + per_cycle * c, "handles": handles} for c in range(0, cycles, every)]
    rows.append({"cycle": cycles - 1, "private_mb": start_mb + per_cycle * (cycles - 1), "handles": handles})
    return rows


#: BUG-319: private MB of the server on idle ERE-3, lane G run 2 (450 cycles, sampled every 10 and at 449).
ERE3_450 = [99.64, 153.72, 156.43, 160.27, 162.91, 169.11, 173.19, 137.54, 179.88, 180.68, 179.27, 182.18, 184.82,
            190.5, 148.28, 197.23, 198.33, 193.9, 173.38, 200.03, 201.81, 162.32, 208.06, 207.44, 209.95, 209.91, 210.5,
            210.1, 212.28, 212.17, 214.87, 218.13, 215.76, 217.83, 218.16, 219.45, 220.98, 220.2, 221.4, 222.38, 222.67,
            223.65, 223.88, 224.53, 226.59, 201.31]


def _ere3_readings():
    cycles = list(range(0, 450, 10)) + [449]
    return [{"cycle": c, "private_mb": mb, "handles": 213} for c, mb in zip(cycles, ERE3_450)]


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.soak = _load()

    def test_commit_that_levels_off_passes_on_its_late_third_and_the_early_slope_is_only_noted(self):
        """Lead ruling 2026-12-04: the late third decides; the early slope (0.20 > bar) is a note."""
        got = self.soak.verdict(450, 450, True, True, _ere3_readings())
        self.assertEqual((got["status"], got["judged_from_cycle"]), ("PASS", 300), got)
        self.assertAlmostEqual(got["growth_mb_per_cycle"], 0.07, delta=0.01)
        self.assertGreater(got["early_mb_per_cycle_to_300"], self.soak.GROWTH_MB_PER_CYCLE)

    def test_a_steady_leak_over_450_cycles_still_fails(self):
        got = self.soak.verdict(450, 450, True, True, _readings(100.0, 0.2, cycles=450))
        self.assertEqual(got["status"], "FAIL", got)
        self.assertAlmostEqual(got["growth_mb_per_cycle"], 0.2, places=3)

    def test_one_low_last_sample_does_not_decide_the_slope(self):
        rows = _readings(100.0, 0.2, cycles=450)
        rows[-1]["private_mb"] -= 30.0
        self.assertEqual(self.soak.verdict(450, 450, True, True, rows)["status"], "FAIL")

    def test_the_green_rate_passes_and_the_red_rate_fails(self):
        green = self.soak.verdict(300, 300, True, True, _readings(53.0, 0.096))
        self.assertEqual(green["status"], "PASS", green)
        self.assertAlmostEqual(green["growth_mb_per_cycle"], 0.096, places=3)
        red = self.soak.verdict(300, 300, True, True, _readings(54.0, 0.36))
        self.assertEqual(red["status"], "FAIL", red)

    def test_a_death_a_short_run_or_a_failed_cycle_fails(self):
        rows = _readings(53.0, 0.05)
        self.assertEqual(self.soak.verdict(300, 256, False, True, rows[:26])["status"], "FAIL")
        self.assertEqual(self.soak.verdict(300, 300, False, True, rows)["status"], "FAIL")
        self.assertEqual(self.soak.verdict(300, 300, True, False, rows)["status"], "FAIL")
        died = self.soak.verdict(300, 0, False, True, [])
        self.assertEqual((died["status"], died["private_growth_mb_after_warmup"]), ("FAIL", None))

    def test_handle_growth_over_the_limit_fails(self):
        rows = _readings(53.0, 0.05)
        rows[-1]["handles"] += self.soak.HANDLE_LIMIT + 1
        self.assertEqual(self.soak.verdict(300, 300, True, True, rows)["status"], "FAIL")

    def test_the_old_variants_and_warm_up_are_kept(self):
        self.assertEqual([v[0] for v in self.soak.VARIANTS], ["1/0", "1/1", "2/-0.5", "rev 1/0.5"])
        self.assertEqual(self.soak.WARM_CYCLE, 10)


@unittest.skipUnless(sys.platform == "win32", "Windows process counters")
class ReadingTests(unittest.TestCase):
    def test_this_process_and_the_commit_headroom_are_read(self):
        soak = _load()
        stats = soak.proc_stats(os.getpid())
        self.assertGreater(stats["private_mb"], 1.0)
        self.assertGreater(stats["handles"], 0)
        self.assertIsNone(soak.proc_stats(0))
        self.assertGreater(soak.commit_headroom_gb(), 0.0)


class PlacementTests(unittest.TestCase):
    def test_listed_and_never_run_by_run_checks(self):
        self.assertFalse(SOAK.name.endswith("_check.py"))  # run_checks globs *_check.py
        source = SOAK.read_text(encoding="utf-8")
        self.assertIn('("DOC.HISTORY.UNDO", {})', source)
        self.assertIn('"server_alive_at_end"', source)
        cmake = (SOAK.parents[1] / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("Test/thicken_mcp_soak.py", cmake)
        self.assertIn("Test/test_bug319_thicken_soak.py", cmake)


if __name__ == "__main__":
    unittest.main()
