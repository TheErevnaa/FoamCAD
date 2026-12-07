# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2181: follow_neighbours does not hand OCCT's face offset a large body with spline neighbours (plain CPython).

On the 2172-face pavilion, a planar door jamb between two B-spline walls ran BRepOffset_MakeOffset for 262 s
(400+ CPU-s in the GUI, window Not Responding) and returned a solid `_followed` rejected, then the slab
fallback ran anyway. The offset re-intersects every face; the guard keeps it off big bodies whose neighbours
are not analytic, so the slab (which was the outcome anyway) is reached at once.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: FoamApp, and Part (imported lazily by the code under test), are in sys.modules only while this
# module imports and runs: a module-level setdefault left them there for every test discover runs, and
# test_feature_history / test_edge_refind took the empty Part.
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.direct import stack  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Plane:
    pass


class Cylinder:
    pass


class BSplineSurface:
    pass


class Face:
    def __init__(self, surface):
        self.Surface = surface()
        self.Edges = []

    def isSame(self, other):
        return self is other


class Solid:
    def __init__(self, faces):
        self.Faces = faces
        self.Solids = [self]

    def ancestorsOfType(self, _edge, _kind):
        return []


class Shape(Solid):
    pass


def body(face_count):
    solid = Solid([Face(Plane) for _ in range(face_count)])
    shape = Shape(solid.Faces)
    shape.Solids = [solid]
    return shape


class FollowGuardTests(unittest.TestCase):
    def run_follow(self, face_count, neighbour_surface):
        shape = body(face_count)
        picked = [Face(Plane)]
        neighbours = [Face(neighbour_surface)]
        with mock.patch.object(stack, "shaped_neighbours", return_value=neighbours), \
                mock.patch.object(stack, "_offset_faces", return_value="result") as offset, \
                mock.patch.object(stack, "_bordering_rounds", return_value=[]):
            out = stack.follow_neighbours(shape, picked, 100.0)
        return out, offset.call_count

    def test_big_body_with_a_spline_neighbour_skips_the_offset(self):
        out, calls = self.run_follow(2172, BSplineSurface)
        self.assertIsNone(out)
        self.assertEqual(calls, 0)

    def test_small_body_with_a_spline_neighbour_still_offsets(self):
        out, calls = self.run_follow(40, BSplineSurface)
        self.assertEqual((out, calls), ("result", 1))

    def test_big_body_with_analytic_neighbours_still_offsets(self):
        for surface in (Plane, Cylinder):
            out, calls = self.run_follow(2172, surface)
            self.assertEqual((out, calls), ("result", 1), surface.__name__)

    def test_the_limit_is_the_documented_constant(self):
        self.assertEqual(stack.FOLLOW_MAX_FACES, 300)
        out, calls = self.run_follow(stack.FOLLOW_MAX_FACES, BSplineSurface)
        self.assertEqual(calls, 1)
        out, calls = self.run_follow(stack.FOLLOW_MAX_FACES + 1, BSplineSurface)
        self.assertEqual(calls, 0)


if __name__ == "__main__":
    unittest.main()
