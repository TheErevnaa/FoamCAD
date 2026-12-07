# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X17 rows (plain CPython; each test fails on the b4c0b3de75 baseline).

- BUG-3472: Arc by 3 Points' commit asks ``make_arc_3points`` for ``face=None`` (Draft's "Make face" setting, as
  DRAFT.DRAW), where stock left the default False;
- BUG-3475: a Draft in-command shortcut that ends the command (Exit, Close, Wipe, Undo) waits for Enter and acts only
  on a lone letter, so "abc" no longer ends Polyline on its first letter;
- BUG-3479: Suppress Feature runs with nothing selected and says what it needs; Enter on an armed tool that is not
  ready says why nothing was applied;
- BUG-3481: Save configuration with an empty name is refused beside the Name field;
- BUG-3489 / BUG-3490: a ShapeString height or Hatch scale of 0 (or less) is refused with a reason.
"""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402


def _foam(name):
    module = types.ModuleType(name)
    module.ActiveDocument = None
    module.Console = types.SimpleNamespace(PrintMessage=lambda *a, **k: None, PrintWarning=lambda *a, **k: None,
                                           PrintError=lambda *a, **k: None, PrintLog=lambda *a, **k: None)
    module.Version = lambda: ("1", "0", "0")
    module.getMainWindow = lambda: None
    module.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda *a: [])
    return module


_STUBS = ModuleStubs({"FoamApp": _foam("FoamApp"), "FoamGui": _foam("FoamGui")})
with _STUBS:
    from Gui import commands_drafting, commands_history, draft_coords, toolmode
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class ArcFaceTests(unittest.TestCase):
    """BUG-3472 (T214): GUI Arc by 3 Points made MakeFace False, DRAFT.DRAW True."""

    def test_the_arc_call_asks_for_the_setting(self):
        stock = ["arc = Draft.make_arc_3points([a, b, c], placement=pl, primitive=False)", "Draft.autogroup(arc)"]
        out = commands_drafting.arc_face_by_setting(stock)
        self.assertEqual(out[0], "arc = Draft.make_arc_3points([a, b, c], placement=pl, primitive=False, face=None)")
        self.assertEqual(out[1], stock[1])

    def test_a_call_that_names_face_and_other_lines_are_kept(self):
        lines = ["arc = Draft.make_arc_3points([a, b, c], face=True)", "FoamApp.ActiveDocument.recompute()"]
        self.assertEqual(commands_drafting.arc_face_by_setting(lines), lines)

    def test_routing_patches_the_stock_tool(self):
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("face_by_setting()  # BUG-3472", source)


class EndingShortcutTests(unittest.TestCase):
    """BUG-3475 (T210): "abc" typed in Polyline's point box ended the command on the "a" (Exit)."""

    letters = {"A": "Exit", "O": "Close", "W": "Wipe", "U": "Undo"}

    def test_a_typed_ending_letter_is_held(self):
        for text in ("a", "A", "abc", "o1", "w"):
            self.assertTrue(draft_coords.held_shortcut(text, self.letters), text)
        for text in ("", "1", "10,20", "xyz", "-5"):
            self.assertFalse(draft_coords.held_shortcut(text, self.letters), text)

    def test_only_a_lone_letter_runs_on_enter(self):
        self.assertEqual(draft_coords.typed_shortcut("a", self.letters), "Exit")
        self.assertEqual(draft_coords.typed_shortcut(" O ", self.letters), "Close")
        for text in ("abc", "aa", "", "1", "x"):
            self.assertIsNone(draft_coords.typed_shortcut(text, self.letters), text)

    def test_the_ending_shortcuts_are_the_four_that_finish(self):
        self.assertEqual(set(draft_coords.ENDING_SHORTCUTS), {"Exit", "Close", "Wipe", "Undo"})

    def test_abc_is_refused_as_a_value(self):
        why = draft_coords.value_problem("abc", lambda t: float(t))
        self.assertIn("not a number", why)


