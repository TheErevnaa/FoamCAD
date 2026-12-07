# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q22 / UX-10: source-level guards for the accessibility fixes the live check
(q22_scaling_keyboard_gui_check.py) proved: option value and unit boxes carry
accessible names, the options scroll area is not a dead Tab stop, and the
in-canvas value pill's field is tied to its label."""
from __future__ import annotations

import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[1] / "Gui"
OPTIONS = (GUI / "options_host.py").read_text("utf-8")
MANIPULATOR = (GUI / "manipulator.py").read_text("utf-8")


class AccessibilityGuards(unittest.TestCase):
    def test_option_value_box_is_named_after_its_field(self):
        # label = tr(field.label): the i18n pass names the box with the translated label
        self.assertIn("widget.setAccessibleName(label)", OPTIONS)

    def test_option_unit_box_is_named(self):
        self.assertIn('units.setAccessibleName(f"{label} unit")', OPTIONS)

    def test_options_scroll_area_is_not_a_tab_stop(self):
        self.assertIn("scroll.setFocusPolicy(QtCore.Qt.NoFocus)", OPTIONS)

    def test_value_pill_field_is_the_label_buddy(self):
        self.assertIn("self.label.setBuddy(self.line_edit)", MANIPULATOR)


if __name__ == "__main__":
    unittest.main()
