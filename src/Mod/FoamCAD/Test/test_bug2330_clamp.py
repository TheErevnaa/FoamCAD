# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2330: the tight-box clamp never tessellates a face with a wild control net. Plain CPython (stub faces)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import handlers  # noqa: E402


class Box:
    def __init__(self, *b):
        self.XMin, self.YMin, self.ZMin, self.XMax, self.YMax, self.ZMax = b
        self.DiagonalLength = sum((b[3 + i] - b[i]) ** 2 for i in range(3)) ** 0.5


class P:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class BSplineSurface:
    pass


class Face:
    """A spline face: its kernel (tight) box, its pole (loose) box and its tessellation."""

    def __init__(self, tight, loose, mesh):
        self.Surface, self.tight, self.loose, self.mesh, self.tessellated = BSplineSurface(), tight, loose, mesh, 0

    def optimalBoundingBox(self, use_triangulation=True, use_shape_tolerance=False):
        return self.tight

    def copy(self, copy_geometry=True, copy_mesh=False):
        return self

    @property
    def BoundBox(self):
        return self.loose

    def tessellate(self, deflection):
        self.tessellated += 1
        return [P(*p) for p in self.mesh], []


class Shape:
    def __init__(self, faces):
        self.Faces = faces
        self.BoundBox = Box(-100, -100, -100, 100, 100, 100)


class Clamp(unittest.TestCase):
    def test_a_wild_face_keeps_its_kernel_box_and_is_not_tessellated(self):
        # BUG-2330: a 299 mm tube whose net spans 1957 mm; its tessellation never returned
        wild = Face(Box(-11, 9, 74, 109, 293, 115), Box(-648, -55, -560, 671, 367, 823), [])
        out = handlers._clamp_to_trimmed(Shape([wild]), Box(-11, 9, 74, 109, 293, 115))
        self.assertEqual(wild.tessellated, 0)
        self.assertEqual(out.XMin, -11)  # its own box (the deflection margin is cut back to the kernel box)
        self.assertAlmostEqual(out.YMax, 293.0, delta=1e-9)  # never wider than the kernel box

    def test_a_tame_trimmed_face_is_still_cut_back(self):
        # BUG-2309 kept: an uncut loft extent (y to -57.6) is cut back to the mesh (y to -45.5)
        tame = Face(Box(-10, -57.6, -5, 10, 0, 5), Box(-11, -60, -6, 11, 1, 6),
                    [(-10, -45.5, -5), (10, 0, 5)])
        out = handlers._clamp_to_trimmed(Shape([tame]), Box(-10, -57.6, -5, 10, 0, 5))
        self.assertEqual(tame.tessellated, 1)
        self.assertAlmostEqual(out.YMin, -45.5 - 0.0693, delta=0.001)

    def test_faces_past_the_budget_keep_their_kernel_box(self):
        faces = [Face(Box(0, 0, 0, 1, 1, 1), Box(0, 0, 0, 1, 1, 1), [(0, 0, 0), (1, 1, 1)]) for _ in range(3)]
        budget = handlers.CLAMP_BUDGET_S
        handlers.CLAMP_BUDGET_S = -1.0
        try:
            handlers._clamp_to_trimmed(Shape(faces), Box(0, 0, 0, 1, 1, 1))
        finally:
            handlers.CLAMP_BUDGET_S = budget
        self.assertEqual([f.tessellated for f in faces], [0, 0, 0])

    def test_wild_means_many_times_the_face(self):
        self.assertTrue(handlers.wild_control_net(Face(Box(0, 0, 0, 1, 1, 1), Box(-5, -5, -5, 5, 5, 5), [])))
        self.assertFalse(handlers.wild_control_net(Face(Box(0, 0, 0, 1, 1, 1), Box(-1, -1, -1, 2, 2, 2), [])))


if __name__ == "__main__":
    unittest.main()
