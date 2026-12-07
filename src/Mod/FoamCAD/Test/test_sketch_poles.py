# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2302: addressing a sketch B-spline's poles through their circles. Plain CPython, fake Sketcher."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import sketch_poles  # noqa: E402


class P:
    def __init__(self, x, y):
        self.x, self.y = x, y


class Spline:
    TypeId = "Part::GeomBSplineCurve"

    def __init__(self, poles, weights=None):
        self._poles = poles
        self._weights = list(weights) if weights else [1.0] * len(poles)

    def getPoles(self):
        return list(self._poles)

    def getWeights(self):
        return list(self._weights)


class Circle:
    TypeId = "Part::GeomCircle"

    def __init__(self, x, y):
        self.Center = P(x, y)
        self.Radius = 3.3  # the Sketcher's own: a sixth of the first pole span, whatever the weight


class Line:
    TypeId = "Part::GeomLineSegment"


class Alignment:
    Type = "InternalAlignment"

    def __init__(self, first, second):
        self.First, self.Second = first, second


class Sketch:
    def __init__(self, poles, weights=None):
        self.Geometry, self.Constraints, self.exposed = [Line(), Spline(poles, weights)], [], 0
        self.poles = poles

    def exposeInternalGeometry(self, geometry):
        self.exposed += 1
        # the Sketcher adds the circles in its own order (here reversed on purpose)
        for pole in reversed(self.poles):
            self.Geometry.append(Circle(pole.x, pole.y))
            self.Constraints.append(Alignment(len(self.Geometry) - 1, geometry))


class Poles(unittest.TestCase):
    def test_a_pole_is_found_by_position_and_the_circles_are_exposed_once(self):
        sk = Sketch([P(0, 0), P(5, 8), P(10, 2)])
        first = sketch_poles.pole_circle(sk, 1, 1)
        self.assertEqual((sk.Geometry[first].Center.x, sk.Geometry[first].Center.y), (5, 8))
        again = sketch_poles.pole_circle(sk, 1, 2)
        self.assertEqual(sk.Geometry[again].Center.x, 10)
        self.assertEqual(sk.exposed, 1)

    def test_coincident_poles_resolve_by_pole_order(self):
        # BUG-2732: a closed clamped spline repeats pole 0 as its last pole; pole 5 must not resolve to pole 0
        sk = Sketch([P(0, 0), P(20, 0), P(30, 15), P(15, 30), P(-5, 15), P(0, 0)])
        for pole in sk.poles:  # exposed in pole order, as the Sketcher does
            sk.Geometry.append(Circle(pole.x, pole.y))
            sk.Constraints.append(Alignment(len(sk.Geometry) - 1, 1))
        self.assertEqual(sketch_poles.pole_circle(sk, 1, 5), 7)
        self.assertEqual(sketch_poles.pole_circle(sk, 1, 0), 2)
        self.assertEqual(sk.exposed, 0)

    def test_new_pole_circles_start_at_the_weights(self):
        # W7-X22: the solver equates weight and circle radius; circles left at the Sketcher's radius changed a
        # rational spline's weights and moved its poles at the next solve
        sk = Sketch([P(0, 0), P(5, 8), P(10, 2)], weights=[1.0, 2.0, 0.5])
        added = sketch_poles.expose_internal_geometry(sk, 1)
        self.assertEqual(added, [2, 3, 4])
        radius = {(sk.Geometry[i].Center.x, sk.Geometry[i].Center.y): sk.Geometry[i].Radius for i in added}
        self.assertEqual(radius, {(0, 0): 1.0, (5, 8): 2.0, (10, 2): 0.5})

    def test_bad_requests_are_explained(self):
        sk = Sketch([P(0, 0), P(5, 8)])
        with self.assertRaises(sketch_poles.PoleError) as ctx:
            sketch_poles.pole_circle(sk, 1, 2)
        self.assertIn("2 poles", str(ctx.exception))
        with self.assertRaises(sketch_poles.PoleError) as ctx:
            sketch_poles.pole_circle(sk, 0, 0)
        self.assertIn("not a B-spline", str(ctx.exception))

    def test_the_spec_lets_a_pole_stand_for_a_point(self):
        from foamcad.facade.param_spec import RULES  # noqa: PLC0415
        rules = RULES["CAD.SKETCH.CONSTRAINT.ADD"]
        with_pole = {"constraint": "distance_x", "geometry": 1, "pole": 2, "value": 3, "sketch": "S"}
        self.assertEqual([r.violation(with_pole) for r in rules if r.violation(with_pole)], [])
        without = {"constraint": "distance_x", "geometry": 1, "value": 3, "sketch": "S"}
        self.assertTrue(any(r.violation(without) for r in rules))



