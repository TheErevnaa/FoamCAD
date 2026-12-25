# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X10: the pure parts of the Sketcher and Drafting residual rows (plain CPython).

BUG-3427  the sketch tool status text is cleared with the tool, only when it is still this module's.
BUG-3428  a value panel with no value boxes yet sends one pointer move into the view (keyboard-only user).
BUG-3446  the Point tool (hidden stock widget, on-view X/Y) gets a value panel; it goes when the tool's hints go.
BUG-3364  Construction Mode and Sketcher Snap report their state to the ribbon.
BUG-3456  a selection sets the visible buttons' actions from their commands before the ribbon pass (a tool picked right after is not greyed).
BUG-3358  the Drafting Draw/Modify panels' Name/Layer/Plane group and the commit strings that apply them.

The live halves are ``w7x10_sketch_p24_gui_check.py``. Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_GUI = types.ModuleType("FoamGui")
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from Gui import draft_coords, draft_placement, ribbon, sketch_tool_settings, sketch_values  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source(name):
    return (_MODULE / "Gui" / name).read_text(encoding="utf-8")


class StatusGoesWithTheTool(unittest.TestCase):
    """BUG-3427."""

    def test_only_its_own_text_is_cleared(self):
        self.assertTrue(sketch_tool_settings.owns_status("SketcherToolSettings"))
        self.assertFalse(sketch_tool_settings.owns_status("SketchOffset"))
        self.assertFalse(sketch_tool_settings.owns_status(None))

    def test_every_release_path_clears_it(self):
        source = _source("sketch_tool_settings.py")
        body = source[source.index("def _stop_values"):source.index("def _give_back")]
        self.assertIn("_clear_status()", body)


class KeyboardOnlyValueBoxes(unittest.TestCase):
    """BUG-3428."""

    def test_the_move_goes_to_the_pointer_in_the_view_else_the_centre(self):
        self.assertEqual(sketch_values.nudge_point((10, 20), (200, 100)), (10.0, 20.0))
        self.assertEqual(sketch_values.nudge_point((-5, 20), (200, 100)), (100.0, 50.0))
        self.assertEqual(sketch_values.nudge_point((10, 100), (200, 100)), (100.0, 50.0))

    def test_the_move_goes_where_the_view_last_had_the_pointer(self):
        """BUG-4743: input sent to the view leaves the system cursor elsewhere."""
        self.assertEqual(sketch_values.nudge_point((-5, 20), (200, 100), (30.0, 40.0)), (30.0, 40.0))
        self.assertEqual(sketch_values.nudge_point((10, 20), (200, 100), (30.0, 40.0)), (30.0, 40.0))
        self.assertEqual(sketch_values.nudge_point((10, 20), (200, 100), (300.0, 40.0)), (100.0, 50.0))

    def test_an_empty_mirror_nudges_once(self):
        source = _source("sketch_values.py")
        body = source[source.index("    def sync(self):"):source.index("    def rebuild(")]
        self.assertIn("self.nudge()", body)
        self.assertIn("self.nudges < NUDGES", body)
        self.assertGreater(sketch_values.NUDGES, 0)


class PointToolValues(unittest.TestCase):
    """BUG-3446."""

    W = "SketcherGui::SketcherToolDefaultWidget"

    def test_hidden_default_widget_with_on_view_boxes(self):
        self.assertTrue(sketch_tool_settings.values_only(self.W, False, False, 1))
        self.assertTrue(sketch_tool_settings.values_only(self.W, False, False, 2))

    def test_not_shown_box_returned_widget_boxes_off_or_other_widget(self):
        self.assertFalse(sketch_tool_settings.values_only(self.W, True, False, 1))   # the stock widget is hosted
        self.assertFalse(sketch_tool_settings.values_only(self.W, False, True, 1))   # given back by this module
        self.assertFalse(sketch_tool_settings.values_only(self.W, False, False, 0))  # on-view boxes turned off
        self.assertFalse(sketch_tool_settings.values_only("QWidget", False, False, 1))

    def test_the_tool_ended_when_its_hints_went(self):
        self.assertTrue(sketch_tool_settings.tool_ended("", True))
        self.assertFalse(sketch_tool_settings.tool_ended("Left click: place point", True))
        self.assertFalse(sketch_tool_settings.tool_ended("", False))


class NativeToggleState(unittest.TestCase):
    """BUG-3364 / BUG-3351."""

    def test_construction_mode_follows_the_draft_tool_bar(self):
        for state in (True, False):
            bar = types.SimpleNamespace(isConstructionMode=lambda state=state: state)
            with mock.patch.object(ribbon, "FoamGui", types.SimpleNamespace(draftToolBar=bar)):
                self.assertIs(ribbon._command_checked("Draft_ToggleConstructionMode"), state)

    def test_construction_mode_without_draft_is_a_plain_button(self):
        with mock.patch.object(ribbon, "FoamGui", types.SimpleNamespace()):
            self.assertIsNone(ribbon._command_checked("Draft_ToggleConstructionMode"))

    def test_sketcher_snap_follows_its_parameter(self):
        groups = {}

        class Group:
            def __init__(self, value):
                self.value = value

            def GetBool(self, _name, default):
                return default if self.value is None else self.value

        for value, want in ((None, True), (False, False), (True, True)):
            app = types.SimpleNamespace(ParamGet=lambda path, value=value: groups.setdefault(path, Group(value)))
            groups.clear()
            with mock.patch.object(ribbon, "FoamApp", app):
                self.assertIs(ribbon._command_checked("Sketcher_Snap"), want)
            self.assertEqual(list(groups), [ribbon.SKETCHER_SNAP_GROUP])


