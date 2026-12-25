# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 REV-K: defects found by the independent review of the merged App-side changes (plain CPython).

Each class fails on dad3302b72 and names its register row.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import features, relation_group as rg  # noqa: E402
from foamcad.direct import handlers  # noqa: E402
from foamcad.facade.dispatch import Facade  # noqa: E402
from foamcad.facade.envelope import EntityRef  # noqa: E402

import test_p27c_relation_group as rgt  # noqa: E402
import test_p27c_result_names as rnt  # noqa: E402


class _Shape(SimpleNamespace):
    def isNull(self):
        return False


def _shape():
    box = SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=40.0, YMax=30.0, ZMax=20.0, DiagonalLength=55.0)
    return _Shape(Faces=[1] * 6, Edges=[1] * 12, Volume=24000.0, Area=5200.0, BoundBox=box, Placement=(0, 0))


class FoldToZeroIsAChange(unittest.TestCase):
    """BUG-3990: a second Pull that folds the first back to zero (D21) deletes the Pull node and shows the original
    body unchanged; the no-change rule (D20) saw only that body, identical to before, and aborted the whole command,
    so the first Pull stayed. A command that deleted an object changed the model."""

    def test_a_deleted_node_is_not_no_change(self):
        shape = _shape()
        box = SimpleNamespace(Name="Box", Label="Box", Shape=shape)
        fake = SimpleNamespace(_document=SimpleNamespace(getObject=lambda name: box if name == "Box" else None))
        ctx = SimpleNamespace(
            command=SimpleNamespace(command_id="DIRECT.PULL.PLANAR", params={"base": "Pull"}),
            created=[], modified=[EntityRef("object", "Box")], deleted=[EntityRef("object", "Pull")])
        before = SimpleNamespace(get=lambda name: shape)
        self.assertEqual(Facade._noop_rule(fake, ctx, before), "")
        ctx.deleted = []  # the same step without the deletion is still a quiet no change
        self.assertIn("No change", Facade._noop_rule(fake, ctx, before))


class FoldKeepsTheBodyName(unittest.TestCase):
    """BUG-3991: a folded Pull (D21) removes the Pull that carried the body's name and pushes a new one on the
    original in the same command; the original kept "MotorFL original", so the new result was named
    "MotorFL original" and the original "MotorFL original original"."""

    def test_the_new_result_takes_the_name_back(self):
        doc = rnt._Doc()
        motor = rnt._Obj(doc, "Part__Feature", "MotorFL")
        pull = rnt._Obj(doc, "Pull", Base=motor)
        self.assertEqual(rnt._run(doc, ["Part__Feature"]), ["MotorFL original", "MotorFL"])
        doc.Objects.remove(pull)
        motor.InList.remove(pull)
        rnt._Obj(doc, "Pull001", Base=motor)
        self.assertEqual(rnt._run(doc, ["Part__Feature"], deleted=["Pull"]), ["MotorFL original", "MotorFL"])

    def test_an_older_user_still_holds_the_name(self):
        doc = rnt._Doc()
        motor = rnt._Obj(doc, "Part__Feature", "MotorFL")
        pull = rnt._Obj(doc, "Pull", Base=motor)
        rnt._run(doc, ["Part__Feature"])
        rnt._Obj(doc, "Other", "Kept", Base=motor)  # a consumer from before this command
        doc.Objects.remove(pull)
        motor.InList.remove(pull)
        self.assertEqual(rnt._run(doc, ["Part__Feature", "Other"], "CAD.DELETE", deleted=["Pull"]),
                         ["MotorFL original", "Kept"])


class MoveUpToAlone(unittest.TestCase):
    """BUG-3992: DIRECT.MOVE.BODY with up_to= and no position or rotation (the op's own refusal names up_to= as a
    motion) ran assembly_place first, which BUG-3691 made refuse a PLACE without position or rotation."""

    def setUp(self):
        self.calls = []
        target = SimpleNamespace(Name="Box", Label="Box", Placement="P0", TypeId="Part::Box")
        lookup = lambda ctx, name: target  # noqa: E731
        patches = {
            (handlers, "_object"): lookup, (features, "_object"): lookup,
            (handlers, "_feature_body"): lambda obj: None,
            (handlers, "_foamcad"): lambda: SimpleNamespace(Placement=lambda p: p),
            (handlers, "_move_up_to"): lambda ctx, obj, *_: self.calls.append(("up_to", obj.Name)),
            (handlers, "_record"): lambda ctx, obj, created=True: self.calls.append(("record", obj.Name, created)),
        }
        for (module, name), value in patches.items():
            self.addCleanup(setattr, module, name, getattr(module, name))
            setattr(module, name, value)

    def test_up_to_alone_moves(self):
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DIRECT.MOVE.BODY",
                                                      params={"base": "Box", "up_to": "Wall"}))
        handlers.move_body(ctx)
        self.assertEqual(self.calls, [("up_to", "Box"), ("record", "Box", False)])


class _DyingGroup(rgt._Group):
    """A group that, like a deleted FreeCAD object, refuses every attribute once it is removed."""

    def __getattribute__(self, name):
        if object.__getattribute__(self, "__dict__").get("_deleted") and not name.startswith("__"):
            raise RuntimeError(f"Cannot access attribute '{name}' of deleted object")
        return object.__getattribute__(self, name)


class _Doc(rgt._FullDoc):
    def addObject(self, type_id, name):
        if type_id == rg.GROUP_TYPE:
            return _DyingGroup(self.world, name, type_id)
        return super().addObject(type_id, name)

    def removeObject(self, name):
        for obj in self.world.objects:
            if object.__getattribute__(obj, "Name") == name:
                obj.__dict__["_deleted"] = True
        self.world.objects = [o for o in self.world.objects if not o.__dict__.get("_deleted")]


class DissolvedGroupIsNotRead(unittest.TestCase):
    """BUG-3993: moving a copy out of a two-member Symmetry group dissolves (deletes) the group; detach_moved then
    read group.Group of the deleted object, which FreeCAD refuses ("of deleted object"), so CAD.GROUP.ASSIGN failed."""

    def test_moving_one_of_two_out(self):
        world = rgt._World()
        doc = _Doc(world)
        source = rgt._Obj(world, "Arm", Shape=rgt._Shape(), Label="Arm")
        copy = rgt._Obj(world, "ArmM", "Part::Mirroring", Source=source, Label="ArmM")
        group = rg.make_group(doc, "mirror", source, [copy])
        before = {copy.Name: (copy, group, list(group.Group))}
        group.Group = [source]  # what CAD.GROUP.ASSIGN did
        changed = rg.detach_moved(doc, before)
        self.assertIn(source, changed)
        self.assertNotIn(group, world.objects)
        self.assertIsNone(rg.group_of(source))


if __name__ == "__main__":
    unittest.main()
