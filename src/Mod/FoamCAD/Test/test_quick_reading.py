# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-04 / A4-05: `measure_ext.quick_reading`, the numbers the status bar and Measure show.

The status bar used to report centroid to centroid as "distance": two parallel faces 10 mm apart but
offset sideways read more than 10. The kernel now reads the minimum distance (the same `distToShape`
CAD.MEASURE reports), the angle of two planes or lines, the centre distance of two circular picks, and
totals for three or more picks, and leaves the minimum out (pending) for picks too large to read at
once. The stubs below stand in for Part shapes; nothing here needs the application.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.measure_ext import (  # noqa: E402
    QUICK_BUDGET, QUICK_MANY, many_totals, pick_cost, quick_reading, undirected_angle,
)


class V:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)


class Plane:
    pass


class Line:
    pass


class Circle:
    def __init__(self, radius, centre):
        self.Radius, self.Center = radius, V(*centre)


class Cylinder:
    def __init__(self, radius, axis_point):
        self.Radius, self.Center = radius, V(*axis_point)


class BSplineSurface:
    def __init__(self, nu, nv):
        self.NbUPoles, self.NbVPoles = nu, nv


class Vertex:
    ShapeType = "Vertex"

    def __init__(self, x, y, z):
        self.Point = V(x, y, z)


class Shape:
    """A face or edge whose closest points to any other stub are given up front."""

    def __init__(self, kind, centre, closest=None, **extra):
        self.ShapeType = kind
        self.CenterOfMass = V(*centre)
        self._closest = closest
        self.Edges = extra.pop("edges", [])
        self.calls = 0
        for key, value in extra.items():
            setattr(self, key, value)

    def distToShape(self, other):  # noqa: N802 - Part API
        self.calls += 1
        p, q = self._closest
        return math.dist(p, q), [(V(*p), V(*q))], []


def plane_face(centre, normal, closest=None, area=100.0):
    face = Shape("Face", centre, closest, Surface=Plane(), Area=area, ParameterRange=(0, 1, 0, 1))
    face.normalAt = lambda u, v: V(*normal)
    return face