class NothingSelectedTests(unittest.TestCase):
    """BUG-3479 (T048/T109): Suppress Feature and Enter on Delete Relation with nothing selected were silent."""

    def test_the_reason_names_the_tool_and_what_to_select(self):
        none = commands_history.no_feature_reason("Suppress Feature", 0)
        self.assertIn("Suppress Feature", none)
        self.assertIn("nothing is selected", none)
        self.assertTrue(none.endswith("\n"))
        self.assertIn("3 objects are selected", commands_history.no_feature_reason("Suppress Feature", 3))

    def test_suppress_runs_with_a_document_and_refuses_with_the_reason(self):
        said = []
        doc = object()
        with patch.object(commands_history.FoamApp, "ActiveDocument", doc, create=True), \
                patch.object(commands_history, "selected_objects", lambda: []), \
                patch.object(commands_history, "user_error", said.append), \
                patch.object(commands_history, "_invoke_report") as invoke:
            command = commands_history.SuppressFeature()
            self.assertTrue(command.IsActive())
            command.Activated()
        invoke.assert_not_called()
        self.assertEqual(len(said), 1)
        self.assertIn("nothing is selected", said[0])

    def test_an_armed_tool_says_why_enter_applied_nothing(self):
        mode = toolmode.ToolMode("relation_delete", "FoamCAD_FeatureRelationDelete", "CAD.RELATION.DELETE",
                                 ("Object",), "Delete Relation — pick the relation to delete", minimum=1)
        why = toolmode.not_ready_reason(mode, ())
        self.assertIn("Delete Relation", why)
        self.assertIn("Not applied: ", why)  # BUG-4188
        self.assertIn("nothing is picked", why)
        self.assertIn("pick the relation to delete", why)

    def test_complete_reports_the_reason(self):
        source = (_MODULE / "Gui" / "toolmode.py").read_text(encoding="utf-8")
        self.assertIn("not_ready_reason(mode, _picks())", source)


class ConfigurationNameTests(unittest.TestCase):
    """BUG-3481 (T579): an empty name read as "no active document"."""

    def _config(self):
        status = types.ModuleType("Gui.statusbar")
        status.user_error = status.user_message = status.user_warning = lambda *_a: None
        with patch_modules({"Gui.statusbar": status}):
            return importlib.import_module("Gui.commands_assembly_config")

    def test_an_empty_name_is_refused_beside_its_field(self):
        try:
            config = self._config()
            for name in ("", "   ", None):
                with self.assertRaises(config.FieldError) as caught:
                    config.save_answer({"name": name, "placements": True})
                self.assertEqual(caught.exception.field, "name")
                self.assertIn("needs a name", str(caught.exception))
            self.assertEqual(config.save_answer({"name": " Open ", "placements": True})[0], "Open")
        finally:
            sys.modules.pop("Gui.commands_assembly_config", None)


class ZeroSizeTests(unittest.TestCase):
    """BUG-3489 / BUG-3490 (T241/T242): a 0 height / scale committed a null shape with no word."""

    def test_zero_and_less_are_refused_with_the_reason(self):
        for value in (0, 0.0, -2, "0"):
            why = commands_drafting.size_problem("Height", value)
            self.assertIn("Height must be greater than 0", why)
            self.assertIn("nothing was made", why)
        self.assertIn("must be a number", commands_drafting.size_problem("Scale", "abc"))

    def test_a_positive_size_passes(self):
        for value in (5, 0.01, "2.5"):
            self.assertIsNone(commands_drafting.size_problem("Scale", value))

    def test_routing_guards_the_stock_panels(self):
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("refuse_zero_sizes()  # BUG-3489/3490", source)
        for name in ("ShapeStringTaskPanelCmd", "ShapeStringTaskPanelEdit", "Draft_Hatch_TaskPanel"):
            self.assertIn(name, source)


if __name__ == "__main__":
    unittest.main()
