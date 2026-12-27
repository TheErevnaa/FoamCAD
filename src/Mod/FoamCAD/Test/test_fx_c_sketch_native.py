# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5142, 5148, 5168: areas of squares that share sides and of curves that stand alone; Horizontal and Vertical
turn a slanted shape and keep its size."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    import Sketcher
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from foamcad.cad import sketch_surface, sketch_turn


def loop(sketch, points):
    pts = [FoamApp.Vector(*p, 0) for p in points]
    return [sketch.addGeometry(Part.LineSegment(a, b)) for a, b in zip(pts, pts[1:] + pts[:1])]


class Base(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('FxC')
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def areas(self, left_out=None):
        self.doc.recompute()
        found = sketch_surface._areas(self.sketch.Shape, self.sketch, left_out)
        return [round(f.Area, 1) for f in sketch_surface._region_faces(found).Faces] if found else []


class Areas(Base):
    def test_squares_that_share_sides(self):
        a, b, c, d = (0, 0), (0, -30), (-30, 0), (30, 0)
        for at in ((a, b, c), (b, a, c), (c, b, a), (a, d, c), (a, b, c, d)):
            with self.subTest(at=at):
                self.sketch.deleteAllGeometry()
                for x, y in at:
                    loop(self.sketch, [(x, y), (x + 30, y), (x + 30, y + 30), (x, y + 30)])
                self.assertEqual(self.areas(), [900.0] * len(at))

    def test_a_circle_and_an_ellipse_beside_loose_lines(self):
        up = FoamApp.Vector(0, 0, 1)
        self.sketch.addGeometry(Part.Circle(FoamApp.Vector(-30, 0, 0), up, 10))
        self.sketch.addGeometry(Part.Ellipse(FoamApp.Vector(-30, 40, 0), 12, 5))
        self.sketch.addGeometry(Part.LineSegment(FoamApp.Vector(10, 0, 0), FoamApp.Vector(30, 5, 0)))
        self.sketch.addGeometry(Part.LineSegment(FoamApp.Vector(30, 5, 0), FoamApp.Vector(28, 25, 0)))
        left = []
        self.assertEqual(self.areas(left), [round(100 * math.pi, 1), round(60 * math.pi, 1)])
        self.assertEqual(left, ['Edge3', 'Edge4'])

    def test_a_circle_a_rectangle_and_a_point(self):
        self.sketch.addGeometry(Part.Circle(FoamApp.Vector(-30, 0, 0), FoamApp.Vector(0, 0, 1), 10))
        loop(self.sketch, [(0, 0), (30, 0), (30, 20), (0, 20)])
        self.sketch.addGeometry(Part.Point(FoamApp.Vector(50, 50, 0)))
        self.assertEqual(self.areas(), [600.0, round(100 * math.pi, 1)])


class Turn(Base):
    def rectangle(self, angle, at=(5, 7)):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        sides = loop(self.sketch, [(at[0] + x * c - y * s, at[1] + x * s + y * c)
                                   for x, y in ((0, 0), (30, 0), (30, 20), (0, 20))])
        for i, line in enumerate(sides):
            self.sketch.addConstraint(Sketcher.Constraint('Coincident', line, 2, sides[(i + 1) % 4], 1))
        for one, two in ((0, 2), (1, 3)):
            self.sketch.addConstraint(Sketcher.Constraint('Parallel', sides[one], sides[two]))
        self.sketch.addConstraint(Sketcher.Constraint('Perpendicular', sides[0], sides[1]))

    def add(self, kind, line=0):
        constraint = Sketcher.Constraint(kind, line)
        sketch_turn.turn_line(self.sketch, line, kind, self.sketch.Constraints)
        self.sketch.addConstraint(constraint)
        self.assertEqual(self.sketch.solve(), 0)
        line = self.sketch.Geometry[line]
        flat = line.EndPoint - line.StartPoint
        self.assertAlmostEqual(flat.y if kind == 'Horizontal' else flat.x, 0, 6)

    def sizes(self):
        return [round(g.length(), 4) for g in self.sketch.Geometry]

    def test_a_turned_rectangle_keeps_its_size(self):
        for angle in (10, 30, 40, 44, 80, 130, 200, -60):
            for kind in ('Horizontal', 'Vertical'):
                with self.subTest(angle=angle, kind=kind):
                    self.sketch.deleteAllGeometry()
                    self.rectangle(angle)
                    self.add(kind)
                    self.assertEqual(self.sizes(), [30, 20, 30, 20])

    def test_a_corner_on_the_origin_stays_there(self):
        self.rectangle(40, at=(0, 0))
        self.sketch.addConstraint(Sketcher.Constraint('Coincident', 0, 1, -1, 1))
        self.add('Horizontal')
        self.assertEqual(self.sizes(), [30, 20, 30, 20])
        self.assertLess(self.sketch.Geometry[0].StartPoint.Length, 1e-9)

    def test_a_corner_on_an_axis_stays_on_it(self):
        self.rectangle(10, at=(-10, 0))
        self.sketch.addConstraint(Sketcher.Constraint('PointOnObject', 0, 1, -1))
        self.add('Horizontal')
        self.assertEqual(self.sizes(), [30, 20, 30, 20])
        self.assertLess(abs(self.sketch.Geometry[0].StartPoint.y), 1e-9)

    def test_a_single_line_keeps_its_length(self):
        self.sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(30, 5, 0)))
        length = self.sizes()
        self.add('Vertical')
        self.assertEqual(self.sizes(), length)

    def test_the_loose_end_turns_when_the_line_before_is_horizontal(self):
        points = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(20, 0, 0), FoamApp.Vector(40, 15, 0)]
        for a, b in zip(points, points[1:]):
            self.sketch.addGeometry(Part.LineSegment(a, b))
        self.sketch.addConstraint(Sketcher.Constraint('Coincident', 0, 2, 1, 1))
        self.sketch.addConstraint(Sketcher.Constraint('Horizontal', 0))
        self.add('Vertical', 1)
        self.assertEqual(self.sizes(), [20, 25])
        self.assertLess((self.sketch.Geometry[0].StartPoint).Length, 1e-9)

    def test_other_shapes_are_not_touched(self):
        self.rectangle(40)
        circle = self.sketch.addGeometry(Part.Circle(FoamApp.Vector(90, 9, 0), FoamApp.Vector(0, 0, 1), 6))
        self.add('Vertical')
        self.assertLess((self.sketch.Geometry[circle].Center - FoamApp.Vector(90, 9, 0)).Length, 1e-9)


if __name__ == '__main__':
    unittest.main()
