# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3071: a ribbon menu button's drop-down stays reachable while a variant in it is enabled, even when the
button's own (primary) command is not -- Exit Isolation under Isolate, Exit Focus under Focus, Context Exit under
Context Edit, and every other menu button in ``ribbon_spec``. A click on the face of such a button opens the drop-down
instead of running the disabled primary. Stand-in Qt objects; no FoamCAD process.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from Gui import ribbon  # noqa: E402
    from Gui import ribbon_spec  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Action:
    def __init__(self, enabled, separator=False):
        self.enabled, self.separator = enabled, separator

    def isEnabled(self):  # noqa: N802 - Qt API
        return self.enabled

    def isSeparator(self):  # noqa: N802 - Qt API
        return self.separator


class Menu:
    def __init__(self, *states):
        self.items = [Action(s) for s in states]

    def actions(self):
        return list(self.items)


class Button:
    def __init__(self, menu=None):
        self._foamcad_menu, self.enabled, self.writes, self.shown = menu, True, 0, 0

    def isEnabled(self):  # noqa: N802 - Qt API
        return self.enabled

    def setEnabled(self, value):  # noqa: N802 - Qt API
        self.enabled, self.writes = bool(value), self.writes + 1

    def showMenu(self):  # noqa: N802 - Qt API
        self.shown += 1


def menu_buttons():
    for tab in ribbon_spec.RIBBON_SPEC:
        for group in tab.groups:
            for button in group.buttons:
                if button.menu:
                    yield tab.label, button


class MenuButtonEnablementTests(unittest.TestCase):
    def test_every_menu_button_stays_on_while_one_variant_is(self):
        swept = list(menu_buttons())
        self.assertGreater(len(swept), 50)  # the sweep covers the whole ribbon, not a sample
        names = {b.action for _t, b in swept}
        for wanted in ("FoamCAD_IsolateSelection", "FoamCAD_FocusFaces", "FoamCAD_ContextEdit",
                       "FoamCAD_AssemblyIsolate"):
            self.assertIn(wanted, names)
        for tab, spec in swept:
            for live in range(len(spec.menu)):
                states = [i == live for i in range(len(spec.menu))]
                button = Button(Menu(*states))
                with self.subTest(tab=tab, button=spec.action, variant=spec.menu[live].action):
                    self.assertTrue(ribbon.set_button_enabled(button, False))
                    self.assertTrue(button.enabled)
            button = Button(Menu(*([False] * len(spec.menu))))
            with self.subTest(tab=tab, button=spec.action, variants="none"):
                self.assertFalse(ribbon.set_button_enabled(button, False))
                self.assertFalse(button.enabled)

    def test_primary_on_enables_whatever_the_variants(self):
        button = Button(Menu(False, False))
        button.enabled = False
        self.assertTrue(ribbon.set_button_enabled(button, True))
        self.assertTrue(button._foamcad_primary_on)

    def test_a_plain_button_follows_its_command(self):
        button = Button()
        self.assertFalse(ribbon.set_button_enabled(button, False))
        self.assertTrue(ribbon.set_button_enabled(button, True))

    def test_only_a_change_is_written(self):
        button = Button(Menu(True))
        ribbon.set_button_enabled(button, False)
        ribbon.set_button_enabled(button, False)
        ribbon.set_button_enabled(button, True)
        self.assertEqual(button.writes, 0)  # on throughout: a variant, then the primary

    def test_separators_are_no_variant(self):
        menu = Menu(False)
        menu.items.append(Action(True, separator=True))
        self.assertFalse(ribbon.variant_live(menu))

    def test_face_click_opens_the_drop_down_while_only_a_variant_is_live(self):
        button = Button(Menu(True))
        ribbon.set_button_enabled(button, False)
        with mock.patch.object(ribbon, "_trigger_current_action") as run, \
                mock.patch.object(ribbon, "_primary_now", return_value=False):
            ribbon._click_button(button, "FoamCAD_IsolateSelection")
        run.assert_not_called()
        self.assertEqual(button.shown, 1)
        ribbon.set_button_enabled(button, True)
        with mock.patch.object(ribbon, "_trigger_current_action") as run, \
                mock.patch.object(ribbon, "_primary_now", return_value=True):
            ribbon._click_button(button, "FoamCAD_IsolateSelection")
        run.assert_called_once_with("FoamCAD_IsolateSelection")

    def test_face_click_asks_the_command_now_not_the_last_refresh(self):
        button = Button(Menu(True))
        ribbon.set_button_enabled(button, False)  # the refresh tick has not seen the new selection yet
        with mock.patch.object(ribbon, "_trigger_current_action") as run, \
                mock.patch.object(ribbon, "_primary_now", return_value=True):
            ribbon._click_button(button, "FoamCAD_IsolateSelection")
        run.assert_called_once_with("FoamCAD_IsolateSelection")
        self.assertEqual(button.shown, 0)


if __name__ == "__main__":
    unittest.main()
