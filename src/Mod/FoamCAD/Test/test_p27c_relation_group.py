# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, MP (ADR-DM-001): Mirror and Pattern make a Symmetry / Pattern group node, and a body moved out
of it is independent (plain CPython).

BUG-3625: the tree showed no group for a mirror or pattern, so there was nothing to be linked through and nothing to
drag a member out of. BUG-3624: Mirror of a whole PartDesign Body fused the copy into the source, so there was
no separate body. Fails on e6aba94bbe (no relation_group module, no group made).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import relation_group as rg  # noqa: E402


class _World:
    def __init__(self):
        self.objects = []

    def groups(self):
        return [o for o in self.objects if isinstance(o, _Group)]


class _Obj:
    def __init__(self, world, name, type_id="Part::Feature", **attrs):
        self.world, self.Name, self.TypeId = world, name, type_id
        self.__dict__.update(attrs)
        world.objects.append(self)

    @property
    def InList(self):
        return [g for g in self.world.groups() if self in g.Group]

    def getParentGroup(self):
        found = self.InList
        return found[0] if found else None


class _Group(_Obj):
    def __init__(self, world, name, type_id=rg.GROUP_TYPE):
        super().__init__(world, name, type_id)
        self.Group = []

    def addProperty(self, _type, name, *_args):
        setattr(self, name, "")


class _Doc:
    def __init__(self, world):
        self.world = world

    def addObject(self, type_id, name):
        return _Group(self.world, name, type_id)

    def getObject(self, name):  # REV-K: detach_moved asks the document whether a dissolved group is gone
        return next((o for o in self.world.objects if o.Name == name), None)


class GroupNode(unittest.TestCase):
    def setUp(self):
        self.world = _World()
        self.doc = _Doc(self.world)

    def test_a_mirror_groups_source_and_copy(self):
        source = _Obj(self.world, "ArmFL", "Part::Box")
        copy = _Obj(self.world, "ArmFR", "Part::Mirroring", Source=source)
        group = rg.make_group(self.doc, "mirror", source, [copy])
        self.assertEqual(group.Label if hasattr(group, "Label") else group.Name, "Symmetry")
        self.assertEqual(rg.relation(group), "mirror")
        self.assertEqual(group.Group, [source, copy])
        self.assertIs(rg.group_of(copy), group)
        self.assertIs(rg.source_of(copy), source)
        self.assertEqual(rg.copy_link(copy), "Source")

    def test_the_group_takes_the_source_place_in_its_parent(self):
        part = _Group(self.world, "Drone", "App::Part")
        other = _Obj(self.world, "Hub")
        source = _Obj(self.world, "Boom")
        part.Group = [other, source]
        array = _Obj(self.world, "LinearPattern", "Part::FeaturePython", Base=source)
        part.Group = part.Group + [array]  # join_container put the result in the Part
        group = rg.make_group(self.doc, "pattern", source, [array])
        self.assertEqual(part.Group, [other, group])
        self.assertEqual(group.Group, [source, array])
        self.assertIs(rg.source_of(array), source)

    def test_a_second_copy_joins_the_existing_group(self):
        source = _Obj(self.world, "Arm")
        first = _Obj(self.world, "Mirror", "Part::Mirroring", Source=source)
        group = rg.make_group(self.doc, "mirror", source, [first])
        second = _Obj(self.world, "Mirror001", "Part::Mirroring", Source=source)
        self.assertIs(rg.make_group(self.doc, "mirror", source, [second]), group)
        self.assertEqual(group.Group, [source, first, second])

    def test_a_plain_body_is_no_copy(self):
        box = _Obj(self.world, "Box", "Part::Box")
        self.assertIsNone(rg.source_of(box))
        self.assertIsNone(rg.group_of(box))
        mirror = _Obj(self.world, "M", "Part::Mirroring", Source=None, Base=object())
        self.assertIsNone(rg.source_of(mirror))


class _Shape:
    def copy(self):
        return self