class TestTwoPicks(unittest.TestCase):
    def test_parallel_offset_faces_read_their_gap_not_their_centroids(self):
        # The A4-05 case: 10 mm apart, 30 mm sideways. Centroids are 31.6 apart.
        a = plane_face((0, 0, 0), (0, 0, 1), closest=((5, 0, 0), (5, 0, 10)))
        b = plane_face((30, 0, 10), (0, 0, -1))
        reading = quick_reading([a, b])
        self.assertEqual(reading["kind"], "pair")
        self.assertAlmostEqual(reading["min_distance_mm"], 10.0)
        self.assertEqual(reading["delta_mm"], (0.0, 0.0, 10.0))
        self.assertAlmostEqual(reading["centre_distance_mm"], math.hypot(30, 10))
        self.assertFalse(reading["centres"])
        self.assertAlmostEqual(reading["angle_deg"], 0.0)

    def test_perpendicular_planes_read_ninety_degrees(self):
        a = plane_face((0, 0, 0), (0, 0, 1), closest=((0, 0, 0), (0, 0, 0)))
        b = plane_face((0, 5, 5), (0, 1, 0))
        self.assertAlmostEqual(quick_reading([a, b])["angle_deg"], 90.0)

    def test_two_holes_read_axis_to_axis(self):
        a = Shape("Face", (0, 0, 5), closest=((3, 0, 0), (17, 0, 0)), Surface=Cylinder(3.0, (0, 0, 0)))
        b = Shape("Face", (20, 0, 5), Surface=Cylinder(3.0, (20, 0, 0)))
        reading = quick_reading([a, b])
        self.assertTrue(reading["centres"])
        self.assertAlmostEqual(reading["centre_distance_mm"], 20.0)
        self.assertAlmostEqual(reading["min_distance_mm"], 14.0)
        self.assertNotIn("angle_deg", reading)

    def test_a_large_freeform_pick_leaves_the_minimum_pending(self):
        big = Shape("Face", (0, 0, 0), closest=((0, 0, 0), (0, 0, 1)), Surface=BSplineSurface(80, 80))
        small = Vertex(0, 0, 5)
        self.assertGreater(pick_cost(big), QUICK_BUDGET)
        reading = quick_reading([big, small])
        self.assertTrue(reading["min_pending"])
        self.assertNotIn("min_distance_mm", reading)
        self.assertEqual(big.calls, 0, "the exact distance must not run over budget")
        self.assertAlmostEqual(reading["centre_distance_mm"], 5.0)  # an untrimmed surface: its centre is cheap

    def test_bug2599_boundary_edges_count_their_poles(self):
        # The pavilion's Face2: a 2x98-pole B-spline bounded by 991 B-spline edges (6770 poles in all). Counted
        # one per edge it cost 1187, under the budget, and its pair reading took 1.0-1.1 s on the GUI thread.
        edges = [Shape("Edge", (0, 0, 0), Curve=type("C", (), {"NbPoles": 7})()) for _ in range(991)]
        face = Shape("Face", (0, 0, 0), Surface=BSplineSurface(2, 98), edges=edges)
        self.assertEqual(pick_cost(face), 2 * 98 + 991 * 7)
        self.assertGreater(pick_cost(face), QUICK_BUDGET)

    def test_bug2599_over_budget_reads_no_centre_of_mass(self):
        class Counted(Shape):
            reads = 0

            @property
            def CenterOfMass(self):  # noqa: N802 - Part API
                Counted.reads += 1
                return V(0, 0, 0)

            @CenterOfMass.setter
            def CenterOfMass(self, value):  # noqa: N802 - Part API
                pass

        # The centre of mass integrates over the trimmed face: 345-406 ms for the pavilion's ~991-edge faces
        edges = [Shape("Edge", (0, 0, 0), Curve=type("C", (), {"NbPoles": 7})()) for _ in range(991)]
        big = Counted("Face", (0, 0, 0), closest=((0, 0, 0), (0, 0, 1)), Surface=BSplineSurface(2, 98), edges=edges)
        other = Counted("Face", (0, 0, 9), Surface=BSplineSurface(4, 4))
        reading = quick_reading([big, other])
        self.assertEqual((Counted.reads, big.calls), (0, 0))
        self.assertTrue(reading["min_pending"])
        self.assertNotIn("centre_distance_mm", reading)

    def test_bug2599_two_large_circular_picks_keep_axis_to_axis(self):
        a = Shape("Face", (0, 0, 5), closest=((3, 0, 0), (17, 0, 0)), Surface=Cylinder(3.0, (0, 0, 0)),
                  edges=[Shape("Edge", (0, 0, 0), Curve=type("C", (), {"NbPoles": QUICK_BUDGET})())])
        b = Shape("Face", (20, 0, 5), Surface=Cylinder(3.0, (20, 0, 0)))
        reading = quick_reading([a, b])
        self.assertTrue(reading["min_pending"])
        self.assertEqual(a.calls, 0)
        self.assertAlmostEqual(reading["centre_distance_mm"], 20.0)

    def test_an_edge_of_an_unsupported_curve_type_still_reads(self):
        """BUG-3768: Edge.Curve raised TypeError ("undefined curve type") on the drone's propeller edges and the
        airframe face's boundary, so the edge+face pick read "delta -" with no value."""
        class Odd(Shape):
            @property
            def Curve(self):  # noqa: N802 - Part API
                raise TypeError("undefined curve type")

        edge = Odd("Edge", (0, 0, 0), closest=((0, 0, 0), (0, 0, 4)), Length=10.0, Vertexes=[])
        face = Shape("Face", (0, 0, 9), Surface=Cylinder(5.0, (0, 0, 9)), edges=[Odd("Edge", (0, 0, 0))])
        reading = quick_reading([edge, face])
        self.assertAlmostEqual(reading["min_distance_mm"], 4.0)
        self.assertNotIn("angle_deg", reading)
        self.assertEqual(quick_reading([edge])["length_mm"], 10.0)

    def test_two_vertices_read_their_span(self):
        a = Shape("Vertex", (0, 0, 0), closest=((0, 0, 0), (3, 4, 0)))
        a.Point = V(0, 0, 0)
        reading = quick_reading([a, Vertex(3, 4, 0)])
        self.assertAlmostEqual(reading["min_distance_mm"], 5.0)


