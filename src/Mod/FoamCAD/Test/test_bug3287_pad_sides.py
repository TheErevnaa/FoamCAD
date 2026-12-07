# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3287: the Pad Symmetric rows of p24_w2b_labels_gui_check prove the Symmetric end condition.

The old row passed whenever two opposite handles stood along the normal, which Two Sides shows too (6-E verify r2:
the Symmetric choice failed and the handle rows after it passed). ``pad_sides`` reads the End box, the handles'
fields, mirror flags and shares, and where each handle stands. It is taken from the check's own source (the check
runs its session when imported).
"""

import ast
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "p24_w2b_labels_gui_check.py"


def _load():
    tree = ast.parse(CHECK.read_text(encoding="utf-8"))
    keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "pad_sides")
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "PAD_SIDES" for t in n.targets))]
    scope = {}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(CHECK), "exec"), scope)  # noqa: S102
    return scope["pad_sides"]


def handle(name, mirror, share, z):
    return {"name": name, "mirror": mirror, "share": share, "point": [10.0, -50.0, z]}


TWO_SIDES = [handle("length", False, 1.0, 1.0), handle("length2", False, 1.0, -2.0)]
SYMMETRIC = [handle("length", False, 0.5, 1.0), handle("length", True, 0.5, -1.0)]
# 6-E verify r2: the choice stayed on Two Sides and length was set to 2 (length2 kept 2)
STUCK_ON_TWO_SIDES = [handle("length", False, 1.0, 2.0), handle("length2", False, 1.0, -2.0)]


class PadSidesTest(unittest.TestCase):
    def setUp(self):
        self.pad_sides = _load()

    def test_each_end_condition_passes_with_its_own_handles(self):
        self.assertEqual(self.pad_sides("Two Sides", "Two Sides", TWO_SIDES), "")
        self.assertEqual(self.pad_sides("Symmetric", "Symmetric", SYMMETRIC), "")

    def test_symmetric_fails_when_the_choice_stayed_on_two_sides(self):
        self.assertIn("End box", self.pad_sides("Symmetric", "Two Sides", STUCK_ON_TWO_SIDES))
        # even if the box were read wrong, the handles give it away
        self.assertIn("handles", self.pad_sides("Symmetric", "Symmetric", STUCK_ON_TWO_SIDES))

    def test_symmetric_fails_when_a_handle_stands_at_the_whole_length(self):
        moved = [SYMMETRIC[0], handle("length", True, 0.5, -2.0)]
        self.assertIn("want z = -1", self.pad_sides("Symmetric", "Symmetric", moved))

    def test_a_handle_without_a_point_fails(self):
        self.assertTrue(self.pad_sides("Two Sides", "Two Sides", [TWO_SIDES[0], dict(TWO_SIDES[1], point=None)]))


if __name__ == "__main__":
    unittest.main()