class _FullDoc(_Doc):
    def addObject(self, type_id, name):
        if type_id == rg.GROUP_TYPE:
            return super().addObject(type_id, name)
        obj = _Obj(self.world, name, type_id)
        obj.Label = name
        return obj

    def removeObject(self, name):
        self.world.objects = [o for o in self.world.objects if o.Name != name]


class MovedOutIsIndependent(unittest.TestCase):
    """ADR-DM-001 step c: a body moved out of the group no longer follows it; the rest stay linked."""

    def setUp(self):
        self.world = _World()
        self.doc = _FullDoc(self.world)
        self.top = _Group(self.world, "Drone", "App::Part")
        self.source = _Obj(self.world, "Boom", Shape=_Shape(), Label="Boom")
        self.top.Group = [self.source]
        self.copies = [_Obj(self.world, f"Boom{i}", "Part::Mirroring", Source=self.source, Label=f"Boom{i}")
                       for i in range(2)]
        self.group = rg.make_group(self.doc, "mirror", self.source, self.copies)
        self.group.Label = "Symmetry"

    def _move_out(self, obj):
        before = {obj.Name: (obj, self.group, list(self.group.Group))}
        self.group.Group = [o for o in self.group.Group if o is not obj]  # what CAD.GROUP.ASSIGN did
        self.top.Group = self.top.Group + [obj]
        return rg.detach_moved(self.doc, before)

    def test_a_copy_moved_out_is_made_from_a_fixed_copy(self):
        copy = self.copies[0]
        self._move_out(copy)
        self.assertIsNot(copy.Source, self.source)
        self.assertEqual(copy.Source.TypeId, "Part::Feature")
        self.assertFalse(copy.Source.Visibility)
        self.assertIs(self.copies[1].Source, self.source)  # the other member stays linked
        self.assertEqual(self.group.Group, [self.source, self.copies[1]])

    def test_the_source_moved_out_leaves_the_copies_linked_to_each_other(self):
        self._move_out(self.source)
        frozen = self.copies[0].Source
        self.assertIs(self.copies[1].Source, frozen)
        self.assertEqual(self.group.Group, [frozen] + self.copies)
        self.assertIs(rg.group_source(self.group), frozen)

    def test_a_group_left_with_one_member_dissolves(self):
        self._move_out(self.copies[0])
        self._move_out(self.copies[1])
        self.assertNotIn(self.group, self.world.objects)
        self.assertIn(self.source, self.top.Group)
        self.assertIsNone(rg.group_of(self.source))

    def test_group_assign_detaches(self):
        text = (_MODULE / "foamcad" / "cad" / "assembly_operations.py").read_text(encoding="utf-8")
        self.assertIn('"CAD.GROUP.ASSIGN": assign_group_detaching,', text)
        block = text[text.index("def assign_group_detaching("):text.index("def _is_container(")]
        self.assertLess(block.index("group_of(obj)"), block.index("assign_group(ctx)"))
        self.assertIn("detach_moved(", block)


class FeaturesMakeIt(unittest.TestCase):
    def setUp(self):
        self.text = (_MODULE / "foamcad" / "cad" / "features.py").read_text(encoding="utf-8")

    def _block(self, start, end):
        i = self.text.index(start)
        return self.text[i:self.text.index(end, i)]

    def test_mirror_and_patterns_group_their_result(self):
        mirror = self._block("def mirror(", "def _relation_group(")
        self.assertIn('_relation_group(ctx, "mirror", base, obj)', mirror)
        self.assertIn('_relation_group(ctx, "pattern", base, obj)', self._block("def _live_array(", "def _count("))
        self.assertIn('_relation_group(ctx, "pattern", base, obj)',
                      self._block("def _finish_ext_pattern(", "def pattern_driven("))

    def test_a_whole_body_mirrors_to_a_separate_body(self):
        mirror = self._block("def mirror(", "def _relation_group(")
        self.assertIn("member[1] is None and not fuse", mirror)
        self.assertLess(mirror.index("member[1] is None and not fuse"), mirror.index("_transform_feature("))

    def test_listed_for_the_build(self):
        self.assertIn("foamcad/cad/relation_group.py", (_MODULE / "CMakeLists.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
