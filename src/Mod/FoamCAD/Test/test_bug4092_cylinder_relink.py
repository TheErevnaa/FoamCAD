# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4092: a Pull Radius whose cylinder wall an upstream edit trimmed differently follows the wall.

On the M7 shaft (PLAN-026 w4-draft-b) PullRadius001 was authored against the full r16 wall that the old
PullRadius made by closing the keyway. Since BUG-3599 the PullRadius keeps the keyway open, so the first recompute
after any upstream edit (the Constraint13 revert of the replay) gave the wall a keyway opening: area 5026.5 ->
4865.5 mm^2, and PullRadius001 went Invalid "Face1 cannot be relinked". The wall is the same cylinder; the new rung
(`stack._relink_same_cylinder`) takes the one face of the same radius whose axis passes the stored centre.
Kernel-free: the faces are stand-ins with what the rung reads.
"""

from __future__ import annotations

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct import stack  # noqa: E402
from foamcad.direct.anchor import FaceSignature  # noqa: E402


class _V:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return _V(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return _V(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k):
        return _V(self.x * k, self.y * k, self.z * k)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    @property
    def Length(self):
        return self.dot(self) ** 0.5


class Cylinder:  # the surface kind is read from the class name
    def __init__(self, radius, centre=(0.0, 0.0, 0.0), axis=(1.0, 0.0, 0.0)):
        self.Radius, self.Center, self.Axis = radius, _V(*centre), _V(*axis)


class Plane:
    pass


class _Face:
    def __init__(self, surface, area, centroid, span=(30.0, 80.0)):
        self.Surface, self.Area, self.CenterOfMass = surface, area, _V(*centroid)
        self.Vertexes = [SimpleNamespace(Point=_V(x, 0.0, 16.0)) for x in span]
        self.ParameterRange = (0.0, 1.0, 0.0, 1.0)

    def normalAt(self, _u, _v):  # noqa: N802 - FoamCAD API
        return _V(0.0, 0.0, -1.0)


def _shape(faces):
    return SimpleNamespace(Faces=faces, BoundBox=SimpleNamespace(DiagonalLength=160.0))


#: PullRadius001's stored target: the full r16 wall of the M7 shaft (x 30..80).
_AUTHORED = FaceSignature.of(_Face(Cylinder(16.0), 5026.548246, (55.0, 0.0, 0.0))).encode()


def _relink(faces, signature=_AUTHORED):
    with patch_modules({"FoamApp": SimpleNamespace(Vector=_V)}):
        return stack._relink_same_cylinder(_shape(faces), ["Face1"], [signature])


class TestSameCylinderRelink(unittest.TestCase):
    def test_a_wall_trimmed_by_an_upstream_edit_is_followed(self):
        # the M7 recompute: the r16 wall now has the keyway opening in it, centroid off the axis by 0.526 mm
        faces = [_Face(Plane(), 25.0, (55.0, 15.2, 3.1)),
                 _Face(Cylinder(10.0), 1489.1, (18.15, 0.0, 0.0), span=(6.3, 30.0)),
                 _Face(Cylinder(16.0), 4865.461909, (55.0, -0.526, 0.0))]
        self.assertEqual(_relink(faces), [3])

    def test_an_unchanged_face_resolves_by_its_signature(self):
        faces = [_Face(Plane(), 25.0, (0.0, 0.0, 0.0)), _Face(Cylinder(16.0), 5026.548246, (55.0, 0.0, 0.0))]
        self.assertEqual(_relink(faces), [2])

    def test_a_wall_split_in_two_stays_refused(self):
        halves = [_Face(Cylinder(16.0), 2400.0, (55.0, 10.0, 0.0)), _Face(Cylinder(16.0), 2400.0, (55.0, -10.0, 0.0))]
        self.assertIsNone(_relink(halves))

    def test_another_radius_or_another_place_is_not_the_wall(self):
        self.assertIsNone(_relink([_Face(Cylinder(15.0), 4561.4, (55.0, -0.49, 0.0))]))
        moved_off = _Face(Cylinder(16.0, centre=(0.0, 40.0, 0.0)), 4865.5, (55.0, 40.0, 0.0))
        self.assertIsNone(_relink([moved_off]), "an axis farther than the radius from the stored centre")
        beside = _Face(Cylinder(16.0), 1000.0, (100.0, 0.0, 0.0), span=(90.0, 110.0))
        self.assertIsNone(_relink([beside]), "a coaxial wall whose extent misses the stored centre")

    def test_only_cylinders_take_this_rung(self):
        planar = FaceSignature.of(_Face(Plane(), 400.0, (10.0, 10.0, 10.0))).encode()
        self.assertIsNone(_relink([_Face(Plane(), 300.0, (10.0, 10.0, 10.0))], planar))


if __name__ == "__main__":
    unittest.main()
