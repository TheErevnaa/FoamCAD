# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for register rows that had no check (PLAN-021 R1 closure). Plain CPython, source-level.

- BUG-455: Auto-Prep's length fields are plain mm number fields. A "length"/"angle" field (or a number field with a
  handle_scale) gets an in-canvas drag handle, and that handle was the ghost drawn over the view.
- BUG-1740: the critical campaign's verify_commit polls up to 3 s for the panel to close instead of one fixed 250 ms
  wait, so a slow close is not reported as a failed commit.
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == name]


class AutoPrepFieldsHaveNoHandle(unittest.TestCase):
    def test_no_auto_prep_field_draws_a_canvas_handle(self):
        tree = ast.parse((ROOT / "Gui" / "commands_autoprep.py").read_text(encoding="utf-8"))
        fields = _calls(tree, "OptionField")
        self.assertGreater(len(fields), 5)
        for call in fields:
            key = ast.literal_eval(call.args[0])
            kind = ast.literal_eval(call.args[2]) if len(call.args) > 2 else "length"  # OptionField's default
            for keyword in call.keywords:
                if keyword.arg == "kind":
                    kind = ast.literal_eval(keyword.value)
                if keyword.arg == "handle_scale":
                    self.assertEqual(ast.literal_eval(keyword.value), 0.0, key)
            self.assertNotIn(kind, ("length", "angle"), "%s would get an in-canvas drag handle" % key)


class VerifyCommitPollsForTheClose(unittest.TestCase):
    def test_panel_close_is_polled_for_at_least_three_seconds(self):
        tree = ast.parse((ROOT / "Distribution" / "critical_campaign.py").read_text(encoding="utf-8"))
        verify = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "verify_commit")
        waits = [c for c in ast.walk(verify) if isinstance(c, ast.Call)
                 and getattr(c.func, "attr", None) == "wait_for" and len(c.args) >= 2]
        timeouts = [ast.literal_eval(c.args[1]) for c in waits if isinstance(c.args[1], ast.Constant)]
        self.assertTrue(timeouts and max(timeouts) >= 3.0, timeouts)
        sleeps = [c for c in ast.walk(verify) if isinstance(c, ast.Call) and getattr(c.func, "attr", None) in
                  ("sleep", "qWait")]
        self.assertEqual(sleeps, [], "a fixed wait is back in verify_commit")


if __name__ == "__main__":
    unittest.main()
