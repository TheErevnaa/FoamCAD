# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-09 / PLAN-015 section 8.1: the same command means the same thing from every entry point,
and an unavailable command says why where the user is looking (plain CPython, FoamCAD faked).

Command search, the tree menu and the ribbon's drop-downs all dispatch through ``ribbon._run``.
That path used to print an unavailable command's refusal to the console only, so Find Command
(which lists every command whether or not it can run) looked dead.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

if "FoamApp" not in sys.modules:
    foamcad = types.ModuleType("FoamApp")
    foamcad.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                            PrintMessage=lambda *_: None, PrintError=lambda *_: None)
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import commands_display, commands_views, ribbon, statusbar  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Selection:
    def __init__(self, selected):
        self.selected = selected

    def hasSelection(self, *_args):  # noqa: N802 - FoamCAD API
        return self.selected

    def getSelectionEx(self, *_args):  # noqa: N802 - FoamCAD API
        return []


def _gui(selected=False, editing=False):
    document = types.SimpleNamespace(getInEdit=lambda: object() if editing else None)
    return types.SimpleNamespace(Selection=_Selection(selected), ActiveDocument=document)


class UnavailableCommandSaysWhy(unittest.TestCase):
    def _run_unavailable(self, action, document):
        shown = []
        with patch.object(ribbon, "_command_action", return_value=None), \
                patch.object(ribbon, "_registered_enabled", return_value=False), \
                patch.object(ribbon.FoamApp, "ActiveDocument", document, create=True), \
                patch.object(statusbar, "user_warning", side_effect=shown.append):
            result = ribbon._run(action)
        return result, shown

    def test_run_of_an_unavailable_command_is_reported_in_the_status_bar(self):
        result, shown = self._run_unavailable("Sketcher_CreateCircle", object())
        self.assertIsNone(result)
        self.assertEqual(len(shown), 1, "the refusal never reached the status bar")
        self.assertIn("unavailable", shown[0])
        self.assertIn("enter sketch edit first", shown[0])

    def test_without_a_document_the_message_says_to_open_one(self):
        _result, shown = self._run_unavailable("Sketcher_CreateCircle", None)
        self.assertEqual(len(shown), 1)
        self.assertIn("open a document", shown[0])

    def test_the_message_names_the_command_not_only_its_id(self):
        info = {"menuText": "Circle"}
        command = types.SimpleNamespace(getInfo=lambda: info)
        with patch.object(ribbon.FoamGui, "Command", types.SimpleNamespace(get=lambda _n: command),
                          create=True):
            _result, shown = self._run_unavailable("Sketcher_CreateCircle", object())
        self.assertIn("Circle", shown[0])

    def test_availability_helper_agrees_with_the_run_path(self):
        with patch.object(ribbon, "_command_action", return_value=None), \
                patch.object(ribbon, "_registered_enabled", return_value=False), \
                patch.object(ribbon.FoamApp, "ActiveDocument", object(), create=True):
            enabled, reason = ribbon.action_availability("Sketcher_CreateCircle")
        self.assertFalse(enabled)
        self.assertIn("enter sketch edit first", reason)
        with patch.object(ribbon, "_command_action", return_value=None), \
                patch.object(ribbon, "_registered_enabled", return_value=True):
            self.assertEqual(ribbon.action_availability("Sketcher_CreateCircle"), (True, ""))
        self.assertEqual(ribbon.action_availability("ui:report-view"), (True, ""))


class DisplayCommandsGiveTheirOwnReason(unittest.TestCase):
    """The tree-menu commands (Delete, Cut, Copy, Show, Hide...) name what they need."""

    NEEDS_SELECTION = ("FoamCAD_Delete", "FoamCAD_DeleteWithHistory", "FoamCAD_CutToClipboard",
                       "FoamCAD_ShowSelection", "FoamCAD_HideSelection", "FoamCAD_Appearance",
                       "FoamCAD_MakeComponent", "FoamCAD_MoveToTopLevel")

    def _reason(self, name, document=True, selected=False, editing=False):
        gui = _gui(selected, editing)
        with patch.object(commands_display.FoamApp, "ActiveDocument", types.SimpleNamespace(Name="D") if document else None,
                          create=True), \
                patch.object(commands_display, "FoamGui", gui):
            command = commands_display.COMMANDS[name]()
            return command.IsActive(), command.unavailable_reason()

    def test_each_selection_command_asks_for_a_selection(self):
        for name in self.NEEDS_SELECTION:
            with self.subTest(name):
                active, reason = self._reason(name)
                self.assertFalse(active)
                self.assertIn("select", reason)
                self.assertNotIn("current context", reason)

    def test_without_a_document_they_ask_for_one(self):
        for name in self.NEEDS_SELECTION:
            with self.subTest(name):
                _active, reason = self._reason(name, document=False)
                self.assertIn("open a document", reason)

    def test_cut_says_to_leave_edit_mode(self):
        active, reason = self._reason("FoamCAD_CutToClipboard", selected=True, editing=True)
        self.assertFalse(active)
        self.assertIn("edit", reason)

    def test_an_active_command_has_no_reason(self):
        active, reason = self._reason("FoamCAD_HideSelection", selected=True)
        self.assertTrue(active)
        self.assertEqual(reason, "")


