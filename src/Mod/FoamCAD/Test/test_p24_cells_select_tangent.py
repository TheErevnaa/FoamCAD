# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane CELLS, P24-W4CELLS-004: Select Tangent from an edge.

Live finding (W4/CELLS/live/minibar-r1): the mini toolbar (and the viewport menu's Edge > Select submenu) offers
Tangent for a picked edge, but the command only took a seed face and refused with "select a seed face", so the
selection stayed the one edge. It now grows an edge pick to its tangent edge chain (fillet_suite.tangent_chain).
"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

SOURCE = (HERE.parent / "Gui" / "commands.py").read_text(encoding="utf-8")


def _rule():
    start = SOURCE.index("def tangent_seed_kind(")
    end = SOURCE.index("\n\n\n", start)
    scope = {}
    exec(compile(SOURCE[start:end], "commands.py", "exec"), scope)  # noqa: S102 - our own pure function
    return scope["tangent_seed_kind"]


class SelectTangentSeedTests(unittest.TestCase):
    def test_faces_win_then_edges(self):
        kind = _rule()
        self.assertEqual(kind([3], [(object(), [1])]), "face")
        self.assertEqual(kind([], [(object(), [1])]), "edge")
        self.assertEqual(kind([], []), "")

    def test_the_command_grows_an_edge_pick(self):
        start = SOURCE.index("class SelectTangent(_SelectByIntent):")
        body = SOURCE[start:start + 1200]
        self.assertIn("def Activated(self)", body)
        self.assertIn("_select_tangent_edges(obj, edges", body)
        helper = SOURCE[SOURCE.index("def _select_tangent_edges("):start]
        self.assertIn("tangent_chain(obj.Shape, edges)", helper)


if __name__ == "__main__":
    unittest.main()
