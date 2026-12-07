# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4318 (R12-C1b, A1 assembly): Split, click a BodyLink face then a Hinge face: the Body box read "Chamfer".
BodyLink is a component whose part (M6_bracket's Body) is stored in another file, and a face picked on it resolves
to that file's feature (the Body's tip, Chamfer); Hinge resolves to the link itself. The boxes now name the
component of the assembly document, as the commit (component_base) and the pick boxes (view_refs) already do.
Driven through SplitBody.Activated with the selection the GUI hands it.
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_GUI = types.ModuleType("FoamGui")
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})
with _STUBS:
    from Gui import commands_direct, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Doc:
    def __init__(self, name):
        self.Name = name
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class _Obj:
    def __init__(self, doc, name, typeid="Part::Feature", **values):
        self.Document, self.Name, self.TypeId = doc, name, typeid
        doc.Objects.append(self)
        for key, value in values.items():
            setattr(self, key, value)


def _entry(obj, *subs):
    return SimpleNamespace(Object=obj, ObjectName=obj.Name, SubElementNames=subs)


class SplitNamesTheComponent(unittest.TestCase):
    def setUp(self):
        self.a1, m6, m9 = _Doc("A1"), _Doc("M6_bracket"), _Doc("M9_hinge_final")
        chamfer = _Obj(m6, "Chamfer", "PartDesign::Chamfer")
        body = _Obj(m6, "Body", "PartDesign::Body", Group=[chamfer], Tip=chamfer)
        cut = _Obj(m9, "Cut", "Part::Cut")
        self.asm = _Obj(self.a1, "A1_Assembly", "Assembly::AssemblyObject")
        _Obj(self.a1, "BodyLink", "App::Link", LinkedObject=body)
        self.hinge = _Obj(self.a1, "Hinge", "App::Link", LinkedObject=cut)
        # what the GUI hands the command: resolved picks (the feature of M6, the Hinge link) and the raw paths
        self.resolved = [chamfer, self.hinge]
        self.resolved_ex = [_entry(chamfer, "Face4"), _entry(self.hinge, "Face3")]
        self.raw_ex = [_entry(self.asm, "BodyLink.Chamfer.Face4"), _entry(self.asm, "Hinge.Face3")]
        self.shown = {}

    def _activate(self):
        _APP.ActiveDocument = self.a1
        _GUI.Selection = SimpleNamespace(
            getSelection=lambda: list(self.resolved),
            getSelectionEx=lambda *args: list(self.raw_ex if args[1:] == (0,) else self.resolved_ex))

        def show_options(tool_id, title, fields, apply, **_kw):
            self.shown.update({f.name: f.default for f in fields})

        with mock.patch.object(options_host, "show_options", show_options):
            commands_direct.SplitBody().Activated()

    def test_body_box_names_the_component_not_its_feature(self):
        self._activate()
        self.assertEqual(self.shown["base"], "BodyLink")  # was "Chamfer"
        self.assertEqual(self.shown["tool"], "Hinge")
        self.assertEqual(self.shown["tool_face"], "Hinge.Face3")

    def test_cutter_face_on_a_component_is_named_by_the_component(self):
        self.resolved.reverse()
        self.resolved_ex.reverse()
        self.raw_ex.reverse()
        self._activate()
        self.assertEqual((self.shown["base"], self.shown["tool"]), ("Hinge", "BodyLink"))
        self.assertEqual(self.shown["tool_face"], "BodyLink.Face4")  # was "Chamfer.Face4"

    def test_plain_bodies_keep_their_names(self):
        box, cyl = _Obj(self.a1, "Box"), _Obj(self.a1, "Cyl")
        self.resolved[:] = [box, cyl]
        self.resolved_ex[:] = [_entry(box, "Face1"), _entry(cyl, "Face2")]
        self.raw_ex[:] = list(self.resolved_ex)
        self._activate()
        self.assertEqual((self.shown["base"], self.shown["tool"], self.shown["tool_face"]),
                         ("Box", "Cyl", "Cyl.Face2"))


if __name__ == "__main__":
    unittest.main()
