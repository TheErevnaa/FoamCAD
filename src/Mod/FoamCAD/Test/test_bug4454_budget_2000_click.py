# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4454: w3_budget_gui_check had no 2000-body click metric, so BUG-1673's 2000-body click p95 never reached the
budget table (QRUN-20261203-ERE3 measured the clicks in extras only). Plain CPython."""
import ast
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE / "Distribution"))
import budget_harness as h  # noqa: E402

CHECK = MODULE / "Test" / "w3_budget_gui_check.py"


def _select_budgets():
    tree = ast.parse(CHECK.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "SELECT_BUDGETS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("SELECT_BUDGETS not found")


class Budget2000ClickTests(unittest.TestCase):
    def test_both_2000_fixtures_have_a_click_budget_judged_like_the_10k_one(self):
        ten_k = h.BY_ID["scale.10000.select"]
        for budget_id in ("scale.2000.light.select", "scale.2000.exact.select"):
            budget = h.BY_ID[budget_id]
            self.assertEqual((budget.stat, budget.op, budget.limit, budget.unit), (ten_k.stat, ten_k.op, ten_k.limit, "ms"))
            self.assertFalse(budget.gated, "not a row of the PLAN-015 table: it must not change the M4 gate")
            self.assertIn("BUG-1673", budget.plan)

    def test_the_ere3_numbers_are_misses_and_too_few_samples_never_pass(self):
        budget = h.BY_ID["scale.2000.light.select"]
        self.assertEqual(h.judge(budget, [150.0] * 22 + [207.7, 207.7])[0], h.MISS)  # p95 207.7 ms (ERE-3 extras)
        self.assertEqual(h.judge(budget, [40.0] * 24)[0], h.PASS)
        self.assertEqual(h.judge(budget, [40.0] * 5)[0], h.INSUFFICIENT)
        self.assertEqual(h.judge(budget, [])[0], h.NOT_MEASURED)

    def test_the_gate_ignores_the_new_rows(self):
        metrics = {"scale.2000.light.select": {"gated": False, "verdict": h.MISS},
                   "scale.2000.exact.select": {"gated": False, "verdict": h.NOT_MEASURED},
                   "click.p95": {"gated": True, "verdict": h.PASS}}
        self.assertNotIn("scale.2000.light.select", h.gate(metrics).get("failing", []))
        self.assertNotIn("scale.2000.exact.select", h.gate(metrics).get("failing", []))

    def test_the_scale_click_records_the_2000_budgets(self):
        select = _select_budgets()
        self.assertEqual(select["2000.lightweight"], "scale.2000.light.select")
        self.assertEqual(select["2000.exact"], "scale.2000.exact.select")
        for budget_id in select.values():
            self.assertIn(budget_id, h.BY_ID)
        source = CHECK.read_text(encoding="utf-8")
        scale_click = source[source.index('phase("scale-click")'):source.index('phase("scale-autosave")')]
        self.assertIn("select_id = SELECT_BUDGETS.get(key)", scale_click)
        self.assertIn("rec.add(select_id, clicks,", scale_click)
        self.assertIn('rec.add("scale.10000.select", clicks,', scale_click)  # unchanged, recorded once
        self.assertIn('key != "10000.lightweight"', scale_click)
        self.assertIn("FOAMCAD_W3B_SIZES=2000:lightweight,2000:exact", source)


if __name__ == "__main__":
    unittest.main()
