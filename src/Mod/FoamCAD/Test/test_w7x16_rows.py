# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X16: BUG-3468 (Move to Top Level from a Component), BUG-3471 (Bounding Box route, also in
test_stale_r6_broken), BUG-3473 (Place dock explains a refused key). Plain CPython, FoamCAD faked."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_group_assign_resolution as fakes  # noqa: E402
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)
with _STUBS:
    sys.modules["FoamApp"].ActiveDocument = getattr(sys.modules["FoamApp"], "ActiveDocument", None)
    from Gui import commands_display as display  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Shift:
    """A translation-only stand-in for App.Placement."""

    def __init__(self, x=0.0):
        self.x = x

    def multiply(self, other):
        return Shift(self.x + other.x)

    __mul__ = multiply

    def inverse(self):
        return Shift(-self.x)


class Placed(fakes.Obj):
    def __init__(self, doc, name, type_id):
        super().__init__(doc, name, type_id)
        self.__dict__["Placement"] = Shift()
        self.__dict__["Document"] = doc

    def touch(self):
        pass

    def __setattr__(self, name, value):  # as FreeCAD: a part's Group says who is in it
        if name == "Group":
            for obj in [o for o in self.Group if o not in value]:
                self.removeObject(obj)
            for obj in [o for o in value if o not in self.Group]:
                self.addObject(obj)
        else:
            super().__setattr__(name, value)

    def removeObject(self, obj):  # as FreeCAD: leaving a component leaves its coordinate system
        super().removeObject(obj)
        if obj._owner is self:
            obj._owner = None

    def getGlobalPlacement(self):  # noqa: N802 - FreeCAD API
        owner = self._owner
        return (owner.getGlobalPlacement() if owner is not None else Shift()).multiply(self.Placement)


class PlacedDoc(fakes.Doc):
    def findObjects(self, _kind):  # noqa: N802 - FreeCAD API: no feature uses the body
        return []

    def addObject(self, type_id, name):
        obj = super().addObject(type_id, name)
        placed = Placed(self, obj.Name, type_id)
        placed._label = obj._label
        self.Objects[self.Objects.index(obj)] = placed
        return placed


class MoveToTopLevelFacadeTests(unittest.TestCase):
    """BUG-3468: group="/" takes an object filed in no folder out of its component (App::Part, not an assembly)."""

    def setUp(self):
        self.doc = PlacedDoc()
        self.outer = self.doc.addObject("App::Part", "Outer")
        self.comp = self.doc.addObject("App::Part", "Comp")
        self.outer.addObject(self.comp)
        self.body = self.doc.addObject("Part::Feature", "Body")
        self.comp.addObject(self.body)
        self.outer.Placement, self.comp.Placement, self.body.Placement = Shift(100.0), Shift(30.0), Shift(5.0)
        self.asm = self.doc.addObject("Assembly::AssemblyObject", "Assembly")
        self.link = self.doc.addObject("App::Link", "Link")
        self.asm.addObject(self.link)
        self.top = self.doc.addObject("Part::Feature", "Top")

    def assign(self, **params):
        case = fakes.GroupResolutionTests()
        case.doc = self.doc
        return case.assign(**params)

    def test_body_in_a_component_moves_to_the_components_container_keeping_its_place(self):
        ctx = self.assign(group="/", objects=["Body"])
        self.assertNotIn(self.body, self.comp.Group)
        self.assertIs(self.body.getParentGeoFeatureGroup(), self.outer)
        self.assertEqual(self.body.getGlobalPlacement().x, 135.0)
        self.assertEqual([r.identifier for r in ctx.modified], ["Body"])

    def test_component_at_the_root_leaves_the_body_at_the_root(self):
        self.outer.removeObject(self.comp)
        self.comp._owner = None
        self.assign(group="/", objects=["Body"])
        self.assertIsNone(self.body.getParentGeoFeatureGroup())
        self.assertEqual(self.body.Placement.x, 35.0)

    def test_a_part_of_an_assembly_stays_and_says_why(self):
        with self.assertRaisesRegex(fakes.geometry_error(), "stays in its assembly"):
            self.assign(group="/", objects=["Link"])
        self.assertIn(self.link, self.asm.Group)

    def test_a_top_level_body_is_refused_not_committed_as_a_no_op(self):
        with self.assertRaisesRegex(fakes.geometry_error(), "nothing to move"):
            self.assign(group="/", objects=["Top"])

    def test_a_folder_inside_the_component_is_left_first(self):
        folder = self.doc.getObject(self.assign(group="Sub", objects=["Body"]).created[0].identifier)
        self.assign(group="/", objects=["Body"])
        self.assertNotIn(self.body, folder.Group)
        self.assertIn(self.body, self.comp.Group)  # out of the folder only, still in the component


