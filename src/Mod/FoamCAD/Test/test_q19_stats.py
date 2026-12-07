# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2183: the Q19 deceleration verdict is noise-aware and still catches a linear leak."""
import os
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import q19_stats  # noqa: E402


class DecelerationTests(unittest.TestCase):
    def test_linear_leak_fails_even_with_noise(self):
        rng = random.Random(1)
        ys = [3.0 * i + rng.uniform(-0.3, 0.3) for i in range(30)]
        self.assertFalse(q19_stats.decelerates(ys[:10], ys[-10:], 0.75))

    def test_filling_heap_passes(self):
        ys, y = [], 0.0
        for i in range(30):
            y += 8.0 * (0.9 ** i)
            ys.append(y)
        self.assertTrue(q19_stats.decelerates(ys[:10], ys[-10:], 0.75))

    def test_the_recorded_borderline_ratio_passes(self):
        # BUG-2183 shape: late/early = 0.751 with noise of the size seen on the airliner.
        zig = [3.0 * v for v in (1, -1, -1, 1, 1, -1, -1, 1)]  # zero-slope noise, so the slopes stay exact
        early = [3.09 * i + zig[i] for i in range(8)]
        late = [100 + 2.32 * i - zig[i] for i in range(8)]
        self.assertAlmostEqual(q19_stats.slope(late) / q19_stats.slope(early), 0.751, places=2)
        self.assertTrue(q19_stats.decelerates(early, late, 0.75))

    def test_noiseless_series_keeps_the_exact_bar(self):
        early = [3.0 * i for i in range(8)]
        self.assertTrue(q19_stats.decelerates(early, [2.2 * i for i in range(8)], 0.75))
        self.assertFalse(q19_stats.decelerates(early, [2.3 * i for i in range(8)], 0.75))

    def test_flat_early_series_is_not_a_leak(self):
        self.assertTrue(q19_stats.decelerates([5.0] * 6, [1.0 * i for i in range(6)], 0.75))

    def test_slope_matches_known_line(self):
        self.assertAlmostEqual(q19_stats.slope([1, 3, 5, 7]), 2.0)
        self.assertEqual(q19_stats.slope([4.0]), 0.0)


# BUG-2482: 1J's 72-cycle airliner soak on build 2 (Plan/artifacts/plan-021-20261111/1J/b2475): the check's private
# bytes per cycle (lean72.priv, MiB) and the pymalloc arenas allocated (lean72.series column 2).  It passed 27/0 as a
# 'plateau' (early +4.77, late +1.63 MiB/cycle) while private bytes went 199 -> 401 MiB.
LEAN72_PRIVATE = [199, 190, 215, 232, 194, 242, 246, 249, 258, 264, 227, 270, 272, 237, 287, 292, 292, 286, 301, 300,
                  306, 308, 311, 312, 320, 322, 326, 312, 304, 344, 340, 340, 342, 343, 342, 354, 333, 352, 352, 354,
                  326, 360, 362, 364, 360, 368, 368, 372, 354, 367, 373, 377, 374, 380, 381, 384, 364, 388, 390, 381,
                  389, 389, 390, 398, 393, 395, 398, 404, 409, 408, 396, 401]
LEAN72_ARENAS = [48, 55, 61, 67, 70, 77, 79, 83, 85, 88, 91, 96, 98, 103, 106, 109, 110, 114, 117, 120, 124, 127, 131,
                 132, 136, 138, 141, 144, 146, 150, 153, 155, 156, 158, 159, 161, 162, 163, 163, 166, 166, 166, 167,
                 169, 171, 173, 175, 177, 178, 177, 179, 181, 183, 185, 185, 187, 189, 191, 190, 192, 192, 194, 194,
                 195, 195, 198, 199, 200, 203, 205, 206, 208]
WARMUP = 2


