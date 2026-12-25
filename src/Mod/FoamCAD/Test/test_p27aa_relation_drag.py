# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3625 (R508): a tree drag out of a Symmetry / Pattern group leaves no empty group.

CAD.GROUP.ASSIGN detaches a body moved out of a relation group and dissolves a group left with one member
(ADR-DM-001 point 3), but the stock tree moves the object natively ("Move object" / "Drop object"), so none of that
ran and the emptied group stayed. The history observer's RelationDragGuard now records a relation group's members
before a native change of its Group, and when the committed step is the tree's move and members left, undoes it and
makes it again as CAD.GROUP.ASSIGN. Plain CPython; fails on 1cdc81ad5e (no ``moved_out`` / ``RelationDragGuard``).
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

from _module_stubs import patch_modules  # noqa: E402
from foamcad.cad import relation_group as rg  # noqa: E402
from Gui.history_observer import RelationDragGuard  # noqa: E402


class _Doc:
    def __init__(self, name="M7"):
        self.Name = name
        self.objects = {}
        self.UndoNames = []
        self.Restoring = self.Transacting = self.ApplyingChangeSet = False
        self.undone = 0

    def add(self, name, type_id="Part::Feature", **kw):
        obj = types.SimpleNamespace(Name=name, Label=name, TypeId=type_id, Document=self, Group=[], parent=None, **kw)
        obj.getParentGroup = lambda o=obj: o.parent
        self.objects[name] = obj
        return obj

    def getObject(self, name):  # noqa: N802 - kernel API name
        return self.objects.get(name)

    def undo(self):
        self.undone += 1


def _model():
    doc = _Doc()
    group = doc.add("Symmetry", rg.GROUP_TYPE, **{rg.RELATION_PROPERTY: "mirror"})
    body, mirror = doc.add("Body"), doc.add("Body_mirror")
    group.Group = [body, mirror]
    body.parent = mirror.parent = group
    folder = doc.add("Folder001", rg.GROUP_TYPE)
    return doc, group, body, mirror, folder


class MovedOut(unittest.TestCase):
    def test_a_member_dragged_to_the_top_level(self):
        doc, group, body, mirror, _folder = _model()
        before = {"Symmetry": ["Body", "Body_mirror"]}
        group.Group, mirror.parent = [body], None
        self.assertEqual(rg.moved_out(doc, before), {"/": ["Body_mirror"]})

    def test_a_member_dragged_into_a_folder(self):
        doc, group, body, mirror, folder = _model()
        group.Group, mirror.parent, folder.Group = [body], folder, [mirror]
        self.assertEqual(rg.moved_out(doc, {"Symmetry": ["Body", "Body_mirror"]}), {"Folder001": ["Body_mirror"]})

    def test_a_member_dragged_into_a_body_cannot_be_replayed(self):
        doc, group, body, mirror, _folder = _model()
        part = doc.add("Part", "App::Part")
        group.Group, mirror.parent = [body], part
        self.assertEqual(rg.moved_out(doc, {"Symmetry": ["Body", "Body_mirror"]}), {None: ["Body_mirror"]})

    def test_nothing_left(self):
        doc, _group, _body, _mirror, _folder = _model()
        self.assertEqual(rg.moved_out(doc, {"Symmetry": ["Body", "Body_mirror"]}), {})


