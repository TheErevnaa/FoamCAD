# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4639: the Dynamic Grid Options panel scrolled sideways and spent two lines on each check box.

Source-level guard for the options host (the GUI sweep Test/bug4639_options_width_gui_check.py measures every
panel): the body's labels wrap and its lists keep a short minimum before the scroll area takes it, a check box
carries its own label, and a value box beside its unit box has a capped width. Plain CPython.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOST = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")


class OptionsFitWidth(unittest.TestCase):
    def test_body_is_fitted_before_the_scroll_area_takes_it(self):
        self.assertIn("def _fit_width(body)", HOST)
        self.assertLess(HOST.index("    _fit_width(body)\n"), HOST.index("    scroll.setWidget(body)\n"))

    def test_check_box_holds_its_label(self):
        self.assertIn('if row is None and field.kind == "bool":', HOST)
        self.assertIn("widget.setText(label)", HOST)
        self.assertIn("rows[field.name] = (widget, widget)", HOST)

    def test_value_box_is_capped_beside_its_unit(self):
        self.assertIn("widget.setMaximumWidth(_VALUE_WIDTH)", HOST)
        self.assertIn("units.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)", HOST)


if __name__ == "__main__":
    unittest.main()
