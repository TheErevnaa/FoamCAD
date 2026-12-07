# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 6 fix lane AF: rows that failed their GUI replay on 1cdc81ad5e (plain CPython).

- BUG-4091 (R829): an edge Pull committed with Action Chamfer reopened at Chamfer, not at its declared Edge round.
  Kept open, the form re-ran on the result and carried its edited choices; the edge it chamfered is gone.
- BUG-3687 / BUG-3863 (R845): Clearance with parts picked in the viewport of an assembly sent the other file's
  feature names ('Chamfer'): a pick box got the pick resolved into the part's file.
- BUG-4090 / 3729 / 3723 (R820): the Scale panel with a coordinate system picked in the view scaled the picked axis
  or plane as a body (OCCT NCollection_List::First on the infinite plane, or a refusal); the pick stands for its
  coordinate system, and CAD.SCALE refuses datum geometry as a target.
- BUG-3650 (R825): with a document open, a unit system chosen in Preferences > General was overridden by the
  document's own unit system, so the units chip kept naming the old one.
- BUG-3628 (R825): the units chip opened Preferences with the page tree focused, not the unit-system combo.
"""

from __future__ import annotations

import ast
import importlib
import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import options_host
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source(*parts):
    return _MODULE.joinpath(*parts).read_text(encoding="utf-8")


def _function(text, name):
    tree = ast.parse(text)
    node = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == name)
    return ast.get_source_segment(text, node)


class EdgePullOpensAtItsDefault(unittest.TestCase):
    """BUG-4091."""

    def _mark(self, dock):
        namespace = {}
        exec(_function(_source("Gui", "commands.py"), "mark_edge_pull"), namespace)  # noqa: S102 - our own source
        namespace["mark_edge_pull"](dock)
        return dock

    def test_an_edge_pull_goes_back_to_targeting_after_a_commit(self):
        dock = self._mark(types.SimpleNamespace())
        self.assertTrue(options_host.rearms_after_commit(dock))
        self.assertFalse(options_host.rearms_after_commit(types.SimpleNamespace()))  # a face Pull stays on its result
        self.assertTrue(options_host.stays_on_result("Pull"))

    def test_the_action_is_not_carried_to_the_next_edge(self):
        dock = self._mark(types.SimpleNamespace(_foamcad_per_run={"result_policy"}))
        self.assertEqual(options_host.per_run_fields("Pull", dock), {"mode", "result_policy"})
        self.assertNotIn("mode", options_host.per_run_fields("Pull", types.SimpleNamespace()))

    def test_pull_marks_its_edge_form_and_the_commit_reads_it(self):
        pull = _function(_source("Gui", "commands.py"), "Pull")
        self.assertRegex(pull, r"if dock is not None and edge_mode:\n\s+_wire_round_edge\(dock\)\n\s+mark_edge_pull\(dock\)")
        host = _source("Gui", "options_host.py")
        start = host.index("    def stay_on_result(")
        stay = host[start:host.index("    def reopen(", start)]
        guard = stay.index("rearms_after_commit(dock)")
        self.assertLess(guard, stay.index("_reselect("))
        self.assertIn("clearSelection()", stay[guard:stay.index("_reselect(")])


class _Doc:
    def __init__(self, name):
        self.Name = self.Label = name
        self.FileName, self.Partial = "C:/w/%s.foamcad" % name, False
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class _Obj:
    def __init__(self, doc, name, typeid="Part::Feature", **values):
        self.Document, self.Name, self.Label, self.TypeId = doc, name, name, typeid
        doc.Objects.append(self)
        for key, value in values.items():
            setattr(self, key, value)


class ViewPicksOnComponents(unittest.TestCase):
    """BUG-3687 / BUG-3863: a view pick reaches the pick box resolved into the part's own file."""

    def setUp(self):
        self.asm, self.part = _Doc("A1"), _Doc("M9")
        self.body = _Obj(self.part, "Body", "PartDesign::Body")
        self.chamfer = _Obj(self.part, "Chamfer")
        self.assembly = _Obj(self.asm, "Assembly", "Assembly::AssemblyObject")
        self.hinge = _Obj(self.asm, "Hinge", "App::Link", LinkedObject=self.body)
        self.housing = _Obj(self.asm, "Housing")
        with patch_modules({"FoamApp": types.SimpleNamespace(ActiveDocument=self.asm),
                            "FoamGui": types.SimpleNamespace()}):
            sys.modules.pop("Gui.open_part", None)
            self.op = importlib.import_module("Gui.open_part")

    def _entry(self, obj, *subs):
        return types.SimpleNamespace(Object=obj, SubElementNames=subs)

    def test_a_face_picked_through_the_assembly_names_the_component(self):
        entries = [self._entry(self.assembly, "Hinge.Body.Chamfer.Face3")]
        self.assertEqual(self.op.component_pick(self.asm, "M9", "Chamfer", "Face3", entries), "Hinge.Face3")
        self.assertEqual(self.op.component_pick(self.asm, "M9", "Chamfer", "", entries), "Hinge")

    def test_a_face_picked_on_the_link_itself_names_the_component(self):
        entries = [self._entry(self.hinge, "Face3")]
        self.assertEqual(self.op.component_pick(self.asm, "M9", "Body", "Face3", entries), "Hinge.Face3")

    def test_a_pick_of_this_document_is_left_alone(self):
        entries = [self._entry(self.housing, "Face1")]
        self.assertIsNone(self.op.component_pick(self.asm, "A1", "Housing", "Face1", entries))
        self.assertIsNone(self.op.component_pick(self.asm, "M9", "Other", "Face1", entries))
        self.assertIsNone(self.op.component_pick(None, "M9", "Chamfer", "Face1", entries))

    def test_an_unarmed_pick_box_gets_the_component(self):
        """A form's empty pick box takes a view pick from the resolved selection stamp (BUG-2448 route)."""
        entries = [self._entry(self.assembly, "Hinge.Body.Chamfer.Face3"), self._entry(self.housing, "Face1")]
        stamp = (("M9", "Chamfer", ("Face3",)), ("A1", "Housing", ("Face1",)))
        with patch_modules({"Gui.open_part": self.op}):
            self.assertEqual(options_host.view_refs(stamp, self.asm, entries), ["Hinge.Face3", "Housing.Face1"])
            self.assertEqual(options_host.view_refs(stamp, None, entries), ["Chamfer.Face3", "Housing.Face1"])
        host = _source("Gui", "options_host.py")
        take = host[host.index("    def take_unarmed_pick("):]
        self.assertIn("view_refs(current, document)", take[:take.index("        if route == \"none\":")])

    def test_the_bodies_slot_lists_the_component(self):
        """The Clearance/Interference Bodies slot takes 'Hinge.Face3' as the body Hinge."""
        from Gui import pick_list

        model = pick_list.PickList([pick_list.Slot("bodies", "Bodies", ("Body",), whole=True)])
        model.add("Hinge.Face3")
        model.add("Housing.Face1")
        self.assertEqual(model.refs("bodies"), ["Hinge", "Housing"])

    def test_the_pick_session_and_the_bodies_field_translate(self):
        session = _function(_source("Gui", "pick_list.py"), "PickSession")
        self.assertIn("component_pick(FoamApp.ActiveDocument, doc, obj, sub, entries)", session)
        self.assertEqual(session.count("convert(component(doc, obj, sub) or"), 2)
        field = _function(_source("Gui", "commands_gp7.py"), "_bodies_field")
        self.assertIn("component_base({\"targets\": names}, FoamApp.ActiveDocument", field)
        self.assertIn('getSelectionEx("", 0)', field)


