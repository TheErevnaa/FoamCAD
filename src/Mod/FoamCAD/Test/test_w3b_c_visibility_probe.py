# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3b B-C, BUG-1673: the ribbon's Show hidden / Invert visibility probes stop at the first match
(plain CPython, FoamCAD faked).  They run on every selection change; the full lists cost a pass over every
object of a 10,000-occurrence assembly each time.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_visibility_invert as base  # noqa: E402  (installs the FoamCAD fakes)
setUpModule, tearDownModule = base._STUBS.install, base._STUBS.remove  # BUG-2453: base's fakes, while this runs

display = base.display


class _Counting(base._Obj):
    reads = 0

    @property
    def Shape(self):  # noqa: N802
        type(self).reads += 1
        return self._shape

    @Shape.setter
    def Shape(self, value):  # noqa: N802
        self._shape = value


class _CountingGroup(base._Obj):
    reads = 0
    @property
    def Group(self):
        self.reads += 1
        return list(self._members)
    @Group.setter
    def Group(self, value):
        self._members = value


class VisibilityProbe(unittest.TestCase):
    def doc(self, count, hidden_at=None):
        _Counting.reads = 0
        objects = [_Counting("B%d" % i, visible=(i != hidden_at)) for i in range(count)]
        return base._Doc(*objects)

    def test_agrees_with_the_full_lists(self):
        for count, hidden_at in ((0, None), (5, None), (5, 0), (5, 4)):
            doc = self.doc(count, hidden_at)
            shown, hidden = display.visibility_groups(doc)
            self.assertEqual(display.has_visibility_group(doc), bool(shown or hidden))
            self.assertEqual(display.has_visibility_group(doc, hidden_only=True), bool(hidden))

    def test_invert_probe_stops_at_the_first_body(self):
        doc = self.doc(500)
        self.assertTrue(display.has_visibility_group(doc))
        self.assertLessEqual(_Counting.reads, 2)

    def test_show_hidden_probe_reads_no_shape_of_a_visible_body(self):
        doc = self.doc(500)
        self.assertFalse(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(_Counting.reads, 0)

    def test_visible_occurrences_do_not_copy_their_common_parent_group(self):
        class Group(base._Obj):
            reads = 0
            returned_items = 0
            @property
            def Group(self):
                self.reads += 1
                self.returned_items += len(self._members)
                return list(self._members)  # native PropertyLinkList copies wrappers
            @Group.setter
            def Group(self, value):
                self._members = value
        links = [base._Obj("L%d" % i, type_id="App::Link") for i in range(1000)]
        group = Group("Assembly", type_id="Assembly::AssemblyObject", container="App::Part", members=links)
        doc = base._Doc(group, *links)
        before = [(obj.Name, obj.Visibility) for obj in doc.Objects]
        self.assertFalse(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(group.reads, 0, "excluded occurrences must not materialize parent.Group")
        self.assertEqual(group.returned_items, 0)
        self.assertEqual([(obj.Name, obj.Visibility) for obj in doc.Objects], before)

    def test_eligible_body_in_hidden_component_is_still_found(self):
        body = _Counting("Body", visible=True)
        component = base._Obj("Component", visible=False, type_id="App::Part",
                              container="App::Part", members=[body])
        _Counting.reads = 0
        doc = base._Doc(component, body)
        self.assertTrue(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(display.visibility_groups(doc), ([], ["Body"]))

    def test_visible_eligible_bodies_share_one_membership_materialization(self):
        bodies = [_Counting("Body%d" % i) for i in range(1000)]
        group = _CountingGroup("Component", type_id="App::Part", container="App::Part", members=bodies)
        doc = base._Doc(group, *bodies)
        _Counting.reads = 0
        self.assertFalse(display.has_visibility_group(doc, hidden_only=True))
        self.assertLessEqual(group.reads, 1)
        self.assertEqual(_Counting.reads, 0, "visible eligible bodies need no Shape/Faces")
        # Per-probe state cannot go stale after an ordinary visibility edit.
        group.Visibility = False
        self.assertTrue(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(group.reads, 2)

    def test_nested_hidden_parent_and_group_cycles_preserve_visibility(self):
        body = _Counting("Body")
        inner = _CountingGroup("Inner", type_id="App::Part", container="App::Part", members=[body])
        outer = _CountingGroup("Outer", type_id="App::Part", container="App::Part", members=[inner])
        inner.Group.append(outer)  # setter below makes a real membership cycle
        inner.Group = [body, outer]
        outer.InList.append(inner)
        doc = base._Doc(body, inner, outer)
        inner.reads = outer.reads = 0
        _Counting.reads = 0
        self.assertFalse(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual((inner.reads, outer.reads), (1, 1))
        self.assertEqual(_Counting.reads, 0)
        outer.Visibility = False
        self.assertTrue(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(display.visibility_groups(doc), ([], ["Body"]))

    def test_same_names_across_documents_do_not_create_membership(self):
        from types import SimpleNamespace
        doc_a, doc_b = SimpleNamespace(Name="SameDocName"), SimpleNamespace(Name="SameDocName")
        body_a = _Counting("SameName");body_a.Document = doc_a
        body_b = _Counting("SameName");body_b.Document = doc_b
        hidden = _CountingGroup("SameParentName", visible=False, type_id="App::Part",
                                container="App::Part", members=[body_b])
        hidden.Document = doc_b
        body_a.InList.append(hidden)  # a non-Group reference, not containment
        _Counting.reads = 0
        self.assertFalse(display.has_visibility_group(base._Doc(body_a), hidden_only=True))
        self.assertEqual(hidden.reads, 1)
        self.assertEqual(_Counting.reads, 0)
        self.assertTrue(display.has_visibility_group(base._Doc(body_a, body_b), hidden_only=True))


if __name__ == "__main__":
    unittest.main()