class ViewCommandsGiveTheirOwnReason(unittest.TestCase):
    """Named Views, Capture and Turntable need a 3D view, and say so on every route."""

    NAMES = ("FoamCAD_NamedViews", "FoamCAD_SaveNamedView", "FoamCAD_CaptureImage", "FoamCAD_Turntable")

    def test_each_view_command_asks_for_a_3d_view_through_the_shared_lookup(self):
        gui = types.SimpleNamespace(ActiveDocument=None)
        with patch.object(commands_views, "FoamGui", gui),                 patch.object(ribbon.FoamApp, "ActiveDocument", object(), create=True):
            for name in self.NAMES:
                with self.subTest(name):
                    self.assertFalse(commands_views.COMMANDS[name]().IsActive())
                    reason = ribbon._unavailable_reason(name)
                    self.assertIn("3D view", reason)
                    self.assertNotIn("current context", reason)

    def test_an_active_view_command_has_no_reason(self):
        view = types.SimpleNamespace(getCamera=lambda: "")
        gui = types.SimpleNamespace(ActiveDocument=types.SimpleNamespace(ActiveView=view))
        with patch.object(commands_views, "FoamGui", gui):
            self.assertTrue(commands_views.COMMANDS["FoamCAD_NamedViews"]().IsActive())
            self.assertEqual(commands_views.COMMANDS["FoamCAD_NamedViews"]().unavailable_reason(), "")


class FindCommandKeyIsNotAmbiguous(unittest.TestCase):
    """BUG-1541: Std_SendToPythonConsole shares Ctrl+Shift+P and is active with one object selected."""

    class _Action:
        def __init__(self, key):
            self.key = key

        def shortcut(self):
            return types.SimpleNamespace(toString=lambda: self.key)

        def setShortcut(self, key):  # noqa: N802 - Qt API
            self.key = key

    def _gui(self, key):
        action = self._Action(key)
        command = types.SimpleNamespace(getAction=lambda: [action])
        return action, types.SimpleNamespace(Command=types.SimpleNamespace(get=lambda _n: command))

    def test_the_stock_command_loses_the_shared_key(self):
        action, gui = self._gui("Ctrl+Shift+P")
        with patch.object(ribbon, "FoamGui", gui):
            self.assertEqual(ribbon.release_find_command_key(), ["Std_SendToPythonConsole"])
        self.assertEqual(action.key, "")

    def test_a_command_the_user_remapped_is_left_alone(self):
        action, gui = self._gui("Ctrl+Alt+P")
        with patch.object(ribbon, "FoamGui", gui):
            self.assertEqual(ribbon.release_find_command_key(), [])
        self.assertEqual(action.key, "Ctrl+Alt+P")

    def test_a_missing_stock_command_is_not_an_error(self):
        gui = types.SimpleNamespace(Command=types.SimpleNamespace(get=lambda _n: None))
        with patch.object(ribbon, "FoamGui", gui):
            self.assertEqual(ribbon.release_find_command_key(), [])

    def test_stock_assembly_letters_are_released(self):
        """BUG-3694: 'drag component' typed with the ribbon focused created two BOMs (stock Assembly_CreateBom, O)."""
        action, gui = self._gui("O")
        with patch.object(ribbon, "FoamGui", gui):
            self.assertIn("Assembly_CreateBom", ribbon.release_stock_letter_keys())
        self.assertEqual(action.key, "")
        kept, gui = self._gui("Ctrl+B")
        with patch.object(ribbon, "FoamGui", gui):
            self.assertEqual(ribbon.release_stock_letter_keys(), [])
        self.assertEqual(kept.key, "Ctrl+B")


if __name__ == "__main__":
    unittest.main()
