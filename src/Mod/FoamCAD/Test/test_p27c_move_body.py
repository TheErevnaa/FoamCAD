# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, PO: Move Body on a PartDesign Body moves the Body (plain CPython; fails on e6aba94bbe).

BUG-3679 / BUG-3953: Move Body picked on a PartDesign Body resolves to its feature (the Pad). A feature's own
Placement follows its sketch and is rewritten on recompute, so the move committed an undo step and moved
nothing (drag, typed value, rotate), and a copy landed on the original. The move asked of the feature is applied
to its Body.
"""

from __future__ import annotations

import math
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.direct import handlers  # noqa: E402


class _Pose:
    """A planar rigid pose (rotation about Z in degrees, then translation), enough for the composition rule."""

    def __init__(self, x=0.0, y=0.0, angle=0.0):
        self.x, self.y, self.angle = float(x), float(y), float(angle)

    def multiply(self, other):
        c, s = math.cos(math.radians(self.angle)), math.sin(math.radians(self.angle))
        return _Pose(self.x + c * other.x - s * other.y, self.y + s * other.x + c * other.y,
                     self.angle + other.angle)

    def inverse(self):
        c, s = math.cos(math.radians(-self.angle)), math.sin(math.radians(-self.angle))
        return _Pose(-(c * self.x - s * self.y), -(s * self.x + c * self.y), -self.angle)

    def close(self, other):
        return (abs(self.x - other.x) < 1e-9 and abs(self.y - other.y) < 1e-9
                and abs((self.angle - other.angle + 180) % 360 - 180) < 1e-9)


class BodyPose(unittest.TestCase):
    def check(self, body, feature, asked):
        new_body = handlers.body_pose_for_feature(body, feature, asked)
        # the feature lands where it was asked to go, seen from the Body's parent
        self.assertTrue(new_body.multiply(feature).close(body.multiply(asked)))
        return new_body

    def test_a_typed_shift_moves_the_body(self):
        new_body = self.check(_Pose(), _Pose(200, 0), _Pose(210, 0))
        self.assertTrue(new_body.close(_Pose(10, 0)))

    def test_a_turned_body_and_a_rotation(self):
        self.check(_Pose(5, 95, 90), _Pose(200, 0, 0), _Pose(200, 0, 30))
        self.check(_Pose(-3, 7, 33), _Pose(12, -4, 15), _Pose(40, 2, 15))

    def test_an_unchanged_pose_leaves_the_body(self):
        body = _Pose(5, 95, 90)
        self.assertTrue(self.check(body, _Pose(1, 2, 3), _Pose(1, 2, 3)).close(body))


class FeatureBody(unittest.TestCase):
    def _obj(self, type_id, parent=None, in_list=()):
        obj = types.SimpleNamespace(TypeId=type_id, InList=list(in_list), BaseFeature=None)
        obj.getParentGeoFeatureGroup = lambda: parent
        return obj

    def test_a_feature_resolves_to_its_body(self):
        body = self._obj("PartDesign::Body")
        pad = self._obj("PartDesign::Pad", parent=body)
        self.assertIs(handlers._feature_body(pad), body)

    def test_a_body_or_a_loose_solid_moves_itself(self):
        body = self._obj("PartDesign::Body")
        self.assertIsNone(handlers._feature_body(body))
        self.assertIsNone(handlers._feature_body(self._obj("Part::Box")))

    def test_move_body_takes_the_body_path(self):
        text = (_MODULE / "foamcad" / "direct" / "handlers.py").read_text(encoding="utf-8")
        start = text.index("def move_body(")
        block = text[start:text.index("\ndef _feature_body(", start)]
        self.assertLess(block.index("_feature_body(target)"), block.index("assembly_place(ctx)"))



class _Shift:
    """A translation-only Placement (with its Vector and identity Rotation), enough for `place_pose`."""

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)
        self.Base, self.Rotation = self, _Turn()

    def __getitem__(self, index):
        return (self.x, self.y, self.z)[index]

    def __sub__(self, other):
        return _Shift(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, other):
        return _Shift(self.x + other.x, self.y + other.y, self.z + other.z)

    multiply = __mul__

    def inverse(self):
        return _Shift(-self.x, -self.y, -self.z)

    def multVec(self, vector):
        return self * vector

    def normalize(self):
        return self


class _Turn:
    def multVec(self, vector):
        return vector

    def __mul__(self, other):
        return self


def _placement(*args):
    return args[0] if args and isinstance(args[0], _Shift) and len(args) == 2 else (args[0] if args else _Shift())


class RepeatedMoveIsAbsolute(unittest.TestCase):
    """PLAN-027 FX, BUG-3679/3953: repeating Move Body position=x100 on a Body's Pad moved the Body to x=200, since
    the Local frame was the Body itself. It is now the Body's parent, as for a plain Part object, so the second
    move leaves the Body at x=100 (no change, which D20's facade rule answers as a note, not a refusal)."""

    def test_the_second_move_to_the_same_position_changes_nothing(self):
        from foamcad.cad import features
        from foamcad.facade.envelope import Quantity

        body = types.SimpleNamespace(TypeId="PartDesign::Body", Placement=_Shift(100, 0, 0))
        body.getGlobalPlacement = lambda: body.Placement
        pad = types.SimpleNamespace(TypeId="PartDesign::Pad", Placement=_Shift())
        pad.getGlobalPlacement = lambda: body.Placement * pad.Placement
        params = {"position": (Quantity(100.0, "mm"), Quantity(0.0, "mm"), Quantity(0.0, "mm"))}
        foam = types.SimpleNamespace(Placement=_placement, Vector=_Shift, Rotation=_Turn)
        with unittest.mock.patch.object(features, "_foamcad", return_value=foam):
            pose = features.place_pose(pad, params, None, frame_owner=body)
            stale = features.place_pose(pad, params, None)  # the old frame: the Body itself
        new_body = handlers.body_pose_for_feature(body.Placement, pad.Placement, pose)
        self.assertEqual((new_body.x, new_body.y, new_body.z), (100.0, 0.0, 0.0))
        self.assertEqual(handlers.body_pose_for_feature(body.Placement, pad.Placement, stale).x, 200.0)
        text = (_MODULE / "foamcad" / "direct" / "handlers.py").read_text(encoding="utf-8")
        block = text[text.index("def _move_feature_body("):text.index("\ndef offset_face(")]
        self.assertIn("frame_owner=body", block)
        self.assertNotIn("raise GeometryError", block)  # D20: no refusal for a move that changes nothing

    def test_a_body_keeps_its_shape_before_for_the_no_change_rule(self):
        from foamcad.cad import shapes_before

        def group(type_id):
            return types.SimpleNamespace(TypeId=type_id, hasExtension=lambda name: name == "App::GroupExtension")

        self.assertFalse(shapes_before._derived(group("PartDesign::Body")))
        self.assertTrue(shapes_before._derived(group("App::Part")))


class CopyLeavesTheOriginal(unittest.TestCase):
    """BUG-3876: Move a copy put the original at the destination first and recomputed it, then put it back. On
    M6.foamcad, Body001 is merged into Body, so that detour broke Body's Draft/Fillet and the copy rolled back."""

    def test_the_original_is_never_placed(self):
        class _Target:
            TypeId, Name, Label, OutList, InList = "Part::Box", "Box", "Box", [], []

            def __init__(self):
                self.assigned = []
                self.__dict__["Placement"] = _Pose(0, 0)

            def __setattr__(self, name, value):
                if name == "Placement":
                    self.assigned.append(value)
                object.__setattr__(self, name, value)

        target = _Target()
        copies = []

        class _Doc:
            def copyObject(self, obj, _deep):
                copy = types.SimpleNamespace(Label="", Placement=None)
                copies.append(copy)
                return copy

        foam = types.SimpleNamespace(Placement=lambda p: p)
        moved = _Pose(100, 0)
        ctx = types.SimpleNamespace(modified=[])
        with unittest.mock.patch.object(handlers, "_foamcad", return_value=foam),                 unittest.mock.patch.object(handlers, "_doc", return_value=_Doc()),                 unittest.mock.patch.object(handlers, "_recompute"),                 unittest.mock.patch.object(handlers, "_record"),                 unittest.mock.patch.object(handlers, "_warn_coincident"),                 unittest.mock.patch.object(_Pose, "__mul__", _Pose.multiply, create=True):
            handlers._copy_placed(ctx, target, target.Placement, 2, moved)
        self.assertEqual(target.assigned, [])
        self.assertEqual([(c.Placement.x, c.Placement.y) for c in copies], [(100, 0), (200, 0)])

    def test_a_mirror_copy_shares_its_source(self):
        """BUG-3682: Move a copy of K09_mirror copied its source too, a second body on top of the first."""
        target = types.SimpleNamespace(TypeId="Part::Mirroring", Name="M", Label="M", OutList=["Src"], InList=[],
                                       Placement=_Pose(0, 0))
        deep = []

        class _Doc:
            Objects = []

            def copyObject(self, _obj, with_dependencies):
                deep.append(with_dependencies)
                return types.SimpleNamespace(Label="", Placement=None)

        foam = types.SimpleNamespace(Placement=lambda p: p)
        with unittest.mock.patch.object(handlers, "_foamcad", return_value=foam),                 unittest.mock.patch.object(handlers, "_doc", return_value=_Doc()),                 unittest.mock.patch.object(handlers, "_recompute"),                 unittest.mock.patch.object(handlers, "_record"),                 unittest.mock.patch.object(_Pose, "__mul__", _Pose.multiply, create=True):
            handlers._copy_placed(types.SimpleNamespace(modified=[]), target, target.Placement, 1, _Pose(10, 0))
        self.assertEqual(deep, [False])

    def test_move_body_copies_without_placing_the_original(self):
        text = (_MODULE / "foamcad" / "direct" / "handlers.py").read_text(encoding="utf-8")
        start = text.index("def move_body(")
        block = text[start:text.index("\ndef _feature_body(", start)]
        self.assertLess(block.index("if copy and not params.get(\"up_to\"):"), block.index("assembly_place(ctx)"))
        self.assertIn("place_pose(target, params", block)


if __name__ == "__main__":
    unittest.main()
