# SPDX-License-Identifier: LGPL-2.1-or-later
"""D47 (owner 2026-11-24; BUG-3609): a New Sketch on YZ is the stock YZ plane (local x world Y, y world Z,
normal +X), seen from +X as the Right view, so a positive Pull of its region goes +X (plain CPython)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402


class _Vector(tuple):
    def __new__(cls, x=0.0, y=0.0, z=0.0):
        return super().__new__(cls, (float(x), float(y), float(z)))


class _Rotation:
    """Quaternion (x, y, z, w) or (axis, degrees), with multVec, as FoamApp.Rotation."""

    def __init__(self, *args):
        import math
        if len(args) == 4:
            self.q = tuple(float(a) for a in args)
        else:
            axis, angle = args
            norm = math.sqrt(sum(c * c for c in axis))
            half = math.radians(angle) / 2.0
            self.q = tuple(c / norm * math.sin(half) for c in axis) + (math.cos(half),)

    def multVec(self, v):  # noqa: N802 - FoamApp API
        x, y, z, w = self.q
        q = (x, y, z)
        cross = lambda a, b: (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        t = tuple(2.0 * c for c in cross(q, v))
        u = cross(q, t)
        return _Vector(*(round(v[i] + w * t[i] + u[i], 9) for i in range(3)))


_APP = types.ModuleType("FoamApp")
_APP.Rotation, _APP.Vector = _Rotation, _Vector
_STUBS = ModuleStubs({"FoamApp": _APP, "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.cad import handlers  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class YzSketchFrameTest(unittest.TestCase):
    def axes(self, plane):
        rotation = handlers._sketch_rotations(_APP)[plane]
        return tuple(rotation.multVec(_Vector(*v)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))

    def test_yz_is_the_stock_right_view_frame(self):
        self.assertEqual(self.axes("YZ"), ((0, 1, 0), (0, 0, 1), (1, 0, 0)))

    def test_xy_and_xz_are_unchanged(self):
        self.assertEqual(self.axes("XY"), ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        self.assertEqual(self.axes("XZ"), ((1, 0, 0), (0, 0, 1), (0, -1, 0)))


if __name__ == "__main__":
    unittest.main()
