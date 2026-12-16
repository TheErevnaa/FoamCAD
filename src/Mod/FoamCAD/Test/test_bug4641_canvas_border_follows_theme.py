# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4641: the in-canvas value box kept its sky-blue border (rgba(0, 180, 240)) in the Light theme.

The border, the focus border and the leader lines take ``border``/``focus`` from Gui/canvas_theme.py: black in a
light theme, the theme's own border colour in a dark one; no sky blue anywhere (owner). Plain CPython.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import canvas_theme  # noqa: E402


class CanvasBorderFollowsTheme(unittest.TestCase):
    def test_light_border_is_black_dark_uses_the_theme_border(self):
        light, dark = canvas_theme.colours(True), canvas_theme.colours(False)
        self.assertEqual((light["border"], light["focus"], light["accent"]), ("0, 0, 0", "#000000", "#000000"))
        self.assertEqual((dark["border"], dark["focus"]), ("12, 12, 12", "#ffffff"))

    def test_no_blue_in_either_set(self):
        for light in (True, False):
            for key, value in canvas_theme.colours(light).items():
                if value.startswith("#"):
                    r, g, b = (int(value[i:i + 2], 16) for i in (1, 3, 5))
                else:
                    r, g, b = (int(v) for v in value.split(","))
                self.assertLess(b - max(r, g), 40, (light, key, value))

    def test_no_box_hard_codes_the_blue(self):
        for name in ("manipulator.py", "pick_list.py"):
            text = (ROOT / "Gui" / name).read_text(encoding="utf-8")
            for blue in ("0, 180, 240", "#00b4f0"):
                self.assertNotIn(blue, text, name)


class EmptyThemeKeepsTheRunningTheme(unittest.TestCase):
    """BUG-4633: an empty Theme with FreeCAD.qss made Preferences pick FreeCAD Light, whatever ran."""

    def test_a_set_theme_is_kept(self):
        self.assertEqual(canvas_theme.running_theme("FreeCAD Dark", "FreeCAD.qss", 0xF7F7F7FF), "FreeCAD Dark")

    def test_the_shared_sheet_resolves_by_the_view_background(self):
        self.assertEqual(canvas_theme.running_theme("", "FreeCAD.qss", 522133503), "FreeCAD Dark")  # Dark pack
        self.assertEqual(canvas_theme.running_theme("", "FreeCAD.qss", 4160223231), "FreeCAD Light")  # Light pack

    def test_other_sheets_are_left_to_preferences(self):
        self.assertEqual(canvas_theme.running_theme("", "", 522133503), "")
        self.assertEqual(canvas_theme.running_theme("", "Behave-dark.qss", 522133503), "")


if __name__ == "__main__":
    unittest.main()
