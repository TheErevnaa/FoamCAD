# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 6 lane 6-ABD: the pure parts of the wave 6 message, ribbon and undo rows.

BUG-2761  Agent wording (``sides=[a, b]``, ``CAD.SKETCH.CREATE with support=``, ``given: [...]``) is said for the form.
BUG-2834  Every ribbon facade is a declared op, a query or a capability row (UI.MODE.3D is one).
BUG-2835  A lone sketch pockets the solid it belongs to.
BUG-2838  An edge or vertex pick in a face tool says "pick faces, not edges or vertices".
BUG-2842  The DRAFT.MODIFY capability text names every action the handler takes.
BUG-2843  A Corner Trim that succeeded is a message, not an error.
BUG-2845  Export DXF is off (with a reason) without a sketch.
BUG-2846  A Sketcher tool off while its sketch is in edit asks for geometry, not "enter sketch edit".
BUG-2847  A snap toggle off because Snap Lock is off says so.
BUG-2848  New Sketch names a curved face and why it cannot carry the sketch.
BUG-2850  Simplify's "nothing to change" on a NURBS body says it does not convert spline faces.
BUG-2851  Advanced (Repair) declares no op; it only opens its menu.
BUG-2852  Surface from Curves declares no single op; its MCP route says which ops it picks from.
BUG-2853  Split Region does not warn that the new region claims faces the source names.
BUG-2854  A Remap that changes nothing leaves no Undo step (no revision).
BUG-2864  Assembly and drawing commands are off (with a reason) without an assembly or a sheet.
BUG-2872  Drawing exports are read-only operations (no Undo step).
BUG-2875  The Defeature count follows a change of the selected objects.

