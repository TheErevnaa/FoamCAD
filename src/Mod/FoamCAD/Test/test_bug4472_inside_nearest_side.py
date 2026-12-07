# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4472: `inside.contains` meshed the whole skin for one probe near it.

On the Porsche outward shells one wall probe 0.15 mm from the skin made the winding number mesh all 30 faces at
0.019 mm (4.3 M triangles, about 250 s of OCCT meshing), once in lost_walls and again in wall_probes. A closed
solid's False from OCCT is now checked at the nearest boundary point: the point is inside exactly when it lies
behind the outward normal there (on an edge, behind the sum of the normals of the faces meeting there). Only a
vertex, an open shell or a normal square to the way to the point still asks the winding number.

Runs in plain CPython: a freeform-looking box whose distToShape is computed exactly in Python.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.cad import inside  # noqa: E402


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return Vec(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k):
        return Vec(self.x * k, self.y * k, self.z * k)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    @property
    def Length(self):
        return math.sqrt(self.dot(self))


class BSplineSurface:  # the name makes the face freeform for inside._is_analytic
    def parameter(self, point):
        return (0.0, 0.0)


class Edge:
    def __init__(self, key):
        self.key = key

    def isSame(self, other):
        return self.key == other.key


class Face:
    """One side of the box: axis `axis`, at the low (-1) or high (+1) end; outward normal flipped when `flip`."""

    def __init__(self, axis, end, flip, broken=False):
        self.axis, self.end, self.flip, self.broken = axis, end, flip, broken
        self.Surface = BSplineSurface()
        others = [a for a in range(3) if a != axis]
        self.Edges = [Edge(frozenset({(axis, end), (a, e)})) for a in others for e in (-1, 1)]

    def normalAt(self, u, v):
        if self.broken:
            raise RuntimeError("normal not defined")
        n = [0.0, 0.0, 0.0]
        n[self.axis] = self.end * (-1.0 if self.flip else 1.0)
        return Vec(*n)


class Box:
    def __init__(self, lo, hi):
        self.XMin, self.YMin, self.ZMin = lo
        self.XMax, self.YMax, self.ZMax = hi
        self.DiagonalLength = math.dist(lo, hi)


class Boundary:
    """Part.Compound of the faces of one or more boxes, with an exact distToShape to a point."""

    def __init__(self, faces):
        self.Faces = list(faces)
        self.Edges = []
        for f in self.Faces:
            for e in f.Edges:
                if not any(e.isSame(x) and x.owner is f.owner for x in self.Edges):
                    e.owner = f.owner
                    self.Edges.append(e)

    def distToShape(self, vertex):
        best = None
        for solid in {f.owner for f in self.Faces}:
            d, q, support = solid.nearest(vertex.Point)
            if best is None or d < best[0]:
                best = (d, q, support)
        d, q, (kind, item, param) = best
        if kind == "Face":
            index = self.Faces.index(item)
        elif kind == "Edge":
            index = next(i for i, e in enumerate(self.Edges) if e.isSame(item) and e.owner is item.owner)
        else:
            index = 0
        return d, [(q, vertex.Point)], [(kind, index, param, "Vertex", 0, None)]


class Solid:
    """An axis-aligned box made of six freeform-looking faces; `reverse` makes it a cavity (normals inward)."""

    def __init__(self, lo, hi, reverse=False, closed=True, broken=False):
        self.lo, self.hi, self.closed = lo, hi, closed
        self.Faces = [Face(a, e, reverse, broken) for a in range(3) for e in (-1, 1)]
        for f in self.Faces:
            f.owner = self
            for e in f.Edges:
                e.owner = self
        self.BoundBox = Box([v - 1 for v in lo], [v + 1 for v in hi])  # OCCT's boxes are a little loose too
        self.Solids = [self]
        self.Orientation = "Forward"

    def isClosed(self):
        return self.closed

    def isInside(self, point, tol, on_surface):
        return False  # the BUG-300 symptom: OCCT answers False

    def hashCode(self):
        return id(self)

    def nearest(self, p):
        c = [p.x, p.y, p.z]
        inside_box = all(self.lo[a] < c[a] < self.hi[a] for a in range(3))
        if inside_box:  # to the nearest side
            d, a, e = min((min(c[a] - self.lo[a], self.hi[a] - c[a]), a, -1 if c[a] - self.lo[a] <=
                           self.hi[a] - c[a] else 1) for a in range(3))
            q = list(c)
            q[a] = self.lo[a] if e < 0 else self.hi[a]
            return d, Vec(*q), ("Face", self._face(a, e), (0.0, 0.0))
        q = [min(max(c[a], self.lo[a]), self.hi[a]) for a in range(3)]
        on = [(a, -1 if q[a] == self.lo[a] else 1) for a in range(3) if q[a] in (self.lo[a], self.hi[a])
              and not (self.lo[a] < c[a] < self.hi[a])]
        d = (Vec(*c) - Vec(*q)).Length
        if len(on) == 1:
            return d, Vec(*q), ("Face", self._face(*on[0]), (0.0, 0.0))
        if len(on) == 2:
            key = frozenset(on)
            face = self._face(*on[0])
            return d, Vec(*q), ("Edge", next(e for e in face.Edges if e.key == key), 0.0)
        return d, Vec(*q), ("Vertex", None, None)

    def _face(self, axis, end):
        return next(f for f in self.Faces if f.axis == axis and f.end == end)