class SelectionRetestsCommands(unittest.TestCase):
    """BUG-3456: Mirror clicked right after its edges were selected was still greyed (the native actions follow on
    their own timer); a selection pass now re-tests the commands first."""

    def trigger(self):
        self.calls, self.jobs = [], []
        try:
            trigger = ribbon.RefreshTrigger(lambda: self.calls.append("pass"),
                                            lambda delay, fn: self.jobs.append((delay, fn)),
                                            update=lambda: self.calls.append("update"))
        except TypeError as exc:  # the baseline trigger takes no update
            self.fail("RefreshTrigger takes no update: %s" % exc)
        return trigger

    def run_first(self):
        delay, fn = self.jobs.pop(0)
        fn()
        return delay

    def test_a_selection_updates_before_the_pass(self):
        trigger = self.trigger()
        trigger.addSelection("doc", "obj", "Edge1")
        self.assertEqual(self.run_first(), ribbon.RefreshTrigger.SELECTION_MS)
        self.assertEqual(self.calls, ["update", "pass"])
        for name in ("removeSelection", "setSelection", "clearSelection"):
            self.calls.clear()
            self.jobs.clear()
            getattr(trigger, name)("doc")
            self.run_first()
            self.assertEqual(self.calls, ["update", "pass"], name)

    def test_history_and_documents_do_not_update(self):
        trigger = self.trigger()
        trigger.slotCommitTransaction("doc")
        self.run_first()
        self.assertEqual(self.calls, ["pass"])
        self.calls.clear()
        self.jobs.clear()
        trigger.slotActivateDocument("doc")
        self.run_first()
        self.assertEqual(self.calls, ["pass"])

    def test_the_session_trigger_updates_the_commands(self):
        body = _source("ribbon.py")
        body = body[body.index("def _install_refresh_signals"):body.index("def _sync_menu_action")]
        self.assertIn("update=lambda: iter_sync_ribbon_actions(visible_only=True)", body)  # stepped: BUG-1673


class DraftPlacement(unittest.TestCase):
    """BUG-3358."""

    def test_which_panels_get_the_group(self):
        self.assertEqual(draft_placement.strip_kind("Line"), "draw")
        self.assertEqual(draft_placement.strip_kind("Rectangle"), "draw")
        self.assertEqual(draft_placement.strip_kind("Arc_3Points"), "draw")  # BUG-4820
        self.assertEqual(draft_placement.strip_kind("Move"), "modify")
        self.assertEqual(draft_placement.strip_kind("Offset"), "modify")
        self.assertIsNone(draft_placement.strip_kind("Trimex"))
        self.assertIsNone(draft_placement.strip_kind(None))

    def test_plane_choices(self):
        self.assertIsNone(draft_placement.plane_method("(current)"))
        self.assertEqual(draft_placement.plane_method("XY (Top)"), "set_to_top")
        self.assertEqual(draft_placement.plane_method("XZ (Front)"), "set_to_front")
        self.assertEqual(draft_placement.plane_method("YZ (Side)"), "set_to_side")
        with self.assertRaises(ValueError):
            draft_placement.plane_method("ZX")

    def test_label_only_for_one_object_layer_for_each(self):
        self.assertEqual(draft_placement.placement_plan(["Line"], "Rail", "Layer"), ("Line", ["Line"]))
        self.assertEqual(draft_placement.placement_plan(["Line001", "Line002"], "Rail", "Layer"),
                         (None, ["Line001", "Line002"]))
        self.assertEqual(draft_placement.placement_plan(["Line"], "  ", None), (None, []))
        self.assertEqual(draft_placement.placement_plan(["Line"], "Rail", None), ("Line", []))

    def test_commit_is_wrapped_only_with_a_name_or_layer_on_show(self):
        self.assertFalse(draft_placement.wants_commit_hook({"strip": None, "name": "A", "layer": "L"}))
        self.assertFalse(draft_placement.wants_commit_hook({"strip": object(), "name": " ", "layer": None}))
        self.assertTrue(draft_placement.wants_commit_hook({"strip": object(), "name": "A", "layer": None}))
        self.assertTrue(draft_placement.wants_commit_hook({"strip": object(), "name": "", "layer": "Layer"}))

    def test_wrapped_strings_keep_the_trailing_recompute_last(self):
        cmds = ["line = Draft.make_line(a, b)", "Draft.autogroup(line)", "FreeCAD.ActiveDocument.recompute()"]
        out = draft_placement.wrap_commit(cmds, " Rail ", "Layer")
        self.assertEqual(out[:2], ["import Gui.draft_placement as _foamcad_placement", "_foamcad_placement.mark()"])
        self.assertEqual(out[2:4], cmds[:2])
        self.assertEqual(out[4], "_foamcad_placement.apply(name='Rail', layer='Layer')")
        self.assertEqual(out[-1], cmds[-1])
        out = draft_placement.wrap_commit(["x = 1"], "Rail", None)
        self.assertEqual(out[-1], "_foamcad_placement.apply(name='Rail', layer=None)")

    def test_a_name_with_quotes_stays_one_python_string(self):
        call = draft_placement.wrap_commit(["x = 1"], "it's \"a\"", None)[-1]
        args = call[call.index("(") + 1:-1]
        self.assertEqual(eval("dict(%s)" % args), {"name": "it's \"a\"", "layer": None})  # noqa: S307

    def test_the_draft_panel_hook_attaches_and_installs(self):
        source = _source("draft_coords.py")
        self.assertIn("draft_placement.attach(self)", source)
        self.assertIn("draft_placement.install()", source)


if __name__ == "__main__":
    unittest.main()