class RetentionVerdictTests(unittest.TestCase):
    def test_lean72_fails(self):
        ys = LEAN72_PRIVATE[WARMUP:]
        third = len(ys) // 3
        self.assertTrue(q19_stats.decelerates(ys[:third], ys[-third:], 0.75), "the old rule let it off")
        verdict = q19_stats.retention(ys)
        self.assertTrue(verdict["flagged"])
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["disposition"], "")
        self.assertIn("over the plateau bound", verdict["reason"])
        self.assertGreater(verdict["late"], 3 * q19_stats.LATE_SLOPE_MAX_MIB_PER_CYCLE)

    def test_lean72_arenas_fail_on_their_own(self):
        self.assertFalse(q19_stats.retention([float(a) for a in LEAN72_ARENAS[WARMUP:]], 0.5, None)["ok"])

    def test_flat_series_passes(self):
        rng = random.Random(2)
        ys = [200.0 + rng.uniform(-8.0, 8.0) for _ in range(70)]  # lean72-sized noise, no growth
        verdict = q19_stats.retention(ys, arenas_mib=[48.0] * 70)
        self.assertTrue(verdict["ok"])
        self.assertEqual(verdict["disposition"], "not flagged")

    def test_a_real_plateau_passes_and_growing_arenas_take_it_back(self):
        rng = random.Random(3)
        ys = [200.0 + 150.0 * (1 - 0.85 ** i) + rng.uniform(-2.0, 2.0) for i in range(70)]  # fills, then flat
        verdict = q19_stats.retention(ys, arenas_mib=[60.0] * 70)
        self.assertTrue(verdict["flagged"])
        self.assertEqual((verdict["ok"], verdict["disposition"]), (True, "plateau"))
        verdict = q19_stats.retention(ys, arenas_mib=[float(a) for a in LEAN72_ARENAS[WARMUP:]])
        self.assertFalse(verdict["ok"])
        self.assertIn("arenas", verdict["reason"])

    def test_a_flagged_short_run_cannot_claim_a_plateau(self):
        verdict = q19_stats.retention(LEAN72_PRIVATE[WARMUP:WARMUP + 8])  # the 8-cycle run that flipped on noise
        self.assertFalse(verdict["ok"])
        self.assertIn("cannot show a plateau", verdict["reason"])

    def test_arena_count_is_read_from_the_malloc_stats(self):
        text = ("# arenas allocated total           =                  212\n"
                "# arenas allocated current         =                  208\n"
                "208 arenas * 1048576 bytes/arena     =          218,103,808\n")
        self.assertEqual(q19_stats.parse_mallocstats(text), (208, 208.0, q19_stats.PYMALLOC))
        self.assertIsNone(q19_stats.parse_mallocstats("nothing here"))
        live = q19_stats.pymalloc_arenas()
        self.assertTrue(live is None or live[1] > 0)

    @unittest.skipUnless(sys.platform == "win32", "the C FILE route is the Windows path")
    def test_every_reading_counts_arenas_not_only_the_first(self):
        """BUG-4455: the R29 soak read 274 MiB once and 0.0 ever after; every sample must see the arenas."""
        readings = [q19_stats.pymalloc_arenas() for _ in range(3)]
        self.assertTrue(all(r is not None and r[0] >= 1 and r[1] > 0 for r in readings), readings)
        self.assertIn("arenas allocated current", q19_stats._mallocstats_to_file())


#: BUG-4456: the idle ERE-3 q19 airliner run (QRUN-20261203-ERE3/BUG-1591/q19-partial.json), cycles 3-24.
ERE3_HANDLES = [1623, 1621, 1621, 1621, 1621, 1623, 1623, 1623, 1623, 1633, 1633, 1633, 1633, 1631, 1633, 1633, 1633,
                1633, 1633, 1632, 1633, 1635]
ERE3_THREADS = [50, 49, 49, 49, 49, 50, 50, 51, 51, 53, 53, 53, 53, 52, 52, 52, 53, 53, 53, 53, 53, 54]


#: BUG-4456/4491 (lane Q): lead-PC q19 airliner, 60 cycles (STEP11-20261130/LANE-Q/probe60_series-partial.json).
LANEQ_HANDLES = [1916, 1914, 1914, 1912, 1912, 1912, 1912, 1912, 1912, 1912, 1912, 1912, 1924, 1924, 1924, 1924, 1924,
                 1920, 1920, 1920, 1920, 1922, 1922, 1922, 1922, 1922, 1930, 1930, 1930, 1930, 1930, 1928, 1932, 1932,
                 1932, 1932, 1932, 1928, 1928, 1932, 1932, 1932, 1932, 1932, 1927, 1928, 1928, 1928, 1928, 1928, 1928,
                 1928, 1932, 1932, 1932, 1932, 1932, 1928, 1928, 1928]
