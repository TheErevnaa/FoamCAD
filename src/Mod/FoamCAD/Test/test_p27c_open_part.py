# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, owner decision D17: a component whose part is stored in another file (plain CPython).

Open Part opens that file; direct edits and Edit in Context refuse by name; the assembly follows the edited part.
"""

from __future__ import annotations

import importlib
import io
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import patch_modules  # noqa: E402
from foamcad.cad import assembly_operations as AO  # noqa: E402
from foamcad.cad import context_edit as CE  # noqa: E402
from foamcad.cad import linked_edit as LE  # noqa: E402
from foamcad.facade.result_names import BODY_LABEL  # noqa: E402


class _Doc:
    def __init__(self, name, path=""):
        self.Name = self.Label = name
        self.FileName, self.Partial, self.Restoring = path, False, False
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class _Obj:
    def __init__(self, doc, name, typeid="Part::Feature", **values):
        self.Document, self.Name, self.Label, self.TypeId = doc, name, name, typeid
        self.PropertiesList, self.State, self.InList, self.Shape = [], [], [], None
        doc.Objects.append(self)
        for key, value in values.items():
            setattr(self, key, value)

    def addProperty(self, _type, name, *_rest):
        self.PropertiesList.append(name)
        setattr(self, name, [])

    def setEditorMode(self, *_args):
        pass

    def recompute(self):
        pass

    def getLinkedObject(self, _recursive):
        return self.LinkedObject if self.TypeId == "App::Link" else self

    def isDerivedFrom(self, name):
        return self.TypeId == name

    def getParentGeoFeatureGroup(self):
        return None


class _Case(unittest.TestCase):
    def setUp(self):
        self.asm_doc, self.part_doc = _Doc("A1", "C:/w/A1.foamcad"), _Doc("M7", "C:/w/M7.foamcad")
        self.body = _Obj(self.part_doc, "Body", "PartDesign::Body")
        self.assembly = _Obj(self.asm_doc, "Asm", "Assembly::AssemblyObject")
        self.link = _Obj(self.asm_doc, "Shaft", "App::Link", LinkedObject=self.body)
        self.link.InList = [self.assembly]


class Follow(_Case):
    def _follow(self):
        ctx = types.SimpleNamespace(modified=[], warnings=[])
        with mock.patch("foamcad.cad.handlers._recompute", lambda _ctx, _obj: None):
            with mock.patch("foamcad.cad.joint_data.follow_source", lambda *_args: None):
                return LE.follow_files(ctx, [self.link])

    def _edit(self):
        pull = _Obj(self.part_doc, "Pull")
        self.body.PropertiesList.append(BODY_LABEL)
        setattr(self.body, BODY_LABEL, ["Body", "Pull"])
        return pull

    def test_an_unchanged_part_is_left_alone(self):
        self.assertFalse(self._follow())
        self.assertIs(self.link.LinkedObject, self.body)

    def test_the_component_follows_the_edited_part(self):
        pull = self._edit()
        self.assertTrue(self._follow())
        self.assertIs(self.link.LinkedObject, pull)

    def test_an_undo_in_the_part_file_puts_the_component_back(self):
        pull = self._edit()
        self._follow()
        self.part_doc.Objects.remove(pull)  # the undo deletes the new body, and the kernel clears the link
        self.link.LinkedObject = None
        with mock.patch.object(LE, "stored_file", lambda _link: ""), \
                mock.patch.object(AO, "_open_documents", lambda: (self.asm_doc, self.part_doc)):
            self.assertTrue(self._follow())
        self.assertIs(self.link.LinkedObject, self.body)

    def test_a_split_part_is_not_followed(self):
        self._edit()
        _Obj(self.part_doc, "Piece")
        setattr(self.body, BODY_LABEL, ["Body", "Pull", "Piece"])
        self.assertIs(LE.current_body(self.body), self.body)

    def test_the_stored_file_is_read_from_the_link(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr("Persistence.xml", '<Content><XLink file="sub/M7.foamcad" name="Cut"/></Content>')
        self.link.dumpPropertyContent = lambda _name: content.getvalue()
        self.assertEqual(Path(LE.stored_file(self.link)).parts[-3:], ("w", "sub", "M7.foamcad"))


class Refusals(_Case):
    def test_a_direct_edit_names_the_file_and_open_part(self):
        with self.assertRaisesRegex(ValueError, "Shaft shows part Body of M7.foamcad; nothing was changed.*Open Part.*"
                                                "Edit in Context"):
            LE.resolve(self.asm_doc, "DIRECT.PULL.PLANAR", {"base": "Shaft", "faces": [1]})

    def test_edit_in_context_names_the_file_and_open_part(self):
        with self.assertRaisesRegex(Exception, "Shaft shows part Body of M7.foamcad.*Open Part"):
            CE._host_definition(self.link)
        self.link.LinkedObject = None
        with self.assertRaisesRegex(Exception, "its part is missing"):
            CE._host_definition(self.link)


class OpenPart(_Case):
    def setUp(self):
        super().setUp()
        self.calls = []
        app = types.SimpleNamespace(
            openDocument=lambda path, *a: self.calls.append(("open", path, *a)) or self.part_doc,
            setActiveDocument=lambda name: self.calls.append(("app", name)), ActiveDocument=self.asm_doc)
        gui = types.SimpleNamespace(setActiveDocument=lambda name: self.calls.append(("gui", name)),
                                    activateView=lambda *a: self.calls.append(("view", *a)))
        with patch_modules({"FoamApp": app, "FoamGui": gui}):
            sys.modules.pop("Gui.open_part", None)
            self.op = importlib.import_module("Gui.open_part")
        self.warned = []
        for name, value in (("_warn", self.warned.append), ("ASK", [None])):
            patcher = mock.patch.object(self.op, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_an_open_file_is_brought_forward(self):
        self.assertTrue(self.op.open_component(self.link))
        self.assertEqual(self.calls, [("app", "M7"), ("gui", "M7"), ("view", "Gui::View3DInventor", True)])

    def test_a_file_loaded_only_with_the_assembly_is_opened(self):
        with tempfile.NamedTemporaryFile(suffix=".foamcad", delete=False) as handle:
            self.part_doc.FileName = handle.name
        self.addCleanup(Path(handle.name).unlink)
        self.part_doc.Partial = True
        self.assertTrue(self.op.open_component(self.link))
        self.assertEqual(self.calls[0], ("open", handle.name))

    def test_a_missing_file_is_named(self):
        self.link.LinkedObject = None
        with mock.patch.object(LE, "stored_file", lambda _link: "C:/w/gone.foamcad"):
            self.assertFalse(self.op.open_component(self.link))
        self.assertIn("Shaft", self.warned[0])
        self.assertIn("missing: C:/w/gone.foamcad", self.warned[0])
        self.assertEqual(self.calls, [])

    def test_a_part_of_this_document_points_to_edit_in_context(self):
        self.link.LinkedObject = _Obj(self.asm_doc, "Local", "App::Part")
        self.assertFalse(self.op.open_component(self.link))
        self.assertIn("edit it in context", self.warned[0])

    def test_a_pick_inside_a_foreign_part_is_given_to_its_component(self):
        entry = types.SimpleNamespace(Object=self.assembly, SubElementNames=("Shaft.Pad.Face3",))
        _Obj(self.part_doc, "Pad")
        _Obj(self.asm_doc, "Pad")  # another body of the same name: it was the one edited
        params = {"base": "Pad", "faces": [3]}
        self.assertEqual(self.op.component_base(params, self.asm_doc, [entry])["base"], "Shaft")
        local = types.SimpleNamespace(Object=self.asm_doc.getObject("Pad"), SubElementNames=("Face3",))
        self.assertIs(self.op.component_base(params, self.asm_doc, [local]), params)
        self.assertIs(self.op.picked_component([entry]), self.link)

    def test_view_picked_targets_are_given_to_their_components(self):
        """BUG-3863: Clearance on parts picked in the view sent the other file's 'Chamfer'."""
        entry = types.SimpleNamespace(Object=self.assembly, SubElementNames=("Shaft.Chamfer.Face2",))
        _Obj(self.part_doc, "Chamfer")
        params = {"targets": ["Chamfer", "Housing"]}
        self.assertEqual(self.op.component_base(params, self.asm_doc, [entry])["targets"], ["Shaft", "Housing"])
        unchanged = {"targets": ["Housing"]}
        self.assertIs(self.op.component_base(unchanged, self.asm_doc, [entry]), unchanged)

    def test_only_an_edited_part_makes_the_assembly_stale(self):
        self.assertEqual(self.op.stale_assemblies(self.asm_doc, set()), [])
        self.link.State = ["Touched"]
        self.assertEqual(self.op.stale_assemblies(self.asm_doc, set()), [])
        self.assertEqual(self.op.stale_assemblies(self.asm_doc, {"M7"}), [self.assembly])

    def test_edit_in_context_offers_open_part(self):
        self.op.ASK[0] = lambda message: self.warned.append(message) or True
        self.assertTrue(self.op.offer(self.link, "Shaft shows part Body of M7.foamcad"))
        self.assertIn(("gui", "M7"), self.calls)
        self.op.ASK[0] = lambda _message: False
        self.assertFalse(self.op.offer(self.link, "x"))
        text = (_MODULE / "Gui" / "context_edit.py").read_text(encoding="utf-8")
        self.assertIn("open_part.offer(host, kernel_words(exc))", text[text.index("def enter("):text.index("def _refresh_stale")])


class Entries(unittest.TestCase):
    def test_tree_view_and_ribbon_offer_open_part(self):
        for name in ("assembly_tree.py", "commands_display.py", "viewport_menu.py", "ribbon_spec.py"):
            self.assertIn("FoamCAD_OpenPart", (_MODULE / "Gui" / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
