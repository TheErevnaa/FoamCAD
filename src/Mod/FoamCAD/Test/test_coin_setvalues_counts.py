# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3085 (W1-B4): no Python caller passes Coin's multi-field setValues a count larger than the values it gives.

pivy's ``SoMF*.setValues(start, num, seq)`` hands Coin a buffer of ``len(seq)`` values and Coin reads ``num`` of them.
Draft's rectangleTracker passed ``num=50`` with 5 points: Coin read 540 bytes past a 60-byte heap block and, when that
crossed into an unmapped page, faulted in ``Coin4.dll!SoMFVec3f::setValues`` at the start of Draft Stretch (lifeA-1
in verify-ecb46e4c85, AU2 crash-lifeA-r1). Probe: ``Plan/artifacts/plan-024-20261117/W1/B4/probe``.

This reads every ``*.py`` under ``src/Mod`` and checks each ``x.setValues(<int>, <int>, <literal sequence>)``.
Runs without FoamCAD.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parents[2]  # src/Mod


def _sequence_length(node):
    """Number of values in a literal sequence expression (list/tuple literals, `+` and `* <int>` of them), else None."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return len(node.elts)
    if isinstance(node, ast.BinOp):
        left, right = _sequence_length(node.left), _sequence_length(node.right)
        if isinstance(node.op, ast.Add) and left is not None and right is not None:
            return left + right
        if isinstance(node.op, ast.Mult):
            for seq, factor in ((left, node.right), (right, node.left)):
                if seq is not None and isinstance(factor, ast.Constant) and isinstance(factor.value, int):
                    return seq * factor.value
    return None


def overreads(source, name="<source>"):
    """(line, count, values) of every setValues call whose literal count exceeds its literal values."""
    found = []
    for node in ast.walk(ast.parse(source, name)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setValues" and len(node.args) == 3):
            continue
        count = node.args[1]
        if not (isinstance(count, ast.Constant) and isinstance(count.value, int)):
            continue
        values = _sequence_length(node.args[2])
        if values is not None and count.value > values:
            found.append((node.lineno, count.value, values))
    return found


class CoinSetValuesCounts(unittest.TestCase):
    def test_detector_sees_the_draft_tracker_pattern(self):
        self.assertEqual(overreads("c.point.setValues(0, 50, [[0, 0, 0], [2, 0, 0], [0, 0, 0]])"), [(1, 50, 3)])
        self.assertEqual(overreads("c.point.setValues(0, 50, [[0, 0, 0]] * 50)"), [])
        self.assertEqual(overreads("c.point.setValues(0, 5, [[1, 2, 3]] + [[0, 0, 0]] * 4)"), [])
        self.assertEqual(overreads("c.point.setValues(0, n, pts)"), [])

    def test_draft_rectangle_and_polygon_trackers(self):
        path = MOD / "Draft" / "draftguitools" / "gui_trackers.py"
        self.assertEqual(overreads(path.read_text(encoding="utf-8"), str(path)), [])

    def test_no_python_module_overreads(self):
        bad = []
        for path in sorted(MOD.rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            if ".setValues(" not in text:
                continue
            try:
                hits = overreads(text, str(path))
            except SyntaxError:
                continue
            bad += ["%s:%d count %d, %d values" % (path.relative_to(MOD), *hit) for hit in hits]
        self.assertEqual(bad, [], "setValues counts beyond the values given (Coin reads past the buffer)")


if __name__ == "__main__":
    unittest.main()
