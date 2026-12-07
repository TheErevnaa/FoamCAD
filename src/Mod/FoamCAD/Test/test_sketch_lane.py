# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch lane (TI-C-010..013): the pure halves.

Solver-conflict wording, the New Sketch offset field, Sketch-Mode enablement
and the Sketch-tab ribbon entries. The live behaviour (selection highlight,
buttons enabled in edit) needs the GUI harness. Runs without FoamCAD.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})

with _STUBS:
    from Gui import draw_session  # noqa: E402
    from Gui.icon_map import ICON_MAP  # noqa: E402
    from Gui.ribbon_spec import RIBBON_SPEC  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _constraint(kind, name=""):
    return types.SimpleNamespace(Type=kind, Name=name)


def _sketch(**ids):
    base = dict(
        Label="Sketch", Name="Sketch",
        Constraints=[_constraint("Horizontal"), _constraint("Vertical"),
                     _constraint("Parallel", "keep")],
        ConflictingConstraints=[], RedundantConstraints=[],
        PartiallyRedundantConstraints=[], MalformedConstraints=[],
    )
    base.update(ids)
    return types.SimpleNamespace(**base)


def _method(path, owner, name):
    tree = ast.parse((_MODULE_DIR / path).read_text(encoding="utf-8"))
    cls = next(n for n in ast.walk(tree)
               if isinstance(n, ast.ClassDef) and n.name == owner)
    return next(n for n in cls.body
                if isinstance(n, ast.FunctionDef) and n.name == name)


class TestSolverReport(unittest.TestCase):
    """TI-C-010: conflicts are named, not just counted."""

    def test_a_clean_sketch_reports_nothing(self):
        self.assertIsNone(draw_session.solver_report(_sketch()))

    def test_conflicts_are_named_numbered_and_an_error(self):
        level, text, conflicting = draw_session.solver_report(
            _sketch(ConflictingConstraints=[1, 3]))
        self.assertEqual(level, "error")
        self.assertEqual(conflicting, (1, 3))
        self.assertIn("1 (Horizontal)", text)
        self.assertIn("3 (keep, Parallel)", text)
        self.assertIn("over-constrained", text)

    def test_redundancy_alone_is_a_warning_and_selects_nothing(self):
        level, text, conflicting = draw_session.solver_report(
            _sketch(RedundantConstraints=[2]))
        self.assertEqual(level, "warning")
        self.assertEqual(conflicting, ())
        self.assertIn("redundant constraints 2 (Vertical)", text)

    def test_an_out_of_range_number_is_still_reported(self):
        _level, text, _ = draw_session.solver_report(
            _sketch(MalformedConstraints=[9]))
        self.assertIn("malformed constraints 9", text)


class TestSketchCommands(unittest.TestCase):
    def test_new_sketch_offers_an_offset(self):
        """TI-C-011: the offset CAD.SKETCH.CREATE accepts is on the form."""
        method = _method("Gui/commands.py", "CreateSketch", "Activated")
        names = [c.args[0].value for c in ast.walk(method)
                 if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                 and c.func.id == "OptionField"]
        self.assertIn("offset", names)

    def test_new_sketch_offers_no_preview(self):
        """TI-C-015: an empty sketch has nothing to preview; no CANCELLED."""
        method = _method("Gui/commands.py", "CreateSketch", "Activated")
        show = next(c for c in ast.walk(method)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                    and c.func.id == "show_options")
        self.assertNotIn("preview", [k.arg for k in show.keywords])

    def test_constrain_and_validate_run_for_edit(self):
        """TI-C-012: both declare ForEdit so a sketch in edit leaves them on."""
        for path, owner in (("Gui/commands_document.py", "SketchConstrain"),
                            ("Gui/commands.py", "SketchValidate")):
            with self.subTest(owner=owner):
                source = ast.unparse(_method(path, owner, "GetResources"))
                self.assertIn("ForEdit", source)
        source = (_MODULE_DIR / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('"FoamCAD_SketchValidate": SketchValidate', source)


class TestSketchRibbon(unittest.TestCase):
    """TI-C-013: the Sketch tab reaches every native sketch tool it lacked."""

    def _actions(self):
        tab = next(t for t in RIBBON_SPEC if t.label == "Sketch")
        actions = {}
        for group in tab.groups:
            for button in group.buttons:
                for entry in (button, *button.menu):
                    actions[entry.action] = entry
        return actions

    def test_the_missing_tools_are_present_with_stock_icons(self):
        actions = self._actions()
        for action in ("Sketcher_CreateEllipseByCenter", "Sketcher_CreateArcSlot",
                       "Sketcher_Dimension", "Sketcher_Offset",
                       "Sketcher_Projection", "Sketcher_Grid", "Sketcher_Snap",
                       "Sketcher_ToggleDrivingConstraint",
                       "FoamCAD_SketchValidate"):
            with self.subTest(action=action):
                self.assertIn(action, actions)
                self.assertIn(actions[action].icon, ICON_MAP)

    def test_validate_no_longer_routes_to_the_edit_blocked_native(self):
        self.assertNotIn("Sketcher_ValidateSketch", self._actions())

    def test_fillet_routes_to_the_exact_radius_tool(self):
        """TI-C-014: the ribbon Fillet takes a typed radius, not a guess."""
        actions = self._actions()
        self.assertNotIn("Sketcher_CreateFillet", actions)
        self.assertEqual(actions["FoamCAD_SketchFillet"].facade, "CAD.SKETCH.FILLET")
        source = ast.unparse(_method("Gui/commands.py", "SketchFillet", "GetResources"))
        self.assertIn("ForEdit", source)


if __name__ == "__main__":
    unittest.main()
