# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4457: the p5 sketch drag check paces its pointer sweep with a real event loop, not QTest.qWait.

QTest.qWait sleeps between event passes, so a queued solver result or redraw posted during a sleep waits for it and the
measured frame gap is the harness's, not the application's (ERE-3: threaded gap p95 34.9-36.1 ms under qWait, 31.0-32.8
under an event loop on the same build)."""
import ast
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "p5_sketch_drag_gui_check.py"


def _function(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node):
    return [ast.unparse(c.func) for c in ast.walk(node) if isinstance(c, ast.Call)]


class DragPacing(unittest.TestCase):
    def setUp(self):
        self.tree = ast.parse(CHECK.read_text(encoding="utf-8"))

    def test_sweep_loop_uses_the_event_loop_pump(self):
        loop = next(n for n in ast.walk(_function(self.tree, "drag_phase")) if isinstance(n, ast.While))
        calls = _calls(loop)
        self.assertIn("pump_events", calls)
        self.assertFalse([c for c in calls if c.endswith("qWait")], calls)

    def test_pump_runs_a_qeventloop_on_a_precise_timer(self):
        calls = _calls(_function(self.tree, "pump_events"))
        self.assertIn("QtCore.QEventLoop", calls)
        self.assertIn("loop.exec", calls)
        self.assertIn("timer.setTimerType", calls)
        self.assertNotIn("time.sleep", calls)


if __name__ == "__main__":
    unittest.main()