LANEQ_THREADS = [84, 84, 84, 83, 83, 83, 83, 83, 83, 83, 83, 83, 85, 85, 85, 85, 85, 84, 84, 84, 84, 85, 85, 85, 85, 85,
                 87, 87, 87, 87, 87, 86, 87, 87, 87, 87, 87, 86, 86, 87, 87, 87, 87, 87, 86, 86, 86, 86, 86, 86, 86, 86,
                 87, 87, 87, 87, 87, 86, 86, 86]
#: merge-35 replay, lead PC, 26 cycles (STEP11-20261130/MERGE35-REPLAY/q19_series-partial.json).
MERGE35_HANDLES = [1926, 1924, 1921, 1921, 1919, 1919, 1919, 1919, 1919, 1919, 1919, 1921, 1921, 1921, 1923, 1923, 1923,
                   1923, 1923, 1927, 1927, 1927, 1927, 1927, 1929, 1929]


#: lane Q second probe (LANE-Q/probe60b.jsonl): handles, threads and live COM workers (start in combase.dll).
PROBE_B_HANDLES = [2816, 2814, 2811, 2811, 2809, 2809, 2809, 2809, 2809, 2809, 2809, 2811, 2811, 2819, 2819, 2819, 2819,
                   2819, 2823, 2823, 2823, 2823, 2825, 2825, 2825, 2825, 2829, 2829, 2829, 2829, 2829, 2825, 2829, 2829,
                   2829, 2829, 2829, 2825, 2825, 2826, 2830, 2830, 2830, 2830, 2830, 2830, 2830, 2830, 2830, 2830, 2826,
                   2826, 2826, 2826, 2830, 2830, 2830, 2830, 2830, 2830]
PROBE_B_THREADS = [117, 116, 116, 116, 115, 115, 115, 115, 115, 115, 115, 116, 116, 117, 117, 117, 117, 117, 118, 118,
                   118, 118, 119, 119, 119, 119, 120, 120, 120, 120, 120, 119, 120, 120, 120, 120, 120, 119, 119, 119,
                   120, 120, 120, 120, 120, 120, 120, 120, 120, 120, 119, 119, 119, 119, 120, 120, 120, 120, 120, 120]
PROBE_B_COM = [1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 0, 1, 1, 1,
               1, 1, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1]


