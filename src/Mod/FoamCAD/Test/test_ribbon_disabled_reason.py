# SPDX-License-Identifier: LGPL-2.1-or-later
"""Disabled ribbon controls keep their own tooltip and say why (TD-L4-009)."""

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
    foamcad.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

OWN = ("<p style='white-space:pre; margin-bottom:0.5em;'><b>Insert Component</b></p>"
       "<p>Insert a component into the active assembly.</p>")


class _Action:
    def __init__(self, enabled):
        self.enabled = enabled

    def isEnabled(self):
        return self.enabled

    def toolTip(self):
        return OWN

    def statusTip(self):
        return ""


class _Button:
    def __init__(self, name, label, enabled=True):
        self._foamcad_action_name = name
        self._foamcad_label = label
        self._foamcad_action = None
        self.enabled = enabled
        self.tip = ""

    def isEnabled(self):
        return self.enabled

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)

    def toolTip(self):
        return self.tip

    def setToolTip(self, tip):
        self.tip = tip

    def text(self):
        return self._foamcad_label

    def isVisible(self):  # BUG-4495: the refresh takes the buttons on show first
        return True


class _Root:
    def __init__(self, *buttons):
        self.buttons = buttons

    def findChildren(self, kind):
        return list(self.buttons) if kind is _QToolButton else []  # no drop-downs


class _QToolButton:
    pass


def _refresh(*buttons, action=None, registered=False):
    qt = (None, None, types.SimpleNamespace(QToolButton=_QToolButton, QMenu=object))
    with patch.object(ribbon, "_qt", return_value=qt), \
            patch.object(ribbon, "_command_action", return_value=action), \
            patch.object(ribbon, "_registered_enabled", return_value=registered), \
            patch.object(ribbon, "_rich_tip", side_effect=lambda name, label: OWN):
        ribbon._refresh_button_actions(_Root(*buttons))


