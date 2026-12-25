# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 37, the parts that need no window: the interface modes Preferences offers (F-19-8), the shortcut
sheet's keys that a single-key tool takes (F-19-10), the tools that finish an open sketch first (F-13-2), the reasons
of greyed buttons in German (F-19-3) and the camera's need of a 3D view (F-13-3)."""
from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from foamcad.capability.modes import BuildProfile  # noqa: E402
    from Gui import i18n_extract, preferences_page, ribbon, ribbon_spec, shortcuts  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class InterfaceModes(unittest.TestCase):
    def test_only_the_modes_the_build_can_run_are_offered(self):
        for profile, wanted in ((BuildProfile.STANDARD, ("standard", "advanced")),):
            with mock.patch.object(preferences_page.FoamApp, "__foamcad_policy__", SimpleNamespace(profile=profile),
                                   create=True):
                self.assertEqual(preferences_page.shown_choices("OperatingMode", preferences_page.MODES), wanted)
        self.assertEqual(preferences_page.shown_choices("Preset", preferences_page.PRESETS), preferences_page.PRESETS)


class KeysTakenByASingleKeyTool(unittest.TestCase):
    VIEW = [("3D view (single key)", "S", "Find Command", "FoamCAD_CommandSearch"),
            ("3D view (single key)", "Esc", "Select", "Select")]
    ROWS = [("Std", "S, B", "Selection Back", "Std_SelBack"), ("Std", "S, F", "Forward", "Std_SelForward"),
            ("Std", "G, A", "Arc", "Draft_Arc"), ("Sketcher", "S, X", "Symmetry", "Sketcher_Symmetry"),
            ("Std", "Ctrl+S", "Save", "Std_Save")]

    def text(self, rows):
        return shortcuts.conflicts_text(shortcuts.find_conflicts(rows), shortcuts.taken_sequences(rows))

    def test_the_sheet_says_which_keys_do_not_reach_the_view(self):
        text = self.text(self.VIEW + self.ROWS)
        self.assertIn("No shortcut conflicts.", text)
        self.assertIn("S then B, S then F", text)
        self.assertNotIn("G then A", text)
        self.assertNotIn("S then X", text)  # a Sketcher key: the single keys step aside in a sketch

    def test_nothing_is_said_with_the_single_keys_off(self):
        self.assertEqual(self.text(self.ROWS), "No shortcut conflicts.")


class SketchTools(unittest.TestCase):
    def test_a_new_sketch_finishes_the_open_one(self):
        self.assertEqual(set(ribbon_spec.SKETCH_STARTERS), {"FoamCAD_CreateSketch", "FoamCAD_SketchAtStation"})
        self.assertFalse(set(ribbon_spec.SKETCH_STARTERS) & ribbon_spec.model_tool_commands())


class ReasonsInTheLanguageOfTheWindow(unittest.TestCase):
    def test_the_reasons_go_through_tr(self):
        with mock.patch.object(ribbon, "tr", lambda text, *_: "<%s>" % text), \
                mock.patch.object(ribbon, "_has_active_document", lambda: True), \
                mock.patch.object(ribbon, "_sketch_in_edit", lambda: False), \
                mock.patch.object(ribbon, "_own_command",
                                  lambda _name: SimpleNamespace(unavailable_reason=lambda: "select a body first")):
            self.assertEqual(ribbon._command_reason("FoamCAD_X"), "<select a body first>")
            for prefix, why in ribbon._REASON_BY_PREFIX:
                self.assertEqual(ribbon._table_reason(prefix + ("Line" if prefix.endswith("_") else "")), "<%s>" % why)

    def test_every_reason_has_a_german_text(self):
        """The reasons as the source states them: ``needs = "..."`` and what ``unavailable_reason`` returns."""
        reasons = {why for _prefix, why in ribbon._REASON_BY_PREFIX}
        for path in sorted((MODULE / "Gui").glob("commands*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {n.targets[0].id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
                     and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Constant)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "needs" \
                        and isinstance(node.value, ast.Constant):
                    reasons.add(node.value.value)
                if isinstance(node, ast.FunctionDef) and node.name in ("unavailable_reason", "_reason_in_document"):
                    for ret in (r.value for r in ast.walk(node) if isinstance(r, ast.Return) and r.value is not None):
                        for part in ((ret.body, ret.orelse) if isinstance(ret, ast.IfExp) else (ret,)):
                            text = part.value if isinstance(part, ast.Constant) else names.get(getattr(part, "id", ""))
                            if isinstance(text, str):
                                reasons.add(text)
        reasons.discard("")
        self.assertGreater(len(reasons), 20)
        german = i18n_extract.read_ts(i18n_extract.TRANSLATIONS / "FoamCAD_de.ts")
        self.assertEqual(sorted(r for r in reasons if not german.get(("FoamCAD", r))), [])
        extracted = {source for (_context, source) in i18n_extract.collect_messages()}
        self.assertEqual(sorted(reasons - extracted), [])


if __name__ == "__main__":
    unittest.main()
