# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3671 (PLAN-027 lane D5): Move Face moves a face set along a chosen direction.

A plane translated along a direction d by s is the same plane offset along its
normal n by s * (n . d), so each face is an exact normal pull of that signed
length. Plain CPython: the kernel calls are doubled.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
                                     PrintError=lambda *a: None, PrintLog=lambda *a: None)
_APP.ActiveDocument = None
_GUI = types.ModuleType("FoamGui")
_GUI.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])
_GUI.addCommand = lambda *a: None
_GUI.getMainWindow = lambda: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from foamcad.direct import handlers, stack  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from Gui import commands_direct  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _V:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return _V(self.x - other.x, self.y - other.y, self.z - other.z)


class _Face:
    def __init__(self, name, normal):
        self.name, self.normal = name, _V(*normal)


class _Sig:
    def __init__(self, face):
        self.face = face

    @classmethod
    def of(cls, face):
        return cls(face)

    def encode(self):
        return "sig-" + self.face.name


class TestKernel(unittest.TestCase):
    def _move(self, normals, offset, direction):
        faces = {"Face%d" % n: _Face("Face%d" % n, normal) for n, normal in enumerate(normals, 1)}
        calls = []

        def pull(shape, refs, along, signatures=None, op=""):
            calls.append((tuple(refs), along, op))
            return shape

        with mock.patch.object(stack, "_resolve_faces", lambda shape, refs, sigs=None: [faces[r] for r in refs]),                 mock.patch.object(stack, "_require_planar", lambda *a: None),                 mock.patch.object(stack, "outward_normal", lambda face: face.normal),                 mock.patch.object(stack, "_face_number", lambda shape, face: int(face.name[4:])),                 mock.patch.object(stack, "compute_pull_planar", pull),                 mock.patch("foamcad.direct.anchor.FaceSignature", _Sig):
            stack.compute_move_face("shape", list(faces), offset, direction=direction)
        return calls

    def test_no_or_zero_direction_is_the_normal_pull(self):
        self.assertEqual(self._move([(0, 0, 1)], 5.0, None), [(("Face1",), 5.0, "DIRECT.MOVE.FACE")])
        self.assertEqual(self._move([(0, 0, 1)], 5.0, (0, 0, 0)), [(("Face1",), 5.0, "DIRECT.MOVE.FACE")])

    def test_shoulders_facing_both_ways_move_the_same_way_along_the_axis(self):
        # Face1 faces +Z (gains material), Face2 faces -Z (loses it), Face3 is a wall parallel to Z (unchanged)
        calls = self._move([(0, 0, 1), (0, 0, -1), (1, 0, 0)], 5.0, (0, 0, 2))
        self.assertEqual(sorted((refs, along) for refs, along, _op in calls),
                         [(("Face1",), 5.0), (("Face2",), -5.0)])

    def test_an_oblique_face_offsets_by_the_projected_length(self):
        calls = self._move([(0.6, 0, 0.8)], 10.0, (0, 0, 1))
        self.assertAlmostEqual(calls[0][1], 8.0)

    def test_faces_all_parallel_to_the_direction_are_refused(self):
        with self.assertRaises(stack.DirectEditError) as caught:
            self._move([(1, 0, 0)], 5.0, (0, 0, 1))
        self.assertIn("parallel", str(caught.exception))

    def test_the_node_stores_its_direction(self):
        # its own kind: the V1 move_face node stays option-free (test_direct.TestPostV1Options)
        self.assertNotIn(stack.KIND_MOVE_FACE, stack._OPTIONS)
        names = [entry[0] for entry in stack._OPTIONS[stack.KIND_MOVE_FACE_ALONG]]
        self.assertEqual(names, ["Direction"])
        self.assertEqual(stack._OPTIONS[stack.KIND_MOVE_FACE_ALONG][0][2], "direction")
        self.assertIs(stack._COMPUTE[stack.KIND_MOVE_FACE_ALONG], stack.compute_move_face)


class TestFacadeDirection(unittest.TestCase):
    def test_the_op_declares_direction(self):
        self.assertIn("direction", SPEC["DIRECT.MOVE.FACE"])

    def test_axis_names_vectors_and_normal(self):
        self.assertEqual(handlers.move_direction(None, "z"), (0.0, 0.0, 1.0))
        self.assertEqual(handlers.move_direction(None, "Normal"), (0.0, 0.0, 0.0))
        self.assertEqual(handlers.move_direction(None, [0, 0, -4]), (0.0, 0.0, -1.0))

    def test_a_round_face_gives_its_axis_and_a_plane_is_refused(self):
        cylinder = types.SimpleNamespace(Surface=type("Cylinder", (), {"Axis": _V(0, 2, 0)})())
        plane = types.SimpleNamespace(Surface=type("Plane", (), {})())
        shape = types.SimpleNamespace(getElement=lambda name: {"Face3": cylinder, "Face1": plane}[name])
        self.assertEqual(handlers.move_direction(shape, "Face3"), (0.0, 1.0, 0.0))
        with self.assertRaises(Exception) as caught:
            handlers.move_direction(shape, "Face1")
        self.assertIn("no axis", str(caught.exception))


class TestPanel(unittest.TestCase):
    def test_choices_and_their_parameter(self):
        choices = commands_direct.move_direction_choices([("Edge4", (1.0, 0.0, 0.0))], [("Face7", (0.0, 0.0, 1.0))])
        self.assertEqual(list(choices), ["Normal", "X", "Y", "Z", "Edge4", "Face7 axis"])
        self.assertIsNone(choices["Normal"])
        self.assertIsNone(commands_direct.move_direction_param("Normal"))
        self.assertEqual(commands_direct.move_direction_param("Face7 axis"), "Face7")
        self.assertEqual(commands_direct.move_direction_param("Edge4"), "Edge4")
        self.assertEqual(commands_direct.move_direction_param("Z"), "Z")

    def test_move_face_sends_the_direction_and_the_arrow_follows_it(self):
        commands = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('OptionField("direction", "Direction", "choice", "Normal"', commands)
        self.assertIn('{"direction": direction} if direction else {}', commands)
        self.assertIn("dock._foamcad_move_directions = directions", commands)
        manipulator = (ROOT / "Gui" / "manipulator.py").read_text(encoding="utf-8")
        self.assertIn("_foamcad_move_directions", manipulator)
        ghost = (ROOT / "foamcad" / "direct" / "ghost.py").read_text(encoding="utf-8")
        self.assertIn("return _move_faces_along(obj, faces, params)", ghost)  # the preview ghost follows it too


if __name__ == "__main__":
    unittest.main()
