# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-20: the budget harness's verdict logic (plain CPython, no FoamCAD).

Proves the rules the M4 gate depends on: a number above its limit is a MISS, missing or too few
samples are never a PASS, a limit is the plan's number, and the gate is met only when every gated
budget passes.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))
import budget_harness as h  # noqa: E402


class StatisticsTest(unittest.TestCase):
    def test_nearest_rank_percentile(self):
        data = list(range(1, 101))
        self.assertEqual(h.percentile(data, 0.95), 95)
        self.assertEqual(h.percentile(data, 0.99), 99)
        self.assertEqual(h.percentile([5.0], 0.99), 5.0)
        self.assertIsNone(h.percentile([], 0.5))

    def test_small_sample_p99_is_the_max(self):
        self.assertEqual(h.percentile([1, 2, 3, 400], 0.99), 400)


class JudgeTest(unittest.TestCase):
    def test_plan_numbers_are_frozen(self):
        limits = {b.id: b.limit for b in h.BUDGETS}
        self.assertEqual(limits["click.p95"], 100.0)
        self.assertEqual(limits["click.p99"], 200.0)
        self.assertEqual(limits["popup.p95"], 150.0)
        self.assertEqual(limits["preview.light.p95"], 150.0)
        self.assertEqual(limits["preview.heavy.pending"], 250.0)
        self.assertEqual(limits["frame.p95"], 33.3)
        self.assertEqual(limits["cancel.ack"], 250.0)
        self.assertEqual(limits["cancel.discard"], 2000.0)
        self.assertEqual(limits["autosave.main_thread"], 100.0)
        self.assertEqual(limits["newdoc.warm"], 1000.0)
        self.assertEqual(limits["scale.1000.exact"], 15000.0)
        self.assertEqual(limits["scale.1000.light"], 10000.0)
        self.assertEqual(limits["scale.10000.light"], 60000.0)

    def test_over_limit_is_a_miss(self):
        budget = h.BY_ID["click.p95"]
        verdict, value = h.judge(budget, [50.0] * 29 + [101.0] * 3)
        self.assertEqual(verdict, h.MISS)
        self.assertEqual(value, 101.0)

    def test_at_limit_passes(self):
        verdict, _ = h.judge(h.BY_ID["click.p95"], [100.0] * 30)
        self.assertEqual(verdict, h.PASS)

    def test_too_few_samples_is_never_a_pass(self):
        verdict, _ = h.judge(h.BY_ID["click.p95"], [1.0] * 5)
        self.assertEqual(verdict, h.INSUFFICIENT)
        verdict, value = h.judge(h.BY_ID["click.p95"], [])
        self.assertEqual((verdict, value), (h.NOT_MEASURED, None))

    def test_count_budget_needs_zero(self):
        stalls = h.BY_ID["stall.routine"]
        self.assertEqual(h.judge(stalls, [0.0])[0], h.PASS)
        self.assertEqual(h.judge(stalls, [2.0])[0], h.MISS)
        self.assertEqual(h.judge(h.BY_ID["popup.wrong_target"], [0.0] * 10)[0], h.PASS)
        self.assertEqual(h.judge(h.BY_ID["popup.wrong_target"], [0.0] * 9 + [1.0])[0], h.MISS)

    def test_report_only_budget_never_passes_or_misses(self):
        self.assertEqual(h.judge(h.BY_ID["scale.10000.memory"], [900.0])[0], h.REPORT)
        self.assertEqual(h.judge(h.BY_ID["scale.10000.memory"], [])[0], h.NOT_MEASURED)


class RecorderTest(unittest.TestCase):
    def _all_pass(self):
        rec = h.Recorder()
        for budget in h.BUDGETS:
            if budget.op == "none":
                rec.add(budget.id, [1.0] * budget.min_samples)
            elif budget.op == "==":
                rec.add(budget.id, [0.0] * budget.min_samples)
            else:
                rec.add(budget.id, [budget.limit * 0.5] * budget.min_samples)
        return rec

    def test_gate_met_only_when_all_gated_pass(self):
        record = self._all_pass().record({}, "abc")
        self.assertTrue(record["gate"]["met"], record["gate"])

    def test_one_miss_fails_the_gate(self):
        rec = self._all_pass()
        rec.samples["frame.p95"] = [50.0] * 30
        record = rec.record({}, "abc")
        self.assertFalse(record["gate"]["met"])
        self.assertIn("frame.p95", record["gate"]["not_passing"])
        self.assertEqual(record["metrics"]["frame.p95"]["verdict"], h.MISS)

    def test_unmeasured_metric_fails_the_gate_with_its_reason(self):
        rec = self._all_pass()
        del rec.samples["preview.heavy.pending"]
        rec.not_measured("preview.heavy.pending", "no pending indicator")
        record = rec.record({}, "abc")
        row = record["metrics"]["preview.heavy.pending"]
        self.assertEqual(row["verdict"], h.NOT_MEASURED)
        self.assertEqual(row["reason"], "no pending indicator")
        self.assertFalse(record["gate"]["met"])

    def test_raw_samples_are_kept(self):
        rec = h.Recorder()
        rec.add("newdoc.warm", [900, 1300, 800, 700, 650])
        row = rec.record({}, "abc")["metrics"]["newdoc.warm"]
        self.assertEqual(row["samples"], [900.0, 1300.0, 800.0, 700.0, 650.0])
        self.assertEqual(row["verdict"], h.MISS)  # the max (1300 ms) is over 1 s
        self.assertEqual(row["value"], 1300.0)

    def test_unknown_id_is_an_error(self):
        with self.assertRaises(KeyError):
            h.Recorder().add("nope", 1.0)

    def test_markdown_renders(self):
        text = h.render_markdown(self._all_pass().record({"tier_note": "x"}, "abc"))
        self.assertIn("M4 gate: **MET**", text)


