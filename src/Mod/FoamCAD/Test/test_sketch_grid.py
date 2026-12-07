# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-I: the sketch grid from the ribbon, the Drafting grid fitted to the model, toggles shown.

* BUG-2813: Sketch > Grid holds Show Grid, Auto Spacing, Grid Spacing and Snap to Grid; the first three set
  the sketch's view properties through CAD.DISPLAY.SET.
* BUG-2886: the Drafting grid's spacing and centre follow the model (`Gui/draft_grid.py`).
* BUG-2947: the ribbon's Drafting snap toggles and FoamCAD toggles report whether they are on.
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

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    app = types.ModuleType("FoamApp")
    app.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import commands_sketchgrid, draft_grid, ribbon  # noqa: E402
    from Gui.ribbon_spec import RIBBON_SPEC  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _grid_menu():
    for tab in RIBBON_SPEC:
        for group in tab.groups:
            for button in group.buttons:
                if button.action == "Sketcher_Grid":
                    return button.menu
    return ()


class TheRibbonGridMenu(unittest.TestCase):
    def test_the_grid_menu_holds_show_auto_spacing_and_snap(self):
        actions = [entry.action for entry in _grid_menu()]
        for name in ("FoamCAD_SketchGridShow", "FoamCAD_SketchGridAuto", "FoamCAD_SketchGridSpacing",
                     "FoamCAD_SketchSnapToGrid", "Sketcher_Snap"):
            self.assertIn(name, actions)

    def test_the_view_property_entries_route_through_the_display_operation(self):
        routed = {entry.action: entry.facade for entry in _grid_menu()}
        for name in ("FoamCAD_SketchGridShow", "FoamCAD_SketchGridAuto", "FoamCAD_SketchGridSpacing"):
            self.assertEqual(routed[name], "CAD.DISPLAY.SET")
            self.assertEqual(commands_sketchgrid.COMMANDS[name].operation_id, "CAD.DISPLAY.SET")

    def test_every_entry_is_a_registered_command_with_a_stock_icon(self):
        from Gui.icon_map import ICON_MAP as ICONS

        for entry in _grid_menu():
            if entry.action.startswith("FoamCAD_"):
                self.assertIn(entry.action, commands_sketchgrid.COMMANDS)
                self.assertIn(commands_sketchgrid.COMMANDS[entry.action].icon_key, ICONS)

    def test_snap_to_grid_is_a_preference_with_no_operation(self):
        self.assertEqual(commands_sketchgrid.SketchSnapToGrid.operation_id, "")


class TheGridParameters(unittest.TestCase):
    sketch = types.SimpleNamespace(Name="Sketch")

    def test_a_toggle_sets_one_view_property_of_the_sketch(self):
        self.assertEqual(commands_sketchgrid.grid_params(self.sketch, ShowGrid=False),
                         {"objects": ["Sketch"], "properties": {"ShowGrid": False}})

    def test_the_spacing_form_sets_size_and_auto_in_one_call(self):
        from foamcad.facade import Quantity

        # Contract A.3: a length goes to the facade with its unit (a bare float was rolled back live)
        self.assertEqual(commands_sketchgrid.spacing_params(self.sketch, {"spacing": Quantity(0.5, "cm"),
                                                                          "auto": False}),
                         {"objects": ["Sketch"], "properties": {"GridSize": Quantity(5.0, "mm"),
                                                                "GridAuto": False}})

    def test_a_spacing_of_zero_or_less_is_refused_with_a_reason(self):
        for bad in (0.0, -2.0):
            with self.assertRaisesRegex(ValueError, "more than 0 mm"):
                commands_sketchgrid.spacing_params(self.sketch, {"spacing": bad, "auto": True})

    def test_snap_to_grid_reads_the_sketcher_snap_preference(self):
        group = types.SimpleNamespace(GetBool=lambda name, default: name == "SnapToGrid")
        with patch.object(commands_sketchgrid.FoamApp, "ParamGet", create=True,
                          side_effect=lambda path: group if path == commands_sketchgrid.SNAP_GROUP else None):
            self.assertTrue(commands_sketchgrid.snap_to_grid_on())
            self.assertTrue(commands_sketchgrid.SketchSnapToGrid().is_checked())


