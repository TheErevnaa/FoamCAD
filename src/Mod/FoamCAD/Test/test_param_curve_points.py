# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2284: a spline/loft section is parametric through its stored points.

`PARAM.BIND.PROPERTY` accepts an indexed path `Points[2].z`, so one parameter can drive one coordinate of one
point of a CAD.CURVE.CREATE curve (and thereby a loft or sweep section built from it). Runs without FoamCAD."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.param import handlers as H  # noqa: E402


class Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __eq__(self, other):
        return (self.x, self.y, self.z) == (other.x, other.y, other.z)


class Curve:
    """FeaturePython stand-in: reading Points returns copies, like a document property."""

    def __init__(self, pts):
        self._pts = [Vec(*p) for p in pts]
        self.writes = 0

    @property
    def Points(self):
        return [Vec(p.x, p.y, p.z) for p in self._pts]

    @Points.setter
    def Points(self, value):
        self.writes += 1
        self._pts = [Vec(p.x, p.y, p.z) for p in value]


class IndexedPathTests(unittest.TestCase):
    def setUp(self):
        self.curve = Curve([(0, 0, 0), (10, 5, 0), (20, 0, 0)])

    def test_has_path_checks_the_index_and_the_component(self):
        self.assertTrue(H._has_path(self.curve, "Points[1].y"))
        self.assertFalse(H._has_path(self.curve, "Points[3].y"))
        self.assertFalse(H._has_path(self.curve, "Points[-1].y"))
        self.assertFalse(H._has_path(self.curve, "Points[1].w"))
        self.assertFalse(H._has_path(self.curve, "Points[x].y"))
        self.assertFalse(H._has_path(self.curve, "Nope[0].y"))
        self.assertFalse(H._has_path(self.curve, "Points[1]"))  # a whole point is not a number

    def test_set_path_writes_one_coordinate_back_to_the_list(self):
        H._set_path(self.curve, "Points[1].y".split("."), 7.5)
        self.assertEqual([(p.x, p.y, p.z) for p in self.curve.Points], [(0, 0, 0), (10, 7.5, 0), (20, 0, 0)])
        self.assertEqual(self.curve.writes, 1)

    def test_read_value_and_holds(self):
        self.assertEqual(H._read_path(self.curve, "Points[1].x"), 10)
        H._set_path(self.curve, "Points[2].z".split("."), 3.0)
        self.assertEqual(H._read_path(self.curve, "Points[2].z"), 3.0)

    def test_targets_list_every_coordinate(self):
        self.assertEqual(H.indexed_targets("Points", 2), [
            "Points[0].x", "Points[0].y", "Points[0].z", "Points[1].x", "Points[1].y", "Points[1].z"])

    def test_plain_paths_still_work(self):
        class Box:
            Length = 5.0

        self.assertTrue(H._has_path(Box(), "Length"))
        self.assertEqual(H._read_path(Box(), "Length"), 5.0)


if __name__ == "__main__":
    unittest.main()
