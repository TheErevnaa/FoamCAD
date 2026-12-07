"""BUG-3649: the Inspect density placeholder said "e.g. 7850 or 7.85", so 7.85 typed bare (kg/m3) gave a mass
1000 times too small. The placeholder now says a plain number is kg/m3 (source guard: the field is GUI-only), and the result names a
density below 25 kg/m3 as a likely g/cm3 value typed without its unit."""

import unittest
from pathlib import Path


class DensityPlaceholder(unittest.TestCase):
    def test_placeholder_names_the_bare_unit(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "panel_query.py").read_text(encoding="utf-8")
        self.assertIn('setPlaceholderText(tr("e.g. 7850 (a plain number is kg/m3) or 7.85 g/cm3"))', source)
        self.assertNotIn('tr("e.g. 7850 or 7.85 g/cm3")', source)


class LightDensityHint(unittest.TestCase):
    def test_bare_g_cm3_value_gets_a_unit_hint(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))
        import result_text as rt
        light = rt.mass_lines({"mass_kg": 0.0001, "density_kg_m3": 7.85})
        self.assertEqual(len(light), 2)
        self.assertIn("if you meant g/cm3, type the unit (e.g. 7.85 g/cm3)", light[1])
        self.assertEqual(len(rt.mass_lines({"mass_kg": 0.1, "density_kg_m3": 7850.0})), 1)


if __name__ == "__main__":
    unittest.main()