class GeomPoint:
    TypeId = "Part::GeomPoint"

    def __init__(self, x, y):
        self.X, self.Y = x, y


class Interpolated(Spline):
    """A spline through *through* points: knot k sits at through point k (what interpolate builds)."""

    def __init__(self, through):
        super().__init__([P(0, 0)] * (len(through) + 2))
        self.through = through

    def getKnots(self):
        return [float(i) for i in range(len(self.through))]

    def value(self, u):
        return self.through[int(round(u))]


class KnotSketch(Sketch):
    def __init__(self, through):
        self.Geometry, self.Constraints, self.exposed = [Line(), Interpolated(through)], [], 0
        self.through = through

    def exposeInternalGeometry(self, geometry):
        self.exposed += 1
        for pole in self.Geometry[geometry].getPoles():  # the pole circles first, then the knot points
            self.Geometry.append(Circle(pole.x, pole.y))
            self.Constraints.append(Alignment(len(self.Geometry) - 1, geometry))
        for point in self.through:
            self.Geometry.append(GeomPoint(point.x, point.y))
            self.Constraints.append(Alignment(len(self.Geometry) - 1, geometry))


class Knots(unittest.TestCase):
    """BUG-2731: a through point (knot) of an interpolated spline is addressed like a pole."""

    def test_a_through_point_is_its_knot_point(self):
        sk = KnotSketch([P(0, 0), P(10, 5), P(20, 0), P(30, 5)])
        index = sketch_poles.knot_point(sk, 1, 2)
        self.assertEqual((sk.Geometry[index].X, sk.Geometry[index].Y), (20, 0))
        self.assertEqual(sk.Geometry[sketch_poles.knot_point(sk, 1, 0)].X, 0)
        self.assertEqual(sk.exposed, 1, "the knot points are exposed once")

    def test_coincident_knots_resolve_by_order(self):
        sk = KnotSketch([P(0, 0), P(10, 5), P(20, 0), P(0, 0)])
        last, first = sketch_poles.knot_point(sk, 1, 3), sketch_poles.knot_point(sk, 1, 0)
        self.assertNotEqual(last, first)
        self.assertGreater(last, first)

    def test_a_missing_knot_is_explained(self):
        sk = KnotSketch([P(0, 0), P(10, 5)])
        with self.assertRaises(sketch_poles.PoleError) as ctx:
            sketch_poles.knot_point(sk, 1, 5)
        self.assertIn("2 knots", str(ctx.exception))
        self.assertIn("through point", str(ctx.exception))

    def test_the_spec_lets_a_knot_stand_for_a_point(self):
        from foamcad.facade.param_spec import RULES, SPEC  # noqa: PLC0415
        self.assertIn("knot", SPEC["CAD.SKETCH.CONSTRAINT.ADD"])
        self.assertIn("other_knot", SPEC["CAD.SKETCH.CONSTRAINT.ADD"])
        rules = RULES["CAD.SKETCH.CONSTRAINT.ADD"]
        for params in ({"constraint": "distance_x", "geometry": 1, "knot": 2, "value": 3, "sketch": "S"},
                       {"constraint": "coincident", "geometry": 1, "knot": 0, "other_geometry": 0,
                        "other_point": 1, "sketch": "S"},
                       {"constraint": "coincident", "geometry": 0, "point": 1, "other_geometry": 1,
                        "other_knot": 3, "sketch": "S"}):
            self.assertEqual([r.violation(params) for r in rules if r.violation(params)], [], params)

    def test_the_rule_schema_lists_every_alternative(self):
        from foamcad.facade.value_types import RequiredWhen  # noqa: PLC0415
        one = RequiredWhen("c", ("a",), ("point",), unless="pole").schema()
        self.assertEqual(one["if"]["allOf"][1], {"not": {"required": ["pole"]}})
        two = RequiredWhen("c", ("a",), ("point",), unless=("pole", "knot")).schema()
        self.assertEqual(two["if"]["allOf"][1:], [{"not": {"required": ["pole"]}}, {"not": {"required": ["knot"]}}])


if __name__ == "__main__":
    unittest.main()
