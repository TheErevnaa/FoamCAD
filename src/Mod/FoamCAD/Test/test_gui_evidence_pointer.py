# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5106: a real pointer move without a button must not end a drag that a GUI check simulates."""
import ast
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
import gui_evidence as ge  # noqa: E402

GUARD = {"_re": re}
exec(compile(ge._POINTER_GUARD, "_POINTER_GUARD", "exec"), GUARD)  # noqa: S102 - the driver's own source
LEFT, RIGHT, NONE = 1, 2, 0


class Pointer(unittest.TestCase):
    def setUp(self):
        self.pointer = GUARD["HeldPointer"]()

    def test_a_real_move_without_a_button_is_dropped_only_while_the_check_holds_one(self):
        decide = self.pointer.decide
        self.assertFalse(decide("move", True, NONE, 0, 0.0))
        self.assertFalse(decide("press", False, LEFT, LEFT, 1.0))
        self.assertTrue(decide("move", True, NONE, 0, 1.1))
        self.assertFalse(decide("release", False, LEFT, 0, 1.2))
        self.assertFalse(decide("move", True, NONE, 0, 1.3))
        self.assertEqual(self.pointer.dropped, 1)

    def test_everything_else_passes_while_a_button_is_held(self):
        decide = self.pointer.decide
        decide("press", False, LEFT, LEFT, 0.0)
        self.assertFalse(decide("move", False, NONE, LEFT, 0.1))  # the check's own drag
        self.assertFalse(decide("move", False, NONE, 0, 0.2))  # the check's own "button is up" (BUG-2264)
        self.assertFalse(decide("move", True, NONE, LEFT, 0.3))  # a real drag
        self.assertFalse(decide("press", True, LEFT, LEFT, 0.4))
        self.assertFalse(decide("release", True, LEFT, 0, 0.5))
        self.assertEqual(self.pointer.dropped, 0)

    def test_the_second_button_keeps_the_hold(self):
        decide = self.pointer.decide
        decide("press", False, LEFT, LEFT, 0.0)
        decide("press", False, RIGHT, LEFT | RIGHT, 0.1)
        decide("release", False, LEFT, RIGHT, 0.2)
        self.assertTrue(decide("move", True, NONE, 0, 0.3))
        decide("release", False, RIGHT, 0, 0.4)
        self.assertFalse(decide("move", True, NONE, 0, 0.5))

    def test_a_release_that_never_comes_ends_after_the_limit(self):
        self.pointer.decide("press", False, LEFT, LEFT, 0.0)
        self.assertTrue(self.pointer.decide("move", True, NONE, 0, 30.0))
        self.assertFalse(self.pointer.decide("move", True, NONE, 0, 30.1))

    def test_a_real_press_holds_nothing(self):
        self.pointer.decide("press", True, LEFT, LEFT, 0.0)
        self.assertFalse(self.pointer.decide("move", True, NONE, 0, 0.1))

    def test_a_check_can_ask_for_the_real_moves_and_the_next_check_starts_afresh(self):
        self.pointer.start("x = 1\nGUI_EVIDENCE_REAL_MOVES = True  # why\n")
        self.pointer.decide("press", False, LEFT, LEFT, 0.0)
        self.assertFalse(self.pointer.decide("move", True, NONE, 0, 0.1))
        self.pointer.start("")
        self.assertFalse(self.pointer.decide("move", True, NONE, 0, 0.2))  # that press belonged to the last check
        self.pointer.decide("press", False, LEFT, LEFT, 0.3)
        self.assertTrue(self.pointer.decide("move", True, NONE, 0, 0.4))

    def test_the_driver_carries_it_and_writes_the_count(self):
        ast.parse(ge._DRIVER)
        self.assertNotIn("@POINTER_GUARD@", ge._DRIVER)
        self.assertIn("class HeldPointer", ge._DRIVER)
        self.assertIn('record["real_moves_dropped"] = _POINTER.dropped', ge._DRIVER)
        self.assertIn('getattr(gestures._FILTER[0], "replaying", False)', ge._DRIVER)  # Esc: FoamCAD's own release
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui", "gestures.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("_FILTER = [None]", source)
        self.assertIn("self.replaying = True", source)


if __name__ == "__main__":
    unittest.main()
