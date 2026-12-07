# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3756: CAD.WALL_THICKNESS on the pavilion shell never finished (216 s on its 10-face ring, hours on the
2336-face body): every ray was a Boolean of the whole solid (0.29 s each). A ray is now cut against the faces whose
boxes it crosses (`_ray_exit`), and the passes stop at a CPU budget with the unsampled faces named. Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import handlers  # noqa: E402


class V(tuple):
    """A 3-vector with the FoamApp.Vector calls `_ray_exit` uses."""

    def __new__(cls, x, y, z):
        return super().__new__(cls, (float(x), float(y), float(z)))

    def __sub__(self, o):
        return V(self[0] - o[0], self[1] - o[1], self[2] - o[2])

    def dot(self, o):
        return self[0] * o[0] + self[1] * o[1] + self[2] * o[2]


class Pt:
    def __init__(self, z):
        self.X, self.Y, self.Z = 0.0, 0.0, z


class Box:
    def __init__(self, crossed=True):
        self.crossed = crossed

    def intersect(self, base, direction):
        return self.crossed


class Plane:
    """A face z = const with outward normal +z or -z, its domain |x|, |y| <= 1 (the ray runs down x = y = 0)."""

    def __init__(self, z, up, inside=True):
        self.z, self.up, self.inside = z, up, inside
        self.Surface = self

    def parameter(self, point):
        return 0.0, 0.0

    def isPartOfDomain(self, u, v):
        return self.inside

    def normalAt(self, u, v):
        return V(0, 0, 1 if self.up else -1)

    def distToShape(self, other):
        return (1.0, None, None)


class Segment:
    """The ray from z = start down to z = end; `intersectCS` meets each plane at its z when between them."""

    def __init__(self, start, end):
        self.StartPoint, self.EndPoint = V(0, 0, start), V(0, 0, end)

    def intersectCS(self, surface):
        low, high = sorted((self.StartPoint[2], self.EndPoint[2]))
        return ([Pt(surface.z)] if low <= surface.z <= high else []), []


DOWN = V(0, 0, -1)


def exit_of(faces, start=10.0, skip=0.5, boxes=None):
    candidates = [(face, Box() if boxes is None else boxes[i]) for i, face in enumerate(faces)]
    return handlers._ray_exit(candidates, Segment(start + 0.1, -100.0), V(0, 0, start), DOWN, skip, 1e-6)


class RayExit(unittest.TestCase):
    def test_a_slab_is_left_through_its_far_face(self):
        # top face z=10 (outward up, where the ray starts), bottom face z=4 (outward down): wall 6
        hit = exit_of([Plane(10, True), Plane(4, False)])
        self.assertAlmostEqual(hit[0], 6.0)
        self.assertEqual(tuple(hit[1]), (0.0, 0.0, 4.0))

    def test_the_nearest_exit_wins_over_a_farther_face(self):
        hit = exit_of([Plane(-20, False), Plane(10, True), Plane(7, False)])
        self.assertAlmostEqual(hit[0], 3.0)

    def test_a_hit_outside_the_trimmed_face_is_not_an_exit(self):
        with mock.patch.object(handlers, "_near_face", lambda face, point, tol: False):
            hit = exit_of([Plane(7, False, inside=False), Plane(2, False)])
        self.assertAlmostEqual(hit[0], 8.0)

    def test_a_hit_on_the_trimmed_face_boundary_is_an_exit(self):
        with mock.patch.object(handlers, "_near_face", lambda face, point, tol: True):
            hit = exit_of([Plane(7, False, inside=False), Plane(2, False)])
        self.assertAlmostEqual(hit[0], 3.0)

    def test_a_face_whose_box_the_ray_misses_is_not_intersected(self):
        hit = exit_of([Plane(7, False), Plane(2, False)], boxes=[Box(False), Box(True)])
        self.assertAlmostEqual(hit[0], 8.0)

    def test_entering_first_means_the_ray_was_not_in_material_and_the_boolean_decides(self):
        # the first face met faces up (outward against the ray): the ray started outside the solid
        self.assertIsNone(exit_of([Plane(7, True), Plane(2, False)]))

    def test_no_face_hit_hands_the_ray_to_the_boolean(self):
        self.assertIsNone(exit_of([Plane(10, True)]))

    def test_an_expired_budget_stops_the_ray(self):
        candidates = [(Plane(10, True), Box()), (Plane(4, False), Box())]
        self.assertIsNone(handlers._ray_exit(candidates, Segment(10.1, -100.0), V(0, 0, 10), DOWN, 0.5, 1e-6,
                                             lambda: True))


