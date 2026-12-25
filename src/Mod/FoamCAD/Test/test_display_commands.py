# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-049: Delete, Show/Hide/Isolate, Appearance and Make Component call
their facade operations from the GUI (plain CPython, FoamCAD faked)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)

with _STUBS:
    from Gui import commands_display as display  # noqa: E402
    from Gui import native_tasks, ribbon_spec, toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

FACADE_OPS = ("CAD.DELETE", "CAD.VISIBILITY.SET", "CAD.APPEARANCE.SET", "CAD.COMPONENT.CREATE")

#: StdWorkbench::setupContextMenu("Tree") for a selection (src/Gui/Workbench.cpp),
#: which PythonWorkbench::setupContextMenu also runs for every FoamCAD workspace.
STOCK_TREE_MENU = (
    "Std_ToggleFreeze", "Separator",
    "Std_Placement", "Std_ToggleVisibility", "Std_ShowSelection", "Std_HideSelection",
    "Std_ToggleSelectability", "Std_TreeSelectAllInstances", "Separator",
    "Std_SetMaterial", "Std_SetAppearance",  # added by the Material module's manipulator
    "Std_RandomColor", "Std_ToggleTransparency", "Separator",
    "Std_Cut", "Std_Copy", "Std_Paste", "Std_Delete", "Std_SendToPythonConsole", "Separator",
)


class _Obj:
    def __init__(self, name, type_id="Part::Feature", *, shape=True, group=False,
                 parent=None, color=(0.8, 0.8, 0.8), transparency=0):
        self.Name = self.Label = name
        self.TypeId = type_id
        if shape:
            self.Shape = object()
        self._group = group
        self._parent = parent
        self.ViewObject = types.SimpleNamespace(ShapeColor=color, Transparency=transparency)

    def hasExtension(self, name):  # noqa: N802 - FoamCAD API
        return self._group and name == "App::GroupExtension"

    def getParentGeoFeatureGroup(self):  # noqa: N802 - FoamCAD API
        return self._parent


class _Doc:
    Name = "Doc"

    def __init__(self, *objects):
        self.Objects = list(objects)

    def getObject(self, name):  # noqa: N802 - FoamCAD API
        return next((o for o in self.Objects if o.Name == name), None)


class _Env:
    """Fake FoamApp/FoamGui with a selection, an edit state and a command log."""

    def __init__(self, *selected, in_edit=False, doc=None):
        self.doc = doc or _Doc(*selected)
        self.selected = list(selected)
        self.ran, self.invoked = [], []
        self.result = types.SimpleNamespace(succeeded=True)
        env = self
        selection = types.SimpleNamespace(
            getSelectionEx=lambda *_: [types.SimpleNamespace(Object=o) for o in env.selected],
            getSelection=lambda *_: list(env.selected),
            clearSelection=lambda: env.selected.clear(),
            addSelection=lambda obj: env.selected.append(obj))
        self.app = types.SimpleNamespace(ActiveDocument=self.doc)
        self.gui = types.SimpleNamespace(
            Selection=selection,
            ActiveDocument=types.SimpleNamespace(getInEdit=lambda: object() if in_edit else None),
            runCommand=lambda name: env.ran.append((name, [o.Name for o in env.selected])))

    def invoke(self, command_id, **params):
        self.invoked.append((command_id, params))
        return self.result

    def __enter__(self):
        self._patches = [patch.object(display, "FoamApp", self.app),
                         patch.object(display, "FoamGui", self.gui),
                         patch.object(display, "_invoke", self.invoke),
                         # P7-NAT: Std_Delete goes through the broker; its own tests cover the brokered path
                         patch.object(native_tasks, "FoamApp", self.app),
                         patch.object(native_tasks, "FoamGui", self.gui),
                         patch.dict("os.environ", {"FOAMCAD_NATIVE_TASKS": "0"}),
                         # PLAN-019 P3: converted sites hand their follow-up to `then`
                         patch.object(display, "_invoke_then",
                                      lambda cid, then, **p: (lambda r: (then(r), r)[1])(display._invoke(cid, **p)))]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


class GraphClosesWithDocument(unittest.TestCase):  # D-B088-3
    def test_only_the_closed_documents_graphs(self):
        graphs = [("plate", "g1"), ("duct", "g2"), ("plate", "g3")]
        self.assertEqual(display.graphs_to_close(graphs, "plate"), ["g1", "g3"])
        self.assertEqual(display.graphs_to_close(graphs, "other"), [])


class CutTests(unittest.TestCase):
    """BUG-352: Std_Cut is dead in the 3D view; Cut is copy, then CAD.DELETE."""

    def test_cut_copies_then_deletes_through_the_facade(self):
        box = _Obj("Box")
        order = []
        with _Env(box) as env:
            env.gui.runCommand = lambda name: order.append(name)
            invoke = env.invoke
            env.invoke = lambda cid, **kw: (order.append(cid), invoke(cid, **kw))[1]
            with patch.object(display, "_invoke", env.invoke):
                display.Cut().Activated()
        self.assertEqual(order, ["Std_Copy", "CAD.DELETE"])

    def test_cut_needs_a_selection_and_not_edit_mode(self):
        for selected, in_edit, expected in (((), False, False), (("Box",), False, True),
                                            (("Box",), True, False)):
            with _Env(*[_Obj(n) for n in selected], in_edit=in_edit) as env:
                env.gui.Selection.hasSelection = lambda *_: bool(env.selected)
                self.assertEqual(display.Cut().IsActive(), expected, (selected, in_edit))

    def test_cut_is_registered_and_the_ribbon_uses_it(self):
        self.assertIs(display.COMMANDS["FoamCAD_CutToClipboard"], display.Cut)
        # FoamCAD_Cut is the exact boolean Cut; the clipboard Cut must not shadow it.
        self.assertNotIn("FoamCAD_Cut", display.COMMANDS)
        actions = {b.action for tab in ribbon_spec.RIBBON_SPEC for g in tab.groups for b in g.buttons}
        self.assertIn("FoamCAD_CutToClipboard", actions)
        self.assertNotIn("Std_Cut", actions)


class CutSubElementTests(unittest.TestCase):
    """BUG-390: Cut with a face selected deleted the whole body."""

    def _face_env(self):
        box = _Obj("Box")
        env = _Env(box)
        env.gui.Selection.getSelectionEx = lambda *_: [
            types.SimpleNamespace(Object=box, SubElementNames=("Face6",))]
        env.gui.Selection.hasSelection = lambda *_: True
        return env

    def test_cut_with_a_face_selected_copies_and_deletes_nothing(self):
        warnings = []
        with self._face_env() as env, patch.object(
                display, "user_warning", lambda text: warnings.append(text)):
            display.Cut().Activated()
        self.assertEqual(env.ran, [])
        self.assertEqual(env.invoked, [])
        self.assertTrue(warnings and "Cut" in warnings[0] and "whole" in warnings[0], warnings)

    def test_cut_of_whole_bodies_still_works(self):
        with _Env(_Obj("Box")) as env:
            env.gui.Selection.getSelectionEx = lambda *_: [
                types.SimpleNamespace(Object=env.selected[0], SubElementNames=())]
            display.Cut().Activated()
        self.assertEqual(env.invoked, [("CAD.DELETE", {"objects": ["Box"], "operands": True})])