class MoveToTopLevelCommandTests(unittest.TestCase):
    """BUG-3468: the tree entry is offered for an object directly in a component, not for an assembly part."""

    def test_in_folder_counts_a_component_but_not_an_assembly(self):
        doc = PlacedDoc()
        comp, asm = doc.addObject("App::Part", "Comp"), doc.addObject("Assembly::AssemblyObject", "Asm")
        body, link, top = (doc.addObject("Part::Feature", "Body"), doc.addObject("App::Link", "Link"),
                           doc.addObject("Part::Feature", "Top"))
        comp.addObject(body)
        asm.addObject(link)
        self.assertEqual([display._in_folder(o) for o in (body, link, top)], [True, False, False])
        self.assertIn("leaves its component", display.MoveToTopLevel.tool_tip)


class PlaceDockKeysTests(unittest.TestCase):
    """BUG-3473: the Place dock names its status label (ui_state lists it) and explains refused keys."""

    def test_place_dock_installs_the_refused_key_filter(self):
        source = (MODULE / "Gui" / "panel_document.py").read_text(encoding="utf-8")
        place = source[source.index("def show_assembly_place_panel"):source.index("def _focus_place")]
        self.assertIn('setObjectName("FoamCADPlaceStatus")', place)
        self.assertIn("_EscapeRevert(dock).make_filter()", place)
        self.assertIn('"FoamCADPlace_position_" + axis', place)


class PlaceReasonStaysTests(unittest.TestCase):
    """BUG-3473: a preview landing after a refused key does not paint over the reason; the next edit ends it."""

    def setUp(self):
        with _STUBS:
            from Gui import panel_document
        self.pd = panel_document

        class Label:
            def __init__(self):
                self.text, self.props = "", {}

            def setText(self, text):  # noqa: N802 - Qt API
                self.text = text

            def setProperty(self, name, value):  # noqa: N802 - Qt API
                self.props[name] = value

            def property(self, name):
                return self.props.get(name)

        self.dock = types.SimpleNamespace(_foamcad_status=Label())

    def test_reason_survives_a_late_preview_until_the_next_edit(self):
        status = self.dock._foamcad_status
        status.setText("'c' is not part of a value: type a number")
        status.setProperty("foamcadState", "invalid")
        self.pd._place_says(self.dock, "Preview ready for LB; Done commits one placement")
        self.assertIn("not part of a value", status.text)
        with patch.object(self.pd, "_schedule_place_preview", lambda _d: None):
            self.pd._place_edited(self.dock)
        self.pd._place_says(self.dock, "Preview ready for LB; Done commits one placement")
        self.assertTrue(status.text.startswith("Preview ready"))


class BoundingBoxRouteTests(unittest.TestCase):
    """BUG-3471: the ribbon command goes through view_tools._view_overlay, the MCP route's own helper."""

    def test_command_calls_the_mcp_helper(self):
        calls = []
        box = types.SimpleNamespace(Name="Box", ViewObject=types.SimpleNamespace(PropertiesList=["BoundingBox"],
                                                                                   BoundingBox=False))
        doc = types.SimpleNamespace(Name="D", Objects=[box])
        app = types.SimpleNamespace(ActiveDocument=doc,
                                    ParamGet=lambda _p: types.SimpleNamespace(GetBool=lambda *_a: False))
        gui = types.SimpleNamespace(Selection=types.SimpleNamespace(
            getSelectionEx=lambda *_a: [types.SimpleNamespace(Object=box)]))
        with patch.object(display, "FoamApp", app), patch.object(display, "FoamGui", gui), \
                patch.object(display, "user_message", lambda _t: None), \
                patch.object(display, "_view_overlay", lambda d, a: calls.append((d, a)), create=True):
            display.BoundingBox().Activated()
        self.assertEqual(calls, [(doc, {"bounding_box": True, "objects": ["Box"]})])


if __name__ == "__main__":
    unittest.main()
