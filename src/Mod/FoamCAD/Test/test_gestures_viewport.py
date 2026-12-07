# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 wave V1: who owns the right button, and what Shift+click means.

The decisions live in pure functions and a small tracker in `Gui/gestures.py`,
so they are checked here without a window. The Qt side (a real QTest mouse on
the GL canvas, each navigation style's right-drag and chords) is
`Test/viewport_rmb_gui_check.py`.

Rules under test (PLAN-016 section 3.1, Q5a, section 4.4, Q2):
* FoamCAD owns the right button only in navigation styles where it has no drag
  meaning. A press in any other style is never swallowed.
* A swallowed press is given back (replayed) when a second button joins it, so
  a chord started with the right button still reaches the navigation style.
* The menu opens at the release point, and not after a drag.
* Shift+left press over an item adds it and nothing else; no hit, an armed
  tool, a handle drag, or any other modifier leaves the press to FoamCAD.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

import gestures  # noqa: E402
from gestures import (  # noqa: E402
    CLICK_RADIUS_PX,
    RIGHT_DRAG_STYLES,
    RightButtonTracker,
    focus_click_action,
    rmb_owned,
    shift_press_action,
    style_key,
)


class TestWhoOwnsTheRightButton(unittest.TestCase):
    def test_style_names_normalise(self):
        self.assertEqual(style_key("Gui::CADNavigationStyle"), "CAD")
        self.assertEqual(style_key("CADNavigationStyle"), "CAD")
        self.assertEqual(style_key("Gui::OpenSCADNavigationStyle"), "OpenSCAD")
        self.assertEqual(style_key(""), "CAD")

    def test_styles_whose_right_button_drags_are_not_owned(self):
        for name in ("OpenSCAD", "TinkerCAD", "Gesture", "MayaGesture"):
            self.assertIn(name, RIGHT_DRAG_STYLES)
            self.assertFalse(rmb_owned("Gui::%sNavigationStyle" % name), name)

    def test_styles_where_it_only_opens_a_menu_are_owned(self):
        for name in ("CAD", "Inventor", "Revit", "Blender", "SolidWorks", "Touchpad",
                     "OpenCascade", "SiemensNX"):
            self.assertTrue(rmb_owned("Gui::%sNavigationStyle" % name), name)

    def test_an_unknown_style_is_not_owned(self):
        # A style we have not measured may drag with the right button.
        self.assertFalse(rmb_owned("Gui::SomethingNewNavigationStyle"))


class TestRightButtonTracker(unittest.TestCase):
    def setUp(self):
        self.t = RightButtonTracker()

    def press(self, owned=True, enabled=True, modifiers=False, others=False, pos=(100, 100)):
        return self.t.press(owned, enabled, modifiers, others, pos)

    def test_an_owned_press_is_held(self):
        self.assertEqual(self.press(), "hold")

    def test_a_press_in_a_dragging_style_is_never_swallowed(self):
        self.assertEqual(self.press(owned=False), "pass")
        self.assertEqual(self.t.release((100, 100)), "pass")
        self.assertEqual(self.press(owned=False), "pass")
        self.assertEqual(self.t.release((180, 150)), "pass")

    def test_the_preference_off_passes_everything(self):
        self.assertEqual(self.press(enabled=False), "pass")
        self.assertEqual(self.t.release((100, 100)), "pass")

    def test_a_modifier_or_a_held_button_passes_the_press(self):
        self.assertEqual(self.press(modifiers=True), "pass")
        self.assertEqual(self.press(others=True), "pass")

    def test_a_still_release_opens_the_menu_where_it_happened(self):
        self.press()
        self.assertEqual(self.t.release((100 + CLICK_RADIUS_PX, 100)), "menu")

    def test_a_dragged_release_opens_no_menu_but_is_swallowed(self):
        self.press()
        self.assertEqual(self.t.release((100 + CLICK_RADIUS_PX + 1, 100)), "swallow")

    def test_a_release_with_nothing_held_passes(self):
        self.assertEqual(self.t.release((1, 1)), "pass")

    def test_a_second_button_gives_the_press_back_once(self):
        self.press()
        self.assertEqual(self.t.other_press(), "replay")
        self.assertEqual(self.t.other_press(), "pass")
        # The release that follows belongs to the style now.
        self.assertEqual(self.t.release((100, 100)), "pass")

    def test_a_second_button_with_nothing_held_passes(self):
        self.assertEqual(self.t.other_press(), "pass")

    def test_reset_forgets_the_hold(self):
        self.press()
        self.t.reset()
        self.assertEqual(self.t.release((100, 100)), "pass")

    def test_holding_state_is_visible(self):
        self.assertFalse(self.t.held)
        self.press()
        self.assertTrue(self.t.held)
        self.t.release((100, 100))
        self.assertFalse(self.t.held)


class TestShiftAddsAndNothingElse(unittest.TestCase):
    def action(self, **kw):
        base = dict(shift_only=True, left_only=True, armed=False, handle=False, hit=True)
        base.update(kw)
        return shift_press_action(**base)

    def test_shift_press_over_an_item_adds(self):
        self.assertEqual(self.action(), "add")

    def test_no_hit_is_left_to_the_box_select(self):
        self.assertEqual(self.action(hit=False), "pass")

    def test_other_modifiers_or_buttons_are_left_alone(self):
        self.assertEqual(self.action(shift_only=False), "pass")
        self.assertEqual(self.action(left_only=False), "pass")

    def test_an_armed_tool_or_a_handle_keeps_its_click(self):
        self.assertEqual(self.action(armed=True), "pass")
        self.assertEqual(self.action(handle=True), "pass")


class TestTheFilterSource(unittest.TestCase):
    """Structural claims read from the runtime half."""

    def setUp(self):
        self.source = (_MODULE / "Gui" / "gestures.py").read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def _function(self, name):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return ast.unparse(node)
        raise AssertionError(name)

    def test_the_menu_is_picked_at_the_release_point(self):
        text = self._function("_right")
        self.assertIn("RightButtonTracker", self.source)
        self.assertIn("show_viewport_context_menu(g, w, p)", text)
        self.assertIn("self.right.release(point)", text)

    def test_the_old_unconditional_swallow_is_gone(self):
        text = self._function("eventFilter")
        self.assertNotIn("self.context_press = True", text)

    def test_shift_add_never_removes(self):
        text = self._function("_shift_add")
        self.assertIn("addSelection", text)
        for forbidden in ("removeSelection", "clearSelection"):
            self.assertNotIn(forbidden, text)

    def test_the_menu_uses_the_shared_target_rule(self):
        text = self._function("show_viewport_context_menu")
        self.assertIn("context_target", text)
        self.assertIn("menu_model", text)
        self.assertNotIn("actions_for_entries", text)

    def test_the_native_menu_entry_is_a_plain_action(self):
        text = self._function("show_viewport_context_menu")
        self.assertNotIn("setCheckable", text)

    def test_layering_holds(self):
        self.assertNotIn("from foamcad", self.source)


class TestFocusClicks(unittest.TestCase):
    """F5 (Shift adds, Ctrl removes) and F6 (plain clicks pass through ghosted faces)."""

    def test_shift_adds_the_nearest_face_even_if_ghosted(self):
        self.assertEqual(focus_click_action("shift", [True, False]), ("add", 0))

    def test_ctrl_removes_the_nearest_focused_face(self):
        self.assertEqual(focus_click_action("ctrl", [True, False, False]), ("remove", 1))
        self.assertEqual(focus_click_action("ctrl", [True, True]), ("pass", None))

    def test_a_plain_click_passes_through_ghosted_faces(self):
        self.assertEqual(focus_click_action("", [True, True, False]), ("select", 2))

    def test_a_plain_click_on_a_focused_face_is_foamcads(self):
        self.assertEqual(focus_click_action("", [False, True]), ("pass", None))

    def test_all_ghosted_selects_nothing(self):
        self.assertEqual(focus_click_action("", [True, True]), ("clear", None))

    def test_nothing_under_the_pointer_or_another_modifier_passes(self):
        self.assertEqual(focus_click_action("", []), ("pass", None))
        self.assertEqual(focus_click_action("other", [True]), ("pass", None))


class TestFilterSourceFocusAndGestures(unittest.TestCase):
    def test_a_second_click_with_a_gesture_is_swallowed_before_native_promotion(self):
        text = (_MODULE / "Gui" / "gestures.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        press = next(ast.unparse(n) for n in ast.walk(tree)
                     if isinstance(n, ast.FunctionDef) and n.name == "_press")
        self.assertIn("_pending_gesture(clicks)", press)
        release = next(ast.unparse(n) for n in ast.walk(tree)
                       if isinstance(n, ast.FunctionDef) and n.name == "_release")
        self.assertNotIn("apply_gesture", release)


if __name__ == "__main__":
    unittest.main()