class ScaleTakesAPickedCoordinateSystem(unittest.TestCase):
    """BUG-4090."""

    def _split(self):
        text = _source("Gui", "commands_solid_features.py")
        tree = ast.parse(text)
        namespace = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and node.targets[0].id in ("SCALE_FRAME_TYPES", "SCALE_DATUM_TYPES"):
                exec(ast.get_source_segment(text, node), namespace)  # noqa: S102 - our own source
        exec(_function(text, "scale_split"), namespace)  # noqa: S102 - our own source
        return namespace["scale_split"]

    def test_an_axis_or_plane_picked_in_the_view_is_its_coordinate_system(self):
        doc = _Doc("D")
        box = _Obj(doc, "K01_box", "Part::Box")
        lcs = _Obj(doc, "LCS45", "Part::LocalCoordinateSystem")
        axis = _Obj(doc, "X_Axis003", "App::Line", InList=[lcs])
        plane = _Obj(doc, "XY_Plane003", "App::Plane", InList=[lcs])
        origin_axis = _Obj(doc, "X_Axis", "App::Line", InList=[_Obj(doc, "Origin", "App::Origin")])
        split = self._split()
        self.assertEqual(split([box, axis]), (["LCS45"], ["K01_box"]))
        self.assertEqual(split([box, plane, lcs]), (["LCS45"], ["K01_box"]))
        self.assertEqual(split([box, origin_axis]), ([], ["K01_box"]))
        self.assertEqual(split([lcs, box]), (["LCS45"], ["K01_box"]))
        self.assertIn("frames, targets = scale_split(selection)", _source("Gui", "commands_solid_features.py"))

    def test_cad_scale_refuses_datum_geometry_as_a_target(self):
        from foamcad.cad import scale_feature
        from foamcad.cad.handlers import GeometryError

        doc = _Doc("D")
        _Obj(doc, "X_Axis003", "App::Line", Shape=types.SimpleNamespace(isNull=lambda: False))
        ctx = types.SimpleNamespace(document=doc, command=types.SimpleNamespace(
            command_id="CAD.SCALE", params={"target": ["X_Axis003"]}))
        with self.assertRaises(GeometryError) as caught:
            scale_feature._targets(ctx)
        self.assertIn("datum geometry", str(caught.exception))