The live halves are ``w6abd_rows_p24_gui_check.py``. Runs without FoamCAD.
"""

from __future__ import annotations

import ast
import csv
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_GUI = types.ModuleType("FoamGui")
# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from foamcad.cad.draft_2d import MODIFY_ACTIONS  # noqa: E402
    from foamcad.facade.dispatch import EXTERNAL_EXPORT_PREFIXES, READ_ONLY_OPERATIONS  # noqa: E402
    from foamcad.facade.params import DECLARED  # noqa: E402
    from foamcad.query import QUERIES  # noqa: E402
    from Gui import commands as base  # noqa: E402
    from Gui import commands_assembly, commands_drawing, panel_document, result_text, ribbon  # noqa: E402
    from Gui.ribbon_spec import iter_buttons  # noqa: E402
    from test_reconcile_membership import _Shaped  # noqa: E402
    from foamcad.facade import LifecycleState  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_MATRIX = _MODULE / "Resources" / "capability-assurance-matrix.csv"


def _matrix():
    with _MATRIX.open(encoding="utf-8") as handle:
        return {row["operation_id"]: row for row in csv.DictReader(handle)}


def _button(action):
    return next(button for _tab, _group, button in iter_buttons() if button.action == action)


class SpecTruth(unittest.TestCase):
    def test_bug2834_every_ribbon_facade_exists(self):
        rows = _matrix()
        unknown = sorted({(b.action, b.facade) for _t, _g, b in iter_buttons() if b.facade
                          and b.facade not in DECLARED and b.facade not in QUERIES and b.facade not in rows})
        self.assertEqual(unknown, [])
        self.assertIn("UI.MODE.3D", rows, "3D Mode's facade is a capability row (human_decision UI mode)")

    def test_bug2851_advanced_declares_no_op(self):
        self.assertEqual(_button("FoamCAD_RepairAdvanced").facade, "")
        self.assertEqual(_button("FoamCAD_NamedRegionsPanel").facade, "")

    def test_bug2852_surface_from_curves_declares_no_single_op(self):
        self.assertEqual(_button("FoamCAD_SurfaceFromCurves").facade, "")
        import test_mcp_coverage  # noqa: PLC0415

        kind, target, note = test_mcp_coverage.MCP_ROUTES["FoamCAD_SurfaceFromCurves"]
        self.assertEqual((kind, target), ("equivalent_op", "CAD.LOFT"))
        for op in ("CAD.SWEEP", "CAD.SURFACE.FILL", "CAD.SURFACE.NETWORK"):
            self.assertIn(op, note)
        self.assertIn("FoamCAD_RepairAdvanced", test_mcp_coverage.EXCLUDED)


class DraftModifyText(unittest.TestCase):
    WORDS = {"move": "Moves", "rotate": "rotates", "scale": "scales", "offset": "offsets", "mirror": "mirrors",
             "clone": "clones", "array_ortho": "orthogonal", "array_polar": "polar", "array_path": "path",
             "array_point": "point arrays", "fillet": "fillets", "join": "joins", "upgrade": "upgrades",
             "downgrade": "downgrades", "trim_extend": "trims or extends", "stretch": "stretches",
             "split": "splits"}

    def test_bug2842_capability_text_names_every_action(self):
        text = _matrix()["DRAFT.MODIFY"]["known_limitations"]
        self.assertEqual(set(self.WORDS), set(MODIFY_ACTIONS), "a new action needs its word here")
        for action, word in self.WORDS.items():
            self.assertIn(word, text, action)
        self.assertNotIn("stay interactive", text)


class CornerTrimMessage(unittest.TestCase):
    def _run(self, result, text):
        commands_mod = types.ModuleType("Gui.commands")
        commands_mod._FoamCADCommand = type("_FoamCADCommand", (), {})
        statusbar = types.ModuleType("Gui.statusbar")
        statusbar.user_error, statusbar.user_message = mock.MagicMock(), mock.MagicMock()
        fillet = types.ModuleType("Gui.sketch_fillet")
        fillet.sketch_in_edit = lambda: object()
        tools = types.ModuleType("Gui.sketch_tools")
        tools.corner_trim = lambda _sketch, then: then(result, text)
        with patch_modules({"Gui.commands": commands_mod, "Gui.statusbar": statusbar, "Gui.sketch_fillet": fillet,
                            "Gui.sketch_tools": tools}):
            sys.modules.pop("Gui.commands_sketch", None)
            module = importlib.import_module("Gui.commands_sketch")
            sys.modules.pop("Gui.commands_sketch", None)
            module.SketchCornerTrim().Activated()
        return statusbar

    def test_bug2843_success_is_a_message(self):
        bar = self._run(types.SimpleNamespace(succeeded=True), "joined the two lines at their corner")
        bar.user_message.assert_called_once()
        bar.user_error.assert_not_called()

    def test_refusal_stays_an_error(self):
        bar = self._run(types.SimpleNamespace(succeeded=False), "refused: no corner")
        bar.user_error.assert_called_once()
        bar.user_message.assert_not_called()
        bar = self._run(None, "Corner Trim: pick exactly two lines")
        bar.user_error.assert_called_once()


class FaceToolWording(unittest.TestCase):
    def test_bug2838_edges_and_vertices_are_named(self):
        self.assertEqual(base.no_face_reason(["Edge3"]), "pick faces, not edges or vertices")
        self.assertEqual(base.no_face_reason(["Vertex1", "Edge2"]), "pick faces, not edges or vertices")
        self.assertEqual(base.no_face_reason([]), "select faces, not the whole object")


class FacadeWording(unittest.TestCase):
    def test_bug2761_missing_option(self):
        text = "CAD.PATTERN.DRIVEN needs reference when driver is 'curve'; given: ['base', 'count', 'driver', 'name']"
        self.assertEqual(result_text.facade_text(text), "fill in reference when driver is 'curve' first")

    def test_bug2761_profile_is_a_solid(self):
        text = ("CAD.PAD: profile 'Box' is a Part::Box, not a sketch, so it cannot go into a PartDesign Body. To work "
                "on a face of that solid, draw a sketch on the face (CAD.SKETCH.CREATE with support= and "
                "support_face=) and pass the sketch as profile=; to push or pull the face itself use "
                "DIRECT.PULL.PLANAR.")
        shown = result_text.facade_text(text)
        self.assertNotIn("support=", shown)
        self.assertNotIn("profile=", shown)
        self.assertIn("'Box' is a solid, not a sketch", shown)

    def test_bug2761_full_round_sides(self):
        text = "face 3 has 4 neighbouring faces; name the two it rounds between as sides=[a, b]"
        shown = result_text.facade_text(text)
        self.assertNotIn("sides=", shown)
        self.assertIn("pick the two side faces", shown)


class RibbonReasons(unittest.TestCase):
    def test_bug2846_sketch_in_edit_asks_for_geometry(self):
        edited = types.SimpleNamespace(Object=types.SimpleNamespace(TypeId="Sketcher::SketchObject"))
        gui_doc = types.SimpleNamespace(getInEdit=lambda: edited)
        with mock.patch.object(ribbon, "_has_active_document", return_value=True), \
                mock.patch.object(ribbon.FoamGui, "activeDocument", lambda: gui_doc, create=True):
            self.assertEqual(ribbon._table_reason("Sketcher_Offset"), "select the sketch geometry it acts on first")
            self.assertEqual(ribbon._table_reason("Sketcher_LeaveSketch"),
                             "you are not editing a sketch - enter sketch edit first")  # its own entry stays

    def test_not_in_edit_keeps_enter_sketch_edit(self):
        with mock.patch.object(ribbon, "_has_active_document", return_value=True), \
                mock.patch.object(ribbon.FoamGui, "activeDocument", lambda: None, create=True):
            self.assertIn("enter sketch edit first", ribbon._table_reason("Sketcher_Offset"))

    def test_bug2847_snap_lock_off(self):
        with mock.patch.object(ribbon.FoamGui, "Snapper", types.SimpleNamespace(active_snaps=["Endpoint"]),
                               create=True):
            self.assertEqual(ribbon._unavailable_reason("Draft_Snap_Endpoint"),
                             "Snap Lock is off; turn Snap Lock on first")
            self.assertIsNone(ribbon._snap_reason("Draft_Snap_Lock"))
        with mock.patch.object(ribbon.FoamGui, "Snapper", types.SimpleNamespace(active_snaps=["Lock"]),
                               create=True):
            self.assertIsNone(ribbon._snap_reason("Draft_Snap_Endpoint"))

    def test_bug2845_2864_commands_say_why(self):
        for name in ("FoamCAD_ExportDxf", "FoamCAD_AssemblyMate", "FoamCAD_DrawingExportPdf",
                     "FoamCAD_DynamicGrid", "FoamCAD_TurntableLive", "FoamCAD_PairsPanel",  # BUG-4783
                     "FoamCAD_CfdDataPanel"):
            self.assertIsNotNone(ribbon._own_command(name), name)


class _Doc:
    def __init__(self, *types_):
        self.types = types_

    def findObjects(self, type_id):
        return [t for t in self.types if t == type_id]


class Gating(unittest.TestCase):
    def test_bug2864_assembly_commands_need_an_assembly(self):
        mate = commands_assembly.AssemblyGround()
        with mock.patch.object(commands_assembly.FoamApp, "ActiveDocument", _Doc("Part::Box"), create=True):
            self.assertIn("create an assembly first", mate.unavailable_reason())
            self.assertEqual(commands_assembly.AssemblyCreate().unavailable_reason(), "")
            self.assertEqual(commands_assembly.PartProperties().unavailable_reason(), "")
        with mock.patch.object(commands_assembly.FoamApp, "ActiveDocument", _Doc("Assembly::AssemblyObject"),
                               create=True), mock.patch.object(commands_assembly, "_picked_path_objects", lambda: []):
            self.assertEqual(mate.unavailable_reason(), "")

    def test_bug2864_drawing_commands_need_a_sheet(self):
        export = commands_drawing.COMMANDS["FoamCAD_DrawingExportPdf"]()
        with mock.patch.object(_APP, "ActiveDocument", _Doc("Part::Box")):
            self.assertIn("add a drawing sheet first", export.unavailable_reason())
            for free in commands_drawing._SHEET_FREE:
                self.assertFalse(hasattr(commands_drawing.COMMANDS[free], "unavailable_reason"), free)
        with mock.patch.object(_APP, "ActiveDocument", _Doc("TechDraw::DrawPage")):
            self.assertEqual(export.unavailable_reason(), "")

    def test_bug2845_export_dxf_needs_a_sketch(self):
        from Gui import commands_dxf  # noqa: PLC0415

        sketch_mod = types.ModuleType("Gui.commands_sketch")
        sketch_mod.target_sketch = lambda: None
        with patch_modules({"Gui.commands_sketch": sketch_mod}):
            self.assertIn("select a sketch", commands_dxf.ExportDxf().unavailable_reason())
            sketch_mod.target_sketch = lambda: object()
            self.assertEqual(commands_dxf.ExportDxf().unavailable_reason(), "")


class PocketBase(unittest.TestCase):
    def test_bug2835_body_or_attached_solid(self):
        body = types.SimpleNamespace(TypeId="PartDesign::Body")
        in_body = types.SimpleNamespace(getParentGeoFeatureGroup=lambda: body, AttachmentSupport=[])
        self.assertIs(base.pocket_base_for(in_body), body)
        box = types.SimpleNamespace(Shape=types.SimpleNamespace(Solids=[1]))
        on_box = types.SimpleNamespace(getParentGeoFeatureGroup=lambda: None, AttachmentSupport=[(box, ("Face6",))])
        self.assertIs(base.pocket_base_for(on_box), box)
        loose = types.SimpleNamespace(getParentGeoFeatureGroup=lambda: None, AttachmentSupport=[])
        self.assertIsNone(base.pocket_base_for(loose))

    def test_bug3831_a_slot_has_no_tip_angle(self):
        self.assertEqual(base.Hole._type_end_fields("Slot", "Blind"), ("slot_length", "slot_angle", "depth"))
        self.assertIn("tip_angle", base.Hole._type_end_fields("Simple", "Blind"))

    def test_bug3942_only_straight_edges_give_an_axis(self):
        def curve(type_id):
            return types.SimpleNamespace(Curve=types.SimpleNamespace(TypeId=type_id))

        shape = types.SimpleNamespace(getElement={"Edge1": curve("Part::GeomCircle"),
                                                  "Edge2": curve("Part::GeomLine")}.__getitem__)
        document = types.SimpleNamespace(getObject={"Cyl": types.SimpleNamespace(Shape=shape)}.get)
        with mock.patch.object(_APP, "ActiveDocument", document):
            self.assertEqual(base.straight_refs(["Cyl.Edge1", "Cyl.Edge2", "Gone.Edge1", "Cyl.Edge9"]),
                             ("Cyl.Edge2",))

    def test_bug3886_a_loose_sketch_takes_the_one_body_it_touches(self):
        class _Shape:
            Solids = [1]

            def __init__(self, gap):
                self.gap = gap
                self.BoundBox = types.SimpleNamespace(intersect=lambda other: True)

            def distToShape(self, other):  # noqa: N802 - OCC API
                return (self.gap,)

        def body(gap, shown=True):
            return types.SimpleNamespace(TypeId="PartDesign::Body", Visibility=shown, Shape=_Shape(gap))

        def sketch(*bodies):
            return types.SimpleNamespace(Document=types.SimpleNamespace(Objects=bodies), Shape=_Shape(0.0))

        near, far = body(0.0), body(5.0)
        self.assertIs(base.touched_body(sketch(far, near)), near)
        self.assertIsNone(base.touched_body(sketch(far)))
        self.assertIsNone(base.touched_body(sketch(near, body(0.0))), "two bodies: no guess")
        self.assertIsNone(base.touched_body(sketch(body(0.0, shown=False))))


class _Face:
    def __init__(self, planar):
        self.Surface = type("Plane" if planar else "Cylinder", (), {})()


class CurvedSketchFace(unittest.TestCase):
    def test_bug2848_curved_face_is_named(self):
        cyl = types.SimpleNamespace(Name="Cyl")
        entry = types.SimpleNamespace(Object=cyl, SubElementNames=("Face1",), SubObjects=(_Face(False),))
        self.assertEqual(base.curved_face_pick([entry]), "Cyl.Face1")
        flat = types.SimpleNamespace(Object=cyl, SubElementNames=("Face2",), SubObjects=(_Face(True),))
        self.assertEqual(base.curved_face_pick([flat]), "")
        edge = types.SimpleNamespace(Object=cyl, SubElementNames=("Edge1",), SubObjects=())
        self.assertEqual(base.curved_face_pick([edge]), "")
        self.assertIn("is curved", base.CURVED_FACE_TEXT)


class SimplifyNote(unittest.TestCase):
    def test_bug2850_spline_faces_are_named(self):
        from foamcad.prep import handlers as prep  # noqa: PLC0415

        spline = types.SimpleNamespace(Surface=type("BSplineSurface", (), {})())
        plane = types.SimpleNamespace(Surface=type("Plane", (), {})())
        nurbs_box = types.SimpleNamespace(Faces=[spline] * 6)
        self.assertEqual(prep.spline_face_count(nurbs_box), 6)
        self.assertIn("does not turn spline faces into planes", prep._spline_note("PREP.SIMPLIFY", nurbs_box))
        self.assertEqual(prep._spline_note("PREP.SIMPLIFY", types.SimpleNamespace(Faces=[plane] * 6)), "")
        self.assertEqual(prep._spline_note("PREP.MERGE_FACES", nurbs_box), "")
        self.assertIn("NURBS", _matrix()["PREP.SIMPLIFY"]["known_limitations"])


class ReadOnlyOps(unittest.TestCase):
    def test_bug2872_drawing_exports_are_read_only(self):
        for op in ("DRAWING.EXPORT.PDF", "DRAWING.EXPORT.SVG", "DRAWING.EXPORT.DXF", "DRAWING.EXPORT.DWG"):
            self.assertIn(op, READ_ONLY_OPERATIONS)
            self.assertTrue(op.startswith(EXTERNAL_EXPORT_PREFIXES))


class DefeatureCount(unittest.TestCase):
    def test_bug2875_selection_change_restarts_once(self):
        dock = types.SimpleNamespace()
        self.assertTrue(panel_document.defeature_selection_changed(dock, ["Box"]))
        self.assertFalse(panel_document.defeature_selection_changed(dock, ["Box"]))  # a face on the same body
        self.assertTrue(panel_document.defeature_selection_changed(dock, []))
        self.assertTrue(panel_document.defeature_selection_changed(dock, ["Box001", "Box"]))
        self.assertFalse(panel_document.defeature_selection_changed(dock, ["Box", "Box001"]))

    def test_bug2875_panel_installs_the_observer(self):
        source = (_MODULE / "Gui" / "panel_document.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        show = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                    and n.name == "show_defeature_rule_panel")
        calls = {c.func.id for c in ast.walk(show) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
        self.assertIn("_install_panel_observer", calls)


class Regions(_Shaped):
    def test_bug2853_split_does_not_warn_of_a_shared_face(self):
        sem_id = self.create("Caps", self.faces[0:4])
        result = self.run_command("SEM.SURFACE.SPLIT", region=sem_id, members=[self.faces[2]], name="Lid")
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertFalse([w for w in result.warnings if "already name" in w], result.warnings)
        self.assertEqual(self.members(sem_id), ["doc#Block.Face1", "doc#Block.Face2", "doc#Block.Face4"])

    def test_bug2854_remap_with_nothing_to_remap_is_a_read(self):
        self.create("Caps", self.faces[0:2])
        head = self.graph.head
        result = self.run_command("SEM.REMAP", from_revision=str(head))
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(self.graph.head, head, "no revision for a remap that changed nothing")
        self.assertEqual(list(result.semantic_impacts or ()), [])
        self.assertTrue(any("nothing to remap" in w for w in result.warnings), result.warnings)


class StudyRunReceipt(unittest.TestCase):
    def test_bug2877_cancelled_study_with_no_result_resolves(self):
        from foamcad.facade.envelope import LifecycleState  # noqa: PLC0415
        from foamcad.replica.task_study import StudyRun  # noqa: PLC0415
        run = StudyRun.__new__(StudyRun)  # a run cancelled before any chunk result arrived
        run.cancelled, run._stop_reason, run.result, run.finished = True, "", None, True
        result = base.receipt_result(run)
        self.assertEqual(result.status, LifecycleState.CANCELLED)
        self.assertEqual(result.command_id, "PARAM.STUDY.RUN")


if __name__ == "__main__":
    unittest.main()