class DeleteSubElementTests(unittest.TestCase):
    """BUG-480: Delete with a face or edge selected deleted the whole body."""

    def _env(self, *entries):
        objs = [o for o, _ in entries]
        env = _Env(*objs)
        env.gui.Selection.getSelectionEx = lambda *_: [
            types.SimpleNamespace(Object=o, SubElementNames=tuple(subs)) for o, subs in entries]
        env.gui.Selection.hasSelection = lambda *_: True
        return env

    def _run(self, cls, *entries):
        warnings = []
        with self._env(*entries) as env, patch.object(
                display, "user_warning", lambda text: warnings.append(text)):
            cls().Activated()
        return env, warnings

    def test_face_pick_routes_to_fill_one_facade_call(self):
        for cls in (display.Delete, display.DeleteWithHistory):
            env, warnings = self._run(cls, (_Obj("Box"), ("Face6", "Face2")))
            self.assertEqual(env.invoked, [("DIRECT.FILL.FACE_SET",
                                            {"base": "Box", "faces": [6, 2]})])
            self.assertEqual(env.ran, [])

    def test_edge_pick_refuses_and_deletes_nothing(self):
        env, warnings = self._run(display.Delete, (_Obj("Box"), ("Edge3",)))
        self.assertEqual((env.invoked, env.ran), ([], []))
        self.assertTrue(warnings and "Delete" in warnings[0] and "whole body" in warnings[0])

    def test_mixed_selection_refuses_nothing_deleted(self):
        env, warnings = self._run(display.Delete, (_Obj("A"), ()), (_Obj("B"), ("Face1",)))
        self.assertEqual((env.invoked, env.ran), ([], []))
        self.assertTrue(warnings)

    def test_faces_of_two_bodies_refuse(self):
        env, warnings = self._run(display.Delete, (_Obj("A"), ("Face1",)), (_Obj("B"), ("Face1",)))
        self.assertEqual((env.invoked, env.ran), ([], []))
        self.assertTrue(warnings)

    def test_whole_bodies_still_delete(self):
        env, warnings = self._run(display.Delete, (_Obj("Box"), ()))
        self.assertEqual(env.invoked, [("CAD.DELETE", {"objects": ["Box"]})])

    def test_in_edit_stays_native(self):
        box = _Obj("Box")
        env = self._env((box, ("Face1",)))
        env.gui.ActiveDocument = types.SimpleNamespace(getInEdit=lambda: object())
        with env:
            display.Delete().Activated()
        self.assertEqual(env.ran[0][0], "Std_Delete")
        self.assertEqual(env.invoked, [])


class FacadeDeletableTests(unittest.TestCase):
    def test_bodies_are_facade_deletes_containers_are_native(self):
        body = _Obj("Box")
        self.assertTrue(display.facade_deletable(body))
        for obj in (_Obj("Folder", "App::DocumentObjectGroup", group=True),
                    _Obj("Asm", "Assembly::AssemblyObject"),
                    _Obj("Link", "App::Link"),
                    _Obj("Body", "PartDesign::Body"),
                    _Obj("X_Axis", "App::Line", parent=_Obj("Body", "PartDesign::Body")),
                    _Obj("Annot", "App::FeaturePython", shape=False)):
            self.assertFalse(display.facade_deletable(obj), obj.Name)

    def test_body_members_are_facade_deletes(self):
        """BUG-2487: a feature, sketch or axis binder inside a Body goes through CAD.DELETE, not Std_Delete."""
        body = _Obj("Body", "PartDesign::Body")
        for obj in (_Obj("Rev", "PartDesign::Revolution", parent=body),
                    _Obj("Sketch", "Sketcher::SketchObject", parent=body),
                    _Obj("RevAxisBinder", "PartDesign::SubShapeBinder", parent=body)):
            self.assertTrue(display.facade_deletable(obj), obj.Name)

    def test_delete_routes_a_body_feature_to_cad_delete(self):
        rev = _Obj("Rev", "PartDesign::Revolution", parent=_Obj("Body", "PartDesign::Body"))
        with _Env(rev) as env:
            env.doc.Objects.remove(rev)  # the facade deleted it
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("CAD.DELETE", {"objects": ["Rev"]})])
        self.assertEqual(env.ran, [])


class DeleteTests(unittest.TestCase):
    def test_delete_sends_bodies_to_cad_delete_and_containers_to_std_delete(self):
        box, folder = _Obj("Box"), _Obj("Folder", "App::DocumentObjectGroup", group=True)
        with _Env(box, folder) as env:
            env.doc.Objects.remove(box)  # the facade deleted it
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("CAD.DELETE", {"objects": ["Box"]})])
        self.assertEqual(env.ran, [("Std_Delete", ["Folder"])])

    def test_delete_with_history_passes_operands(self):
        with _Env(_Obj("Cut")) as env:
            display.DeleteWithHistory().Activated()
        self.assertEqual(env.invoked, [("CAD.DELETE", {"objects": ["Cut"], "operands": True})])

    def test_refused_delete_leaves_native_part_alone(self):
        with _Env(_Obj("Box"), _Obj("F", "App::DocumentObjectGroup", group=True)) as env:
            env.result = types.SimpleNamespace(succeeded=False)
            display.Delete().Activated()
        self.assertEqual(env.ran, [])

    def test_drawing_objects_go_to_drawing_delete(self):  # PLAN-021 A5-28
        box, view = _Obj("Box"), _Obj("View", "TechDraw::DrawViewPart", shape=False)
        dim = _Obj("Dimension", "TechDraw::DrawViewDimension", shape=False)
        with _Env(box, view, dim) as env:
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("DRAWING.DELETE", {"objects": ["View", "Dimension"]}),
                                       ("CAD.DELETE", {"objects": ["Box"]})])
        self.assertEqual(env.ran, [])  # nothing on a sheet goes to Std_Delete
        with _Env(view) as env:
            env.result = types.SimpleNamespace(succeeded=False)
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("DRAWING.DELETE", {"objects": ["View"]})])  # refused: stops there

    def test_in_edit_delete_is_native(self):
        with _Env(_Obj("Box"), in_edit=True) as env:
            display.Delete().Activated()
        self.assertEqual(env.invoked, [])
        self.assertEqual(env.ran, [("Std_Delete", ["Box"])])