class RibbonDisabledReasonTests(unittest.TestCase):
    def setUp(self):
        # PLAN-034 D16 a: purpose tips are kept by (command, label); `_refresh` builds them with a stand-in
        # `_rich_tip`, which must not reach the next test
        ribbon._PURPOSE_TIPS.clear()
        self.addCleanup(ribbon._PURPOSE_TIPS.clear)

    def test_disabled_native_action_keeps_its_own_text_and_the_reason(self):
        button = _Button("Assembly_Insert", "Insert Link")
        _refresh(button, action=_Action(False))
        self.assertFalse(button.enabled)
        self.assertIn("Insert a component into the active assembly.", button.tip)
        self.assertIn("activate an assembly first", button.tip)
        self.assertNotIn("open a document", button.tip)

    def test_unresolved_command_keeps_its_own_text_and_the_reason(self):
        button = _Button("Assembly_SolveAssembly", "Solve")
        _refresh(button)
        self.assertFalse(button.enabled)
        self.assertIn("Insert a component", button.tip)  # _rich_tip's own text
        self.assertIn("activate an assembly first", button.tip)

    def test_button_built_disabled_gets_the_reason_on_first_refresh(self):
        button = _Button("Assembly_CreateView", "Exploded View", enabled=False)
        _refresh(button)
        self.assertIn("at least two parts", button.tip)

    def test_enabled_native_action_shows_only_its_own_tooltip(self):
        """No reason line on an enabled control: its own tip, then the F1 line (PLAN-034 D16 a)."""
        button = _Button("Assembly_Insert", "Insert Link", enabled=False)
        _refresh(button, action=_Action(True))
        self.assertTrue(button.enabled)
        self.assertEqual(button.tip, OWN + "<p>F1: more</p>")
        self.assertNotIn("Unavailable", button.tip)

    def test_other_commands_keep_the_generic_reason(self):
        with patch.object(ribbon, "_has_active_document", return_value=True):
            self.assertIn("open a document", ribbon._disabled_tip("Part_Box", "Box", "Box"))
            self.assertEqual(ribbon._unavailable_reason("Assembly_ActivateAssembly"),
                             ribbon._GENERIC_REASON)
        with patch.object(ribbon, "_has_active_document", return_value=False):
            self.assertEqual(ribbon._unavailable_reason("Part_Box"), "open a document first")

    def test_prefix_table_gives_the_specific_reason(self):
        """STALE-TOOLS section 6: dropdown entries and natives say what enables them."""
        # FoamCAD_Appearance states its own reason now (N9-09), which reads the document and selection.
        selection = types.SimpleNamespace(hasSelection=lambda *_args: False)
        from Gui import commands_display  # noqa: PLC0415 - another test's stand-ins may be the ones it was imported with
        with patch.object(ribbon, "_has_active_document", return_value=True), \
                patch.object(ribbon.FoamApp, "ActiveDocument", object(), create=True), \
                patch.object(ribbon.FoamGui, "Selection", selection, create=True), \
                patch.object(commands_display, "FoamApp", ribbon.FoamApp), \
                patch.object(commands_display, "FoamGui", ribbon.FoamGui):
            reason = ribbon._unavailable_reason
            self.assertIn("sketch edit", reason("Sketcher_CreateCircle"))
            self.assertIn("sketch edit", reason("Sketcher_ConstrainEqual"))
            self.assertIn("select a sketch", reason("Sketcher_EditSketch"))
            self.assertIn("select a body", reason("Std_ToggleTransparency"))
            self.assertIn("select a body", reason("Std_RandomColor"))
            self.assertIn("select a body", reason("FoamCAD_Appearance"))
            self.assertIn("open a spreadsheet", reason("Spreadsheet_SetAlias"))
            self.assertIn("open a spreadsheet", reason("Spreadsheet_Export"))
            self.assertIn("macro", reason("Std_DlgMacroExecuteDirect"))
            # These two only need a document, so the generic reason stands.
            self.assertEqual(reason("Spreadsheet_CreateSheet"), ribbon._GENERIC_REASON)
            self.assertEqual(reason("Spreadsheet_Import"), ribbon._GENERIC_REASON)
            self.assertEqual(reason("Part_Box"), ribbon._GENERIC_REASON)

    def test_without_a_document_the_reason_is_to_open_one(self):
        with patch.object(ribbon, "_has_active_document", return_value=False):
            self.assertIn("open a document", ribbon._unavailable_reason("Sketcher_CreateCircle"))
            self.assertIn("open a document", ribbon._unavailable_reason("Std_RandomColor"))

    def test_menu_entry_tip_carries_the_table_reason(self):
        entry = types.SimpleNamespace(label="Circle")
        with patch.object(ribbon, "_has_active_document", return_value=True):
            tip = ribbon._menu_entry_tip("Sketcher_CreateCircle", entry, None, False)
        self.assertIn("Circle", tip)
        self.assertIn("enter sketch edit first", tip)
        # enabled: the entry's name, what it does and the F1 line (PLAN-034 D16 a), and no reason
        enabled = ribbon._menu_entry_tip("Sketcher_CreateCircle", entry, None, True)
        self.assertIn("<b>Circle</b>", enabled)
        self.assertIn("F1: more", enabled)
        self.assertNotIn("Unavailable", enabled)
        self.assertNotIn("enter sketch edit first", enabled)

    def test_button_tip_follows_the_reason_while_it_stays_disabled(self):
        button = _Button("Sketcher_CreateCircle", "Circle")
        with patch.object(ribbon, "_has_active_document", return_value=False):
            _refresh(button, action=_Action(False))
        self.assertIn("open a document", button.tip)
        with patch.object(ribbon, "_has_active_document", return_value=True):
            _refresh(button, action=_Action(False))
        self.assertFalse(button.enabled)
        self.assertIn("enter sketch edit first", button.tip)
        self.assertNotIn("open a document", button.tip)

    def test_unresolved_button_tip_follows_the_reason_too(self):
        button = _Button("Std_RandomColor", "Random Color")
        with patch.object(ribbon, "_has_active_document", return_value=False):
            _refresh(button)
        self.assertIn("open a document", button.tip)
        with patch.object(ribbon, "_has_active_document", return_value=True):
            _refresh(button)
        self.assertIn("select a body first", button.tip)

    def test_rich_tip_survives_command_get_returning_none(self):
        gui = types.SimpleNamespace(Command=types.SimpleNamespace(get=lambda _name: None))
        with patch.object(ribbon, "FoamGui", gui):
            self.assertEqual(ribbon._rich_tip("Assembly_Insert", "Insert Link"), "Insert Link")

    def test_face_text_escapes_the_mnemonic_ampersand(self):
        spec = types.SimpleNamespace(label="Rack & Pinion", action="", large=False)
        self.assertEqual(ribbon._face_text(spec), "Rack && Pinion")
        spec = types.SimpleNamespace(label="Gears & Belt", action="", large=True)
        self.assertEqual(ribbon._face_text(spec), "Gears\n&& Belt")


if __name__ == "__main__":
    unittest.main()