class TheDraftGridFit(unittest.TestCase):
    def test_a_small_model_keeps_the_preference_spacing(self):
        self.assertEqual(draft_grid.fitted_spacing(20.0, 100, 1.0), 1.0)

    def test_a_100_m_model_gets_a_grid_that_covers_it(self):
        spacing = draft_grid.fitted_spacing(100_000.0, 100, 1.0)
        self.assertEqual(spacing, 2000.0)
        self.assertGreaterEqual(spacing * 100, draft_grid.COVER * 100_000.0)

    def test_the_spacing_is_a_1_2_5_step(self):
        for extent in (3.3, 47.0, 812.0, 9_999.0, 123_456.0):
            spacing = draft_grid.fitted_spacing(extent, 100, 0.001)
            mantissa = round(spacing / 10 ** int(f"{spacing:e}".split("e")[1]), 6)
            self.assertIn(mantissa, draft_grid.STEPS)
            self.assertGreaterEqual(spacing * 100, draft_grid.COVER * extent * (1 - 1e-9))
            self.assertLess(spacing * 100 / 2.5, draft_grid.COVER * extent * (1 + 1e-9))

    def test_no_model_keeps_the_preference_spacing(self):
        self.assertEqual(draft_grid.fitted_spacing(0.0, 100, 1.0), 1.0)

    def test_the_centre_is_the_main_line_nearest_the_model(self):
        self.assertEqual(draft_grid.fitted_centre(10_004_321.0, -2_600.0, 20_000.0), (10_000_000.0, 0.0))
        self.assertEqual(draft_grid.fitted_centre(15.0, 0.0, 0.0), (0.0, 0.0))

    def test_the_model_box_unites_the_shown_shapes_only(self):
        class Box:
            def __init__(self, lo, hi, valid=True):
                self.lo, self.hi, self.valid = lo, hi, valid

            def isValid(self):  # noqa: N802 - FoamCAD API
                return self.valid

            def united(self, other):
                return Box(min(self.lo, other.lo), max(self.hi, other.hi))

        def obj(box, shown=True):
            return types.SimpleNamespace(Shape=types.SimpleNamespace(BoundBox=box),
                                         ViewObject=types.SimpleNamespace(Visibility=shown))

        doc = types.SimpleNamespace(Objects=[obj(Box(0, 5)), obj(Box(-100, 100), shown=False),
                                             obj(Box(3, 9)), obj(Box(0, 0, valid=False)),
                                             types.SimpleNamespace(Label="no shape")])
        box = draft_grid.model_box(doc)
        self.assertEqual((box.lo, box.hi), (0, 9))
        self.assertIsNone(draft_grid.model_box(types.SimpleNamespace(Objects=[])))


class TheRibbonShowsToggles(unittest.TestCase):
    def test_a_drafting_snap_is_on_while_the_snapper_lists_it(self):
        snapper = types.SimpleNamespace(active_snaps=["Lock", "Angle", "WorkingPlane"])
        with patch.object(ribbon, "FoamGui", types.SimpleNamespace(Snapper=snapper)):
            self.assertIs(ribbon._command_checked("Draft_Snap_Angle"), True)
            self.assertIs(ribbon._command_checked("Draft_Snap_WorkingPlane"), True)
            self.assertIs(ribbon._command_checked("Draft_Snap_Special"), False)
            self.assertIsNone(ribbon._command_checked("Draft_Line"))

    def test_no_snapper_yet_means_no_state(self):
        with patch.object(ribbon, "FoamGui", types.SimpleNamespace()):
            self.assertIsNone(ribbon._snap_checked("Draft_Snap_Angle"))

    def test_a_sketch_grid_toggle_reports_its_state(self):
        with patch.object(commands_sketchgrid, "snap_to_grid_on", return_value=False):
            self.assertIs(ribbon._command_checked("FoamCAD_SketchSnapToGrid"), False)

    def test_show_checked_writes_only_a_change(self):
        class Control:
            def __init__(self):
                self.calls = []
                self.checkable = self.checked = False

            def isCheckable(self):  # noqa: N802 - Qt API
                return self.checkable

            def setCheckable(self, value):  # noqa: N802 - Qt API
                self.calls.append(("checkable", value))
                self.checkable = value

            def isChecked(self):  # noqa: N802 - Qt API
                return self.checked

            def setChecked(self, value):  # noqa: N802 - Qt API
                self.calls.append(("checked", value))
                self.checked = value

        control = Control()
        ribbon._show_checked(control, True)
        ribbon._show_checked(control, True)
        self.assertEqual(control.calls, [("checkable", True), ("checked", True)])


class DisplaySetStaysInProcess(unittest.TestCase):
    """P24-W4I-001: view-provider properties exist only in the GUI process, so CAD.DISPLAY.SET is never routed."""

    def test_display_set_is_pinned_to_the_gui_process(self):
        from foamcad.sched.scheduler import GUI_PROCESS

        self.assertIn("CAD.DISPLAY.SET", GUI_PROCESS)


if __name__ == "__main__":
    unittest.main()