class VisibilityAppearanceComponentTests(unittest.TestCase):
    def test_show_and_hide_call_visibility_set(self):
        with _Env(_Obj("A"), _Obj("B")) as env:
            display.HideSelection().Activated()
            display.ShowSelection().Activated()
        self.assertEqual(env.invoked, [
            ("CAD.VISIBILITY.SET", {"objects": ["A", "B"], "visible": False}),
            ("CAD.VISIBILITY.SET", {"objects": ["A", "B"], "visible": True})])

    def test_appearance_offers_current_colour_and_transparency_and_sends_both(self):
        asked = []

        def ask(color, transparency, preview=None, then=None):  # A4-15: the answer arrives through then
            asked.append((color, transparency))
            then(("#00ff00", 40))

        with _Env(_Obj("A", color=(1.0, 0.0, 0.0), transparency=25)) as env, \
                patch.object(display, "_ask_appearance", ask):
            display.Appearance().Activated()
        self.assertEqual(asked, [((1.0, 0.0, 0.0), 25)])
        self.assertEqual(env.invoked, [("CAD.APPEARANCE.SET",
                                        {"objects": ["A"], "color": "#00ff00", "transparency": 40})])

    def test_appearance_sends_the_material_edge_and_face_choices(self):
        """D8 (UX-7): material, edge style and the picked faces reach CAD.APPEARANCE.SET;
        a colour the form left as it was does not override the material's."""

        def ask(color, transparency, preview=None, then=None):
            display._EXTRAS.update(material="Glass", edge_color="#112233", line_width=2.0, faces=[2])
            then(("#ff0000", 25))

        with _Env(_Obj("A", color=(1.0, 0.0, 0.0), transparency=25)) as env,                 patch.object(display, "_ask_appearance", ask):
            display.Appearance().Activated()
        self.assertEqual(env.invoked, [("CAD.APPEARANCE.SET", {
            "objects": ["A"], "material": "Glass", "edge_color": "#112233", "line_width": 2.0,
            "faces": [2]})])

    def test_appearance_sends_and_previews_only_what_was_set(self):
        """BUG-4755: an untouched colour or transparency (None) stays each body's own."""
        for answer, sent in (((None, None), {"line_width": 4.0}), (("#0000ff", None), {"color": "#0000ff"}),
                             ((None, 60), {"transparency": 60})):
            bodies = [_Obj("A", color=(1.0, 0.0, 0.0), transparency=25), _Obj("B", color=(0.0, 1.0, 0.0))]
            seen = []

            def ask(color, transparency, preview=None, then=None):
                preview(*answer)
                seen.extend((b.ViewObject.ShapeColor, b.ViewObject.Transparency) for b in bodies)
                if answer == (None, None):
                    display._EXTRAS.update(line_width=4.0, faces=[1])
                then(answer)

            with _Env(*bodies) as env, patch.object(display, "_ask_appearance", ask):
                display.Appearance().Activated()
            self.assertEqual(env.invoked, [("CAD.APPEARANCE.SET", dict({"objects": ["A", "B"]}, **sent))])
            own = [((1.0, 0.0, 0.0), 25), ((0.0, 1.0, 0.0), 0)]
            self.assertEqual(seen, [((0.0, 0.0, 1.0) if answer[0] else c, t if answer[1] is None else 60)
                                    for c, t in own])

    def test_appearance_nothing_set_sends_nothing(self):
        def ask(color, transparency, preview=None, then=None):
            then((None, None))

        with _Env(_Obj("A")) as env, patch.object(display, "_ask_appearance", ask):
            display.Appearance().Activated()
        self.assertEqual(env.invoked, [])

    def test_default_look_then_a_colour_keeps_the_colour(self):
        """BUG-4794: the colour set after Default look goes with it; the default colour itself is not repeated."""
        from foamcad.cad import assembly_operations
        for colour, sent in (("#c94a3d", {"color": "#c94a3d"}), ("#808080", {})):
            def ask(_color, transparency, preview=None, then=None):
                display._EXTRAS.update(default_look=True)
                then((colour, 0))

            with _Env(_Obj("A", color=(1.0, 0.0, 0.0))) as env, patch.object(display, "_ask_appearance", ask), \
                    patch.object(assembly_operations, "_default_shape_color", lambda: (128 / 255,) * 3):
                display.Appearance().Activated()
            self.assertEqual(env.invoked, [("CAD.APPEARANCE.SET", dict({"objects": ["A"], "default_look": True},
                                                                       **sent))])

    def test_appearance_previews_live_and_restores_the_view(self):
        """ISSUE-39: the form previews on the bodies (through a folder); the
        view returns to its colour on cancel and on OK the facade sets it."""
        body = _Obj("A", color=(1.0, 0.0, 0.0), transparency=25)
        folder = _Obj("F", "App::DocumentObjectGroup", group=True, shape=False)
        folder.ViewObject = types.SimpleNamespace()  # a folder shows no colour
        folder.Group = [body]
        seen = []

        def ask(color, transparency, preview=None, then=None):
            preview("#0000ff", 60)
            seen.append((body.ViewObject.ShapeColor, body.ViewObject.Transparency))
            then(answer)

        for answer in (None, ("#0000ff", 60)):
            with _Env(folder) as env, patch.object(display, "_ask_appearance", ask):
                display.Appearance().Activated()
            self.assertEqual((body.ViewObject.ShapeColor, body.ViewObject.Transparency),
                             ((1.0, 0.0, 0.0), 25))
        self.assertEqual(seen, [((0.0, 0.0, 1.0), 60)] * 2)
        self.assertEqual(env.invoked, [("CAD.APPEARANCE.SET",
                                        {"objects": ["F"], "color": "#0000ff", "transparency": 60})])

    def test_move_to_top_level_sends_only_objects_in_a_folder(self):
        loose, filed = _Obj("Loose"), _Obj("Filed")
        folder = _Obj("F", "App::DocumentObjectGroup", group=True, shape=False)
        folder.isDerivedFrom = lambda kind: kind == "App::DocumentObjectGroup"
        folder.Group = [filed]
        filed.InList = [folder]
        with _Env(loose) as env:
            self.assertFalse(display.MoveToTopLevel().IsActive())
        with _Env(loose, filed) as env:
            self.assertTrue(display.MoveToTopLevel().IsActive())
            display.MoveToTopLevel().Activated()
        self.assertEqual(env.invoked, [("CAD.GROUP.ASSIGN", {"group": "/", "objects": ["Filed"]})])
        self.assertIn({"insert": "FoamCAD_MoveToTopLevel", "menuItem": "Std_Cut"},
                      display._TreeMenu().modifyContextMenu("Tree"))

    def test_cancelled_appearance_changes_nothing(self):
        with _Env(_Obj("A")) as env, patch.object(display, "_ask_appearance", lambda *_, **__: None):
            display.Appearance().Activated()
        self.assertEqual(env.invoked, [])

    def test_make_component_proposes_a_free_name_and_uses_the_answer(self):
        offered = []
        taken = _Obj("Component")
        with _Env(_Obj("A"), doc=None) as env, patch.object(
                display, "_ask_label", lambda default: offered.append(default) or "Fan unit"):
            env.doc.Objects.append(taken)
            display.MakeComponent().Activated()
        self.assertEqual(offered, ["Component 2"])
        self.assertEqual(env.invoked, [("CAD.COMPONENT.CREATE",
                                        {"objects": ["A"], "label": "Fan unit"})])


    def test_make_component_form_sends_label_and_name(self):  # PLAN-024 BUG-2988
        self.assertEqual(display.component_params({"label": " Fan unit ", "name": ""}, ["A"]),
                         {"objects": ["A"], "label": "Fan unit"})
        self.assertEqual(display.component_params({"label": "Fan", "name": "Fan_1"}, ["A"]),
                         {"objects": ["A"], "label": "Fan", "name": "Fan_1"})
        with self.assertRaisesRegex(ValueError, "label"):
            display.component_params({"label": " "}, ["A"])
        with self.assertRaisesRegex(ValueError, "not a valid name"):
            display.component_params({"label": "Fan", "name": "Fan unit"}, ["A"])
        opened = []
        with _Env(_Obj("A"), doc=None) as env, patch.object(display, "_component_form",
                                                             lambda default, objects, assembly=None: opened.append(
                                                                 (default, objects))):
            display.MakeComponent().Activated()
        self.assertEqual(opened, [("Component", ["A"])])  # the real seam opens the form, nothing runs yet
        self.assertEqual(env.invoked, [])