class ComWorkerRegressorTests(unittest.TestCase):
    """BUG-4456 (lane Q): the COM worker's 0/1 toggle (1 thread, 4 handles) is taken out of the late slope; a
    per-cycle leak is not."""

    def test_the_toggle_alone_is_no_slope(self):
        toggle = [1] * 2 + [0] * 7 + [1] * 5
        b, se = q19_stats.slope_se_given([2826 + 4 * t for t in toggle], toggle)
        self.assertAlmostEqual(b, 0.0)
        self.assertGreater(q19_stats.slope_se([2826 + 4 * t for t in toggle])[0], 0.1)  # the plain slope is fooled

    def test_without_a_varying_transient_it_is_the_plain_slope(self):
        ys = [1, 2, 2, 3, 5, 5, 6]
        self.assertEqual(q19_stats.slope_se_given(ys, None), q19_stats.slope_se(ys))
        self.assertEqual(q19_stats.slope_se_given(ys, [1] * 7), q19_stats.slope_se(ys))

    def test_the_recorded_probe_passes_at_44_and_60(self):
        for ys, bar in ((PROBE_B_HANDLES, max(5, 0.02 * PROBE_B_HANDLES[2])), (PROBE_B_THREADS, 5)):
            for n in (44, 60):
                verdict = q19_stats.counter_growth(ys[2:n], 0.1, bar, PROBE_B_COM[2:n])
                self.assertTrue(verdict["ok"], (n, verdict))

    def test_a_leak_after_the_fill_still_fails_with_the_toggle(self):
        for every in (4, 8):
            leak = [h + max(0, i - 27) // every for i, h in enumerate(PROBE_B_HANDLES)]
            verdict = q19_stats.counter_growth(leak[2:44], 0.1, 10_000, PROBE_B_COM[2:44])
            self.assertFalse(verdict["ok"], (every, verdict))
            self.assertIn("still grows", verdict["reason"])

    def test_the_q19_check_feeds_the_com_count_to_handles_and_threads(self):
        source = (Path(__file__).resolve().parent / "q19_workload_gui_check.py").read_text(encoding="utf-8")
        self.assertIn("out['com_workers'] = com_workers(tids)", source)
        self.assertIn("com if key in ('handles', 'threads') and None not in com else None", source)
        self.assertIn("GetModuleHandleW('combase.dll')", source)


class CounterGrowthTests(unittest.TestCase):
    """BUG-4456: a pool's one-time step is not a per-cycle leak; a linear leak still fails."""

    def test_the_recorded_step_fails_the_fit_and_its_22_cycles_cannot_show_a_plateau(self):
        verdict = q19_stats.counter_growth(ERE3_HANDLES, 0.1, max(5, 0.02 * ERE3_HANDLES[0]))
        self.assertGreater(verdict["fit"], 0.5)  # the +0.741/cycle the old check failed on
        self.assertFalse(verdict["ok"])
        self.assertIn("needs >= %d after warm-up" % q19_stats.COUNTER_PLATEAU_MIN_CYCLES, verdict["reason"])

    def test_the_same_step_with_a_flat_tail_long_enough_is_a_plateau(self):
        for series in (ERE3_HANDLES + [1633, 1632, 1633, 1633, 1634, 1633] * 4, ERE3_THREADS + [53, 53, 52, 53, 54, 53] * 4):
            verdict = q19_stats.counter_growth(series, 0.1, max(5, 0.02 * series[0]))
            self.assertTrue(verdict["ok"], verdict)  # lane Q: the 42-cycle window may leave the fit under the bar
            self.assertIn(verdict["disposition"], ("plateau", "not flagged"), verdict)

    def test_a_linear_leak_fails_however_long(self):
        rng = random.Random(5)
        series = [1623 + round(0.74 * i + rng.uniform(-1.5, 1.5)) for i in range(50)]
        verdict = q19_stats.counter_growth(series, 0.1, 10_000)
        self.assertFalse(verdict["ok"])
        self.assertIn("still grows", verdict["reason"])

    def test_the_step_bar_always_holds_and_a_flat_series_is_not_flagged(self):
        self.assertIn("grew by 8", q19_stats.counter_growth([50] * 20 + [58] * 20, 0.1, 5)["reason"])
        self.assertEqual(q19_stats.counter_growth([63] * 22, 0.1, 5)["disposition"], "not flagged")

    def test_one_low_sample_at_the_start_is_not_a_step(self):
        """The ERE-3 q19 USER series of lane G run 2 (cycles 3-26): 84 is a one-cycle dip, the series ends 3 above
        the 89 it started at and is flat for its last 14 cycles."""
        user = [84, 89, 89, 90, 89, 90, 90, 90, 91, 87, 92, 92, 91, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92] + [92] * 18
        verdict = q19_stats.counter_growth(user, 0.1, 5)
        self.assertEqual((verdict["step"], verdict["ok"]), (3, True), verdict)
        self.assertIn("grew by 8", q19_stats.counter_growth([84] * 3 + [92] * 21, 0.1, 5)["reason"])

    def test_the_pool_fill_needs_the_long_window(self):
        """BUG-4456/4491 (lane Q, lead PC, LANE-Q/probe60): 60 cycles of the q19 airliner.  Thread-pool workers,
        the recovery worker and a COM worker start up to cycle 27, then the counters stay flat.  A 26-cycle run ends
        inside that fill and is not judged; 44 cycles show the plateau; the merge-35 26-cycle run is not judged."""
        for full, bar in ((LANEQ_HANDLES, max(5, 0.02 * LANEQ_HANDLES[2])), (LANEQ_THREADS, 5)):
            short = q19_stats.counter_growth(full[2:26], 0.1, bar)
            self.assertTrue(short["ok"] or short["disposition"] == "not flagged" or "needs >= 42" in short["reason"],
                            short)
            for n in (44, 60):
                self.assertTrue(q19_stats.counter_growth(full[2:n], 0.1, bar)["ok"], (n, full[2:n]))
        handles = q19_stats.counter_growth(LANEQ_HANDLES[2:26], 0.1, max(5, 0.02 * LANEQ_HANDLES[2]))
        self.assertEqual((handles["ok"], handles["reason"]), (False, "24 cycles cannot show a plateau (needs >= 42 after warm-up)"))
        merge35 = q19_stats.counter_growth(MERGE35_HANDLES[2:], 0.1, max(5, 0.02 * MERGE35_HANDLES[2]))
        self.assertFalse(merge35["ok"])
        self.assertIn("needs >= 42", merge35["reason"])

    def test_a_leak_after_the_fill_still_fails(self):
        """The long window lets nothing grow: one thread every 4 cycles after the lane Q fill still fails."""
        leak = LANEQ_THREADS[:44] + [87 + (i // 4) for i in range(1, 17)]
        verdict = q19_stats.counter_growth(leak[2:], 0.1, 10_000)
        self.assertFalse(verdict["ok"])
        self.assertIn("still grows", verdict["reason"])


class WallLimit(unittest.TestCase):
    """BUG-4345: Q19_GUI_BUDGET_S=840 did not stop the run before gui_evidence's 870 s watchdog (23 of 24 cycles
    of 23-37 s, no verdict)."""

    def test_the_limit_is_the_budget_or_the_watchdog_less_the_margin(self):
        self.assertIsNone(q19_stats.wall_limit_s(None, None))
        self.assertIsNone(q19_stats.wall_limit_s("0", ""))
        self.assertEqual(q19_stats.wall_limit_s("840", None), 840.0)
        self.assertEqual(q19_stats.wall_limit_s("840", "870000"), 870.0 - q19_stats.WATCHDOG_MARGIN_S)
        self.assertEqual(q19_stats.wall_limit_s("600", "870000"), 600.0)
        self.assertEqual(q19_stats.wall_limit_s(None, "870000"), 870.0 - q19_stats.WATCHDOG_MARGIN_S)

    def test_a_cycle_starts_only_when_it_ends_before_the_watchdog(self):
        limit = q19_stats.wall_limit_s("840", "870000")
        cycles = [36.4] * 22 + [37.0]  # run 3's shape: 23 cycles ended near 838 s
        elapsed = sum(cycles)
        self.assertLessEqual(elapsed, 840)  # the old rule (budget not used yet) started cycle 24 here
        self.assertGreater(elapsed + max(cycles), 870)  # ... which the watchdog ended, with no verdict
        self.assertFalse(q19_stats.next_cycle_fits(elapsed, cycles, limit))
        self.assertTrue(q19_stats.next_cycle_fits(300.0, cycles, limit))
        self.assertTrue(q19_stats.next_cycle_fits(10_000.0, [], limit))  # the first cycle always runs
        self.assertTrue(q19_stats.next_cycle_fits(10_000.0, cycles, None))



class DriverFillTests(unittest.TestCase):
    """BUG-4506: write-combined private memory is the GPU driver's; it is judged apart from FoamCAD's own growth."""

    def test_own_series_is_private_minus_write_combined(self):
        own, _ = q19_stats.driver_fill([100.0, 110.0, 121.0], [10, 20, 30])
        self.assertEqual(own, [90.0, 90.0, 91.0])

    def test_ere3_shadow_maps_growing_per_view_fail_but_leave_foamcad_clean(self):
        # c11 on ERE-3's Radeon: 1.5 buffers of 4.066 MiB per closed view, with no plateau over 144 views
        wc = [int(6.1 * i) for i in range(30)]
        private = [300.0 + w + (0.2 if i % 2 else -0.2) for i, w in enumerate(wc)]
        own, fill = q19_stats.driver_fill(private, wc)
        self.assertFalse(fill["ok"])
        self.assertGreater(fill["late"], q19_stats.LATE_SLOPE_MAX_MIB_PER_CYCLE)
        self.assertTrue(q19_stats.retention(own)["ok"])

    def test_a_fill_that_stops_is_a_fixed_cost_per_process(self):
        # lead PC NVIDIA shape: most of the shadow-map buffers come with the first views, then none
        wc = [min(80, 20 * i) for i in range(30)]
        _, fill = q19_stats.driver_fill([400.0 + w for w in wc], wc)
        self.assertTrue(fill["ok"])
        self.assertEqual(fill["disposition"], "plateau")

    def test_a_flat_fill_is_not_flagged(self):
        _, fill = q19_stats.driver_fill([400.0] * 10, [64] * 10)
        self.assertEqual(fill["disposition"], "not flagged")

if __name__ == "__main__":
    unittest.main()
