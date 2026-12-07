# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 P29-199: Measure reads a disc's and a torus's diameter, the angle of two round faces' axes, and a body's
inertia about a picked line (upstream 5e482a8310, 356fe85d01, 03488e2cb6 and the Mass Properties axis option).

Stubs stand in for Part shapes, as in test_quick_reading; nothing here needs the application.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad.measure_ext import axis_extras, inertia_about_line, quick_reading  # noqa: E402
from test_quick_reading import V, Plane, Circle, Line, Shape, Vertex, plane_face  # noqa: E402


class Toroid:
    def __init__(self, major, minor):
        self.MajorRadius, self.MinorRadius = major, minor


class Cylinder:
    def __init__(self, radius, centre, axis):
        self.Radius, self.Center, self.Axis = radius, V(*centre), V(*axis)


class Cone:
    def __init__(self, apex, axis):
        self.Apex, self.Axis, self.Center = V(*apex), V(*axis), None


class Matrix:
    def __init__(self, rows):
        for i, row in enumerate(rows, start=1):
            for j, value in enumerate(row, start=1):
                setattr(self, "A%d%d" % (i, j), value)


def box_solid(a, b, c, centre):
    """A solid a x b x c mm centred at `centre`: its tensor about the centre of mass at density 1."""
    v = a * b * c
    solid = Shape("Solid", centre, None, Volume=v,
                  MatrixOfInertia=Matrix(((v * (b * b + c * c) / 12.0, 0, 0), (0, v * (a * a + c * c) / 12.0, 0),
                                          (0, 0, v * (a * a + b * b) / 12.0))))
    solid.Solids = [solid]
    solid.Faces = []
    return solid


def edge_line(p, q, closest):
    edge = Shape("Edge", p, closest, Curve=Line())
    edge.Vertexes = [Vertex(*p), Vertex(*q)]
    return edge


def circle_edge(radius):
    return Shape("Edge", (0, 0, 0), None, Curve=Circle(radius, (0, 0, 0)))


class Diameters(unittest.TestCase):
    def test_a_disc_reads_its_diameter(self):
        disc = plane_face((0, 0, 0), (0, 0, 1))
        disc.Edges = [circle_edge(12.5)]
        reading = quick_reading([disc])
        self.assertEqual(reading["radius_mm"], 12.5)

    def test_a_ring_reads_its_outer_diameter(self):
        ring = plane_face((0, 0, 0), (0, 0, 1))
        ring.Edges = [circle_edge(4.0), circle_edge(10.0)]
        self.assertEqual(quick_reading([ring])["radius_mm"], 10.0)

    def test_a_square_face_still_reads_no_radius(self):
        face = plane_face((0, 0, 0), (0, 0, 1))
        face.Edges = [Shape("Edge", (0, 0, 0), None, Curve=Line()) for _ in range(4)]
        self.assertNotIn("radius_mm", quick_reading([face]))

    def test_a_torus_reads_tube_and_major_radius(self):
        torus = Shape("Face", (0, 0, 0), None, Surface=Toroid(30.0, 5.0), Area=100.0, Edges=[])
        reading = quick_reading([torus])
        self.assertEqual((reading["radius_mm"], reading["major_radius_mm"]), (5.0, 30.0))

    def test_rows_show_diameter_and_major_radius(self):
        import measure_zone as Z  # noqa: PLC0415

        rows = dict(Z.reading_rows({"kind": "one", "type": "Face", "area_mm2": 1.0, "radius_mm": 5.0,
                                    "major_radius_mm": 30.0}))
        self.assertEqual((rows["Diameter"], rows["Major radius"]), ("10.00 mm", "30.00 mm"))
        self.assertEqual(Z.shown_label("Major radius"), "Major radius")


class SinglePickRadius(unittest.TestCase):
    """BUG-4036 (lead hunk H2): CAD.MEASURE's single-pick radius reads a disc and a torus, as the panel does."""

    def test_disc_torus_and_square(self):
        from foamcad.cad.handlers import _element_radius  # noqa: PLC0415

        disc = plane_face((0, 0, 0), (0, 0, 1))
        disc.Edges = [circle_edge(4.0), circle_edge(12.5)]
        torus = Shape("Face", (0, 0, 0), None, Surface=Toroid(30.0, 5.0), Area=100.0, Edges=[])
        square = plane_face((0, 0, 0), (0, 0, 1))
        square.Edges = [Shape("Edge", (0, 0, 0), None, Curve=Line()) for _ in range(4)]
        self.assertEqual((_element_radius(disc), _element_radius(torus), _element_radius(square)), (12.5, 5.0, None))