class MaterialPanelTests(unittest.TestCase):
    """BUG-3251 (owner decision 2026-11-20): the tree's Material entry opens a FoamCAD form that commits
    CAD.MATERIAL.SET (Std_SetMaterial's task panel wrote ShapeMaterial outside the facade, with no undo step)."""

    def test_card_choices_by_name_and_shared_names_told_apart(self):
        choices = display.card_choices([("u-steel-1", "Steel-Generic"), ("aaaaaaaa-1", "Default"),
                                        ("bbbbbbbb-2", "Default"), ("u-abs", "ABS-Generic"), ("u-none", "")])
        self.assertEqual(list(choices), ["ABS-Generic", "Default (aaaaaaaa)", "Default (bbbbbbbb)", "Steel-Generic"])
        self.assertEqual(choices["Steel-Generic"], "u-steel-1")

    def test_form_values_become_the_facade_request(self):
        choices = {"Steel-Generic": "u-steel-1"}
        self.assertEqual(display.material_params({"material": "Steel-Generic"}, ["Box"], choices),
                         {"objects": ["Box"], "material": "u-steel-1"})
        with self.assertRaises(ValueError) as caught:  # refused with a reason, nothing sent
            display.material_params({"material": "Unobtainium"}, ["Box"], choices)
        self.assertIn("Unobtainium", str(caught.exception))
        self.assertIn("not a material card", str(caught.exception))

    def test_the_command_opens_the_form_on_the_selection_with_its_current_card(self):
        box = _Obj("Box")
        box.ShapeMaterial = types.SimpleNamespace(UUID="u-steel-1", Name="Steel-Generic")
        opened = []
        with _Env(box, _Obj("Cyl")) as env, patch.object(display, "_material_form",
                                                         lambda objects, current: opened.append((objects, current))):
            display.SetMaterial().Activated()
        self.assertEqual(opened, [(["Box", "Cyl"], "u-steel-1")])
        self.assertEqual(env.invoked, [])  # Done commits, not the click on the entry
        self.assertIs(display.COMMANDS["FoamCAD_SetMaterial"], display.SetMaterial)
        self.assertEqual(display.SetMaterial.operation_id, "CAD.MATERIAL.SET")
        from Gui import icon_map
        self.assertTrue(icon_map.ICON_MAP[display.SetMaterial.icon_key].endswith("/Material_Edit.svg"))

    def test_the_tree_offers_ours_in_place_of_std_set_material(self):
        entries = display._TreeMenu().modifyContextMenu("Tree")
        self.assertIn({"insert": "FoamCAD_SetMaterial", "menuItem": "Std_RandomColor"}, entries)
        self.assertIn({"remove": "Std_SetMaterial"}, entries)
        for names in (("FoamCAD_SetMaterial", "Std_SetMaterial", "Std_RandomColor"),
                      ("Std_SetMaterial", "FoamCAD_SetMaterial", "Std_RandomColor")):  # either manipulator first
            menu = _Menu(*names)
            self.assertTrue(display.drop_stock_appearance(menu))
            self.assertEqual([a.objectName() for a in menu.actions()], ["FoamCAD_SetMaterial", "Std_RandomColor"])


class _Action:
    def __init__(self, name):
        self._name = name

    def objectName(self):  # noqa: N802 - Qt API
        return self._name


class _Menu:
    def __init__(self, *names):
        self.items = [_Action(n) for n in names]

    def actions(self):
        return list(self.items)

    def removeAction(self, action):  # noqa: N802 - Qt API
        self.items.remove(action)


