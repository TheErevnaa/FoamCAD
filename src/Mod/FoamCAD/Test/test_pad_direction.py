# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2306: CAD.PAD direction on a polyline profile. Plain CPython with a stub kernel; the real one is in
bug2306_2307_primitive_pad_check.py."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import solid_edit  # noqa: E402
from foamcad.direct import pull_result  # noqa: E402


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    @property
    def Length(self):
        return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)

    def normalize(self):
        n = self.Length
        self.x, self.y, self.z = self.x / n, self.y / n, self.z / n


class Plane:
    Axis = Vec(0, -1, 0)


class Wire:
    Faces = []

    def isNull(self):
        return False

    def findPlane(self):
        return Plane()


class Polyline:
    """Identity placement (a Part::Polygon), points in the XZ plane."""
    Shape = Wire()

    def isDerivedFrom(self, _type):
        return False

    def getGlobalPlacement(self):
        raise AssertionError("a polyline's plane must come from its points, not its placement")


class Quantity:
    def __init__(self, value, unit=""):
        self.value, self.unit = value, unit


class Direction(unittest.TestCase):
    def test_an_xz_polyline_has_a_normal_along_y(self):
        solid_edit._foamcad = lambda: type("K", (), {"Vector": Vec})
        normal = solid_edit.profile_normal(Polyline())
        self.assertAlmostEqual(abs(normal.y), 1.0)
        # so direction Y is along the normal, not "in the plane"
        self.assertAlmostEqual(abs(normal.x * 0 + normal.y * 1 + normal.z * 0), 1.0)

    def test_unit_less_quantities_make_a_direction(self):
        self.assertEqual([pull_result._component(v) for v in (Quantity(0), Quantity(1.0, ""), 0)], [0.0, 1.0, 0.0])


if __name__ == "__main__":
    unittest.main()