def box_triangles(x, y, z):
    """The 12 outward triangles of the box [0, x] x [0, y] x [0, z], one face number per side (bottom 0, top 1)."""
    corner = lambda i, j, k: (i * x, j * y, k * z)  # noqa: E731
    quads = [  # each quad counter-clockwise seen from outside
        [corner(0, 0, 0), corner(0, 1, 0), corner(1, 1, 0), corner(1, 0, 0)],  # bottom, -z
        [corner(0, 0, 1), corner(1, 0, 1), corner(1, 1, 1), corner(0, 1, 1)],  # top, +z
        [corner(0, 0, 0), corner(1, 0, 0), corner(1, 0, 1), corner(0, 0, 1)],  # -y
        [corner(0, 1, 0), corner(0, 1, 1), corner(1, 1, 1), corner(1, 1, 0)],  # +y
        [corner(0, 0, 0), corner(0, 0, 1), corner(0, 1, 1), corner(0, 1, 0)],  # -x
        [corner(1, 0, 0), corner(1, 1, 0), corner(1, 1, 1), corner(1, 0, 1)],  # +x
    ]
    triangles, owners = [], []
    for number, (a, b, c, d) in enumerate(quads):
        triangles += [[a, b, c], [a, c, d]]
        owners += [number, number]
    return triangles, owners


class WallMesh(unittest.TestCase):
    """The triangulated ray caster that measures every face of a large solid (BUG-3756)."""

    def setUp(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy")
        triangles, owners = box_triangles(100.0, 80.0, 6.0)
        self.mesh = handlers._WallMesh(triangles, owners, 0.01, leaf=2)

    def test_a_ray_from_the_top_leaves_through_the_bottom(self):
        length, face, leaving = self.mesh.exit((30.0, 20.0, 6.0), (0.0, 0.0, -1.0), 1, 1e-6)
        self.assertAlmostEqual(length, 6.0, places=6)
        self.assertEqual((face, leaving), (0, True))

    def test_query_lists_every_crossing_nearest_first(self):
        t, face, leaving = self.mesh.query((30.0, 20.0, 10.0), (0.0, 0.0, -1.0))
        self.assertEqual(face.tolist()[0], 1)
        self.assertEqual(sorted(set(face.tolist())), [0, 1])
        self.assertEqual(leaving.tolist()[0], False)
        self.assertEqual(t.tolist(), sorted(t.tolist()))

    def test_a_point_off_the_face_is_not_on_it(self):
        self.assertTrue(self.mesh.on_face((30.0, 20.0, 6.0), (0.0, 0.0, -1.0), 1))
        self.assertFalse(self.mesh.on_face((130.0, 20.0, 6.0), (0.0, 0.0, -1.0), 1))

    def test_every_face_gets_a_thickness(self):
        minima = self.mesh.face_minima(1, 1e-6)  # one ray asked for: each face still gets its first triangle
        self.assertEqual(sorted(minima), [0, 1, 2, 3, 4, 5])
        self.assertAlmostEqual(minima[0][0], 6.0, places=6)
        self.assertAlmostEqual(minima[1][0], 6.0, places=6)

    def test_the_source_casts_every_face_on_the_mesh_and_the_thinnest_exactly(self):
        source = Path(handlers.__file__).read_text(encoding="utf-8")
        body = source[source.index("def wall_thickness("):source.index("def _wall_polish(")]
        self.assertIn("face_minima(_WALL_COARSE_RAYS", body)
        self.assertIn("[:_WALL_EXACT_FACES]", body)
        self.assertIn("_exact_exit(segment", body)


# Only the class names matter to `_wall_face_mesh` (``Plane`` is taken by the ray tests above)
PlaneSurface, BSplineSurface = type("Plane", (), {}), type("BSplineSurface", (), {})
Line, Circle = type("Line", (), {}), type("Circle", (), {})


class MeshFace:
    """A face of a fake solid. ``tessellate(d)`` returns ``triangles(d)`` triangles and records ``d``."""

    def __init__(self, surface, curves, triangles):
        self.Surface, self.triangles, self.asked = surface(), triangles, []
        self.Edges = [mock.Mock(Curve=curve()) for curve in curves]

    def tessellate(self, deflection):
        self.asked.append(deflection)
        return [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0, 1, 2)] * self.triangles(deflection)


class MeshSolid:
    def __init__(self, *faces, diagonal=1000.0):
        self.Faces = list(faces)
        self.BoundBox = mock.Mock(DiagonalLength=diagonal)

    def copy(self):
        return self


def exploding(deflection):
    """Triangles of a free-form face that BRepMesh cannot mesh fine: 10 x per sqrt(10) step (the B-spline plate)."""
    return int(round(500.0 * (1.0 / deflection) ** 2))