class ReachabilityTests(unittest.TestCase):
    def test_every_op_has_a_ribbon_control_bound_to_a_registered_command(self):
        from Gui import commands_ux

        registered = {**display.COMMANDS, **commands_ux.COMMANDS}
        for op in FACADE_OPS:
            actions = {b.action for _t, _g, b in ribbon_spec.iter_buttons() if b.facade == op}
            self.assertTrue(actions, op)
            for action in actions:
                self.assertIn(action, registered, (op, action))
                self.assertEqual(registered[action].operation_id, op)

    def test_tree_menu_routes_delete_show_hide_through_the_facade(self):
        entries = display._TreeMenu().modifyContextMenu("Tree")
        removed = {e["remove"] for e in entries if "remove" in e}
        inserted = {e["insert"] for e in entries if "insert" in e}
        self.assertEqual(removed, {"Std_Delete", "Std_ShowObjects", "Std_ShowSelection",
                                   "Std_HideSelection", "Std_Cut", "Std_SetAppearance", "Std_Paste",
                                   "Std_TreeSelectAllInstances", "Std_SetMaterial",  # BUG-3251
                                   "Std_ToggleVisibility", "Std_ToggleSelectability",  # BUG-2950/2951
                                   "Std_ToggleFreeze",  # BUG-2956
                                   "Std_Copy"})  # M7 D-B051-1: FoamCAD Copy, no dependency dialog
        self.assertLessEqual({"FoamCAD_Delete", "FoamCAD_ShowSelection", "FoamCAD_HideSelection",
                              "FoamCAD_IsolateSelection", "FoamCAD_Appearance",
                              "FoamCAD_MakeComponent", "FoamCAD_ShowAll",
                              "FoamCAD_ToggleVisibility", "FoamCAD_ToggleSelectability", "FoamCAD_Copy"}, inserted)
        # every insert lands before an item that is removed after it, not after
        order = [e.get("insert") or e.get("remove") for e in entries]
        for entry in entries:
            if "insert" in entry and entry["menuItem"] in removed:
                self.assertLess(order.index(entry["insert"]), order.index(entry["menuItem"]))
        self.assertEqual(display._TreeMenu().modifyContextMenu("View"), [])

    def test_tree_menu_carries_the_history_rows_before_cut_is_replaced(self):
        """BUG-2955 r2: one manipulator inserts the history rows (Insert Feature Here...) on Std_Cut before removing
        it; a manipulator of their own, anchored on FoamCAD_CutToClipboard, lost them when it ran first."""
        from Gui import commands_history as history
        entries = display._TreeMenu().modifyContextMenu("Tree")
        order = [e.get("insert") or e.get("remove") for e in entries]
        for name in history._ENTRIES:
            self.assertIn({"insert": name, "menuItem": "Std_Cut"}, entries)
            self.assertLess(order.index(name), order.index("Std_Cut"))
        self.assertIn("FoamCAD_InsertAtBar", order)
        self.assertEqual([e["menuItem"] for e in history._HistoryTreeMenu().modifyContextMenu("Tree")],
                         ["Std_Cut"] * len(history._ENTRIES))

    def test_foamcad_workspace_tree_menu_ends_up_with_the_facade_routes(self):
        """FoamCAD's manipulator applied to the stock entries a FoamCAD workspace offers."""
        menu = list(STOCK_TREE_MENU)
        for entry in display._TreeMenu().modifyContextMenu("Tree"):
            if "insert" in entry and entry["menuItem"] in menu:
                menu.insert(menu.index(entry["menuItem"]), entry["insert"])
            elif "remove" in entry and entry["remove"] in menu:
                menu.remove(entry["remove"])
        for name in ("FoamCAD_ShowSelection", "FoamCAD_HideSelection", "FoamCAD_IsolateSelection",
                     "FoamCAD_Appearance", "FoamCAD_MakeComponent", "FoamCAD_Delete",
                     "FoamCAD_DeleteWithHistory", "FoamCAD_SetMaterial"):
            self.assertEqual(menu.count(name), 1, name)
        for name in ("Std_Delete", "Std_ShowSelection", "Std_HideSelection", "Std_SetAppearance"):
            self.assertNotIn(name, menu)  # BUG-1236: one Appearance entry, ours
        self.assertNotIn("Std_SetMaterial", menu)  # BUG-3251: one Material entry, ours (CAD.MATERIAL.SET)
        self.assertLess(menu.index("FoamCAD_ShowSelection"), menu.index("FoamCAD_HideSelection"))
        self.assertLess(menu.index("FoamCAD_HideSelection"), menu.index("FoamCAD_IsolateSelection"))
        self.assertEqual(menu.index("FoamCAD_Delete") + 1, menu.index("FoamCAD_DeleteWithHistory"))

    def test_tree_menu_select_all_instances_is_ours(self):  # BUG-2953
        menu = list(STOCK_TREE_MENU)
        for entry in display._TreeMenu().modifyContextMenu("Tree"):
            if "insert" in entry and entry["menuItem"] in menu:
                menu.insert(menu.index(entry["menuItem"]), entry["insert"])
            elif "remove" in entry and entry["remove"] in menu:
                menu.remove(entry["remove"])
        self.assertNotIn("Std_TreeSelectAllInstances", menu)
        self.assertEqual(menu.count("FoamCAD_SelectAllInstances"), 1)
        self.assertIs(display.COMMANDS["FoamCAD_SelectAllInstances"], display.SelectAllInstances)

    def test_select_all_instances_fills_the_selection(self):  # BUG-2953
        bolt = _Obj("Bolt")
        rows = [{"object": "Bolt", "top": "Bolt", "subname": ""},
                {"object": "Link1", "top": "Assembly", "subname": "Link1."}]
        added = []
        with _Env(bolt) as env, patch("foamcad.cad.instances.instances", lambda doc, obj: rows),                 patch.object(display, "user_message", lambda *_: None):
            env.gui.Selection.addSelection = lambda *args: added.append(args)
            display.SelectAllInstances().Activated()
        self.assertEqual(added, [("Doc", "Bolt", ""), ("Doc", "Assembly", "Link1.")])

    def test_keys_route_hide_and_delete_through_the_facade(self):
        self.assertEqual(toolmode.TOOL_KEYS["H"], "FoamCAD_HideSelection")
        self.assertEqual(toolmode.TOOL_KEYS["I"], "FoamCAD_IsolateSelection")
        self.assertEqual(toolmode.DELETE_KEY_COMMAND, "FoamCAD_Delete")
        self.assertEqual(toolmode.DELETE_WITH_HISTORY_KEY_COMMAND, "FoamCAD_DeleteWithHistory")


class _Receipt:
    """A scheduler receipt still in flight; `land()` finishes it the way the scheduler does (callbacks first)."""

    def __init__(self, command_id, undo, name):
        self.command = types.SimpleNamespace(command_id=command_id)
        self.done, self._callbacks, self._undo, self._name = False, [], undo, name

    def add_done_callback(self, fn):
        if self.done:
            fn(self)
        else:
            self._callbacks.append(fn)

    def land(self, commit=True):
        if commit:
            self._undo.append(self._name)
        self.done = True
        for fn in self._callbacks:
            fn(self)


