# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: the interaction contract's judge and tool list (Test/harness/contract.py), without FoamCAD."""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import contract as c  # noqa: E402


class JudgeTest(unittest.TestCase):
    def test_click_outside(self):
        # The owner's D9 decision: an empty-canvas click commits one undo step and the tool stays armed.
        ok = {"accepted": True, "committed": True, "undo_delta": 1, "tool_open": True}
        self.assertEqual(c.judge("C03_click_canvas", ok), "PASS")
        self.assertEqual(c.judge("C03_click_canvas", dict(ok, committed=False, undo_delta=0)), "FAIL")
        self.assertEqual(c.judge("C03_click_canvas", dict(ok, tool_open=False)), "FAIL")

    def test_enter_and_esc(self):
        self.assertEqual(c.judge("C07_enter_field", {"undo_delta": 1}), "PASS")
        self.assertEqual(c.judge("C07_enter_field", {"undo_delta": 0}), "FAIL")
        esc = {"presses": 1, "undo_delta": 0, "closed": True, "preview_left": False}
        self.assertEqual(c.judge("C10_esc", esc), "PASS")
        self.assertEqual(c.judge("C10_esc", dict(esc, presses=3)), "FAIL")
        self.assertEqual(c.outcome("C10_esc", dict(esc, presses=3)), "3 press(es), 0 undo")

    def test_invalid_needs_a_reason(self):
        obs = {"refused": True, "last_valid_kept": True, "reason_shown": False, "committed": False}
        self.assertEqual(c.judge("C11_invalid", obs), "FAIL")
        self.assertEqual(c.judge("C11_invalid", dict(obs, reason_shown=True)), "PASS")

    def test_buttons_and_states(self):
        self.assertEqual(c.judge("C12_buttons", {"buttons": ["Done", "Cancel"]}), "PASS")
        self.assertEqual(c.judge("C12_buttons", {"buttons": ["Create"]}), "FAIL")
        self.assertEqual(c.judge("C01_click_other_field", {"na": True}), "N/A")
        self.assertEqual(c.judge("C01_click_other_field", {"error": "x"}), "NOT-RUN")

    def test_after_commit_against_pull(self):
        self.assertEqual(c.judge("C14_after_commit", {"committed": True, "tool_open": True,
                                                      "reference": "stays open"}), "PASS")
        self.assertEqual(c.judge("C14_after_commit", {"committed": True, "tool_open": False,
                                                      "reference": "stays open"}), "FAIL")

    def test_vs_pull(self):
        pull = {"C07_enter_field": "1 undo"}
        self.assertEqual(c.vs_pull("C07_enter_field", {"undo_delta": 1}, pull), "SAME")
        self.assertEqual(c.vs_pull("C07_enter_field", {"undo_delta": 0}, pull), "DIFF")
        self.assertEqual(c.vs_pull("C10_esc", {}, pull), "")


class ToolsTest(unittest.TestCase):
    def test_menu_entries_and_dedupe(self):
        b = lambda label, action, menu=(): NS(label=label, action=action, facade="F." + action, status="",  # noqa: E731
                                              menu=menu)
        spec = [NS(label="Design", workbench="W", groups=[NS(label="Edit", buttons=[
            b("Pull", "Pull", menu=(b("Sub", "Sub"),)), b("Pull again", "Pull")])])]
        tools = c.ribbon_tools(spec)
        self.assertEqual([t["action"] for t in tools], ["Pull", "Sub"])
        self.assertEqual(tools[1]["menu_of"], "Pull")

    def test_gap_and_csv(self):
        rows = [{"tool": "Pull", "item": "C10_esc", "contract": "FAIL", "vs_pull": "REFERENCE"},
                {"tool": "Move", "item": "C10_esc", "contract": "PASS", "vs_pull": "DIFF"}]
        g = c.gap(rows)
        self.assertEqual(g["Move"]["diff_from_pull"], ["C10_esc"])
        self.assertEqual(g["Pull"]["FAIL"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.csv"
            c.write_csv(path, rows)
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 2)


if __name__ == "__main__":
    unittest.main()
