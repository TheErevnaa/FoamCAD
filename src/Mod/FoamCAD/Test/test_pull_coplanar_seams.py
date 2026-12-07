# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2242: `_coplanar_seams` finds an edge's faces in one pass over the faces, not one shape walk per edge."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


class _Edge:
    def __init__(self, name):
        self.name = name


class Plane:
    pass


class _Face:
    def __init__(self, name, edges):
        self.name, self.Edges = name, edges
        self.Surface = Plane()

    def isSame(self, other):
        return self is other


class _Shape:
    def __init__(self, faces, edges):
        self.Faces, self.Edges, self.walks = faces, edges, 0

    def findSubShape(self, edge):
        return ("Edge", self.Edges.index(edge) + 1)

    def ancestorsOfType(self, *_a):          # the old per-edge walk
        self.walks += 1
        raise AssertionError("a per-edge shape walk")


class CoplanarSeamsTests(unittest.TestCase):
    def test_one_pass_and_same_edges_as_the_per_edge_rule(self):
        from foamcad.direct import stack
        e = [_Edge(i) for i in range(4)]
        a, b, c = _Face("a", [e[0], e[1]]), _Face("b", [e[1], e[2]]), _Face("c", [e[2], e[3], e[3]])
        shape = _Shape([a, b, c], e)
        owners = stack._faces_by_edge(shape)
        self.assertEqual({k: [f.name for f in v] for k, v in owners.items()},
                         {1: ["a"], 2: ["a", "b"], 3: ["b", "c"], 4: ["c"]})   # seam edge 4 held twice by c: once
        shape.walks = 0
        saved = stack.outward_normal

        class _N:
            def getAngle(self, _o):
                return 0.0

            def dot(self, _o):
                return 0.0
        stack.outward_normal = lambda face: _N()
        for f in (a, b, c):
            f.Surface.Position = _N()
        try:
            _N.__sub__ = lambda self, other: self
            seams = stack._coplanar_seams(shape)
        finally:
            stack.outward_normal = saved
        self.assertEqual([x.name for x in seams], [1, 2])   # the two edges shared by exactly two planar faces



class PrecheckedResultTests(unittest.TestCase):
    """BUG-2242: precheck's planar-pull result is reused once by the node's first execute."""

    def test_taken_once_and_only_for_the_same_inputs(self):
        import time
        from foamcad.direct import stack

        class S:
            def isSame(self, other):
                return other is self
        shape, result = S(), object()
        stack._PRECHECKED[0] = (shape, ["Face1"], 5.0, result, time.monotonic())
        self.assertIs(stack._take_prechecked(shape, ["Face1"], 5.0), result)
        self.assertIsNone(stack._take_prechecked(shape, ["Face1"], 5.0))          # consumed
        stack._PRECHECKED[0] = (shape, ["Face1"], 5.0, result, time.monotonic())
        self.assertIsNone(stack._take_prechecked(shape, ["Face2"], 5.0))          # other targets: recompute
        stack._PRECHECKED[0] = (shape, ["Face1"], 5.0, result, time.monotonic() - 1e6)
        self.assertIsNone(stack._take_prechecked(shape, ["Face1"], 5.0))          # stale


if __name__ == "__main__":
    unittest.main()