class TestOneAndMany(unittest.TestCase):
    def test_a_round_edge_reads_length_and_radius(self):
        edge = Shape("Edge", (0, 0, 0), Curve=Circle(9.0, (0, 0, 0)), Length=56.5)
        reading = quick_reading([edge])
        self.assertEqual((reading["length_mm"], reading["radius_mm"]), (56.5, 9.0))

    def test_three_edges_read_their_total_length(self):
        edges = [Shape("Edge", (0, 0, 0), Curve=Line(), Length=n) for n in (10.0, 20.0, 30.0)]
        self.assertEqual(quick_reading(edges), {"kind": "many", "count": 3, "total_length_mm": 60.0})

    def test_four_faces_read_their_total_area(self):
        faces = [plane_face((0, 0, 0), (0, 0, 1), area=25.0) for _ in range(4)]
        self.assertEqual(quick_reading(faces)["total_area_mm2"], 100.0)

    def test_mixed_picks_have_no_total(self):
        picks = [Shape("Edge", (0, 0, 0), Curve=Line(), Length=1.0), plane_face((0, 0, 0), (0, 0, 1)), Vertex(0, 0, 0)]
        reading = quick_reading(picks)
        self.assertNotIn("total_length_mm", reading)
        self.assertNotIn("total_area_mm2", reading)

    def test_nothing_reads_as_none(self):
        self.assertEqual(quick_reading([]), {"kind": "none"})

    def test_up_to_the_limit_the_total_is_read(self):
        faces = [plane_face((0, 0, 0), (0, 0, 1), area=1.0) for _ in range(QUICK_MANY)]
        self.assertEqual(quick_reading(faces)["total_area_mm2"], float(QUICK_MANY))

    def test_over_the_limit_no_area_is_read(self):
        """BUG-2598: Select by Colour picked 2172 pavilion faces; summing their areas held the GUI thread 1.4 s."""

        class Counted:
            ShapeType = "Face"
            reads = 0

            @property
            def Area(self):  # noqa: N802 - Part API
                Counted.reads += 1
                return 1.0

        reading = quick_reading([Counted() for _ in range(2172)])
        self.assertEqual(Counted.reads, 0)
        self.assertEqual(reading, {"kind": "many", "count": 2172, "total_pending": True, "limit": QUICK_MANY,
                                   "type": "Face"})

    def test_over_the_limit_mixed_picks_have_no_type(self):
        picks = [Vertex(0, 0, 0)] + [Shape("Edge", (0, 0, 0), Length=1.0) for _ in range(QUICK_MANY)]
        reading = quick_reading(picks)
        self.assertTrue(reading["total_pending"])
        self.assertNotIn("type", reading)

    def test_many_totals_is_what_measure_reads_in_a_worker(self):
        edges = [Shape("Edge", (0, 0, 0), Length=2.0) for _ in range(3 * QUICK_MANY)]
        self.assertEqual(many_totals(edges), {"total_length_mm": 6.0 * QUICK_MANY})
        self.assertEqual(many_totals([Vertex(0, 0, 0)] * 3), {})


class _Held(Shape):
    """A Part face: copies of one face (one TShape) are `isSame`; `Area` records each integral. Two TShapes share
    each hash on purpose."""

    reads: list = []

    def __init__(self, tshape, area=1.0, **extra):
        super().__init__("Face", (0, 0, 0), **extra)
        self.tshape, self._area = tshape, area

    @property
    def Area(self):  # noqa: N802 - Part API
        _Held.reads.append(self.tshape)
        return self._area

    def hashCode(self):  # noqa: N802 - Part API
        return self.tshape[0] % 2

    def isSame(self, other):  # noqa: N802 - Part API
        return getattr(other, "tshape", None) is self.tshape


class TestBug4518EachFaceIsReadOnce(unittest.TestCase):
    """BUG-4518: the status chip read the total area of five pavilion faces in 1.1-1.7 s: each face's area is an
    integral over its boundary (420-430 ms for a face bounded by 991 B-splines), and the total was integrated again
    for every pick added. A face is now integrated once, until its shape changes."""

    def setUp(self):
        from foamcad.cad import measure_ext

        for table in (getattr(measure_ext, "AREAS", None), getattr(measure_ext, "COSTS", None)):
            if table is not None:
                table.clear()
                self.addCleanup(table.clear)
        _Held.reads = []
        self.tshapes = [[i] for i in range(5)]

    def picks(self, n):
        """The first *n* faces as a new selection hands them over: new copies of the same TShapes."""
        return [_Held(t, area=float(t[0] + 1)) for t in self.tshapes[:n]]

    def test_picking_faces_one_by_one_integrates_each_once(self):
        self.assertEqual(quick_reading(self.picks(1))["area_mm2"], 1.0)
        for n in (3, 4, 5):
            self.assertEqual(quick_reading(self.picks(n)), {"kind": "many", "count": n,
                                                            "total_area_mm2": float(sum(range(1, n + 1)))})
        self.assertEqual(sorted(t[0] for t in _Held.reads), [0, 1, 2, 3, 4], "1+3+4+5 integrals before")

    def test_a_face_of_a_changed_shape_reads_again(self):
        old, new = [0], [0]                   # one hash, two TShapes: a recompute made a new face
        self.assertEqual(many_totals([_Held(old, 2.0)] * 3), {"total_area_mm2": 6.0})
        self.assertEqual(many_totals([_Held(new, 5.0)] * 3), {"total_area_mm2": 15.0})
        self.assertEqual(_Held.reads, [old, new])

    def test_the_table_is_bounded_least_recently_used_out(self):
        from foamcad.cad.measure_ext import FaceTable

        class Keyed(_Held):
            def hashCode(self):  # noqa: N802 - Part API
                return self.tshape[0]

        table = FaceTable(size=4)
        faces = [Keyed([i]) for i in range(6)]
        for face in faces[:4]:
            table.read(face, lambda f: f.Area)
        table.read(faces[0], lambda f: f.Area)       # used again: kept
        for face in faces[4:]:
            table.read(face, lambda f: f.Area)
        self.assertEqual([table.find(f)[0] for f in faces], [True, False, False, True, True, True])

    def test_a_pair_walks_a_large_boundary_once(self):
        walked = []

        class Edge(Shape):
            @property
            def Curve(self):  # noqa: N802 - Part API
                walked.append(1)
                return type("BSplineCurve", (), {"NbPoles": 7})()

        edges = [Edge("Edge", (0, 0, 0)) for _ in range(991)]
        tshape = [3]
        for _ in range(2):
            face = _Held(tshape, Surface=BSplineSurface(2, 98), edges=edges)
            self.assertTrue(quick_reading([face, Vertex(0, 0, 5)])["min_pending"])
        self.assertEqual(len(walked), 991, "the 991 boundary edges' poles were walked on every pair reading")

    def test_a_shape_without_part_identity_still_reads(self):
        self.assertEqual(many_totals([plane_face((0, 0, 0), (0, 0, 1), area=2.0)] * 3), {"total_area_mm2": 6.0})


