"""BUG-3739: axis-to-axis between coaxial cylinders read 50 mm (the offset of their axis points), not 0."""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad.measure_ext import quick_reading  # noqa: E402
from test_quick_reading import V, Shape  # noqa: E402


class Cylinder:
    def __init__(self, radius, point, axis):
        self.Radius, self.Center, self.Axis = radius, V(*point), V(*axis)


def cylinder_face(radius, point, axis):
    return Shape("Face", point, ((0, 0, 0), (0, 0, 0)), Surface=Cylinder(radius, point, axis), Area=100.0,
                 Edges=[])


class AxisDistance(unittest.TestCase):
    def test_coaxial_reads_zero(self):
        reading = quick_reading([cylinder_face(15, (0, 0, 0), (0, 0, 1)), cylinder_face(12.5, (0, 0, 50), (0, 0, -1))])
        self.assertTrue(reading["centres"])
        self.assertAlmostEqual(reading["centre_distance_mm"], 0.0, places=9)

    def test_parallel_axes_read_their_spacing(self):
        reading = quick_reading([cylinder_face(4, (0, 0, 0), (0, 0, 1)), cylinder_face(4, (30, 40, 25), (0, 0, 2))])
        self.assertAlmostEqual(reading["centre_distance_mm"], 50.0, places=9)

    def test_skew_axes_read_the_common_perpendicular(self):
        reading = quick_reading([cylinder_face(4, (0, 0, 0), (1, 0, 0)), cylinder_face(4, (5, 7, 3), (0, 1, 0))])
        self.assertAlmostEqual(reading["centre_distance_mm"], 3.0, places=9)
        self.assertTrue(math.isclose(reading["centre_points_mm"][0][0], 5.0))


if __name__ == "__main__":
    unittest.main()
