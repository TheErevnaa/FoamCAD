# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-9: a report gives its lengths, areas and volumes in the unit system in force (plain CPython)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import measure_zone, result_text  # noqa: E402

_PER = {"length": (25.4, "in"), "area": (25.4 ** 2, "in²"), "volume": (25.4 ** 3, "in³"), "mass": (0.45359237, "lb")}


def _inch(value, dimension):
    size, unit = _PER[dimension]
    return value / size, unit


class ReportUnitsTest(unittest.TestCase):
    def setUp(self):
        self.before = measure_zone.UNIT[0], measure_zone.DECIMALS[0]
        measure_zone.DECIMALS[0] = 2  # an earlier test may leave another preference
        measure_zone.UNIT[0] = _inch

    def tearDown(self):
        measure_zone.UNIT[0], measure_zone.DECIMALS[0] = self.before

    def lines(self, make, payload, *wanted):
        text = "\n".join(make(payload))
        for word in wanted:
            self.assertIn(word, text)
        self.assertNotRegex(text, r"\bmm")

    def test_control_volume_and_area_of_a_body(self):
        self.lines(result_text._measurement, {"volume_mm3": 25.4 ** 3, "area_mm2": 6 * 25.4 ** 2}, "1 in³", "6 in²")

    def test_distance_and_faces(self):
        self.lines(result_text._measurement,
                   {"distance_mm": 25.4, "centre_distance_mm": 50.8,
                    "first": {"ref": "A.Face2", "area_mm2": 25.4 ** 2}, "second": {"ref": "B.Edge1", "length_mm": 76.2}},
                   "1 in", "2 in", "1 in²", "3 in")

    def test_bounding_box(self):
        self.lines(result_text._measurement, {"bounding_box_mm": {"min": [0, 0, 0], "max": [25.4, 50.8, 76.2]}},
                   "1 x 2 x 3 in")

    def test_interference(self):
        self.lines(result_text._interference,
                   {"pairs": [{"left": "A", "right": "B", "interferes": True, "common_volume_mm3": 25.4 ** 3},
                              {"left": "A", "right": "C", "contact_only": True, "common_area_mm2": 25.4 ** 2}]},
                   "1 in³", "1 in²")

    def test_clearance(self):
        self.lines(result_text._clearance, {"minimum_clearance_mm": 25.4,
                                            "pairs": [{"left": "A", "right": "B", "clearance_mm": 50.8}]}, "1 in", "2 in")

    def test_wall_thickness(self):
        self.lines(result_text._wall, {"minimum_thickness_mm": 25.4, "object": "A", "minimum_pair": ["Face1", "Face2"]},
                   "1 in")

    def test_tolerance_report_keeps_three_figures(self):
        self.lines(result_text._tolerance, {"target": "A", "passed": True, "edges": 20, "max_edge_mm": 25.4e-7,
                                            "max_gap_mm": 0.0123456 * 25.4, "limit_mm": 25.4},
                   "largest tolerance 1e-07 in, largest gap 0.0123 in (limit 1 in)")

    def test_comparison_keeps_five_figures(self):
        volume = {"added": 1.2345678 * 25.4 ** 3, "removed": 2 * 25.4 ** 3, "common": 0}
        self.lines(result_text._comparison, {"target": "A", "reference": "B", "volume": volume},
                   "added 1.2346 in³ (green), removed 2 in³ (red), common 0 in³")
        self.lines(result_text._comparison, {"identical": True, "tolerance_mm": 0.0254}, "identical within 0.001 in.")

    def test_mass_moments_are_mass_times_length_squared(self):
        self.lines(result_text.mass_lines, {"mass_kg": 0.45359237, "density_kg_m3": 7850, "principal_moments_kg_mm2":
                                            [0.45359237 * 25.4 ** 2, 0.45359237, 0]}, "Principal moments 1, 0.00155, 0 lb*in^2")

    def test_inertia_about_a_line_in_the_measure_panel(self):
        moment = 3 * 25.4 ** 5
        self.assertEqual(measure_zone.inertia_text({"inertia_about_mm5": moment}), "3.00 in⁵")
        density = 0.45359237 / 25.4 ** 3 * 1e9  # 1 lb/in³
        self.assertEqual(measure_zone.inertia_text({"inertia_about_mm5": moment, "density_kg_m3": density}), "3.00 lb·in²")

    def test_curvature_of_a_face(self):
        self.lines(result_text._curvature_report, {"faces": [{"face": "F", "surface_type": "BSpline",
                                                              "principal_curvature_per_mm": [1 / 25.4, 0]}]}, "1, 0 /in")

    def test_quality_legend_keeps_its_order(self):
        self.assertEqual(result_text.quality_legend("curvature", {"faces": [{"max_curvature": 2 / 25.4, "samples": 9}]}),
                         "Blue: 0 1/in   Green: 1 1/in   Red: 2 1/in (highest curvature)   Grey: not sampled")
        self.assertEqual(result_text.quality_legend("deviation", {"faces": [{"max_mm": 50.8}]}),
                         "Blue: 0 in   Green: 1 in   Red: 2 in (highest deviation)   Grey: not sampled")


class MillimetreSystemTest(unittest.TestCase):
    """The mm system of the application (its names for 1 mm, 1 mm^3 and 1 kg): the texts read as they always did."""

    def setUp(self):
        self.before = measure_zone.UNIT[0], measure_zone.DECIMALS[0]
        measure_zone.DECIMALS[0] = 2  # an earlier test may leave another preference
        measure_zone.UNIT[0] = lambda value, dimension: (value, {"length": "mm", "volume": "mm³", "mass": "kg"}[dimension])

    def tearDown(self):
        measure_zone.UNIT[0], measure_zone.DECIMALS[0] = self.before

    def test_texts(self):
        self.assertIn("largest tolerance 1e-07 mm, largest gap 2.5e-07 mm (limit 0.01 mm)", result_text._tolerance(
            {"max_edge_mm": 1e-7, "max_gap_mm": 2.5e-7, "limit_mm": 0.01})[0])
        self.assertIn("added 500 mm3 (green), removed 1131 mm3 (red), common 22869 mm3", result_text._comparison(
            {"volume": {"added": 500, "removed": 1131, "common": 22869}})[0])
        self.assertEqual(measure_zone.inertia_text({"inertia_about_mm5": 5}), "5.00 mm⁵")
        self.assertEqual(measure_zone.inertia_text({"inertia_about_mm5": 5e9, "density_kg_m3": 2}), "10.00 kg·mm²")
        self.assertEqual(result_text.mass_lines({"mass_kg": 1, "density_kg_m3": 7850, "principal_moments_kg_mm2":
                                                 [1.5, 1.5, 2]})[-1], "Principal moments 1.5, 1.5, 2 kg*mm^2")
        self.assertEqual(result_text.quality_legend("deviation", {"faces": [{"max_mm": 0.2}]}),
                         "Blue: 0 mm   Green: 0.1 mm   Red: 0.2 mm (highest deviation)   Grey: not sampled")


if __name__ == "__main__":
    unittest.main()
