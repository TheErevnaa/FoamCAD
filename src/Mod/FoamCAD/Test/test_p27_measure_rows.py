"""BUG-3655: the Measure panel has a body's surface area and a bore's diameter. BUG-3582: two parallel planar faces
read the distance between their planes, not only the longer minimum between faces offset sideways. BUG-3858: the Hole
panel says whether Depth includes the tip."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import measure_zone as Z  # noqa: E402
from foamcad.cad import measure_ext as X  # noqa: E402


class P:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


def face(point):
    return SimpleNamespace(ShapeType="Face", Vertexes=[SimpleNamespace(Point=P(*point))])


class MeasureRows(unittest.TestCase):
    def test_a_body_reads_volume_and_surface_area(self):
        body = SimpleNamespace(ShapeType="Solid", Volume=1000.0, Area=600.0, Faces=[None] * 6)
        rows = dict(Z.reading_rows(X.quick_reading([body])))
        self.assertTrue(rows["Volume"].startswith("1000.00"))
        self.assertTrue(rows["Area"].startswith("600.00"))

    def test_a_large_body_is_not_integrated_twice(self):
        class Solid:
            ShapeType, Volume, Faces = "Solid", 1000.0, [None] * 500

            @property
            def Area(self):  # noqa: N802
                raise AssertionError("integrated")
        self.assertNotIn("area_mm2", X.quick_reading([Solid()]))

    def test_a_bore_reads_its_diameter(self):
        rows = dict(Z.reading_rows({"kind": "one", "type": "Face", "area_mm2": 10.0, "radius_mm": 4.5}))
        self.assertEqual((rows["Radius"], rows["Diameter"]), ("4.50 mm", "9.00 mm"))

    def test_the_gap_between_two_planes(self):
        gap = X.plane_gap(face((0, 0, 0)), face((2.5, 1.0, 1.0)), (0.0, 0.0, 2.0))
        self.assertAlmostEqual(gap, 1.0)
        self.assertIsNone(X.plane_gap(SimpleNamespace(ShapeType="Edge"), face((0, 0, 0)), (0, 0, 1)))

    def test_the_chip_names_both_when_they_differ(self):
        minimum = math.hypot(2.5, 1.0)
        text = Z.describe_pair({"kind": "pair", "min_distance_mm": minimum, "plane_distance_mm": 1.0,
                                "delta_mm": (2.5, 0.0, 1.0)})
        self.assertIn("planes 1.00 mm", text)
        self.assertIn("min 2.69 mm", text)
        text = Z.describe_pair({"kind": "pair", "min_distance_mm": 1.0, "plane_distance_mm": 1.0,
                                "delta_mm": (0.0, 0.0, 1.0)})
        self.assertIn("distance 1.00 mm", text)

    def test_the_rows_have_the_plane_distance(self):
        rows = dict(Z.reading_rows({"kind": "pair", "min_distance_mm": 2.69, "plane_distance_mm": 1.0,
                                    "delta_mm": (2.5, 0.0, 1.0)}))
        self.assertEqual(rows["Plane to plane"], "1.00 mm")
        self.assertEqual(Z.shown_label("Plane to plane"), "Plane to plane")

    def test_the_hole_depth_says_what_it_is(self):
        source = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("Depth of the full diameter; the drill tip goes further", source)


if __name__ == "__main__":
    unittest.main()
