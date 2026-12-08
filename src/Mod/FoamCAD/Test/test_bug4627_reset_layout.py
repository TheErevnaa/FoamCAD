# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4627: Display > Panels > Reset Layout, and a ribbon that stays in the top dock area.

A saved window state with the ribbon in the left dock area brought it back there at every start, and nothing in the
GUI put the panels back. The live proof is ``Test/bug4627_reset_layout_gui_check.py``.
"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(MODULE / "Gui"))

from Gui.ribbon_spec import TAB_BY_LABEL  # noqa: E402
import dock_style  # noqa: E402


def _function(path, name):
    tree = ast.parse((MODULE / path).read_text(encoding="utf-8"))
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


class ResetLayoutButton(unittest.TestCase):
    def test_panels_group_has_reset_layout(self):
        panels = next(group for group in TAB_BY_LABEL["Display"].groups if group.label == "Panels")
        button = next(b for b in panels.buttons if b.label == "Reset Layout")
        self.assertEqual(button.action, "ui:reset-layout")
        self.assertEqual(button.icon, "refresh")  # a stock icon already in the map

    def test_the_action_is_dispatched_to_reset_layout(self):
        source = ast.unparse(_function("Gui/ribbon.py", "_custom"))
        self.assertIn("key == 'reset-layout'", source)
        self.assertIn("reset_layout(window)", source)

    def test_the_button_says_what_it_does(self):
        tree = ast.parse((MODULE / "Gui/ribbon.py").read_text(encoding="utf-8"))
        tips = next(node.value for node in tree.body
                    if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "UI_TOOLTIPS")
        keys = [key.value for key in tips.keys if isinstance(key, ast.Constant)]
        self.assertIn("ui:reset-layout", keys)


class DefaultAreas(unittest.TestCase):
    def test_known_docks(self):
        self.assertEqual(dock_style.default_dock_area("FoamCADRibbon"), "top")
        self.assertEqual(dock_style.default_dock_area("FoamCADStructure"), "left")
        self.assertEqual(dock_style.default_dock_area("FoamCADOptions"), "left")
        self.assertEqual(dock_style.default_dock_area("", "Report view"), "bottom")

    def test_an_unknown_dock_is_left_where_it_is(self):
        self.assertIsNone(dock_style.default_dock_area("FoamCADSuggest", "Suggestions"))
        self.assertIsNone(dock_style.default_dock_area(None))

    def test_the_reset_width_fits_the_structure_minimum(self):
        self.assertGreaterEqual(dock_style.RESET_DOCK_WIDTH, 275)

    def test_reset_clears_the_saved_state_and_tells_the_user_once(self):
        source = ast.unparse(_function("Gui/dock_style.py", "reset_layout"))
        self.assertIn("RemString('MainWindowState')", source)
        self.assertEqual(source.count("user_message("), 1)
        self.assertNotIn("openTransaction", source)  # not a model change: no undo step


class RibbonStaysOnTop(unittest.TestCase):
    def test_install_keeps_the_ribbon_on_top(self):
        source = (MODULE / "Gui/ribbon.py").read_text(encoding="utf-8")
        self.assertIn("window.addDockWidget(QtCore.Qt.TopDockWidgetArea, dock)\n    _keep_on_top(window, dock)",
                      source.replace("\r\n", "\n"))
        guard = ast.unparse(_function("Gui/ribbon.py", "_keep_on_top"))
        for text in ("setAllowedAreas(QtCore.Qt.TopDockWidgetArea)", "dockLocationChanged.connect",
                     "_after_delayed_startup(restore)", "setFloating(False)"):
            self.assertIn(text, guard)


if __name__ == "__main__":
    unittest.main()
