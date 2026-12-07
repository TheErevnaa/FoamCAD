"""BUG-076: CAD.GROUP.ASSIGN resolves a folder in the objects' own container.

A root folder "Bodywork" used to be found for an assign of assembly links to
"Bodywork" (labels were looked up document-wide), and the cross-container move
was refused. The fakes here make labels document-unique, as FoamCAD does by
default, so a second "Bodywork" becomes "Bodywork001".
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.assembly_operations import FOLDER_NAME_PROPERTY, assign_group  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


def geometry_error():
    """The class assign_group raises: it imports cad.handlers lazily, so after
    another test reloads that module the class is the reloaded one."""
    from foamcad.cad.handlers import GeometryError as error  # noqa: PLC0415

    return error


class Obj:
    def __init__(self, doc, name, type_id):
        self.__dict__.update(_doc=doc, Name=name, TypeId=type_id, _label=name, _owner=None,
                             Group=[], InList=[], PropertiesList=[])

    @property
    def Label(self):
        return self._label

    @Label.setter
    def Label(self, value):  # FoamCAD default: labels are unique in a document
        taken = {o.Label for o in self._doc.Objects if o is not self}
        label, n = value, 0
        while label in taken:
            n += 1
            label = f"{value}{n:03d}"
        self._label = label

    def isDerivedFrom(self, kind):
        return kind == self.TypeId or (kind == "App::Part" and self.TypeId == "Assembly::AssemblyObject")

    def getParentGeoFeatureGroup(self):
        return self._owner

    def addProperty(self, type_id, name, group, doc):
        self.PropertiesList.append(name)
        setattr(self, name, "")

    def addObject(self, obj):
        self.Group.append(obj)
        obj.InList.append(self)
        if self.TypeId != "App::DocumentObjectGroup":
            obj._owner = self
        else:
            obj._owner = self._owner

    def removeObject(self, obj):
        self.Group.remove(obj)
        obj.InList.remove(self)


class Doc:
    Name = "Test"

    def __init__(self):
        self.Objects = []

    def addObject(self, type_id, name):
        taken = {o.Name for o in self.Objects}
        unique, n = name, 0
        while unique in taken:
            n += 1
            unique = f"{name}{n:03d}"
        obj = Obj(self, unique, type_id)
        self.Objects.append(obj)
        obj.Label = name
        return obj

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def recompute(self):
        return None


class GroupResolutionTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        self.body = self.doc.addObject("Part::Feature", "Body")
        self.asm = self.doc.addObject("Assembly::AssemblyObject", "Assembly")
        self.link = self.doc.addObject("App::Link", "Link")
        self.asm.addObject(self.link)
        self.root = self.folder("Bodywork", ["Body"])

    def assign(self, **params):
        command = Command("CAD.GROUP.ASSIGN", Actor.USER, Source.API,
                          SemanticId.new(IdKind.REVISION), "CAD.GROUP.ASSIGN-t", params)
        ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                             regions=types.SimpleNamespace(), policy=types.SimpleNamespace(),
                             document=self.doc)
        assign_group(ctx)
        return ctx

    def folder(self, group, objects=()):
        ctx = self.assign(group=group, objects=list(objects))
        ident = (ctx.created or [ctx.modified[0]])[0].identifier
        return self.doc.getObject(ident)

    def test_assembly_assign_uses_a_folder_in_the_assembly_not_the_root_one(self):
        local = self.folder("Bodywork", ["Link"])
        self.assertIsNot(local, self.root)
        self.assertEqual((local.Group, local in self.asm.Group), ([self.link], True))
        self.assertEqual((local.Label, getattr(local, FOLDER_NAME_PROPERTY)), ("Bodywork001", "Bodywork"))
        self.assertEqual(self.root.Group, [self.body])

    def test_second_assign_from_the_assembly_finds_the_same_folder(self):
        local = self.folder("Bodywork", ["Link"])
        link2 = self.doc.addObject("App::Link", "Link")
        self.asm.addObject(link2)
        ctx = self.assign(group="Bodywork", objects=[link2.Name])
        self.assertEqual(ctx.created, [])
        self.assertEqual(local.Group, [self.link, link2])

    def test_path_and_object_name_address_one_folder(self):
        local = self.folder("Bodywork", ["Link"])
        link2 = self.doc.addObject("App::Link", "Link")
        self.asm.addObject(link2)
        self.assertEqual(self.assign(group="Assembly/Bodywork", objects=[link2.Name]).created, [])
        self.assertIn(link2, local.Group)
        body2 = self.doc.addObject("Part::Feature", "Body")
        self.assertEqual(self.assign(group=self.root.Name, objects=[body2.Name]).created, [])
        self.assertIn(body2, self.root.Group)

    def test_path_creates_the_last_segment_in_that_container(self):
        made = self.doc.getObject(self.assign(group="Assembly/Frame").created[0].identifier)
        self.assertEqual((made.Label, made in self.asm.Group), ("Frame", True))
        with self.assertRaisesRegex(geometry_error(), "no 'Nope' in the document root"):
            self.assign(group="Nope/Frame")

    def test_ambiguous_label_lists_every_candidate_with_its_path(self):
        self.folder("Bodywork", ["Link"])
        with self.assertRaises(geometry_error()) as caught:
            self.assign(group="Bodywork")  # no objects: no container to prefer
        text = str(caught.exception)
        self.assertIn("ambiguous", text)
        self.assertIn("(Bodywork)", text)
        self.assertIn("(Assembly/Bodywork001)", text)
        self.assertIn("a path such as 'Assembly/Bodywork001'", text)  # not the ambiguous 'Bodywork'

    def test_label_taken_by_a_non_folder_is_still_refused(self):
        with self.assertRaisesRegex(geometry_error(), "not a group"):
            self.assign(group="Body")

    # ISSUE-28: "/" means the top level of the objects' own container.
    def test_root_moves_a_body_out_of_its_folder(self):
        ctx = self.assign(group="/", objects=["Body"])
        self.assertEqual((self.root.Group, self.body.InList), ([], []))
        self.assertEqual([r.identifier for r in ctx.modified], ["Body"])
        self.assertEqual(ctx.created, [])

    def test_root_keeps_an_assembly_part_in_its_assembly(self):
        local = self.folder("Bodywork", ["Link"])
        self.assign(group="/", objects=["Link"])
        self.assertEqual(local.Group, [])
        self.assertIn(self.link, self.asm.Group)
        self.assertIs(self.link.getParentGeoFeatureGroup(), self.asm)

    def test_root_parent_unnests_a_group(self):
        inner = self.folder("Inner")
        self.assign(group=inner.Name, parent="Bodywork")
        self.assertIn(inner, self.root.Group)
        self.assign(group=inner.Name, parent="/")
        self.assertNotIn(inner, self.root.Group)
        self.assertEqual(inner.InList, [])

    def test_root_without_objects_or_with_a_label_is_refused(self):
        with self.assertRaisesRegex(geometry_error(), "needs objects"):
            self.assign(group="/")
        with self.assertRaisesRegex(geometry_error(), "takes no label"):
            self.assign(group="/", objects=["Body"], label="X")


if __name__ == "__main__":
    unittest.main()
