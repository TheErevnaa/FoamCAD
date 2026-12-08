# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4629: the Fillet canvas chip named its value twice (Constant: "Radius Radius").

A chip draws its title (the move grip) and each value's label (the scrub handle) side by side; the Fillet
panel passed the same word for both."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import fillet_stations as fs  # noqa: E402


class FilletChipLabels(unittest.TestCase):
    def test_no_chip_repeats_its_title_as_its_label(self):
        seen = 0
        for mode, chips in fs.MODE_CHIPS.items():
            self.assertIn(mode, fs.MODES)
            for name, title, label, field, at in chips:
                seen += 1
                self.assertNotEqual(title.lower(), label.lower(), (mode, name))
                self.assertIn(field, fs.MODE_FIELDS[mode])
                self.assertTrue(0.0 <= at <= 1.0)
        self.assertEqual(seen, 4)

    def test_constant_reads_radius_once(self):
        (name, title, label, field, at), = fs.MODE_CHIPS["Constant"]
        self.assertEqual([title, label].count("Radius"), 1)
        self.assertEqual((name, field, at), ("radius", "radius", 0.5))

    def test_the_panel_builds_its_chips_from_the_table(self):
        source = (Path(fs.__file__).with_name("fillet_panel.py")).read_text(encoding="utf-8")
        self.assertIn("fs.MODE_CHIPS.get(mode, ())", source)


if __name__ == "__main__":
    unittest.main()
