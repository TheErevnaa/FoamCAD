# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1611: a fillet/chamfer finds its edges again after a sketch resize, from plain CPython.

The resolver (`foamcad.cad.edge_refind`) reads only a few attributes of a shape, so these tests drive it
with small stand-ins for a plate's top edges and faces (no OCCT). `w4_r3d_refind_check.py` runs the same
cases on real Part shapes and the PARAM.REGENERATE journeys.

The first group is the regression the bug names (a dimension changes, the numbering and lengths change):
before the resolver the classifier alone reports these edges lost or ambiguous; the second group is what
must still refuse.
"""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# The resolver imports Part lazily; give it stand-ins only while this module imports and runs, so the fake
# `Part` / `FoamApp` do not outlive it and hide the real (or skipped) ones from the other test modules.
_part = types.ModuleType("Part")
_part.Face = type("Face", (), {})
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": _part})  # BUG-2453
with _STUBS:
    from foamcad.cad import edge_refind  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return Vec(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def sub(self, o):
        return self - o

    def __mul__(self, k):
        return Vec(self.x * k, self.y * k, self.z * k)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    @property
    def Length(self):  # noqa: N802 - the OCCT spelling
        return math.sqrt(self.dot(self))


class Plane:
    def __init__(self, axis):
        self.Axis = Vec(*axis)


class Face:
    Orientation = "Forward"

    def __init__(self, normal):
        self.Surface = Plane(normal)


class Line:
    pass


class Circle:
    def __init__(self, radius):
        self.Radius = radius
        self.Center = Vec(0, 0, 0)


class Edge:
    FirstParameter = 0.0

    def __init__(self, a, b, faces=(), curve=None):
        self.p0, self.p1 = Vec(*a), Vec(*b)
        self.Length = (self.p1 - self.p0).Length
        self.LastParameter = self.Length
        self.Curve = curve or Line()
        self.faces = list(faces)
        self.Vertexes = [types.SimpleNamespace(Point=self.p0), types.SimpleNamespace(Point=self.p1)]

    def valueAt(self, t):
        if self.Length == 0.0:
            return self.p0
        return self.p0 + (self.p1 - self.p0) * (t / self.Length)

    def isSame(self, other):
        return other is self


class Shape:
    def __init__(self, edges):
        self.Edges = edges
        pts = [p for e in edges for p in (e.p0, e.p1)]
        xs, ys, zs = ([p.x for p in pts], [p.y for p in pts], [p.z for p in pts])
        self.BoundBox = types.SimpleNamespace(
            XMin=min(xs), XMax=max(xs), YMin=min(ys), YMax=max(ys), ZMin=min(zs), ZMax=max(zs),
            DiagonalLength=math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))

    def ancestorsOfType(self, edge, kind):  # noqa: N802
        return edge.faces


TOP, FRONT, BACK, LEFT, RIGHT = ((0, 0, 1), (0, -1, 0), (0, 1, 0), (-1, 0, 0), (1, 0, 0))


def plate(length, width, height=10.0):
    """The four top edges of a length x width x height plate, named front, back, left, right."""
    top = Face(TOP)
    e = {
        "front": Edge((0, 0, height), (length, 0, height), [top, Face(FRONT)]),
        "back": Edge((0, width, height), (length, width, height), [top, Face(BACK)]),
        "left": Edge((0, 0, height), (0, width, height), [top, Face(LEFT)]),
        "right": Edge((length, 0, height), (length, width, height), [top, Face(RIGHT)]),
    }
    return e, Shape(list(e.values()))


def sub_of(shape, edge):
    return "Edge%d" % (shape.Edges.index(edge) + 1)


def remembered(name, length=100.0, width=50.0):
    edges, shape = plate(length, width)
    return edge_refind.describe(shape, [sub_of(shape, edges[name])])


class SketchResize(unittest.TestCase):
    def resolve(self, name, new_length, new_width):
        rows = remembered(name)
        edges, shape = plate(new_length, new_width)
        return edges, shape, edge_refind.resolve(rows, shape)

    def test_edge_that_moved_with_a_dimension_is_found_by_its_neighbours(self):
        edges, shape, found = self.resolve("back", 100.0, 80.0)
        self.assertTrue(found.resolved, found.outcomes[0].reason)
        self.assertEqual(found.chosen, [sub_of(shape, edges["back"])])

    def test_edge_that_changed_length_is_found(self):
        edges, shape, found = self.resolve("back", 130.0, 50.0)
        self.assertTrue(found.resolved, found.outcomes[0].reason)
        self.assertEqual(found.chosen, [sub_of(shape, edges["back"])])

    def test_both_dimensions_changed_at_once(self):
        edges, shape, found = self.resolve("right", 130.0, 80.0)
        self.assertTrue(found.resolved, found.outcomes[0].reason)
        self.assertEqual(found.chosen, [sub_of(shape, edges["right"])])

    def test_unchanged_edge_stays(self):
        edges, shape, found = self.resolve("front", 100.0, 50.0)
        self.assertEqual(found.chosen, [sub_of(shape, edges["front"])])

    def test_two_remembered_edges_are_not_mistaken_for_each_other(self):
        edges, shape = plate(100.0, 50.0)
        rows = edge_refind.describe(shape, [sub_of(shape, edges["front"]), sub_of(shape, edges["back"])])
        new_edges, new_shape = plate(120.0, 70.0)
        found = edge_refind.resolve(rows, new_shape)
        self.assertEqual(found.chosen, [sub_of(new_shape, new_edges["front"]), sub_of(new_shape, new_edges["back"])])


class StillRefuses(unittest.TestCase):
    def test_equal_edges_that_cannot_be_told_apart_are_ambiguous_with_candidates(self):
        top = Face(TOP)
        side = Face(BACK)

        def two(x_a, x_b):
            return Shape([Edge((x_a, 0, 0), (x_a, 0, 10), [top, side]), Edge((x_b, 0, 0), (x_b, 0, 10), [top, side]),
                          Edge((0, 0, 0), (100, 0, 0), [top, side])])

        before = two(50.0, 50.001)  # the remembered edge was the first one
        rows = edge_refind.describe(before, ["Edge1"])
        found = edge_refind.resolve(rows, two(20.0, 80.0))
        self.assertFalse(found.resolved)
        outcome = found.outcomes[0]
        self.assertEqual(outcome.outcome, "ambiguous")
        self.assertEqual(sorted(c["edge"] for c in outcome.candidates), ["Edge1", "Edge2"])
        text = edge_refind.explain(found, "Fillet", "Pad")
        self.assertIn("Edge1", text)
        self.assertIn("Edge2", text)
        self.assertIn("CAD.FEATURE.EDIT", text)

    def test_nothing_compatible_is_lost(self):
        edges, shape = plate(100.0, 50.0)
        circle = Edge((5, 0, 0), (5, 0, 0.001), [], curve=Circle(5.0))
        rows = edge_refind.describe(Shape([circle]), ["Edge1"])
        found = edge_refind.resolve(rows, shape)
        self.assertFalse(found.resolved)
        self.assertEqual(found.outcomes[0].outcome, "lost")
        self.assertIn("no edge", found.outcomes[0].reason)

    def test_explain_is_empty_when_everything_resolved(self):
        edges, shape = plate(100.0, 50.0)
        rows = edge_refind.describe(shape, ["Edge1"])
        self.assertEqual(edge_refind.explain(edge_refind.resolve(rows, shape), "Fillet", "Pad"), "")


if __name__ == "__main__":
    unittest.main()
