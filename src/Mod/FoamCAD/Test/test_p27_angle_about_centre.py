# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3651: Measure could not read the angle between two bolt holes about the pattern centre ("angle needs two
planar faces or straight edges"). Three picks, each a hole (circular edge or cylinder face) or a vertex, now read
the angle of the first two about the third: in the live panel, drawn in the view, and in CAD.MEASURE
(angle_about_deg). Centres are projected along the hole axis, so holes picked at different depths still agree.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad.measure_ext import angle_about, quick_reading  # noqa: E402
from Gui import measure_overlay  # noqa: E402
from test_quick_reading import V, Vertex  # noqa: E402


class Cylinder:
    def __init__(self, radius, axis_point, axis=(0, 0, 1)):
        self.Radius, self.Center, self.Axis = radius, V(*axis_point), V(*axis)


class Circle:
    def __init__(self, radius, centre, axis=(0, 0, 1)):
        self.Radius, self.Center, self.Axis = radius, V(*centre), V(*axis)


class Face:
    ShapeType = "Face"

    def __init__(self, surface):
        self.Surface = surface


class Edge:
    ShapeType = "Edge"

    def __init__(self, curve):
        self.Curve = curve


def hole(angle_deg, pcd_radius=40.0, z=0.0):
    a = math.radians(angle_deg)
    return Face(Cylinder(3.0, (pcd_radius * math.cos(a), pcd_radius * math.sin(a), z)))


class AngleAboutCentre(unittest.TestCase):
    def test_two_holes_about_the_centre_bore(self):
        centre = Face(Cylinder(10.0, (0, 0, -7)))
        self.assertAlmostEqual(angle_about([hole(0), hole(60), centre]), 60.0)

    def test_holes_at_different_depths_project_on_the_axis(self):
        self.assertAlmostEqual(angle_about([hole(0, z=5), hole(120, z=-3), Vertex(0, 0, 0)]), 120.0)

    def test_circular_edges_and_a_centre_vertex(self):
        first, second = Edge(Circle(3.0, (40, 0, 0))), Edge(Circle(3.0, (0, -40, 0)))
        self.assertAlmostEqual(angle_about([first, second, Vertex(0, 0, 0)]), 90.0)

    def test_other_picks_or_a_coincident_centre_give_none(self):
        self.assertIsNone(angle_about([hole(0), hole(60)]))
        self.assertIsNone(angle_about([hole(0), Face(object()), Vertex(0, 0, 0)]))
        self.assertIsNone(angle_about([hole(0), hole(60), Vertex(40, 0, 0)]))

    def test_live_reading_and_overlay(self):
        reading = quick_reading([hole(0), hole(60), Vertex(0, 0, 0)])
        self.assertEqual(reading["kind"], "many")
        self.assertAlmostEqual(reading["angle_about_deg"], 60.0)
        lines = measure_overlay.label_lines(reading, lambda v: "%g mm" % v)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0][0][0], (0.0, 0.0, 0.0))
        self.assertEqual(lines[0][1], "60°")

    def test_panel_row(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "measure_zone.py").read_text(encoding="utf-8")
        self.assertIn('rows.append(("Angle about centre"', source)

    def test_measure_operation_reports_it(self):
        source = (Path(__file__).resolve().parents[1] / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn('props["angle_about_deg"] = round(about, 9)', source)


if __name__ == "__main__":
    unittest.main()
