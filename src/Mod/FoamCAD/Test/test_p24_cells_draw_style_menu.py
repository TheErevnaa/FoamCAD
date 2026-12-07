# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane CELLS, P24-W4CELLS-010: the viewport menu's Display style entries change the draw style.

Live finding (W4/CELLS/live/vpempty-r1, vpempty-r2): every Display style leaf raised "No such command
'Std_DrawStyleShaded'" and the style stayed as it was. Std_DrawStyle is one command with an action group;
Command.getAction() returns the group's actions themselves (src/Gui/CommandPyImp.cpp), and the menu looked only
inside each action's submenu, found nothing and fell back to runCommand on the action's objectName, which is no
command. The lookup now matches the group's actions first. Plain CPython.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from Gui.viewport_menu import draw_style_action  # noqa: E402


class _Action:
    def __init__(self, name, children=()):
        self._name, self._children = name, list(children)

    def objectName(self):  # noqa: N802 - Qt API
        return self._name

    def menu(self):
        return self if self._children else None

    def actions(self):
        return self._children


class DrawStyleAction(unittest.TestCase):
    def test_a_group_action_is_found_by_its_object_name(self):
        group = [_Action("Std_DrawStyleAsIs"), _Action("Std_DrawStyleShaded"), _Action("Std_DrawStylePoints")]
        self.assertIs(draw_style_action(group, "Std_DrawStyleShaded"), group[1])

    def test_a_submenu_child_is_still_found(self):
        child = _Action("Std_DrawStyleWireframe")
        self.assertIs(draw_style_action([_Action("Std_DrawStyle", [child])], "Std_DrawStyleWireframe"), child)

    def test_an_unknown_style_is_none(self):
        self.assertIsNone(draw_style_action([_Action("Std_DrawStyleAsIs")], "Std_DrawStyleNope"))


if __name__ == "__main__":
    unittest.main()