class AxisAngles(unittest.TestCase):
    def test_two_cylinders_read_the_angle_of_their_axes(self):
        a = Shape("Face", (0, 0, 0), ((0, 0, 0), (1, 0, 0)), Surface=Cylinder(4, (0, 0, 0), (0, 0, 1)), Area=1.0,
                  Edges=[])
        b = Shape("Face", (9, 0, 0), None, Surface=Cylinder(4, (9, 0, 0), (0, 1, 1)), Area=1.0, Edges=[])
        reading = quick_reading([a, b])
        self.assertAlmostEqual(reading["angle_deg"], 45.0, places=9)
        self.assertNotIn("plane_distance_mm", reading)

    def test_a_cone_and_a_line_read_their_angle(self):
        cone = Shape("Face", (0, 0, 0), ((0, 0, 0), (1, 0, 0)), Surface=Cone((0, 0, 0), (0, 0, 1)), Area=1.0,
                     Edges=[])
        line = edge_line((5, 0, 0), (6, 0, 0), None)
        self.assertAlmostEqual(quick_reading([cone, line])["angle_deg"], 90.0, places=9)

    def test_parallel_cylinders_read_no_plane_gap(self):
        a = Shape("Face", (0, 0, 0), ((0, 0, 0), (1, 0, 0)), Surface=Cylinder(4, (0, 0, 0), (0, 0, 1)), Area=1.0,
                  Edges=[], Vertexes=[Vertex(4, 0, 0)])
        b = Shape("Face", (9, 0, 0), None, Surface=Cylinder(4, (20, 0, 0), (0, 0, 1)), Area=1.0, Edges=[],
                  Vertexes=[Vertex(24, 0, 0)])
        reading = quick_reading([a, b])
        self.assertEqual(reading["angle_deg"], 0.0)
        self.assertNotIn("plane_distance_mm", reading)


class InertiaAboutLine(unittest.TestCase):
    def test_box_about_its_own_axis(self):
        box = box_solid(10.0, 20.0, 30.0, (0, 0, 0))
        moment = inertia_about_line(box, (0, 0, 0), (0, 0, 1))
        self.assertAlmostEqual(moment, 6000.0 * (100.0 + 400.0) / 12.0, places=6)

    def test_parallel_axis_adds_volume_times_offset_squared(self):
        box = box_solid(10.0, 20.0, 30.0, (0, 0, 0))
        moment = inertia_about_line(box, (50, 0, 0), (0, 0, 1))
        self.assertAlmostEqual(moment, 6000.0 * 500.0 / 12.0 + 6000.0 * 2500.0, places=6)

    def test_a_body_and_an_edge_read_the_moment_and_the_row_uses_the_density(self):
        import measure_zone as Z  # noqa: PLC0415

        box = box_solid(10.0, 20.0, 30.0, (0, 0, 0))
        box._closest = ((5, 0, 0), (50, 0, 0))
        edge = edge_line((50, 0, -5), (50, 0, 5), ((50, 0, 0), (5, 0, 0)))
        reading = quick_reading([box, edge])
        expected = 6000.0 * 500.0 / 12.0 + 6000.0 * 2500.0
        self.assertAlmostEqual(reading["inertia_about_mm5"], expected, places=6)
        self.assertEqual(reading["inertia_body"], 0)
        self.assertEqual(dict(Z.reading_rows(reading))["Inertia about line"], "%.2f mm⁵" % expected)
        reading["density_kg_m3"] = 7850.0
        self.assertEqual(dict(Z.reading_rows(reading))["Inertia about line"],
                         "%.2f kg·mm²" % (expected * 7850.0e-9))

    def test_two_faces_read_no_inertia(self):
        a = plane_face((0, 0, 0), (0, 0, 1), ((0, 0, 0), (0, 0, 1)))
        b = edge_line((0, 0, 1), (1, 0, 1), None)
        self.assertNotIn("inertia_about_mm5", quick_reading([a, b]))


class McpRoute(unittest.TestCase):
    """CAD.MEASURE's pair report (pair_report -> axis_extras) carries the same numbers for MCP."""

    def test_axis_angle_and_inertia_in_the_report(self):
        box = box_solid(10.0, 20.0, 30.0, (0, 0, 0))
        cylinder = Shape("Face", (50, 0, 0), None, Surface=Cylinder(2, (50, 0, 0), (0, 0, 1)), Area=1.0, Edges=[])
        extras = axis_extras(box, cylinder)
        self.assertAlmostEqual(extras["inertia_about_line_mm5"], 6000.0 * 500.0 / 12.0 + 6000.0 * 2500.0, places=3)
        self.assertEqual(extras["inertia_body"], "first")
        line = edge_line((0, 0, 0), (1, 0, 0), None)
        self.assertAlmostEqual(axis_extras(cylinder, line)["axis_angle_deg"], 90.0, places=6)

    def test_two_planes_add_nothing(self):
        a, b = plane_face((0, 0, 0), (0, 0, 1)), plane_face((0, 0, 5), (0, 0, 1))
        self.assertEqual(axis_extras(a, b), {})


if __name__ == "__main__":
    unittest.main()
