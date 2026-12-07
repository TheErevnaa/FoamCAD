# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2953: every instance of an object (the source and each link to it) with its model-tree selection path;
Select All Instances puts exactly those into the selection and document_inspect reports the same list."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import instances as inst  # noqa: E402


class _Obj:
    def __init__(self, name, type_id="Part::Feature", parent=None, linked=None):
        self.Name = self.Label = name
        self.TypeId = type_id
        self._parent, self._linked = parent, linked

    def isDerivedFrom(self, kind):  # noqa: N802 - FoamCAD API
        return kind == self.TypeId

    def getLinkedObject(self, _recurse):  # noqa: N802 - FoamCAD API
        target = self._linked
        while target is not None and getattr(target, "_linked", None) is not None:
            target = target._linked
        return target

    def getParentGeoFeatureGroup(self):  # noqa: N802 - FoamCAD API
        return self._parent


class _Doc:
    def __init__(self, *objects):
        self.Name, self.Objects = "Doc", list(objects)


def _fixture():
    asm = _Obj("Assembly", "Assembly::AssemblyObject")
    sub = _Obj("Sub", "App::Part", parent=asm)
    bolt = _Obj("Bolt")
    link1 = _Obj("Link1", "App::Link", parent=asm, linked=bolt)
    link2 = _Obj("Link2", "App::Link", parent=sub, linked=bolt)
    chained = _Obj("Link3", "App::Link", linked=link1)
    other = _Obj("Nut")
    return _Doc(asm, sub, bolt, link1, link2, chained, other), bolt, link1, link2, chained, other


class InstanceTests(unittest.TestCase):
    def test_selection_path_walks_geometry_groups(self):
        doc, bolt, link1, link2, chained, _ = _fixture()
        self.assertEqual(inst.selection_path(bolt), ("Bolt", ""))
        self.assertEqual(inst.selection_path(link1), ("Assembly", "Link1."))
        self.assertEqual(inst.selection_path(link2), ("Assembly", "Sub.Link2."))

    def test_instances_of_source_and_of_a_link_are_the_same(self):
        doc, bolt, link1, link2, chained, other = _fixture()
        names = [r["object"] for r in inst.instances(doc, bolt)]
        self.assertEqual(names, ["Bolt", "Link1", "Link2", "Link3"])
        self.assertEqual(inst.instances(doc, link2), inst.instances(doc, bolt))
        self.assertEqual(inst.instances(doc, other), [{"object": "Nut", "top": "Nut", "subname": ""}])

    def test_by_source_lists_only_objects_with_copies(self):
        doc, *_ = _fixture()
        table = inst.instances_by_source(doc)
        self.assertEqual(sorted(table), ["Bolt", "Link1", "Link2", "Link3"])
        self.assertEqual(table["Link1"], table["Bolt"])
        self.assertEqual(inst.instances_by_source(_Doc(_Obj("A"))), {})

    def test_broken_link_is_its_own_source(self):
        dangling = _Obj("Dangling", "App::Link")
        self.assertIs(inst.source_of(dangling), dangling)
        self.assertFalse(inst.is_link(object()))


class InspectionInstancesTests(unittest.TestCase):
    def test_document_inspect_reports_instances(self):
        from foamcad.agent import inspection

        doc, *_ = _fixture()
        for obj in doc.Objects:
            obj.InList = obj.OutList = ()
        report = inspection.inspect_document(doc)
        rows = {r["id"]: r for r in report["objects"] + report["components"]}
        self.assertEqual([r["object"] for r in rows["Bolt"]["instances"]], ["Bolt", "Link1", "Link2", "Link3"])
        self.assertEqual(rows["Link2"]["instances"][2], {"object": "Link2", "top": "Assembly", "subname": "Sub.Link2."})
        self.assertNotIn("instances", rows["Nut"])


if __name__ == "__main__":
    unittest.main()