class MeshDeflection(unittest.TestCase):
    """BUG-4023: the 2e-5 ray mesh of BUG-3756 on a d10 sphere, a d4 torus tube or a B-spline plate ran BRepMesh for
    an hour and past 7 GB (wall_thickness_check timed out at 600 s). Each face now steps from 1e-3 toward 2e-5 while
    the next step is predicted small, so a free-form face inside the pavilion-like solid stops early."""

    def build(self, solid, expired=lambda: False):
        with mock.patch.object(handlers, "_WallMesh", lambda tri, owners, deflection: (len(tri), deflection)):
            return handlers._wall_mesh(solid, expired)

    def test_a_mixed_solid_meshes_its_vent_face_fine_and_stops_its_free_form_face(self):
        fine, start = handlers._WALL_MESH_REL * 1000.0, handlers._WALL_MESH_REL_START * 1000.0
        straight = MeshFace(PlaneSurface, [Line] * 4, lambda d: 2)
        vents = MeshFace(BSplineSurface, [Circle] * 400, lambda d: 4000)  # edges dominate: no growth per step
        free = MeshFace(BSplineSurface, [Circle], exploding)
        count, deflection = self.build(MeshSolid(straight, vents, free))
        self.assertEqual(straight.asked, [fine])  # a plane of straight edges is meshed fine at once
        self.assertAlmostEqual(vents.asked[-1], fine)  # the pavilion's vent face still ends at 2e-5
        self.assertGreater(min(free.asked), 10.0 * fine)  # the free-form face never asks for the hour-long mesh
        self.assertLessEqual(max(exploding(d) for d in free.asked), 3 * handlers._WALL_MESH_FACE_TRIANGLES)
        self.assertAlmostEqual(max(free.asked), start)
        self.assertAlmostEqual(deflection, min(free.asked))  # tolerances follow the coarsest face

    def test_a_plane_with_a_curved_edge_is_stepped_too(self):
        holes = MeshFace(PlaneSurface, [Line] * 4 + [Circle] * 20, exploding)
        self.build(MeshSolid(holes))
        self.assertGreater(min(holes.asked), 10.0 * handlers._WALL_MESH_REL * 1000.0)

    def test_the_pavilion_kind_of_solid_keeps_the_fine_mesh_everywhere(self):
        faces = [MeshFace(PlaneSurface, [Line] * 40, lambda d: 8), MeshFace(BSplineSurface, [Circle] * 991, lambda d: 4913)]
        _count, deflection = self.build(MeshSolid(*faces))
        self.assertAlmostEqual(deflection, handlers._WALL_MESH_REL * 1000.0)

    def test_the_budget_stops_the_triangulation(self):
        face = MeshFace(BSplineSurface, [Circle], lambda d: 10)
        self.assertIsNone(self.build(MeshSolid(face), expired=lambda: True))
        self.assertEqual(face.asked, [])

    def test_the_handler_builds_no_mesh_past_the_budget(self):
        source = Path(handlers.__file__).read_text(encoding="utf-8")
        body = source[source.index("def wall_thickness("):source.index("def _wall_polish(")]
        self.assertIn("_wall_mesh(solid, deadline.expired)", body)
        self.assertIn("not deadline.expired() and wall_mesh(", body)


class Budget(unittest.TestCase):
    def test_a_cpu_budget_bounds_the_measurement(self):
        self.assertLessEqual(handlers._WALL_BUDGET_S, 60.0)  # a safety net: the triangulated pass is the normal path
        self.assertGreater(handlers._WALL_BUDGET_S, 0.0)

    def test_the_partial_warning_names_the_sampled_share(self):
        text = handlers._wall_partial_text("Pavilion", 312, 2336, 20.0)
        self.assertIn("312 of 2336 faces", text)
        self.assertIn("20 s", text)
        self.assertIn("those faces only", text)

    def test_the_report_says_whether_every_face_was_sampled(self):
        source = (Path(handlers.__file__)).read_text(encoding="utf-8")
        body = source[source.index("def wall_thickness("):source.index("def _wall_polish(")]
        for key in ('"faces_sampled": measured', '"faces_total": len(owner)', '"faces_exact": sampled',
                    '"complete": complete', '"mesh_minimum_mm"'):
            self.assertIn(key, body)
        self.assertIn("if deadline.expired():", body)
        self.assertIn("deadline.expired)", body)  # checked inside each ray: one domain test is 1.7 s on the pavilion
        self.assertNotIn("solid.common(ray)", body)  # the Boolean is only the fallback of a ray `_ray_exit` misses


if __name__ == "__main__":
    unittest.main()