class MergeTest(unittest.TestCase):
    def test_two_sessions_combine_samples_and_event_lists(self):
        a, b = h.Recorder(), h.Recorder()
        a.add("click.p95", [10.0] * 20, events=[1])
        b.add("click.p95", [20.0] * 20, events=[2])
        merged = h.Recorder()
        merged.merge_state(a.to_state())
        merged.merge_state(b.to_state())
        row = merged.record({}, "s")["metrics"]["click.p95"]
        self.assertEqual(row["n"], 40)
        self.assertEqual(row["context"]["events"], [1, 2])
        self.assertEqual(row["verdict"], h.PASS)


class RegressionTest(unittest.TestCase):
    def _record(self, value):
        rec = h.Recorder()
        rec.add("newdoc.warm", [value] * 5)
        return rec.record({}, "s")

    def test_fewer_than_five_runs_is_insufficient(self):
        out = h.regression([self._record(500)] * 4, self._record(900), ids=["newdoc.warm"])
        self.assertEqual(out["newdoc.warm"]["verdict"], h.INSUFFICIENT)

    def test_over_ten_percent_is_investigated(self):
        out = h.regression([self._record(500)] * 5, self._record(560), ids=["newdoc.warm"])
        self.assertEqual(out["newdoc.warm"]["verdict"], "INVESTIGATE")
        out = h.regression([self._record(500)] * 5, self._record(540), ids=["newdoc.warm"])
        self.assertEqual(out["newdoc.warm"]["verdict"], h.PASS)


class AttributionTest(unittest.TestCase):
    EVIDENCE = {"process": [{"n": "pid_1_luid_0x00000000_0x000166bd_phys_0", "mb": 90.0},
                            {"n": "pid_1_luid_0x00000000_0x0001779c_phys_0", "mb": 0}],
                "adapters": [{"n": "luid_0x00000000_0x000166bd_phys_0", "mb": 876.0},
                             {"n": "luid_0x00000000_0x0001779c_phys_0", "mb": 438.0}]}

    def test_process_on_the_nvidia_adapter_is_discrete(self):
        out = h.attribute_render_gpu(self.EVIDENCE, {"used_mb": 812.0})
        self.assertEqual(out["renders_on"], "discrete")

    def test_process_on_the_other_adapter_is_not(self):
        evidence = {"process": [{"n": "pid_1_luid_0x00000000_0x0001779c_phys_0", "mb": 50.0}],
                    "adapters": self.EVIDENCE["adapters"]}
        self.assertTrue(h.attribute_render_gpu(evidence, {"used_mb": 812.0})["renders_on"].startswith("other"))

    def test_no_reading_fails_safe(self):
        self.assertEqual(h.attribute_render_gpu(self.EVIDENCE, {})["renders_on"], "unknown")
        self.assertEqual(h.attribute_render_gpu({"process": [], "adapters": []}, {"used_mb": 1})["renders_on"], "unknown")
        self.assertEqual(h.attribute_render_gpu(self.EVIDENCE, {"used_mb": 9000.0})["renders_on"], "unknown")


class GpuTest(unittest.TestCase):
    def test_classes(self):
        self.assertEqual(h.classify_gpu("NVIDIA RTX A4500/PCIe/SSE2"), "discrete")
        self.assertEqual(h.classify_gpu("AMD Radeon(TM) Graphics"), "integrated")
        self.assertEqual(h.classify_gpu("AMD Radeon RX 7800 XT"), "discrete")
        self.assertEqual(h.classify_gpu("Intel(R) UHD Graphics"), "integrated")
        self.assertEqual(h.classify_gpu("llvmpipe"), "software")
        self.assertEqual(h.classify_gpu(""), "unknown")


if __name__ == "__main__":
    unittest.main()