class PreferencesUnitSystemReachesTheDocument(unittest.TestCase):
    """BUG-3650: saving General applies a newly chosen unit system to the open document (status-bar menu route)."""

    def test_the_general_page_sets_the_documents_unit_system(self):
        page = _MODULE.parents[1] / "Gui" / "PreferencePages" / "DlgSettingsGeneral.cpp"
        if not page.exists():
            self.skipTest("the core source is not next to this copy (a build tree)")
        text = page.read_text(encoding="utf-8")
        body = text[text.index("void DlgSettingsGeneral::saveUnitSystemSettings()"):]
        body = body[:body.index("\n}\n") + 3]
        self.assertLess(body.index("previousSchema = "), body.index('SetInt("UserSchema"'))
        branch = body[body.index("getActiveDocument()"):]
        self.assertIn("chosen != previousSchema", branch)
        self.assertLess(branch.index("getMainWindow()->setUserSchema(chosen)"),
                        branch.index("UnitsApi::setSchema(doc->UnitSystem.getValue())"))

    def test_the_chip_names_the_schema_in_force(self):
        chip = _source("Gui", "statusbar.py")
        self.assertIn("Units.getSchema()", chip)
        self.assertIn("FoamGui.showPreferences(group, index)", chip)
        # BUG-3628: the focus waits for the shown combo (the first tick came before the dialog was up)
        opener = _function(chip, "open_units_preferences")
        self.assertIn("box is not None and box.isVisible()", opener)
        self.assertIn("QtCore.QTimer.singleShot(50, lambda: focus(tries - 1))", opener)
        self.assertIn("UNITS_PREFERENCES_PAGE = (\"General\", 0, \"comboBox_UnitSystem\")", chip)


if __name__ == "__main__":
    unittest.main()
