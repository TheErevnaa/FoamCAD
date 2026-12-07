# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 NS3, BUG-3870: a Part-route hole re-seats on the drilled face after the boss grows.

HoleToolFeature re-seated only on its stored face name ("Face13"). A taller boss renumbered the faces, the stored
name then named a face the drill axis does not cross, and the counterbore stayed at the old height with no
warning (w3 housing-c). `reseat` now finds the planar face facing the drill direction that the axis crosses
nearest the old seat (plain CPython; fails on 9c2efcde80).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import hole  # noqa: E402


class _V(tuple):
    def __new__(cls, *xyz):
        return super().__new__(cls, xyz)

    def dot(self, other):
        return sum(a * b for a, b in zip(self, other))

    def __sub__(self, other):
        return _V(*(a - b for a, b in zip(self, other)))

    @property
    def Length(self):  # noqa: N802 - FreeCAD's name
        return self.dot(self) ** 0.5


class Plane:
    pass


class Cylinder:
    pass


def _face(z, normal=(0, 0, -1), surface=Plane, crossed=True):
    return types.SimpleNamespace(Surface=surface(), z=z, normal=_V(*normal), crossed=crossed)


def _frame(face, point):
    if not face.crossed:
        raise ValueError("off face")
    return _V(point[0], point[1], face.z), face.normal


class HoleReseat(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(hole, "face_frame", side_effect=_frame)
        patch.start()
        self.addCleanup(patch.stop)

    def test_takes_the_face_the_axis_crosses_nearest_the_old_seat(self):
        shape = types.SimpleNamespace(Faces=[_face(-300), _face(55), _face(33, crossed=False),
                                             _face(50, surface=Cylinder), _face(54, normal=(0, 0, 1))])
        seated, normal = hole.reseat(shape, _V(0, 0, 45), _V(0, 0, -1))
        self.assertEqual(tuple(seated), (0, 0, 55))
        self.assertEqual(tuple(normal), (0, 0, -1))

    def test_none_when_no_face_qualifies(self):
        shape = types.SimpleNamespace(Faces=[_face(55, normal=(1, 0, 0)), _face(33, crossed=False)])
        self.assertIsNone(hole.reseat(shape, _V(0, 0, 45), _V(0, 0, -1)))


if __name__ == "__main__":
    unittest.main()
