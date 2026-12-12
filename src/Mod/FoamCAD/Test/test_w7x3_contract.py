# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X3: D9 contract gaps in Sketch, Drafting, File and Assembly-activate (plain CPython).

BUG-3342 one Esc ends a Sketcher draw tool; BUG-3343 own-dock and selection tools commit on an empty click;
BUG-3344/3354/3355/3368 refusals are listed by ui_state and Draft fields refuse unreadable text; BUG-3355 Fillet
picks and radius; BUG-3356 Esc cancels a Polyline; BUG-3357 the Draft Esc end is not a 150 ms timer; BUG-3365 New
Layer; BUG-3382 Esc on the ribbon closes a task panel; BUG-3320 Esc closes Revision Comparison.
"""

import sys
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from Gui import draft_coords, drafting_panels, input_tools, sketch_tool_settings, toolmode  # noqa: E402


def _source(name):
    return (HERE.parent / "Gui" / name).read_text(encoding="utf-8")


def _body(source, start, end):
    return source[source.index(start):source.index(end, source.index(start) + 1)]


class MessagesAreListed(unittest.TestCase):
    """BUG-3344/3354/3355/3368: a refusal shown beside a field or on the status line is visible to ui_state."""

    def test_field_notes_and_status_lines_count(self):
        self.assertTrue(input_tools.message_label("FoamCADFieldError_width"))
        self.assertTrue(input_tools.message_label("FoamCADOptionsStatus"))
        self.assertTrue(input_tools.message_label("FoamCADSketchFilletStatus"))
        self.assertFalse(input_tools.message_label("FoamCADSketchFilletTargets"))
        self.assertFalse(input_tools.message_label(""))

    def test_the_panel_state_carries_them(self):
        body = _body(_source("input_tools.py"), "def _state(", "def apply(")
        self.assertIn('"messages": _messages(panel)', body)


class DraftValueRefusal(unittest.TestCase):
    """BUG-3354: Enter or Tab with unreadable text in a Draft field is refused with the reason."""

    @staticmethod
    def quantity(text):
        if not text.replace(".", "", 1).split(" ")[0].lstrip("-").isdigit():
            raise ValueError(text)
        return text

    def test_unreadable_text_is_refused(self):
        why = draft_coords.value_problem("abc", self.quantity)
        self.assertIn("'abc' is not a number or a length", why)

    def test_numbers_points_and_empty_pass(self):
        for text in ("12", "12 mm", "", "  ", "10,20", "@5,5"):
            self.assertIsNone(draft_coords.value_problem(text, self.quantity), text)

    def test_every_tool_panel_gets_the_check(self):
        src = _source("draft_coords.py")
        self.assertIn("cls.taskUi = task_ui", src)
        self.assertEqual(draft_coords.VALUE_FIELDS,
                         ("xValue", "yValue", "zValue", "lengthValue", "angleValue", "radiusValue"))


class DraftEscape(unittest.TestCase):
    def test_esc_drops_the_points_of_a_polyline(self):  # BUG-3356
        line = type("Line", (), {})
        wire = type("Wire", (line,), {})
        cubic = type("CubicBezCurve", (line,), {})
        for klass in (wire, cubic):
            cmd = klass()
            cmd.node = [1, 2, 3]
            self.assertTrue(drafting_panels.drop_unfinished(cmd))
            self.assertEqual(cmd.node, [])
        plain = line()
        plain.node = [1]
        self.assertFalse(drafting_panels.drop_unfinished(plain))  # Draft Line is not a multi-point tool
        self.assertEqual(plain.node, [1])
        self.assertFalse(drafting_panels.drop_unfinished(None))

    def test_the_end_after_esc_runs_on_the_next_turns(self):  # BUG-3357
        body = _body(_source("toolmode.py"), "def _draft_escape(", "def _commit_open_card(")
        self.assertNotIn("singleShot(150", body)
        self.assertIn("singleShot(0, lambda: QtCore.QTimer.singleShot(0, end_if_same))", body)
        self.assertIn("drop_unfinished(now)", body)

    def test_the_draft_end_runs_before_the_task_panel_esc(self):  # BUG-3382 keeps BUG-2773
        src = _source("toolmode.py")
        filt = src[src.index("    class ToolKeyFilter(QtCore.QObject):"):]
        self.assertLess(filt.index("_draft_escape(watched, event)"), filt.index("_task_escape(watched, event"))


class SketcherEscape(unittest.TestCase):
    """BUG-3342: a tool that only reset on Esc (hints still shown) gets the Esc once more."""

    def test_rule(self):
        self.assertTrue(sketch_tool_settings.escape_again("Pick the end", "Pick the start", True, False))
        self.assertFalse(sketch_tool_settings.escape_again("Pick the start", "", True, False))  # it ended
        self.assertFalse(sketch_tool_settings.escape_again("", "", True, False))  # no tool: the sketch's own Esc
        self.assertFalse(sketch_tool_settings.escape_again("a", "b", False, False))
        self.assertFalse(sketch_tool_settings.escape_again("a", "b", True, True))  # a dialog holds the input

    def test_installed_once_with_the_edit_observer(self):
        body = _body(_source("sketch_tool_settings.py"), "def install():", "return _OBSERVER[0]")
        self.assertIn("_install_escape()", body)


class TaskEscapeFromTheRibbon(unittest.TestCase):
    base = dict(task_open=True, where="ribbon", popup=False, modal=False, options_open=False, modifiers=False)

    def rule(self, **changes):
        return toolmode.task_escape_forwards(**{**self.base, **changes})

    def test_esc_on_the_ribbon_closes_the_task_panel(self):  # BUG-3382
        self.assertTrue(self.rule())
        self.assertFalse(self.rule(editing=True))  # a sketch or an active assembly keeps the view's Esc
        self.assertTrue(self.rule(where="tree", editing=True))
        self.assertFalse(self.rule(where="view"))
        self.assertFalse(self.rule(task_open=False))


class RevisionComparisonDock(unittest.TestCase):
    def test_esc_closes_it_and_enter_is_left_alone(self):  # BUG-3320
        src = _source("panel.py")
        self.assertIn('"FoamCADRevisionCompare")', src)
        self.assertIn("panel.has_commit_button(dock)", _source("toolmode.py"))


class LayerAndFillet(unittest.TestCase):
    def test_new_layer_refusals_name_their_field(self):  # BUG-3365
        for values, field in (({"name": " "}, "name"), ({"name": "A", "line_width": 0}, "line_width")):
            with self.assertRaises(drafting_panels.FieldRefusal) as caught:
                drafting_panels.new_layer_params(values)
            self.assertEqual(caught.exception.field, field)

    def test_new_layer_colours(self):
        params = drafting_panels.new_layer_params({"name": "Walls", "line_colour": "Red", "face_colour": "Default"})
        self.assertEqual(params["line_color"], [0.8, 0.0, 0.0])
        self.assertNotIn("shape_color", params)
        self.assertIn("line_colour", _source("commands_drafting.py"))

    def test_the_card_refuses_beside_the_field(self):
        body = _body(_source("commands_drafting.py"), "def open_new_layer(", "return show_options(")
        self.assertIn("raise FieldError(exc.field, exc.text)", body)

    def test_fillet_picks_take_whole_objects(self):  # BUG-3355
        self.assertEqual(drafting_panels.fillet_picks([("L1", (), True), ("L2", (), True)]), ["L1.Edge1", "L2.Edge1"])
        self.assertEqual(drafting_panels.fillet_picks([("L1", ("Edge3",), True), ("L2", (), True)]),
                         ["L1.Edge3", "L2.Edge1"])
        self.assertEqual(drafting_panels.fillet_picks([("P", ("Vertex1",), True), ("T", (), False)]), [])

    def test_fillet_rescales_an_untouched_radius_on_picks(self):
        body = _body(_source("commands_drafting.py"), "def open_fillet(", "class _GripObserver")
        self.assertIn("fit_radius(params, objects)", body)


class LayerSchema(unittest.TestCase):
    def test_mcp_refuses_an_empty_layer_name(self):  # BUG-3365
        from foamcad.facade.param_spec_4d import _LAYER_NAME  # noqa: PLC0415

        self.assertFalse(_LAYER_NAME.accepts(""))
        self.assertFalse(_LAYER_NAME.accepts("   "))
        self.assertTrue(_LAYER_NAME.accepts("Walls"))


class EmptyClickCommits(unittest.TestCase):
    """BUG-3343: Offset Entities (a selection tool) and the own-dock Sketch Fillet / Chamfer commit on an empty
    click."""

    def test_selection_tool_gets_its_target_back(self):
        body = _body(_source("options_host.py"), "    def empty_canvas_click(point, stamp", "    def sketch_handle_press(")
        self.assertIn("restore_selection(stamp)", body)
        self.assertIn("pending_value(any_setting=True)", body)

    def test_own_docks_watch_the_canvas(self):
        for name in ("sketch_fillet.py", "sketch_chamfer.py"):
            src = _source(name)
            self.assertIn("watch_empty_clicks(dock, empty_click, picks)", src, name)
            self.assertIn("restore_selection(stamp)", src, name)


if __name__ == "__main__":
    unittest.main()