class TestAngle(unittest.TestCase):
    def test_undirected(self):
        self.assertAlmostEqual(undirected_angle((1, 0, 0), (-1, 0, 0)), 0.0)
        self.assertAlmostEqual(undirected_angle((1, 0, 0), (1, 1, 0)), 45.0)
        self.assertIsNone(undirected_angle((0, 0, 0), (1, 0, 0)))


class TestPanelAndView(unittest.TestCase):
    """The Measure panel's rows and the dimension lines it draws, from one reading."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))
        import measure_overlay
        import measure_zone

        self.zone, self.overlay = measure_zone, measure_overlay
        a = plane_face((0, 0, 0), (0, 0, 1), closest=((5, 0, 0), (5, 0, 10)))
        self.reading = quick_reading([a, plane_face((30, 0, 10), (0, 0, 1))])

    def test_every_value_at_once(self):
        rows = dict(self.zone.reading_rows(self.reading))
        self.assertEqual(rows["Distance"], "10.00 mm")
        self.assertEqual((rows["dX"], rows["dY"], rows["dZ"]), ("0.00 mm", "0.00 mm", "10.00 mm"))
        self.assertEqual(rows["Centre to centre"], "31.62 mm")
        self.assertEqual(rows["Angle"], "0.00°")

    def test_a_pending_minimum_says_so(self):
        rows = dict(self.zone.reading_rows({"kind": "pair", "min_pending": True, "centre_distance_mm": 5.0}))
        self.assertEqual(rows["Distance"], self.zone.PENDING)

    def test_bug2599_a_pending_pair_without_centres_still_reads(self):
        reading = {"kind": "pair", "min_pending": True, "centres": False}
        self.assertEqual(self.zone.describe_pair(reading), "%s distance: use Measure" % self.zone.PREFIX)
        self.assertEqual(dict(self.zone.reading_rows(reading)), {"Distance": self.zone.PENDING})
        self.assertEqual(self.overlay.label_lines(reading, self.zone.quantity), ())

    def test_a_pending_total_says_so(self):
        reading = {"kind": "many", "count": 2172, "total_pending": True, "limit": QUICK_MANY, "type": "Face"}
        rows = dict(self.zone.reading_rows(reading))
        self.assertEqual((rows["Total area"], rows["Picks"]), (self.zone.PENDING, "2172"))
        self.assertEqual(self.zone.describe_many(reading),
                         "%s 2172 faces (over %d picks: the total is in Measure)" % (self.zone.PREFIX, QUICK_MANY))

    def test_a_read_total_replaces_the_pending_row(self):
        reading = {"kind": "many", "count": 300, "type": "Edge", "total_length_mm": 12.0}
        rows = self.zone.reading_rows(reading)
        self.assertIn(("Total length", "12.00 mm"), rows)
        self.assertNotIn(self.zone.PENDING, dict(rows).values())

    def test_the_view_draws_the_closest_points_with_the_value(self):
        drawn = self.overlay.label_lines(self.reading, self.zone.quantity)
        self.assertEqual(drawn, ((((5.0, 0.0, 0.0), (5.0, 0.0, 10.0)), "10.00 mm"),))

    def test_touching_picks_draw_no_line(self):
        reading = dict(self.reading, min_distance_mm=0.0)
        self.assertEqual(self.overlay.label_lines(reading, self.zone.quantity), ())


if __name__ == "__main__":
    unittest.main()
