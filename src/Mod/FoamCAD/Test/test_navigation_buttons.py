# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2264: the 3D view's held buttons, as Gui/gestures.py tracks them.

A release the view never received (swallowed by an agent request's busy filter, or
taken by a popup) left CAD navigation orbiting with no button held, and with
left+middle stuck it ate every wheel event. `NavigationButtons` names the buttons a
later event shows up, and the buttons Esc must release. The live path is
`Test/bug2264_navigation_gui_check.py`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Gui"))

from gestures import NavigationButtons, button_bits  # noqa: E402

LEFT, RIGHT, MIDDLE = 1, 2, 4


class NavigationButtonsTest(unittest.TestCase):
    def test_delivered_release_leaves_nothing_lost(self):
        nav = NavigationButtons()
        nav.pressed(MIDDLE)
        nav.pressed(RIGHT)
        nav.released(RIGHT)
        nav.released(MIDDLE)
        self.assertEqual(nav.lost(0), 0)

    def test_swallowed_release_is_lost_once_the_button_is_up(self):
        nav = NavigationButtons()
        nav.pressed(MIDDLE)
        nav.pressed(RIGHT)
        nav.released(MIDDLE)  # the right release never reached the view
        self.assertEqual(nav.lost(RIGHT), 0, "still held: nothing to give back")
        self.assertEqual(nav.lost(0), RIGHT)

    def test_lost_stays_until_released(self):
        nav = NavigationButtons()
        nav.pressed(LEFT)
        nav.pressed(MIDDLE)
        self.assertEqual(nav.lost(0), LEFT | MIDDLE)
        self.assertEqual(nav.lost(0), LEFT | MIDDLE, "a release that did not get through is retried")
        nav.released(LEFT)
        nav.released(MIDDLE)
        self.assertEqual(nav.lost(0), 0)

    def test_escape_releases_all_and_swallows_the_real_release_once(self):
        nav = NavigationButtons()
        nav.pressed(MIDDLE)
        nav.pressed(RIGHT)
        for bit in button_bits(nav.escape()):
            nav.ended_by_escape(bit)
        self.assertEqual(nav.down, 0)
        self.assertTrue(nav.swallow_release(RIGHT))
        self.assertFalse(nav.swallow_release(RIGHT))
        self.assertTrue(nav.swallow_release(MIDDLE))

    def test_escape_in_native_edit_keeps_the_left_drag(self):
        """BUG-2241 (W7-X24): a synthetic left release reached the Sketcher before its own Esc handling and
        committed the drag; in a native edit Esc leaves the left button to the editor (cancelDragMove)."""
        nav = NavigationButtons()
        nav.pressed(LEFT)
        nav.pressed(MIDDLE)
        self.assertEqual(nav.escape(editing=True), MIDDLE)
        self.assertEqual(nav.escape(), LEFT | MIDDLE)

    def test_escape_ended_release_not_due_after_a_new_press_or_when_up(self):
        nav = NavigationButtons()
        nav.pressed(RIGHT)
        nav.ended_by_escape(RIGHT)
        nav.press_seen(RIGHT)
        self.assertFalse(nav.swallow_release(RIGHT))
        nav.ended_by_escape(RIGHT)
        nav.lost(0)  # an event shows it up: its release went elsewhere
        self.assertFalse(nav.swallow_release(RIGHT))

    def test_escape_keeps_a_button_an_edit_drag_owns(self):
        """BUG-2241: a sketch drag's left button is not released by Esc; the Sketcher cancels that drag itself."""
        nav = NavigationButtons()
        nav.pressed(LEFT)
        nav.pressed(MIDDLE)
        self.assertEqual(nav.escape(LEFT), MIDDLE)
        self.assertEqual(nav.escape(), LEFT | MIDDLE)
        nav.released(MIDDLE)
        self.assertEqual(list(button_bits(nav.escape(LEFT))), [])

    def test_button_bits(self):
        self.assertEqual(list(button_bits(0)), [])
        self.assertEqual(list(button_bits(LEFT | MIDDLE)), [LEFT, MIDDLE])


if __name__ == "__main__":
    unittest.main()
