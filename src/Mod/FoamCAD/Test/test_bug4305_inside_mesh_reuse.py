# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4305: shell_benchmark_native_check ran past its 2400 s budget on ERE-3.

Most of the Porsche outward shells' time is `inside.contains` meshing the skin for its winding number: a wall
probe 0.15 mm from the arch skin needs a mesh of 4-8 million triangles. The mesh is now built from per-face
arrays (one numpy index per face) instead of one Python tuple per triangle; the triangles are the same.
Runs in plain CPython (fake solids; numpy only).
"""
import os
import sys
import unittest
from collections import namedtuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.cad import inside  # noqa: E402

V = namedtuple("V", "x y z")


class _Face:
    def __init__(self, points, facets, calls):
        self.points, self.facets, self.calls = points, facets, calls

    def tessellate(self, deflection):
        self.calls.append(deflection)
        return self.points, self.facets


class _Solid:
    """A unit square split in two triangles, one reversed triangle above it, and one face with no facets."""

    def __init__(self, code=7, faces=None):
        self.calls, self.code, self.Orientation = [], code, "Forward"
        square = [V(0, 0, 0), V(1, 0, 0), V(1, 1, 0), V(0, 1, 0)]
        self.Faces = faces if faces is not None else [
            _Face(square, [(0, 1, 2), (0, 2, 3)], self.calls),
            _Face([V(0, 0, 1), V(1, 0, 1), V(0, 1, 1)], [(0, 2, 1)], self.calls),
            _Face([], [], self.calls)]

    def hashCode(self):
        return self.code


class MeshTests(unittest.TestCase):
    def setUp(self):
        inside._cache[:] = []

    def tearDown(self):
        inside._cache[:] = []

    def test_the_mesh_holds_every_oriented_triangle_in_order(self):
        tris = inside.triangles(_Solid(), 0.1)
        self.assertEqual(tris.shape, (3, 3, 3))
        self.assertEqual(tris.tolist(), [[[0, 0, 0], [1, 0, 0], [1, 1, 0]],
                                         [[0, 0, 0], [1, 1, 0], [0, 1, 0]],
                                         [[0, 0, 1], [0, 1, 1], [1, 0, 1]]])  # facet corner order kept

    def test_a_solid_without_facets_gives_an_empty_mesh(self):
        self.assertEqual(inside.triangles(_Solid(3, faces=[]), 0.1).shape, (0, 3, 3))

    def test_the_mesh_is_cached_and_a_finer_one_serves_coarser_asks(self):
        solid = _Solid(5)
        first = inside.triangles(solid, 0.1)
        self.assertIs(inside.triangles(solid, 0.2), first)
        self.assertEqual(len(solid.calls), 3)  # one tessellation per face, once

    def test_the_winding_number_of_a_closed_mesh_is_one_inside_and_zero_outside(self):
        corners = [V(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
        quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        calls = []
        cube = _Solid(9, faces=[_Face(corners, [(a, b, c), (a, c, d)], calls) for a, b, c, d in quads])
        self.assertAlmostEqual(abs(inside.winding_number(cube, V(0.5, 0.5, 0.5), 0.1)), 1.0, places=9)
        self.assertAlmostEqual(inside.winding_number(cube, V(2.0, 0.5, 0.5), 0.1), 0.0, places=9)


if __name__ == "__main__":
    unittest.main()
