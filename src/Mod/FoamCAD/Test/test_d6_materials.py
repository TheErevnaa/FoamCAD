# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 (wave D): the material library and the custom property table (pure side).

Runs without FoamCAD. R1-A25 / R3-B16 / R1-m129.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import materials  # noqa: E402


class TestMaterialLibrary(unittest.TestCase):
    def test_known_material_has_density_and_colour(self):
        steel = materials.lookup("Steel")
        self.assertIsNotNone(steel)
        self.assertAlmostEqual(steel.density_kg_m3, 7850.0, delta=100.0)
        self.assertEqual(len(steel.colour), 3)
        self.assertTrue(all(0.0 <= c <= 1.0 for c in steel.colour))

    def test_lookup_ignores_case_and_spacing(self):
        self.assertIs(materials.lookup("  aluminium 6061 "), materials.lookup("Aluminium 6061"))

    def test_unknown_material_is_none_not_a_guess(self):
        self.assertIsNone(materials.lookup("Unobtainium"))
        self.assertIsNone(materials.lookup(""))

    def test_names_are_unique_and_sorted_for_a_picker(self):
        names = materials.names()
        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertEqual(len(names), len(set(n.lower() for n in names)))
        self.assertGreaterEqual(len(names), 10)

    def test_mass_from_volume_uses_kg_per_m3(self):
        # 1 litre of water is one kilogram: 1e6 mm^3 at 1000 kg/m^3.
        self.assertAlmostEqual(materials.mass_kg(1.0e6, 1000.0), 1.0, places=9)

    def test_mass_refuses_negative_density(self):
        with self.assertRaises(ValueError):
            materials.mass_kg(1.0, -1.0)


class TestCustomProperties(unittest.TestCase):
    def test_clean_strips_and_drops_empty_values(self):
        table = materials.clean_custom({" Finish ": " Anodised ", "Vendor": "", "Lot": 42})
        self.assertEqual(table, {"Finish": "Anodised", "Lot": "42"})

    def test_merge_empty_value_deletes_a_key(self):
        merged = materials.merge_custom({"A": "1", "B": "2"}, {"A": "", "C": "3"})
        self.assertEqual(merged, {"B": "2", "C": "3"})

    def test_a_blank_key_is_refused(self):
        with self.assertRaises(ValueError):
            materials.clean_custom({"  ": "x"})

    def test_parse_rows_reads_key_value_lines(self):
        self.assertEqual(materials.parse_rows("Finish = Anodised\nLot: 7\n\n#c\n"),
                         {"Finish": "Anodised", "Lot": "7"})


if __name__ == "__main__":
    unittest.main()
