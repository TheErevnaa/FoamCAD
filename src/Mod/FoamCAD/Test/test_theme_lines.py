# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-129: the default line colour follows the 3D background."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import theme_lines as tl  # noqa: E402

#: Packed background colours of the stock packs (src/Gui/PreferencePacks).
DARK = 522133503     # stock Dark, #1f1f1f
LIGHT = 4160223231   # stock Light
CLASSIC = {"BackgroundColor": 336897023, "BackgroundColor2": 859006463,
           "BackgroundColor3": 2543299327, "BackgroundColor4": 1869583359}


class ThemeLines(unittest.TestCase):
    def test_dark_background_gets_white_lines(self):
        self.assertEqual(tl.updated_line_colour(tl.STOCK_LINE, [DARK]), tl.WHITE)

    def test_light_background_gets_black_lines(self):
        self.assertEqual(tl.updated_line_colour(tl.STOCK_LINE, [LIGHT]), tl.BLACK)

    def test_switching_theme_flips_the_colour_back(self):
        self.assertEqual(tl.updated_line_colour(tl.WHITE, [LIGHT]), tl.BLACK)
        self.assertEqual(tl.updated_line_colour(tl.BLACK, [DARK]), tl.WHITE)

    def test_no_change_when_already_right(self):
        self.assertIsNone(tl.updated_line_colour(tl.WHITE, [DARK]))

    def test_a_users_own_colour_is_kept(self):
        self.assertIsNone(tl.updated_line_colour(0xFF0000FF, [DARK]))

    def test_gradient_uses_its_end_colours(self):
        self.assertEqual(tl.background_colours(False, False, CLASSIC),
                         [CLASSIC["BackgroundColor2"], CLASSIC["BackgroundColor3"]])
        self.assertEqual(len(tl.background_colours(False, True, CLASSIC)), 3)
        self.assertEqual(tl.background_colours(True, True, CLASSIC), [CLASSIC["BackgroundColor"]])

    def test_chosen_colour_is_readable(self):
        for background in (DARK, LIGHT):
            chosen = tl.line_colour_for([background])
            self.assertGreaterEqual(tl.contrast_ratio(tl._hex(chosen), tl._hex(background)), 4.5)

    def test_stock_colour_matches_foamcad_default(self):
        # Gui/ViewParams.h: DefaultShapeLineColor defaults to 421075455 (#191919).
        self.assertEqual(tl.STOCK_LINE, 421075455)

    def test_installed_at_start_up(self):
        source = (Path(__file__).resolve().parents[1] / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn('("theme lines", "Gui.theme_lines", "install_theme_lines")', source)


if __name__ == "__main__":
    unittest.main()
