# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane CELLS, P24-W4CELLS-009: Named views... takes the keyboard when it opens, so one Esc closes it.

Live finding (W4/CELLS/live/vpempty-r1, rows.json vpmenu.empty.triggered): opened from the empty-space viewport
menu, the modeless Named views dialog showed while the keyboard stayed on the 3D view, so Esc went to the view
and the dialog stayed open (it has Close, no Cancel); it then sat over every later document. D9: Esc closes in
one press. The command now raises and activates the dialog after showing it. Plain CPython (source read).
"""
import ast
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "..", "Gui", "commands_views.py")


def _activated_calls():
    tree = ast.parse(open(SOURCE, encoding="utf-8").read())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "NamedViews")
    fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "Activated")
    return [n.func.attr for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]


class NamedViewsFocus(unittest.TestCase):
    def test_the_dialog_is_activated_after_it_shows(self):
        calls = _activated_calls()
        self.assertIn("show", calls)
        self.assertIn("activateWindow", calls)
        self.assertIn("raise_", calls)
        self.assertLess(calls.index("show"), calls.index("activateWindow"))


if __name__ == "__main__":
    unittest.main()
