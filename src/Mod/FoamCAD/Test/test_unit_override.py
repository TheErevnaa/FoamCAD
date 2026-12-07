# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-9): the per-field unit combo converts instead of re-reading the number."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui"))

import unit_override as units  # noqa: E402


class TestConvert(unittest.TestCase):
    def test_length_conversions(self):
        self.assertAlmostEqual(units.convert(25.4, "length", "mm", "in"), 1.0)
        self.assertAlmostEqual(units.convert(1, "length", "ft", "mm"), 304.8)
        self.assertAlmostEqual(units.convert(2, "length", "m", "cm"), 200.0)
        self.assertEqual(units.convert(7.5, "length", "mm", "mm"), 7.5)

    def test_angle_conversions(self):
        self.assertAlmostEqual(units.convert(180, "angle", "deg", "rad"), 3.141592653589793)
        self.assertAlmostEqual(units.convert(3.141592653589793 / 2, "angle", "rad", "deg"), 90.0)

    def test_round_trip(self):
        for unit in ("mm", "cm", "m", "in", "ft"):
            there = units.convert(12.345, "length", "mm", unit)
            self.assertAlmostEqual(units.convert(there, "length", unit, "mm"), 12.345)

    def test_unknown_unit_is_refused(self):
        with self.assertRaises(ValueError):
            units.convert(1, "length", "mm", "furlong")
        with self.assertRaises(ValueError):
            units.convert(1, "volume", "mm", "mm")


class TestSchemaDefault(unittest.TestCase):
    def test_default_length_unit_follows_the_unit_schema(self):
        self.assertEqual(units.default_length_unit(0), "mm")
        self.assertEqual(units.default_length_unit(1), "m")
        self.assertEqual(units.default_length_unit(2), "mm")
        self.assertEqual(units.default_length_unit(5), "in")
        self.assertEqual(units.default_length_unit(9), "ft")
        self.assertEqual(units.default_length_unit(99), "mm")


class TestRange(unittest.TestCase):
    def test_a_range_in_millimetres_is_rescaled_for_the_shown_unit(self):
        self.assertEqual(units.rescale_range((0.0, 25.4), "length", "in"), (0.0, 1.0))
        low, high = units.rescale_range((-1.0e6, 1.0e6), "length", "m")
        self.assertAlmostEqual(high, 1000.0)


if __name__ == "__main__":
    unittest.main()
