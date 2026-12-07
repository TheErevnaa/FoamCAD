# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X4: D9 contract rules behind BUG-3325/3336/3372/3380/3381/3384/3391/3398/3411 (pure parts)."""

import inspect
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})

with _STUBS:
    from Gui import assembly_card_host, bim_points, drawing_sheet_pick, options_host, toolmode
    from Gui import panel_document as panels
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _field(name, kind):
    return types.SimpleNamespace(name=name, kind=kind)


class RefusalNamesTheFieldAndReason(unittest.TestCase):
    """BUG-3398: a refused Done says which value is wrong and why, not a generic line."""

    def test_names_each_marked_field(self):
        text = options_host.refusal_text(["Radius error", "Count: error"], ["must be positive", "not a number"])
        self.assertIn("Radius: must be positive", text)
        self.assertIn("Count: not a number", text)
        self.assertNotIn("error", text)

    def test_no_note_keeps_the_general_hint(self):
        self.assertTrue(options_host.refusal_text([], []))


class FirstValueBoxTakesFocus(unittest.TestCase):
    """BUG-3336: a form that opens on a pick list focuses its first visible value box (Hole: Diameter)."""

    def test_pick_first_form_focuses_the_value(self):
        fields = [_field("faces", "pick"), _field("position", "pick"), _field("diameter", "length")]
        enabled = {f.name: True for f in fields}
        self.assertEqual(options_host.initial_focus_field(fields, enabled), "diameter")

    def test_hidden_value_box_is_skipped(self):
        fields = [_field("faces", "pick"), _field("depth", "length"), _field("diameter", "length")]
        enabled = {f.name: True for f in fields}
        visible = dict(enabled, depth=False)
        self.assertEqual(options_host.initial_focus_field(fields, enabled, visible), "diameter")

    def test_value_first_form_is_unchanged(self):
        fields = [_field("distance", "length"), _field("faces", "pick")]
        self.assertEqual(options_host.initial_focus_field(fields, {"distance": True, "faces": True}), "distance")
        self.assertEqual(options_host.initial_focus_field(fields, {}), "")


class StayArmedAfterACanvasCommit(unittest.TestCase):
    """BUG-3325/3411: Combine, Draft, Revolve Pull re-arm from their tool mode, not only an armed tool."""

    def test_stay_on_result_falls_back_to_the_opening_mode(self):
        source = inspect.getsource(options_host.show_options)
        # BUG-4108: mode_for_command is mode_for plus the ribbon button's mode (Thicken has no TOOL_MODES row)
        self.assertIn("lifecycle.armed() or lifecycle.mode_for_command(rerun_command)", source)


class ArmedEnterCommitsTheOpenedForm(unittest.TestCase):
    """BUG-3372: Enter on an armed pick tool that opens a form commits that form (Iso Curve, Mesh Section)."""

    def test_complete_applies_a_newly_opened_form(self):
        source = inspect.getsource(toolmode.complete)
        self.assertIn("dock is not before", source)
        self.assertIn("apply()", source)


class CardCanvasCommit(unittest.TestCase):
    """BUG-3381/3384: an empty canvas click commits the card once per change, and the card stays open."""

    def test_first_commit_and_each_edit_commit(self):
        self.assertTrue(assembly_card_host.canvas_commit_allowed(stayed=False, edited=False))
        self.assertTrue(assembly_card_host.canvas_commit_allowed(stayed=True, edited=True))

    def test_no_change_since_the_last_commit_commits_nothing(self):
        self.assertFalse(assembly_card_host.canvas_commit_allowed(stayed=True, edited=False))


class SheetClickRegistry(unittest.TestCase):
    """BUG-3391: a sheet click commits the form unless a panel is placing by sheet clicks."""

    def test_registry_follows_start_and_stop(self):
        session = types.SimpleNamespace(watched=[object()])
        self.assertFalse(drawing_sheet_pick.sheet_clicks_active())
        drawing_sheet_pick._PLACING.append(session)
        try:
            self.assertTrue(drawing_sheet_pick.sheet_clicks_active())
            session.watched = []
            self.assertFalse(drawing_sheet_pick.sheet_clicks_active())
        finally:
            drawing_sheet_pick._PLACING.remove(session)


class BimOnePointToolCommitsOnItsClick(unittest.TestCase):
    """BUG-3396: with every point set by view clicks the panel commits, a one-point tool on its one click."""

    def test_commit_follows_the_last_point_for_any_point_count(self):
        source = inspect.getsource(bim_points.PointClicks._event)
        self.assertIn("if next_point(self.order, self.filled) is None:" + chr(10), source)
        self.assertNotIn("len(self.order) == 2", source)
        self.assertIsNone(bim_points.next_point(("position",), {"position"}))


class PlaceDoneDoesNotWaitForThePreview(unittest.TestCase):
    """BUG-3380: Done commits the values shown while the live preview is still pending."""

    def _dock(self):
        spin = lambda value: types.SimpleNamespace(value=lambda: value)  # noqa: E731
        combo = lambda value: types.SimpleNamespace(currentText=lambda: value)  # noqa: E731
        seen = []
        return types.SimpleNamespace(
            _foamcad_position={key: spin(1.0) for key in "xyz"},
            _foamcad_anchor={key: spin(0.0) for key in "xyz"},
            _foamcad_length_unit=combo("mm"), _foamcad_rotation=spin(0.0),
            _foamcad_angle_unit=combo("deg"), _foamcad_axis=combo("Z"),
            _foamcad_frame=combo("Local"), _foamcad_status=types.SimpleNamespace(setText=seen.append),
            _foamcad_place=types.SimpleNamespace(setEnabled=lambda value: None), _foamcad_previewed=None,
            _foamcad_relative=types.SimpleNamespace(isChecked=lambda: True), _foamcad_edited=True,
        ), seen

    def test_done_without_an_answered_preview_commits(self):
        document = types.SimpleNamespace(Name="PlacementDoc")
        target = types.SimpleNamespace(Name="BoltLink", Label="Bolt", Document=document)
        dock, _seen = self._dock()
        applied = types.SimpleNamespace(succeeded=True)
        with patch.object(panels.FoamApp, "ActiveDocument", document, create=True), \
             patch.object(panels.FoamGui, "Selection", create=True,
                          new=types.SimpleNamespace(getSelection=lambda: [target])), \
             patch.object(panels, "invoke", return_value=applied) as invoke:
            self.assertIs(panels._place_component(dock), applied)
        invoke.assert_called_once()
        self.assertEqual(invoke.call_args.args[0], "CAD.ASSEMBLY.PLACE")
        self.assertFalse(dock._foamcad_edited)

    def test_canvas_click_without_an_edit_commits_nothing(self):
        self.assertFalse(panels.place_canvas_commit_allowed(False))
        self.assertTrue(panels.place_canvas_commit_allowed(True))

    def test_no_selection_is_refused_with_its_reason(self):
        document = types.SimpleNamespace(Name="PlacementDoc")
        dock, seen = self._dock()
        with patch.object(panels.FoamApp, "ActiveDocument", document, create=True), \
             patch.object(panels.FoamGui, "Selection", create=True,
                          new=types.SimpleNamespace(getSelection=lambda: [])), \
             patch.object(panels, "invoke") as invoke:
            self.assertIsNone(panels._place_component(dock))
        invoke.assert_not_called()
        self.assertIn("select exactly one component", seen[-1])

    def test_done_is_never_disabled_by_an_edit(self):
        self.assertNotIn("setEnabled(False)", inspect.getsource(panels._invalidate_place_preview))


if __name__ == "__main__":
    unittest.main()
