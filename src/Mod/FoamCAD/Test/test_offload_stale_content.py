# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2189: an operand whose hashCode changed but whose geometry and placement did not is not a stale input.

Plain CPython, with stand-in shapes: the O(1) test (same TShape, orientation, placement) and the sample test
(vertices, edge mid-points and a mid point per face, in world coordinates, within 1e-9 of the diagonal).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import offload_tasks as tasks  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

IDENTITY = (1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0)
BOX = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 10.0))


class Edge:
    def __init__(self, a, b):
        self.a, self.b, self.ParameterRange = a, b, (0.0, 1.0)

    def valueAt(self, t):
        return tuple(p + t * (q - p) for p, q in zip(self.a, self.b))


class Face:
    def __init__(self, origin, bulge=0.0):
        self.origin, self.bulge, self.ParameterRange = origin, bulge, (0.0, 1.0, 0.0, 1.0)

    def valueAt(self, u, v):
        x, y, z = self.origin
        return (x + u, y + v, z + (self.bulge if (u, v) == (0.5, 0.5) else 0.0))


class Shape:
    """`tshape` stands for the TShape object; `points` and `bulge` for where the geometry is."""

    def __init__(self, tshape, points=BOX, matrix=IDENTITY, orientation="Forward", bulge=0.0):
        self.tshape, self.Orientation = tshape, orientation
        self.Placement = types.SimpleNamespace(Matrix=types.SimpleNamespace(A=matrix))
        self.Vertexes = [types.SimpleNamespace(Point=p) for p in points]
        self.Edges = [Edge(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]
        self.Faces = [Face(points[0], bulge)]
        self.Solids, self.Shells = [0], [0]
        self.BoundBox = types.SimpleNamespace(DiagonalLength=17.3)

    def isPartner(self, other):
        return self.tshape is other.tshape


MOVED = tuple((x + 5.0, y, z) for x, y, z in BOX)
MOVED_MATRIX = (1.0, 0, 0, 5.0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0)


class SameContentTest(unittest.TestCase):
    def test_equal_placement_re_assigned_is_not_a_change(self):
        tshape = object()
        self.assertTrue(tasks.same_content(Shape(tshape), Shape(tshape)))  # no serialisation needed

    def test_rebuilt_identical_geometry_is_not_a_change(self):
        before, after = Shape(object()), Shape(object())          # new TShape, same bytes
        self.assertTrue(tasks.same_content(before, after))

    def test_a_real_move_is_a_change(self):
        tshape = object()
        before = Shape(tshape)
        self.assertFalse(tasks.same_content(before, Shape(tshape, points=MOVED, matrix=MOVED_MATRIX)))   # same TShape, moved
        self.assertFalse(tasks.same_content(before, Shape(object(), points=MOVED)))   # rebuilt elsewhere

    def test_a_face_bulged_inside_the_same_boundary_is_a_change(self):
        self.assertFalse(tasks.same_content(Shape(object()), Shape(object(), bulge=0.01)))

    def test_a_sub_tolerance_difference_is_not_a_change(self):
        jitter = tuple((x + 1e-12, y, z) for x, y, z in BOX)
        self.assertTrue(tasks.same_content(Shape(object()), Shape(object(), points=jitter)))

    def test_edited_geometry_is_a_change(self):
        edited = BOX[:3] + ((0.0, 10.0, 11.0),)
        self.assertFalse(tasks.same_content(Shape(object()), Shape(object(), points=edited)))
        self.assertFalse(tasks.same_content(Shape(object()), Shape(object(), points=BOX[:3])))   # topology

    def test_a_flipped_orientation_is_a_change(self):
        tshape = object()
        before = Shape(tshape)
        self.assertFalse(tasks.same_content(before, Shape(tshape, orientation="Reversed")))
        self.assertFalse(tasks.same_content(before, Shape(object(), orientation="Reversed")))

    def test_missing_or_unwritable_shape_is_a_change(self):
        before = Shape(object())
        self.assertFalse(tasks.same_content(None, before))
        self.assertFalse(tasks.same_content(before, None))
        self.assertFalse(tasks.same_content(before, object()))                  # cannot be sampled: changed


if __name__ == "__main__":
    unittest.main()
