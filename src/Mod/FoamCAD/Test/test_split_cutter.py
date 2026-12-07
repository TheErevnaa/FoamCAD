# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A (audit A2-06): the face/plane cutter of Split Body, Split Face and Imprint (plain CPython).

The geometry runs in Test/split_cutter_native_check.py; this covers the choices that need no kernel: which cutter a
tool makes, which pieces `keep` takes, and the refusals.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: FoamApp, and Part (imported lazily by the code under test), are in sys.modules only while this
# module imports and runs: a module-level setdefault left them there for every test discover runs, and
# test_feature_history / test_edge_refind took the empty Part.
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.direct import cutter  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _V:
    def __init__(self, x, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return _V(self.x - other.x, self.y - other.y, self.z - other.z)

    def dot(self, other):
        return self.x * other.x + self.y * other.y + self.z * other.z


class _Piece:
    def __init__(self, x):
        self.CenterOfMass = _V(x)


def plane_cutter():
    return cutter.Cutter("shape", plane=(_V(0.0), _V(1.0)), kind="plane")


class KeepTest(unittest.TestCase):
    def test_both_keeps_every_piece(self):
        pieces = [_Piece(-1), _Piece(1)]
        self.assertEqual(cutter.kept(plane_cutter(), pieces, "both"), pieces)

    def test_first_is_away_from_the_normal_second_is_the_normal_side(self):
        low, high = _Piece(-2), _Piece(3)
        self.assertEqual(cutter.kept(plane_cutter(), [low, high], "first"), [low])
        self.assertEqual(cutter.kept(plane_cutter(), [low, high], "second"), [high])

    def test_a_piece_on_the_cutter_is_refused(self):
        with self.assertRaises(cutter.CutterError) as caught:
            cutter.kept(plane_cutter(), [_Piece(0.0), _Piece(1)], "first")
        self.assertIn("its side cannot be told", str(caught.exception))

    def test_every_piece_on_one_side_is_refused(self):
        with self.assertRaises(cutter.CutterError) as caught:
            cutter.kept(plane_cutter(), [_Piece(1), _Piece(2)], "second")
        self.assertIn("the body lies on one side of the cutter", str(caught.exception))

    def test_an_empty_side_is_refused(self):
        with self.assertRaises(cutter.CutterError) as caught:
            cutter.kept(plane_cutter(), [_Piece(1), _Piece(2)], "first")
        self.assertIn("no piece lies on the first side", str(caught.exception))


class _Shape:
    def __init__(self, faces=(), solids=()):
        self.Faces, self.Solids = list(faces), list(solids)

    def isNull(self):
        return False

    def getElement(self, name):
        raise ValueError(name)


class BuildTest(unittest.TestCase):
    def test_a_body_stays_todays_cutter(self):
        shape = _Shape(faces=[object()] * 6, solids=[object()])
        tool = types.SimpleNamespace(Name="Tool", TypeId="Part::Feature", Shape=shape)
        made = cutter.build(tool, None, False, None)
        self.assertIs(made.shape, shape)
        self.assertEqual(made.kind, "body")
        self.assertFalse(made.new_kind)

    def test_extend_on_a_body_is_refused(self):
        tool = types.SimpleNamespace(Name="Tool", TypeId="Part::Feature",
                                     Shape=_Shape(faces=[object()] * 6, solids=[object()]))
        with self.assertRaises(cutter.CutterError) as caught:
            cutter.build(tool, None, True, None)
        self.assertIn("pick one of its faces in Cutter face (optional)", str(caught.exception))  # BUG-3829
        self.assertNotIn("tool", str(caught.exception).replace("Tool", ""))

    def test_a_missing_face_is_refused(self):
        tool = types.SimpleNamespace(Name="Tool", TypeId="Part::Feature", Shape=_Shape())
        with self.assertRaises(cutter.CutterError) as caught:
            cutter.build(tool, "Face99", False, None)
        self.assertEqual(str(caught.exception), "Tool has no Face99")


class DeclaredTest(unittest.TestCase):
    """The names lane 3A's options panel sends (2A round 5)."""

    def test_split_body_declares_tool_face_extend_keep(self):
        self.assertTrue({"tool", "tool_face", "extend", "keep"} <= set(SPEC["DIRECT.SPLIT.BODY"]))

    def test_split_face_and_imprint_declare_tool_face_and_extend_only(self):
        for op in ("DIRECT.SPLIT.FACE", "DIRECT.IMPRINT"):
            keys = set(SPEC[op])
            self.assertTrue({"tool", "tool_face", "extend"} <= keys, op)
            self.assertNotIn("keep", keys, op)

    def test_keep_values(self):
        self.assertEqual(cutter.KEEP, ("both", "first", "second"))


if __name__ == "__main__":
    unittest.main()
