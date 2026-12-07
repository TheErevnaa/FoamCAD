# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2621: gui_block_by_tool_check's fixture work is a "blockcheck:fixture" stage, not an untagged GUI block.

The fixture's STEP read (5.2 s) and its 2172-face CenterOfMass search (1.4-2.4 s per row) ran on the GUI thread between
rows and were recorded as GUI blocks. The fixture body now runs inside `stall_monitor.stage("fixture",
"blockcheck:fixture", kind)` and the top-face search runs once per fixture kind. A stall during a row's drive is outside
that stage and stays untagged. Plain CPython: the check's GUI imports are inside its `main`.
"""
import ast
import os
import sys
import unittest
from pathlib import Path

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui.stall_monitor import StallMonitor  # noqa: E402

_PATH = Path(__file__).resolve().parent / "gui_block_by_tool_check.py"
_TREE = ast.parse(_PATH.read_text(encoding="utf-8"))


def _function(name):
    return next(n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name)


def _fixture_stage():
    """The `with stall_monitor.stage(...)` statement in fixture()."""
    for node in ast.walk(_function("fixture")):
        if isinstance(node, ast.With):
            call = node.items[0].context_expr
            if isinstance(call, ast.Call) and ast.unparse(call.func) == "stall_monitor.stage":
                return node, call
    return None, None


def _inside(node, text):
    return any(text in ast.unparse(child) for child in node.body)


class FixtureStageTests(unittest.TestCase):
    def test_fixture_work_runs_in_a_blockcheck_fixture_stage(self):
        stage, call = _fixture_stage()
        self.assertIsNotNone(stage, "fixture() has no stall_monitor.stage block")
        self.assertEqual([ast.literal_eval(a) for a in call.args[:2]], ["fixture", "blockcheck:fixture"])
        for text in ("Part.read(", "CenterOfMass", "doc.recompute()", "return (doc, body"):
            self.assertTrue(_inside(stage, text), text + " is outside the fixture stage")

    def test_infra_laps_are_kept_inside_the_stage(self):
        stage, _call = _fixture_stage()
        for step in ("fixture.build", "fixture.session", "fixture.view", "fixture.faces"):
            self.assertTrue(_inside(stage, "lap('%s'" % step), step)

    def test_top_face_search_is_cached_per_kind(self):
        source = ast.unparse(_function("fixture"))
        self.assertIn("if kind not in top_face:", source)
        guard = next(n for n in ast.walk(_function("fixture"))
                     if isinstance(n, ast.If) and ast.unparse(n.test) == "kind not in top_face")
        self.assertIn("CenterOfMass", ast.unparse(guard))
        self.assertEqual(source.count("CenterOfMass"), 1)

    def test_rows_drive_outside_the_fixture(self):
        # the fixture is never called inside a row's measured Window
        for node in ast.walk(_function("drive_row")):
            if isinstance(node, ast.With) and ast.unparse(node.items[0].context_expr) == "Window()":
                self.assertNotIn("fixture(", ast.unparse(node))


class TaggingTests(unittest.TestCase):
    """What the stage does to stall events (the same StallMonitor the live run uses)."""

    def test_fixture_stall_is_tagged_and_a_row_stall_is_not(self):
        clock = [0.0]
        monitor = StallMonitor(threshold_ms=100, interval_ms=20, clock=lambda: clock[0])
        monitor.observe(0.0)
        clock[0] = 0.01
        monitor.begin("fixture", "blockcheck:fixture", "pavilion")
        clock[0] = 2.0
        monitor.end()
        fixture_event = monitor.observe(2.02)
        monitor.observe(2.04)
        row_event = monitor.observe(3.5)   # a product block while the row drives: no fixture stage open
        self.assertEqual([s["owner"] for s in fixture_event["stages"]], ["blockcheck:fixture"])
        self.assertGreater(row_event["blocked_ms"], 1000)
        self.assertEqual(row_event["stages"], [])
        self.assertFalse(row_event["attributed"])


if __name__ == "__main__":
    unittest.main()
