# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane K4006, BUG-4010: the stack shell's first method gets faces of the solid it offsets.

compute_shell resolved the opened faces on the node's shape but called makeThickness on
`_boolean_material(shape)`, a copy (a new TShape), so OCCT always answered "face does not belong to
the shape" and the method never ran. The opened faces are now found on the copy by geometry, as
column_shell does. Plain doubles: the geometry was probed headless (K4006/FIXES.md).
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from foamcad.direct import stack


def _face(area, centre, kind="Plane"):
    return SimpleNamespace(Area=area, CenterOfMass=centre, Surface=type(kind, (), {})())


class _Solid:
    def __init__(self, faces, volume=1000.0, result=None):
        self.Faces, self.Volume, self.result, self.given = faces, volume, result, None

    def copy(self):  # a new TShape: new face objects with the same geometry
        return _Solid([_face(f.Area, f.CenterOfMass, type(f.Surface).__name__) for f in self.Faces],
                      self.Volume, self.result)

    def makeThickness(self, faces, *_args):
        if not all(any(f is own for own in self.Faces) for f in faces):
            raise ValueError("face does not belong to the shape")
        self.given = faces
        return self.result


def _body(result):
    faces = [_face(100.0 + i, (float(i), 0.0, 0.0)) for i in range(6)]
    solid = _Solid(faces, result=result)
    return SimpleNamespace(Solids=[solid], Faces=solid.Faces), solid


def _hollow(volume=400.0):
    return SimpleNamespace(isValid=lambda: True, Solids=[object()], Volume=volume)


class TestThicknessGetsTheCopysFaces(unittest.TestCase):
    def setUp(self):  # the fakes have no geometry to measure a wall on (past_axis_check does)
        fits = mock.patch.object(stack, "wall_fits", return_value=True)
        fits.start()
        self.addCleanup(fits.stop)

    def test_make_thickness_runs_on_the_copy_with_its_own_faces(self):
        result = _hollow()
        shape, _solid = _body(result)
        copies = []
        real_copy = _Solid.copy

        def copy(self):
            made = real_copy(self)
            copies.append(made)
            return made

        with mock.patch.object(_Solid, "copy", copy), \
                mock.patch.object(stack, "_resolve_faces", return_value=[shape.Faces[5]]), \
                mock.patch.object(stack, "column_shell") as column, \
                mock.patch.object(stack, "_offset_shell") as offset:
            got = stack.compute_shell(shape, ["Face6"], 2.0)
        self.assertIs(got, result)
        column.assert_not_called()
        offset.assert_not_called()
        self.assertEqual(len(copies[0].given), 1)
        self.assertIs(copies[0].given[0], copies[0].Faces[5])

    def test_untouched_result_still_falls_back(self):
        shape, _solid = _body(_hollow(volume=1000.0))  # OCCT returned the body unchanged (a filleted box)
        with mock.patch.object(stack, "_resolve_faces", return_value=[shape.Faces[0]]), \
                mock.patch.object(stack, "column_shell", return_value="column") as column:
            self.assertEqual(stack.compute_shell(shape, ["Face1"], 2.0), "column")
        column.assert_called_once()

    def test_face_not_found_on_the_copy_skips_to_the_fallbacks(self):
        shape, _solid = _body(_hollow())
        stray = _face(5.0, (9.0, 9.0, 9.0))
        with mock.patch.object(stack, "_resolve_faces", return_value=[stray]), \
                mock.patch.object(stack, "column_shell", return_value="column"):
            self.assertEqual(stack.compute_shell(shape, ["Face1"], 2.0), "column")

    def test_twin_faces_are_not_guessed(self):
        faces = [_face(100.0, (0.0, 0.0, 0.0)), _face(100.0, (0.0, 0.0, 0.0))]
        self.assertIsNone(stack._faces_on(_Solid(faces), [faces[0]]))


if __name__ == "__main__":
    unittest.main()
