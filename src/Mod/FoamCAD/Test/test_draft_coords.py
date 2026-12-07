# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-19: typed points in the Drafting point prompts (`Gui/draft_coords.py`).

The parser is pure; the hook into Draft is pinned as source, and the live half is
`draft_coords_gui_check.py`. Runs without FoamCAD.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui.draft_coords import is_coordinate_text, parse_coordinate  # noqa: E402


def close(test, got, want):
    (vector, relative), (wvector, wrelative) = got, want
    test.assertEqual(relative, wrelative)
    for a, b in zip(vector, wvector):
        test.assertAlmostEqual(a, b, places=9)


class TestWhatCountsAsAPoint(unittest.TestCase):
    def test_markers(self):
        for text in ("10,20", "@5,0", "@25<30", "25<30", "1;2;3", " @ 1 , 2 "):
            self.assertTrue(is_coordinate_text(text), text)
        for text in ("", "10", "-5", "12.5 mm", "x"):
            self.assertFalse(is_coordinate_text(text), text)

    def test_a_decimal_comma_locale_needs_the_semicolon(self):
        self.assertFalse(is_coordinate_text("1,5", decimal=","))
        self.assertTrue(is_coordinate_text("1,5;2", decimal=","))


class TestParsing(unittest.TestCase):
    def test_absolute(self):
        close(self, parse_coordinate("10,20"), ((10, 20, 0), False))
        close(self, parse_coordinate("10, 20, 5"), ((10, 20, 5), False))
        close(self, parse_coordinate("-1.5;2e1"), ((-1.5, 20, 0), False))

    def test_relative(self):
        close(self, parse_coordinate("@5,0"), ((5, 0, 0), True))
        close(self, parse_coordinate("@ -3,4,1"), ((-3, 4, 1), True))

    def test_polar(self):
        close(self, parse_coordinate("@25<30"), ((25 * math.cos(math.radians(30)), 12.5, 0), True))
        close(self, parse_coordinate("10<90"), ((0, 10, 0), False))
        close(self, parse_coordinate("@10<-90"), ((0, -10, 0), True))

    def test_decimal_comma(self):
        close(self, parse_coordinate("1,5;2,25", decimal=","), ((1.5, 2.25, 0), False))

    def test_units_through_the_converters(self):
        to_mm = {"1 in": 25.4, "2 cm": 20.0}.__getitem__
        to_deg = {"0.5 rad": math.degrees(0.5)}.__getitem__
        close(self, parse_coordinate("1 in,2 cm", to_mm=to_mm), ((25.4, 20.0, 0), False))
        close(self, parse_coordinate("@1 in<0.5 rad", to_mm=to_mm, to_deg=to_deg),
              ((25.4 * math.cos(0.5), 25.4 * math.sin(0.5), 0), True))

    def test_refusals_say_why(self):
        for text, why in (("@", "type x,y"), ("1,2,3,4", "two or three"), ("1,", "missing"),
                          ("a,b", "not a number"), ("5<x", "not an angle"), ("1<2<3", "one <")):
            with self.assertRaises(ValueError) as caught:
                parse_coordinate(text)
            self.assertIn(why, str(caught.exception), text)


class TestTheDraftHook(unittest.TestCase):
    def setUp(self):
        self.source = (_MODULE / "Gui" / "draft_coords.py").read_text(encoding="utf-8")

    def test_points_go_through_the_stock_point_path_in_plane_coordinates(self):
        self.assertIn("toolbar.validatePoint()", self.source)
        self.assertIn("toolbar.globalMode, toolbar.relativeMode = False, relative", self.source)
        self.assertIn("toolbar.globalMode, toolbar.relativeMode = saved", self.source)  # restored in finally

    def test_the_mouse_is_held_while_a_point_is_typed(self):
        self.assertIn("toolbar.mouse = False", self.source)
        self.assertIn("toolbar.mouse_delay_input_start = time.time()", self.source)

    def test_every_point_prompt_gets_it_once(self):
        self.assertIn("cls.pointUi = point_ui", self.source)
        self.assertIn('getattr(cls, "_foamcad_coordinate_entry", False)', self.source)
        drafting = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("installed = install_coordinate_entry()", drafting)
        self.assertIn("install_draft_helpers()  # BUG-990, PLAN-021 A3-19", drafting)


if __name__ == "__main__":
    unittest.main()