class Guard(unittest.TestCase):
    def setUp(self):
        self.doc, self.group, self.body, self.mirror, self.folder = _model()
        self.deferred, self.invoked = [], []
        self.busy = False
        self.guard = RelationDragGuard(lambda _d: self.busy, lambda _ms, fn: self.deferred.append(fn),
                                       invoke=lambda op, **kw: self.invoked.append((op, kw)) or "receipt")
        foamapp = types.ModuleType("FoamApp")
        foamapp.listDocuments = lambda: {self.doc.Name: self.doc}
        patch = patch_modules({"FoamApp": foamapp})
        patch.start()
        self.addCleanup(patch.stop)

    def _drag_out(self, step="Move object"):
        self.guard.slotBeforeChangeObject(self.group, "Group")
        self.group.Group, self.mirror.parent = [self.body], None
        self.guard.slotBeforeChangeObject(self.group, "Group")  # a second change keeps the first record
        self.doc.UndoNames = [step]
        self.guard.slotCommitTransaction(self.doc)

    def test_a_native_drag_out_is_replayed_as_one_governed_regroup(self):
        self._drag_out()
        self.assertEqual(len(self.deferred), 1)
        self.assertTrue(self.deferred[0]())
        self.assertEqual(self.doc.undone, 1)
        self.assertEqual(self.invoked, [("CAD.GROUP.ASSIGN", {"group": "/", "objects": ["Body_mirror"]})])

    def test_a_drop_on_a_folder(self):
        self.guard.slotBeforeChangeObject(self.group, "Group")
        self.group.Group, self.mirror.parent, self.folder.Group = [self.body], self.folder, [self.mirror]
        self.doc.UndoNames = ["Drop object"]
        self.guard.slotCommitTransaction(self.doc)
        self.deferred[0]()
        self.assertEqual(self.invoked, [("CAD.GROUP.ASSIGN", {"group": "Folder001", "objects": ["Body_mirror"]})])

    def _drag_between_parts(self, before_in, now_in, folder=None):
        """`Body_mirror` is dragged; the native move took `Body` along."""
        parts = {name: self.doc.add(name, "App::Part") for name in ("P", "Q")}
        for obj in self.doc.objects.values():
            obj.isDerivedFrom = lambda kind, o=obj: o.TypeId == kind
            obj.getParentGeoFeatureGroup = lambda: None
        guard = RelationDragGuard(lambda _d: self.busy, lambda _ms, fn: self.deferred.append(fn),
                                  invoke=lambda op, **kw: self.invoked.append((op, kw)) or "receipt",
                                  selected=lambda _name: ["Body_mirror"])
        self.body.parent = self.mirror.parent = None
        for name in filter(None, (before_in, now_in)):
            parts[name].Group = [self.body, self.mirror] if name == before_in else []
            guard.slotBeforeChangeObject(parts[name], "Group")
        for obj in (self.body, self.mirror):
            obj.getParentGeoFeatureGroup = lambda: parts.get(now_in)
        self.mirror.parent = folder or parts.get(now_in)
        self.doc.UndoNames = ["Drop object"]
        guard.slotCommitTransaction(self.doc)
        self.deferred[0]()

    def test_a_drag_out_of_a_part_moves_only_what_was_dragged(self):
        self._drag_between_parts("P", None)
        self.assertEqual(self.doc.undone, 1)
        self.assertEqual(self.invoked, [
            ("CAD.GROUP.ASSIGN", {"group": "/", "objects": ["Body_mirror"], "across_parts": True})])

    def test_a_drag_into_another_part(self):
        self._drag_between_parts("P", "Q")
        self.assertEqual(self.invoked, [
            ("CAD.GROUP.ASSIGN", {"group": "Q", "objects": ["Body_mirror"], "across_parts": True})])

    def test_a_drag_from_the_top_level_into_a_part(self):
        self._drag_between_parts(None, "Q")
        self.assertEqual(self.invoked, [
            ("CAD.GROUP.ASSIGN", {"group": "Q", "objects": ["Body_mirror"], "across_parts": True})])

    def test_a_drag_out_of_a_part_onto_a_folder(self):
        self._drag_between_parts("P", None, self.folder)
        self.assertEqual(self.invoked, [
            ("CAD.GROUP.ASSIGN", {"group": "Folder001", "objects": ["Body_mirror"], "across_parts": True})])

    def test_a_governed_command_is_left_alone(self):
        self.busy = True
        self._drag_out()
        self.assertEqual(self.deferred, [])

    def test_another_step_is_left_alone(self):
        self._drag_out(step="FoamCAD: Move to Group")
        self.assertEqual(self.deferred, [])

    def test_a_plain_folder_is_not_watched(self):
        self.guard.slotBeforeChangeObject(self.folder, "Group")
        self.assertEqual(self.guard.before, {})

    def test_an_aborted_step_forgets_the_record(self):
        self.guard.slotBeforeChangeObject(self.group, "Group")
        self.guard.slotAbortTransaction(self.doc)
        self.assertEqual(self.guard.before, {})

    def test_something_done_since_leaves_the_move(self):
        self._drag_out()
        self.doc.UndoNames = ["Recolour", "Move object"]
        self.assertIsNone(self.deferred[0]())
        self.assertEqual((self.doc.undone, self.invoked), (0, []))

    def test_a_drag_into_a_body_is_left_as_the_tree_made_it(self):
        part = self.doc.add("Part", "App::Part")
        self.guard.slotBeforeChangeObject(self.group, "Group")
        self.group.Group, self.mirror.parent = [self.body], part
        self.doc.UndoNames = ["Move object"]
        self.guard.slotCommitTransaction(self.doc)
        self.assertIsNone(self.deferred[0]())
        self.assertEqual((self.doc.undone, self.invoked), (0, []))


if __name__ == "__main__":
    unittest.main()
