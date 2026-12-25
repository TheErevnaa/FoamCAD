# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-14-1 (PLAN-038): the forms of the program use the number box that reads a decimal comma, not Qt's own."""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]


@unittest.skipUnless((SRC / "Gui").is_dir(), "needs the source tree")
class NumberBoxesOfTheFormsTest(unittest.TestCase):
    def test_no_form_has_the_plain_box(self):
        plain, own = [], 0
        for path in [p for part in ("Gui", "Mod") for p in (SRC / part).rglob("*.ui")]:
            root = ET.parse(path).getroot()
            classes = [w.get("class") for w in root.iter("widget")]
            if "QDoubleSpinBox" in classes:
                plain.append(path.relative_to(SRC).as_posix())
            if "Gui::DecimalSpinBox" in classes:
                own += 1
                declared = [c.findtext("class") for c in root.iter("customwidget")]
                self.assertEqual(declared.count("Gui::DecimalSpinBox"), 1, path.name)
        self.assertEqual(plain, [])
        self.assertGreater(own, 0)


if __name__ == "__main__":
    unittest.main()
