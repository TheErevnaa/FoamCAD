# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3532: Select Tangent on an edge of the pavilion froze the GUI for 18 s.

`fillet_suite.tangent_chain` asked ``ancestorsOfType`` for every edge of the shape (one full ancestor map per
edge: 6508 maps on the pavilion) and scanned every edge per chain vertex. The walk is now local: candidates are
the edges of the chain edge's own faces, and faces are looked up only for chain edges and tangent candidates.
These tests run the walk on a stand-in shape that counts its queries and refuses whole-shape edge lists.
"""
import math
import sys
import types
import unittest
from pathlib import Path

try:  # BUG-2590
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import fillet_suite  # noqa: E402


class _Vec:
    def __init__(self, x, y, z=0.0):
        self.v = (x, y, z)

    def __neg__(self):
        return _Vec(*(-c for c in self.v))

    def getAngle(self, other):  # noqa: N802 - FreeCAD API
        dot = sum(a * b for a, b in zip(self.v, other.v))
        norm = math.dist(self.v, (0, 0, 0)) * math.dist(other.v, (0, 0, 0))
        return math.acos(max(-1.0, min(1.0, dot / norm)))


class _Vertex:
    def __init__(self, key):
        self.key = key

    def isSame(self, other):  # noqa: N802
        return self.key == other.key


class _Edge:
    FirstParameter, LastParameter = 0.0, 1.0

    def __init__(self, a, b, direction):
        self.Vertexes = [_Vertex(a), _Vertex(b)]
        self.direction = direction

    def isClosed(self):  # noqa: N802
        return False

    def tangentAt(self, _u):  # noqa: N802
        return self.direction


class _Face:
    def __init__(self, edges):
        self.Edges = edges


class _Shape:
    """Edges 1-5 run along +x through vertices 0..5 on faces A and B; Edge 6 leaves vertex 2 along +y (face A);
    Edge 7 continues along +x from vertex 5 on face A only (one face: not blended); Edge 8 continues along -x
    from vertex 0 on faces C and D (no face shared with the chain). `noise` more edges on faces of their own."""

    def __init__(self, noise):
        x = _Vec(1, 0)
        self.edges = [_Edge(k, k + 1, x) for k in range(5)]
        self.edges += [_Edge(2, "y", _Vec(0, 1)), _Edge(5, 6, x), _Edge(0, -1, _Vec(-1, 0))]
        self.edges += [_Edge("n%d" % k, "m%d" % k, x) for k in range(noise)]
        e = self.edges
        self.faces = [_Face(e[0:7]), _Face(e[0:5]), _Face([e[7]]), _Face([e[7]])]
        self.faces += [_Face([edge]) for edge in e[8:]]
        self.ancestor_calls = 0

    @property
    def Edges(self):  # noqa: N802
        raise AssertionError("tangent_chain listed every edge of the shape")

    @property
    def Faces(self):  # noqa: N802
        raise AssertionError("tangent_chain listed every face of the shape")

    def getElement(self, name):  # noqa: N802
        return self.edges[int(name[len("Edge"):]) - 1]

    def findSubShape(self, edges):  # noqa: N802
        return [("Edge", next(n for n, e in enumerate(self.edges, 1) if e is edge)) for edge in edges]

    def ancestorsOfType(self, edge, _kind):  # noqa: N802
        self.ancestor_calls += 1
        return [f for f in self.faces if any(e is edge for e in f.Edges)]


class TangentChainLocalTests(unittest.TestCase):
    def _chain(self, shape, seeds):
        with patch_modules({"Part": types.SimpleNamespace(Face=_Face)}):
            return fillet_suite.tangent_chain(shape, seeds)

    def test_the_chain_is_the_tangent_two_face_edges_sharing_a_face(self):
        self.assertEqual(self._chain(_Shape(0), [3]), {1, 2, 3, 4, 5})
        self.assertEqual(self._chain(_Shape(0), [6]), {6})
        self.assertEqual(self._chain(_Shape(0), [8]), {8})

    def test_face_lookups_scale_with_the_chain_not_the_shape(self):
        small, large = _Shape(0), _Shape(2000)
        self.assertEqual(self._chain(small, [1]), self._chain(large, [1]))
        self.assertEqual(small.ancestor_calls, large.ancestor_calls)
        self.assertLessEqual(large.ancestor_calls, 2 * 5 + 2)


if __name__ == "__main__":
    unittest.main()
