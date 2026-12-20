# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane CELLS, P24-W4CELLS-006: the Structure tree's history entries in every session.

Live finding (W4/CELLS/live/tree-h1, rows.json tree_entry_misses): in some sessions the tree context menu of a body
had no Insert Feature Here..., Roll Back, Suppress, Fix Feature... at all. The history manipulator inserted its
entries before FoamCAD_CutToClipboard, which the display manipulator puts in; the core keeps manipulators in a
std::set ordered by pointer (src/Gui/WorkbenchManipulator.cpp), so in a session where the history manipulator ran
first its anchor was not there yet and every entry was dropped. The entries now sit before Std_Copy, which no
FoamCAD manipulator touches, so they are there whichever manipulator runs first. Plain CPython.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from test_param_gui import _STUBS  # noqa: E402  FoamApp / FoamGui stand-ins under plain CPython
from test_display_commands import STOCK_TREE_MENU  # noqa: E402

with _STUBS:
    from Gui import commands_display, commands_history  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _apply(menu, manipulator):
    for entry in manipulator.modifyContextMenu("Tree"):
        if "insert" in entry and entry["menuItem"] in menu:
            menu.insert(menu.index(entry["menuItem"]), entry["insert"])
        elif "remove" in entry and entry["remove"] in menu:
            menu.remove(entry["remove"])
    return menu


class HistoryTreeMenuOrder(unittest.TestCase):
    def menu(self, order):
        menu = list(STOCK_TREE_MENU)
        for manipulator in order:
            _apply(menu, manipulator)
        return menu

    def test_entries_whichever_manipulator_runs_first(self):
        # Merged with BUG-2955 r2: the display manipulator returns the history rows itself, so one
        # manipulator carries them and no order between manipulators can drop or double them.
        for order in ((commands_display._TreeMenu(),),):
            menu = self.menu(order)
            for name in commands_history._ENTRIES:
                self.assertEqual(menu.count(name), 1, (name, [type(m).__name__ for m in order]))

    def test_entries_stay_with_the_clipboard_commands(self):
        # Merged with BUG-2955 r2: the display manipulator returns the history rows itself, so one
        # manipulator carries them and no order between manipulators can drop or double them.
        for order in ((commands_display._TreeMenu(),),):
            menu = self.menu(order)
            at = menu.index("FoamCAD_InsertAtBar")
            # M7: the tree's Copy is FoamCAD_Copy, in Std_Copy's place
            self.assertLess(menu.index("FoamCAD_CutToClipboard"), menu.index("FoamCAD_Copy"))
            self.assertLess(at, menu.index("FoamCAD_Copy"))


if __name__ == "__main__":
    unittest.main()
