# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3837: Measure drew little in the view. Two faces at 90 degrees showed the angle only in the panel; a
pair's distance and centre labels sat on each other; one pick (radius, length, area, volume) wrote nothing.

`measure_overlay.label_lines` now writes a pair's angle (when not parallel) at the first closest point, merges two
labels that would overlap into one, and writes one pick's radius, length, area or volume at its centre
(`quick_reading` gives that centre as `at_mm`).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad.measure_ext import quick_reading  # noqa: E402
from Gui import measure_overlay  # noqa: E402
from test_quick_reading import V  # noqa: E402


def fmt(value, dimension="length"):
    return "%g %s" % (value, {"length": "mm", "area": "mm2", "volume": "mm3"}[dimension])


class Box:
    def __init__(self, centre):
        self.Center = V(*centre)


class Circle:
    def __init__(self, radius, centre):
        self.Radius, self.Center = radius, V(*centre)


class Edge:
    ShapeType = "Edge"

    def __init__(self, curve, length, centre):
        self.Curve, self.Length, self.BoundBox = curve, length, Box(centre)


class Face:
    ShapeType = "Face"

    def __init__(self, area, centre):
        self.Surface, self.Area, self.BoundBox = object(), area, Box(centre)


class CanvasLabels(unittest.TestCase):
    def test_angle_of_touching_faces_is_written(self):
        reading = {"kind": "pair", "min_distance_mm": 0.0, "closest_points_mm": ((1, 2, 3), (1, 2, 3)),
                   "angle_deg": 90.0}
        self.assertEqual(measure_overlay.label_lines(reading, fmt), ((((1, 2, 3), (1, 2, 3)), "90.00°"),))

    def test_parallel_faces_write_no_angle(self):
        reading = {"kind": "pair", "min_distance_mm": 10.0, "closest_points_mm": ((0, 0, 0), (0, 0, 10)),
                   "angle_deg": 0.0}
        self.assertEqual(measure_overlay.label_lines(reading, fmt), ((((0, 0, 0), (0, 0, 10)), "10 mm"),))

    def test_overlapping_labels_become_one(self):
        reading = {"kind": "pair", "min_distance_mm": 14.0, "closest_points_mm": ((3, 0, 0), (17, 0, 0)),
                   "centres": True, "centre_points_mm": ((0, 0, 0), (20, 0, 0)), "centre_distance_mm": 20.0}
        drawn = measure_overlay.label_lines(reading, fmt)
        self.assertEqual(drawn[0][1], "14 mm  centres 20 mm")
        self.assertEqual(drawn[1], (((0, 0, 0), (20, 0, 0)), ""))

    def test_separate_labels_stay_apart(self):
        reading = {"kind": "pair", "min_distance_mm": 5.0, "closest_points_mm": ((0, 50, 0), (0, 55, 0)),
                   "centres": True, "centre_points_mm": ((0, 0, 0), (20, 0, 0)), "centre_distance_mm": 20.0}
        drawn = measure_overlay.label_lines(reading, fmt)
        self.assertEqual([text for _segment, text in drawn], ["5 mm", "centres 20 mm"])

    def test_one_pick_writes_its_value_at_its_centre(self):
        circle = quick_reading([Edge(Circle(4.0, (7, 8, 9)), 25.13, (7, 8, 9))])
        self.assertEqual(measure_overlay.label_lines(circle, fmt), ((((7.0, 8.0, 9.0), (7.0, 8.0, 9.0)), "R 4 mm"),))
        face = quick_reading([Face(12.5, (1, 1, 0))])
        self.assertEqual(measure_overlay.label_lines(face, fmt), ((((1.0, 1.0, 0.0), (1.0, 1.0, 0.0)), "12.5 mm2"),))


if __name__ == "__main__":
    unittest.main()