class Compound(Solid):
    def __init__(self, *solids):
        self.Solids = list(solids)
        self.Faces = [f for s in solids for f in s.Faces]
        lo = [min(s.lo[a] for s in solids) for a in range(3)]
        hi = [max(s.hi[a] for s in solids) for a in range(3)]
        self.BoundBox = Box(lo, hi)
        self.Orientation = "Forward"


class Vertex:
    def __init__(self, point):
        self.Point = point


class FakePart:
    Compound = Boundary
    Vertex = Vertex


class NearestSideTests(unittest.TestCase):
    def setUp(self):
        self.meshes = []
        self._saved = inside._foamcad, inside.winding_number
        inside._foamcad = lambda: (None, FakePart)

        def winding(solid, point, deflection=None):
            self.meshes.append((solid, deflection))
            return 0.5  # undecided: OCCT's False stands
        inside.winding_number = winding

    def tearDown(self):
        inside._foamcad, inside.winding_number = self._saved

    def box(self, **kw):
        return Solid((0, 0, 0), (100, 40, 2), **kw)

    def test_a_probe_just_inside_a_face_is_inside_without_a_mesh(self):
        self.assertTrue(inside.contains(self.box(), Vec(50, 20, 1.85), 1e-6, True))  # 0.15 mm under the top
        self.assertTrue(inside.contains(self.box(), Vec(50, 20, 1.85), 1e-6, False))
        self.assertEqual(self.meshes, [])

    def test_a_probe_just_outside_a_face_is_outside_without_a_mesh(self):
        self.assertFalse(inside.contains(self.box(), Vec(50, 20, 2.15), 1e-6, True))
        self.assertFalse(inside.contains(self.box(), Vec(50, 20, -1.0), 1e-6, True))
        self.assertEqual(self.meshes, [])

    def test_a_probe_nearest_an_edge_reads_the_summed_normals(self):
        self.assertFalse(inside.contains(self.box(), Vec(100.3, 20, 2.1), 1e-6, True))
        self.assertEqual(self.meshes, [])

    def test_a_cavity_reverses_the_answer(self):
        cavity = self.box(reverse=True)
        self.assertFalse(inside.contains(cavity, Vec(50, 20, 1.85), 1e-6, True))
        self.assertEqual(self.meshes, [])

    def test_a_vertex_an_open_shell_or_a_failed_normal_still_asks_the_winding_number(self):
        inside.contains(self.box(), Vec(100.1, 40.1, 2.1), 1e-6, True)  # nearest the corner
        inside.contains(self.box(closed=False), Vec(50, 20, 1.85), 1e-6, True)
        inside.contains(self.box(broken=True), Vec(50, 20, 1.85), 1e-6, True)
        self.assertEqual(len(self.meshes), 3)

    def test_overlapping_solids_are_their_union(self):
        a, b = Solid((0, 0, 0), (10, 10, 10)), Solid((5, 0, 0), (20, 10, 10))
        # 6.0 is inside a; its nearest boundary point is b's face at x = 5, whose outside it is
        self.assertTrue(inside.contains(Compound(a, b), Vec(6.0, 5, 5), 1e-6, True))
        self.assertFalse(inside.contains(Compound(a, b), Vec(21.0, 5, 5), 1e-6, True))
        self.assertEqual(self.meshes, [])

    def test_disjoint_solids_outside_both(self):
        a, b = Solid((0, 0, 0), (10, 10, 10)), Solid((12, 0, 0), (20, 10, 10))
        self.assertFalse(inside.contains(Compound(a, b), Vec(11.0, 5, 5), 1e-6, True))
        self.assertTrue(inside.contains(Compound(a, b), Vec(13.0, 5, 5), 1e-6, True))
        self.assertEqual(self.meshes, [])


if __name__ == "__main__":
    unittest.main()
