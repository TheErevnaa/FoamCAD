# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2280 / BUG-2292 / BUG-2293: setting a sketch dimension. Plain CPython with a fake Sketcher."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import sketch_datum  # noqa: E402


class C:
    def __init__(self, type_="Distance", first=0, second=-2000, value=0.0, name="", **_kw):
        self.Type, self.First, self.Second, self.Value, self.Name = type_, first, second, value, name


class G:
    def __init__(self, type_id):
        self.TypeId = type_id


class FakeSketch:
    """setDatum fails like the native one ("Invalid constraint index") when one step jumps more than *reach*."""

    def __init__(self, constraints, geometry, reach=1e9, crossing=None):
        self.Constraints, self.Geometry, self.reach, self.crossing = constraints, geometry, reach, crossing
        self.calls = []

    def setDatum(self, index, value):
        self.calls.append((index, value))
        c = self.Constraints[index]
        if abs(value - c.Value) > self.reach or (self.crossing is not None and value < self.crossing):
            raise ValueError(f"Invalid constraint index: {index}")
        c.Value = value


class RoundedRect(FakeSketch):
    """width, height, radius: a state is solvable only while 2*radius <= min(width, height) (BUG-2295)."""

    def __init__(self, w=10.0, h=10.0, r=4.0):
        super().__init__([C(first=0, value=w, name="w"), C(first=1, value=h, name="h"),
                          C(first=2, value=r, name="r")], [G("Part::GeomLineSegment")])

    def setDatum(self, index, value):
        values = [c.Value for c in self.Constraints]
        values[index] = value
        if 2 * values[2] > min(values[0], values[1]) + 1e-12:
            raise ValueError(f"Invalid constraint index: {index}")
        self.Constraints[index].Value = value


class TrapRect(RoundedRect):
    """As RoundedRect, but the exactly degenerate state (2*radius == min(width, height)) is accepted and then traps
    the sketch: every later setDatum refuses it as conflicting, like the native one (BUG-2294)."""

    def __init__(self, w=8.5, h=7.5, r=3.0):
        super().__init__(w, h, r)
        self.Constraints[2].Type = "Radius"
        self.trapped = False

    def setDatum(self, index, value):
        if self.trapped:
            raise ValueError("Cannot set the datum because the sketch contains conflicting constraints")
        values = [c.Value for c in self.Constraints]
        values[index] = value
        super().setDatum(index, value)
        self.trapped = abs(2 * values[2] - min(values[0], values[1])) < 1e-9


def ellipse_sketch(**kw):
    constraints = [C("InternalAlignment", first=1, second=0), C(first=1, value=60.0, name="major_radius")]
    return FakeSketch(constraints, [G("Part::GeomEllipse"), G("Part::GeomLineSegment")], **kw)


class DatumTests(unittest.TestCase):
    def test_a_radius_that_grows_is_written_after_the_edges_it_sits_on(self):
        sk = TrapRect()
        sketch_datum.set_datums(sk, {2: 4.5, 1: 12.0, 0: 12.0})   # the radius comes first in the caller's dict
        self.assertFalse(sk.trapped)
        self.assertEqual([c.Value for c in sk.Constraints], [12.0, 12.0, 4.5])

    def test_ellipse_axis_takes_a_radius(self):
        sk = ellipse_sketch()
        self.assertEqual(sketch_datum.datum_scale(sk, 1), 2.0)
        self.assertEqual(sketch_datum.set_datum(sk, 1, 40.0), 80.0)
        self.assertEqual(sk.Constraints[1].Value, 80.0)

    def test_plain_distance_is_not_scaled(self):
        sk = FakeSketch([C(first=0, second=1, value=10.0)], [G("Part::GeomLineSegment")])
        self.assertEqual(sketch_datum.datum_scale(sk, 0), 1.0)
        self.assertEqual(sketch_datum.set_datum(sk, 0, 12.0), 12.0)

    def test_a_large_jump_is_taken_in_steps(self):
        sk = FakeSketch([C(first=0, second=1, value=10.0)], [G("Part::GeomLineSegment")], reach=6.0)
        self.assertEqual(sketch_datum.set_datum(sk, 0, 30.0), 30.0)
        self.assertEqual(sk.Constraints[0].Value, 30.0)

    def test_unreachable_value_is_restored_and_explained(self):
        sk = ellipse_sketch(crossing=50.0)
        with self.assertRaises(sketch_datum.DatumError) as ctx:
            sketch_datum.set_datum(sk, 1, 10.0)
        message = str(ctx.exception)
        self.assertNotIn("Invalid constraint index", message)
        self.assertIn("major_radius", message)
        self.assertIn("axes cross", message)
        self.assertEqual(sk.Constraints[1].Value, 60.0, "the sketch is put back")

    def test_dimensions_that_depend_on_each_other_move_together(self):
        sk = RoundedRect()
        with self.assertRaises(sketch_datum.DatumError):  # one at a time cannot get there
            sketch_datum.set_datum(sk, 0, 7.0)
            sketch_datum.set_datum(sk, 2, 3.0)
        sk = RoundedRect()
        done = sketch_datum.set_datums(sk, {0: 7.0, 1: 7.0, 2: 3.0})
        self.assertEqual(done, {0: 7.0, 1: 7.0, 2: 3.0})
        self.assertEqual([c.Value for c in sk.Constraints], [7.0, 7.0, 3.0])

    def test_a_joint_move_that_conflicts_is_refused_and_restored(self):
        sk = RoundedRect()
        with self.assertRaises(sketch_datum.DatumError) as ctx:
            sketch_datum.set_datums(sk, {0: 6.0, 1: 6.0, 2: 4.0})
        self.assertIn("together", str(ctx.exception))
        self.assertEqual([c.Value for c in sk.Constraints], [10.0, 10.0, 4.0])

    def test_a_moderate_move_the_old_ladder_refused_is_reached(self):
        sk = FakeSketch([C(first=0, second=1, value=10.0)], [G("Part::GeomLineSegment")], reach=0.2)
        self.assertEqual(sketch_datum.set_datum(sk, 0, 15.0), 15.0)

    def test_other_errors_are_not_swallowed(self):
        sk = FakeSketch([C(value=1.0)], [G("Part::GeomLineSegment")])
        sk.setDatum = lambda *_a: (_ for _ in ()).throw(RuntimeError("boom"))
        with self.assertRaises(RuntimeError):
            sketch_datum.set_datum(sk, 0, 2.0)


if __name__ == "__main__":
    unittest.main()
