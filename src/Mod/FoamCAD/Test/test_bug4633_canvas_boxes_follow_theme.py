# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4633: the in-canvas value box stayed near-black with white text in the Light theme.

The value pill, the dimension boxes and the chips take their colours from Gui/canvas_theme.py: the old dark set
unchanged in a dark theme, a light set in a light one. Plain CPython.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import canvas_theme  # noqa: E402


def luminance(hex_colour):
    r, g, b = (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class CanvasBoxesFollowTheme(unittest.TestCase):
    def test_dark_set_is_the_old_look(self):
        dark = canvas_theme.colours(False)
        self.assertEqual((dark["panel"], dark["field"], dark["value"]), ("24, 28, 36", "0, 0, 0", "#ffffff"))

    def test_light_set_is_light_with_dark_text(self):
        light = canvas_theme.colours(True)
        self.assertGreater(min(int(v) for v in light["panel"].split(",")), 230)
        for key in ("value", "accent", "text", "soft"):
            self.assertLess(luminance(light[key]), 0.4, key)

    def test_every_box_uses_it(self):
        for name, marker in (("manipulator.py", 'themed("""'), ("manipulator.py", "themed(_CANVAS_STYLE"),
                             ("pick_list.py", "themed(self.STYLE)")):
            text = (ROOT / "Gui" / name).read_text(encoding="utf-8")
            self.assertIn(marker, text, name)
            self.assertNotIn("rgba(24, 28, 36", text, name)


if __name__ == "__main__":
    unittest.main()