class PasteOrderTests(unittest.TestCase):
    """PERF r7 (BUG-2597): a Paste right after Cut lands after the Cut's delete, so undo keeps the user's order."""

    def setUp(self):
        from Gui import options_host

        self.undo, self.turns, self.flight, self.warned = [], [], [], []
        display._PASTES.clear()
        self._patches = [
            patch.object(display, "_in_flight", lambda _doc: [r for r in self.flight if not r.done]),
            patch.object(display, "_later", self.turns.append),
            patch.object(display, "_clipboard_snapshot", lambda: "clip"),
            patch.object(display, "_paste_clipboard", lambda clip: self.undo.append("Paste")),
            patch.object(display, "user_message", lambda *_: None),
            patch.object(display, "user_warning", self.warned.append),
            patch.object(options_host, "_find", lambda: None)]
        for p in self._patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self._patches])
        self.addCleanup(display._PASTES.clear)

    def run_turns(self):
        while self.turns:
            self.turns.pop(0)()

    def test_paste_with_nothing_running_pastes_at_once(self):
        with _Env(_Obj("A")):
            display.Paste().Activated()
        self.assertEqual(self.undo, ["Paste"])
        self.assertEqual(display._PASTES, [])

    def test_paste_right_after_cut_lands_after_the_delete(self):
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        with _Env(_Obj("A")):
            display.Paste().Activated()
            self.assertEqual(self.undo, [], "the Paste ran before the Cut's delete landed")
            delete.land()
            self.assertEqual(self.undo, ["FoamCAD: Delete"], "the Paste runs on a later turn, after `then`")
            self.run_turns()
        self.assertEqual(self.undo, ["FoamCAD: Delete", "Paste"])

    def test_two_pastes_keep_their_order_behind_the_delete(self):
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        with _Env(_Obj("A")):
            display.Paste().Activated()
            later = _Receipt("CAD.PULL", self.undo, "Pull")  # asked for after the first Paste
            self.flight.append(later)
            display.Paste().Activated()
            delete.land()
            self.run_turns()
            self.assertEqual(self.undo, ["FoamCAD: Delete", "Paste"])
            later.land()
            self.run_turns()
        self.assertEqual(self.undo, ["FoamCAD: Delete", "Paste", "Pull", "Paste"])

    def test_a_paste_waits_behind_an_earlier_waiting_paste(self):
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        with _Env(_Obj("A")):
            display.Paste().Activated()
            self.flight.clear()  # nothing else running for the second one
            display.Paste().Activated()
            self.assertEqual(self.undo, [])
            delete.land()
            self.run_turns()
        self.assertEqual(self.undo, ["FoamCAD: Delete", "Paste", "Paste"])

    def test_a_refused_or_cancelled_delete_still_lets_the_paste_run(self):
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        with _Env(_Obj("A")):
            display.Paste().Activated()
            delete.land(commit=False)
            self.run_turns()
        self.assertEqual(self.undo, ["Paste"])

    def test_a_paste_for_a_document_no_longer_active_says_so(self):
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        with _Env(_Obj("A")) as env:
            display.Paste().Activated()
            env.app.ActiveDocument = types.SimpleNamespace(Name="Other")
            delete.land()
            self.run_turns()
        self.assertEqual(self.undo, ["FoamCAD: Delete"])
        self.assertTrue(self.warned and "no longer the active document" in self.warned[0])

    def settling_form(self, answers):
        from Gui import options_host

        asked = []

        def settle():
            asked.append(len(self.undo))
            return answers.pop(0) if answers else False

        form = types.SimpleNamespace(_foamcad_settle=settle)
        return patch.object(options_host, "_find", lambda: form), asked

    def test_the_paste_waits_for_the_open_form_to_take_in_the_delete(self):
        """BUG-3282 (lane D run 7): Move left open on the cut body re-found, closed and re-armed (90-270 ms) inside
        Std_Paste's turn; the Paste now asks the form first and runs on a turn after it has settled."""
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        found, asked = self.settling_form([True, True, False])
        with _Env(_Obj("A")), found:
            display.Paste().Activated()
            delete.land()
            self.turns.pop(0)()
            self.assertEqual(self.undo, ["FoamCAD: Delete"], "the Paste ran while the form was still re-finding")
            self.run_turns()
        self.assertEqual(self.undo, ["FoamCAD: Delete", "Paste"])
        self.assertEqual(asked, [1, 1, 1])  # asked on three turns, all before the Paste

    def test_a_form_that_never_settles_holds_the_paste_a_bounded_number_of_turns(self):
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        self.flight.append(delete)
        found, asked = self.settling_form([True] * 1000)
        with _Env(_Obj("A")), found:
            display.Paste().Activated()
            delete.land()
            self.run_turns()
        self.assertEqual(self.undo, ["FoamCAD: Delete", "Paste"])
        self.assertEqual(len(asked), display.SETTLE_TURNS)

    def test_the_form_settles_by_its_own_context_check(self):
        text = (MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        body = text[text.index("    def settle():"):text.index("    dock._foamcad_settle = settle")]
        self.assertIn("if not closed[0] and not committing[0]:\n            check_context()", body)
        self.assertIn("return not closed[0] and committing[0]", body)

    def test_in_flight_skips_a_recompute_and_finished_receipts(self):
        import Gui

        recompute = _Receipt("DOC.RECOMPUTE", self.undo, "-")
        delete = _Receipt("CAD.DELETE", self.undo, "FoamCAD: Delete")
        landed = _Receipt("CAD.PULL", self.undo, "Pull")
        landed.done = True
        fake = types.SimpleNamespace(in_flight=lambda name: [recompute, delete, landed] if name == "Doc" else [])
        self._patches.pop(0).stop()
        with patch_modules({"Gui.job_host": fake}), patch.object(Gui, "job_host", fake, create=True):
            self.assertEqual(display._in_flight("Doc"), [delete])
            self.assertEqual(display._in_flight("Else"), [])


class PastedBodyTests(unittest.TestCase):
    """PLAN-027 D12 (BUG-3862). GUI replay: copy a body, Paste: it is selected, Move opens, the overlap is said."""

    class _Body(_Obj):
        def __init__(self, name, at, parents=()):
            super().__init__(name)
            self.InList = list(parents)
            self.Label = name
            box = types.SimpleNamespace(at=at, intersect=lambda other: abs(other.at - at) < 1)
            self.Shape = types.SimpleNamespace(Solids=[1], BoundBox=box)

        def isDerivedFrom(self, kind):  # noqa: N802 - FoamCAD API
            return False

    def paste(self, *pasted, tool="", armed=None):
        from Gui import options_host

        said, source = [], self._Body("Source", 0)
        with _Env(source) as env, patch.object(options_host, "active_tool", lambda: tool),                 patch.object(options_host, "_find", lambda: None),                 patch.object(toolmode, "armed", lambda: armed), patch.object(display, "user_message", said.append),                 patch.object(display, "_later", lambda fn: fn()),                 patch.object(display, "_paste_clipboard", lambda clip: env.doc.Objects.extend(pasted)):
            env.doc.Objects = list(env.doc.Objects)
            display._paste_into(env.doc, None)
            return env.ran, [o.Name for o in env.selected], said

    def test_the_body_is_selected_with_the_move_handles_and_the_overlap_is_said(self):
        ran, selected, said = self.paste(self._Body("Copy", 0))
        self.assertEqual(selected, ["Copy"])
        self.assertEqual(ran, [("FoamCAD_DirectMoveBody", ["Copy"])])
        self.assertIn("overlaps Source", said[0])

    def test_a_body_clear_of_the_rest_says_nothing(self):
        ran, _selected, said = self.paste(self._Body("Copy", 50))
        self.assertEqual(([r[0] for r in ran], said), (["FoamCAD_DirectMoveBody"], []))

    def test_operands_of_the_pasted_body_are_not_selected(self):
        result = self._Body("Cut", 0)
        ran, selected, _said = self.paste(result, self._Body("Tool", 0, [result]))
        self.assertEqual(selected, ["Cut"])

    def test_several_bodies_are_selected_only(self):
        ran, selected, _said = self.paste(self._Body("A", 0), self._Body("B", 0))
        self.assertEqual((ran, selected), ([], ["A", "B"]))

    def test_an_open_tool_keeps_its_picks(self):
        for state in ({"tool": "Pull"}, {"armed": types.SimpleNamespace(tool_id="Offset")}):
            self.assertEqual(self.paste(self._Body("Copy", 0), **state)[:2], ([], ["Source"]))


class PasteTurnTests(unittest.TestCase):
    """BUG-3282: Cut then Paste on the pavilion had GUI turns of 0.6-1.3 s after the Paste: Move's form was built by
    an armed Move's refire on the pick and again by Move Body in the same turn. Now Move opens two turns after the
    selection, and not a second time when the pick already opened it. The paste's recompute landing after that Move
    opened made it open again (BUG-3237); it is now the form's model."""

    _Body = PastedBodyTests._Body

    def setUp(self):
        from Gui import job_host, options_host

        self.turns, self.held, self.form, self.flight = [], [], [None], []
        self.env = _Env(self._Body("Source", 0))
        self.env.doc.Objects = list(self.env.doc.Objects)
        self.copy = self._Body("Copy", 0)
        for p in (patch.object(options_host, "active_tool", lambda: "Move" if self.form[0] else ""),
                  patch.object(options_host, "_find", lambda: self.form[0]),
                  patch.object(toolmode, "armed", lambda: None),
                  patch.object(display, "user_message", lambda *_: None),
                  patch.object(display, "_later", self.turns.append),
                  patch.object(display, "_hold_paste_move", lambda *a: self.held.append(a)),
                  patch.object(job_host, "in_flight", lambda _name: list(self.flight)),
                  patch.object(display, "_paste_clipboard", lambda clip: self.env.doc.Objects.append(self.copy))):
            p.start()
            self.addCleanup(p.stop)
        self.env.__enter__()
        self.addCleanup(self.env.__exit__)

    def turn(self):
        self.turns.pop(0)()

    def run_turns(self):
        while self.turns:
            self.turn()

    def selected(self):
        return [o.Name for o in self.env.selected]

    def test_selection_and_move_are_on_separate_turns(self):
        display._paste_into(self.env.doc, None)
        self.turn()  # the turn after the Paste: the pick
        self.assertEqual((self.selected(), self.env.ran), (["Copy"], []))
        self.assertEqual(len(self.turns), 1)
        self.turn()  # the next: the status bar refreshes for the pick, Move waits
        self.assertEqual(self.env.ran, [])
        self.turn()  # then Move
        self.assertEqual(self.env.ran, [("FoamCAD_DirectMoveBody", ["Copy"])])
        self.assertEqual(self.held[0][1], ["Copy"])

    def test_an_armed_move_that_opened_on_the_pick_is_not_opened_again(self):
        opened = object()
        self.env.gui.Selection.addSelection = lambda obj: (self.env.selected.append(obj),
                                                           self.form.__setitem__(0, opened))
        display._paste_into(self.env.doc, None)
        self.run_turns()
        self.assertEqual(self.env.ran, [])
        self.assertIs(self.held[0][4], opened)  # the paste's Move is still the one an undo ends (BUG-4280)

    def test_an_old_move_form_does_not_stand_in_for_the_new_one(self):
        self.form[0] = object()  # Move left open on the body pasted before
        display._paste_into(self.env.doc, None)
        self.run_turns()
        self.assertEqual(self.env.ran, [("FoamCAD_DirectMoveBody", ["Copy"])])

    def test_the_old_move_opened_again_on_the_paste_is_not_built_again(self):
        self.form[0] = object()  # Move left open on the cut body
        display._paste_into(self.env.doc, None)
        reopened = self.form[0] = object()  # BUG-3237: the paste changed the model under it, it opened again
        self.run_turns()
        self.assertEqual(self.env.ran, [])
        self.assertIs(self.held[0][4], reopened)

    def test_a_pick_made_in_between_gets_no_move(self):
        display._paste_into(self.env.doc, None)
        self.turn()
        self.env.selected[:] = [self.env.doc.Objects[0]]
        self.run_turns()
        self.assertEqual((self.env.ran, self.held), ([], []))

    def paste_with_recompute_running(self):
        from foamcad.sched.tasks import Receipt

        rebased, form, recompute = [], types.SimpleNamespace(), Receipt(None)
        form._foamcad_rebase = lambda: rebased.append(self.form[0] is form)
        self.flight[:] = [recompute]
        self.env.gui.Selection.addSelection = lambda obj: (self.env.selected.append(obj),
                                                           self.form.__setitem__(0, form))
        display._paste_into(self.env.doc, None)
        self.run_turns()
        return rebased, recompute

    def test_the_pick_and_move_wait_for_the_paste_recompute_to_land(self):
        """BUG-3282 (lane D run 7): they were built beside the recompute's worker (GIL turns) and its landing; now
        on turns after it, so the form opens on the landed model and needs no rebase (BUG-3237)."""
        rebased, recompute = self.paste_with_recompute_running()
        self.assertEqual((self.selected(), self.env.ran, self.form[0]), (["Source"], [], None))  # untouched
        recompute._finish("succeeded")
        self.run_turns()
        self.assertEqual(self.selected(), ["Copy"])
        self.assertEqual(rebased, [])  # opened after the landing: nothing to take in

    def test_a_move_opened_while_another_job_runs_takes_its_landing_as_its_model(self):
        from foamcad.sched.tasks import Receipt

        display._paste_into(self.env.doc, None)
        self.turn()  # the pick, nothing in flight
        rebased, form, job = [], types.SimpleNamespace(), Receipt(None)
        form._foamcad_rebase = lambda: rebased.append(self.form[0] is form)
        self.flight[:] = [job]  # started between the pick and the Move turn
        self.env.gui.runCommand = lambda name: (self.env.ran.append(name), self.form.__setitem__(0, form))
        self.run_turns()
        job._finish("succeeded")
        self.assertEqual(rebased, [True])

    def test_the_form_takes_the_model_only_with_nothing_edited(self):
        text = (MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        body = text[text.index("    def rebase(own=False):"):text.index("    dock._foamcad_rebase = rebase")]
        # M7 D-B075-8: ``own`` (a commit the form's own header button made) is the one exception
        self.assertIn("not committing[0] and (own or (not changed_fields() and not listed_picks(dock)))", body)
        self.assertIn("baseline_stamp = model_stamp(document)", body)


class PasteEntryPointTests(unittest.TestCase):
    """The ribbon, Ctrl+V and the tree menu all reach FoamCAD_Paste, not the stock Std_Paste."""

    def test_ribbon_paste_is_foamcad_paste(self):
        actions = {b.action for _t, g, b in ribbon_spec.iter_buttons() if b.label == "Paste" and g.label == "Editing"}
        self.assertEqual(actions, {"FoamCAD_Paste"})
        self.assertIs(display.COMMANDS["FoamCAD_Paste"], display.Paste)

    def test_tree_menu_replaces_std_paste(self):
        menu = list(STOCK_TREE_MENU)
        for entry in display._TreeMenu().modifyContextMenu("Tree"):
            if "insert" in entry and entry["menuItem"] in menu:
                menu.insert(menu.index(entry["menuItem"]), entry["insert"])
            elif "remove" in entry and entry["remove"] in menu:
                menu.remove(entry["remove"])
        self.assertNotIn("Std_Paste", menu)
        self.assertEqual(menu.count("FoamCAD_Paste"), 1)
        self.assertLess(menu.index("FoamCAD_CutToClipboard"), menu.index("FoamCAD_Paste"))
        self.assertEqual(menu.count("Std_DuplicateSelection"), 1)  # BUG-3877

    def test_ribbon_has_the_stock_duplicate_next_to_copy(self):  # BUG-3877
        labels = [b.action for _t, g, b in ribbon_spec.iter_buttons() if g.label == "Editing"]
        self.assertEqual(labels.index("Std_DuplicateSelection"), labels.index("FoamCAD_Copy") + 1)

    def test_ctrl_v_moves_from_std_paste_to_foamcad_paste(self):
        claimed = []
        with patch.object(display, "_claim_shortcut", lambda *a: claimed.append(a)):
            display.claim_paste_shortcut()
        self.assertEqual(claimed, [("Std_Paste", "Ctrl+V", "Paste", "FoamCADPasteShortcut",
                                    display._paste_from_shortcut)])

    def test_copy_takes_the_bodies_a_pick_is_built_from_without_the_dialog(self):
        """BUG-3708: Ctrl+C opened the stock Object selection dialog for a body with hidden operands."""
        base, pull = _Obj("Box"), _Obj("PullResult")
        env = _Env(pull, doc=_Doc(base, pull))
        base.Document = pull.Document = env.doc
        env.app.getDependentObjects = lambda objs: [base] + list(objs)
        env.gui.Selection.removeSelection = env.selected.remove
        with env:
            display.copy_with_dependencies()
        self.assertEqual(env.ran, [("Std_Copy", ["PullResult", "Box"])])
        self.assertEqual([o.Name for o in env.selected], ["PullResult"], "the selection is put back")
        claimed = []
        with patch.object(display, "_claim_shortcut", lambda *a: claimed.append(a)):
            display.claim_copy_shortcut()
        self.assertEqual(claimed[0][:4], ("Std_Copy", "Ctrl+C", "Copy", "FoamCADCopyShortcut"))

    def test_copy_in_an_edit_leaves_the_edit_selection_alone(self):
        """PLAN-027 INT2: NS's BUG-3708 copy added the pick's dependencies to the selection even while a sketch was
        being edited (Cut refuses edit mode); in an edit the stock copy runs on the selection as it is."""
        base, sketch = _Obj("Box"), _Obj("Sketch")
        env = _Env(sketch, in_edit=True, doc=_Doc(base, sketch))
        base.Document = sketch.Document = env.doc
        env.app.getDependentObjects = lambda objs: [base] + list(objs)
        env.gui.Selection.removeSelection = env.selected.remove
        with env:
            display.copy_with_dependencies()
        self.assertEqual(env.ran, [("Std_Copy", ["Sketch"])])
        self.assertEqual([o.Name for o in env.selected], ["Sketch"])

    def test_ctrl_v_requests_a_paste_of_the_active_document(self):
        asked = []
        with _Env(_Obj("A")), patch.object(display, "_stock_paste_enabled", lambda: True), \
                patch.object(display, "request_paste", asked.append):
            display._paste_from_shortcut()
        self.assertEqual(asked, ["Doc"])


class OccurrenceCopyKeysTests(unittest.TestCase):
    """PLAN-035 A1: Ctrl+C / Ctrl+V on assembly occurrences copy them and paste them linked; the stock copy of a
    link pasted nothing. Any other selection keeps FoamCAD Copy / Paste."""

    def setUp(self):
        assembly = _Obj("Assembly", "Assembly::AssemblyObject", shape=False)
        assembly.isDerivedFrom = lambda kind: kind == "Assembly::AssemblyObject"
        self.links = [_Obj(name, "App::Link") for name in ("BoxALink", "BoxBLink")]
        for link in self.links:
            link.InList = [assembly]
        self.clipboard = []
        fake = types.ModuleType("Gui.commands_assembly")
        fake._CLIPBOARD = self.clipboard
        fake.identity = lambda obj: ("Doc", obj.Name)
        import Gui  # noqa: PLC0415
        self._patches = [patch_modules({"Gui.commands_assembly": fake}),
                         patch.object(Gui, "commands_assembly", fake, create=True),
                         patch.dict(display._LAST_COPY, {"occurrences": False})]
        for item in self._patches:
            item.start()

    def tearDown(self):
        for item in reversed(self._patches):
            item.stop()

    def _env(self, *selected, copies=True):
        env = _Env(*selected)
        ran = env.gui.runCommand

        def run(name):
            ran(name)
            if name == "FoamCAD_AssemblyCopy" and copies:
                self.clipboard[:] = [("Doc", obj.Name) for obj in env.selected]
        env.gui.runCommand = run
        return env

    def test_ctrl_c_then_ctrl_v_on_occurrences_is_a_linked_paste(self):
        asked = []
        env = self._env(*self.links)
        with env, patch.object(display, "_stock_paste_enabled", lambda: True), \
                patch.object(display, "request_paste", asked.append):
            display._copy_from_shortcut()
            display._paste_from_shortcut()
        self.assertEqual([name for name, _sel in env.ran], ["FoamCAD_AssemblyCopy", "FoamCAD_AssemblyPasteLinked"])
        self.assertEqual(asked, [], "the stock paste is not asked for")

    def test_the_paste_command_pastes_copied_occurrences_linked(self):
        """BUG-4750: ribbon and tree Paste take what Copy occurrences copied, like Ctrl+V."""
        asked = []
        with self._env(*self.links) as env, patch.object(display, "_stock_paste_enabled", lambda: False), \
                patch.object(display, "request_paste", asked.append):
            self.assertFalse(display.Paste().IsActive())
            display._LAST_COPY["occurrences"] = True
            self.assertTrue(display.Paste().IsActive())
            display.Paste().Activated()
        self.assertEqual([name for name, _sel in env.ran], ["FoamCAD_AssemblyPasteLinked"])
        self.assertEqual(asked, [])

    def test_a_body_keeps_foamcad_copy_and_paste(self):
        asked = []
        body = _Obj("Body")
        env = self._env(body)
        with env, patch.object(display, "_stock_paste_enabled", lambda: True), \
                patch.object(display, "request_paste", asked.append):
            display._copy_from_shortcut()
            display._paste_from_shortcut()
        self.assertEqual(env.ran, [("FoamCAD_Copy", ["Body"])])
        self.assertEqual(asked, ["Doc"])

    def test_a_link_outside_an_assembly_and_a_mixed_selection_keep_foamcad_copy(self):
        loose = _Obj("LooseLink", "App::Link")
        for picked in ([loose], [self.links[0], _Obj("Body")]):
            env = self._env(*picked)
            with env:
                display._copy_from_shortcut()
            self.assertEqual([name for name, _sel in env.ran], ["FoamCAD_Copy"], picked)
            self.assertFalse(display._LAST_COPY["occurrences"])

    def test_a_refused_occurrence_copy_does_not_arm_the_paste(self):
        """Occurrences of two assemblies: Copy assembly occurrences says why and copies nothing."""
        env = self._env(*self.links, copies=False)
        with env:
            display._copy_from_shortcut()
        self.assertFalse(display._LAST_COPY["occurrences"])

    def test_a_later_body_copy_takes_ctrl_v_back(self):
        env = self._env(*self.links)
        env.app.getDependentObjects = lambda objs: list(objs)
        with env:
            display._copy_from_shortcut()
            self.assertTrue(display._LAST_COPY["occurrences"])
            display.copy_with_dependencies()  # Copy / Cut of the ribbon, the tree menu or Ctrl+C on a body
        self.assertFalse(display._LAST_COPY["occurrences"])


if __name__ == "__main__":
    unittest.main()
