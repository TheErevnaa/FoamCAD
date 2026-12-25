# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane C fixes (one class per register row)."""

from __future__ import annotations

import importlib
import math
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _module_stubs import patch_modules  # noqa: E402
from test_p27c_open_part import _Doc, _Obj  # noqa: E402


class ComponentFeaturePick(unittest.TestCase):
    """BUG-3686: an edge picked on a component resolves to the feature that made it ('Chamfer' of M7, the Body's
    tip, or an earlier 'Hole001'), not to the Body the component shows. `component_name` matched only the Body, so
    Pull edge round, Fillet, Chamfer, Fill and Pull up-to sent 'Chamfer' and came back 'No object named Chamfer'
    instead of the D17 refusal with Open Part. The preview path did not map the pick at all."""

    def setUp(self):
        self.asm, self.part = _Doc("A1", "C:/w/A1.foamcad"), _Doc("M7", "C:/w/M7.foamcad")
        self.hole = _Obj(self.part, "Hole001", "PartDesign::Hole")
        self.chamfer = _Obj(self.part, "Chamfer", "PartDesign::Chamfer")
        self.body = _Obj(self.part, "Body", "PartDesign::Body", Tip=self.chamfer, Group=[self.hole, self.chamfer])
        self.other = _Obj(self.part, "Loose", "Part::Feature")
        self.assembly = _Obj(self.asm, "Asm", "Assembly::AssemblyObject")
        self.link = _Obj(self.asm, "Shaft", "App::Link", LinkedObject=self.body)
        self.link.InList = [self.assembly]
        app = types.SimpleNamespace(ActiveDocument=self.asm)
        with patch_modules({"FoamApp": app, "FoamGui": types.SimpleNamespace()}):
            sys.modules.pop("Gui.open_part", None)
            self.op = importlib.import_module("Gui.open_part")

    def entry(self, sub):
        return types.SimpleNamespace(Object=self.assembly, SubElementNames=(sub,))

    def test_tip_feature_of_the_shown_body_names_the_component(self):
        params = {"base": "Chamfer", "edges": [34]}
        self.assertEqual(self.op.component_base(params, self.asm, [self.entry("Shaft.Edge34")])["base"], "Shaft")

    def test_earlier_feature_of_the_body_names_the_component(self):
        params = {"base": "Hole001", "faces": [16]}
        self.assertEqual(self.op.component_base(params, self.asm, [self.entry("Shaft.Face16")])["base"], "Shaft")

    def test_object_outside_the_shown_body_is_left_alone(self):
        params = {"base": "Loose", "faces": [1]}
        self.assertIs(self.op.component_base(params, self.asm, [self.entry("Shaft.Face1")]), params)

    def test_preview_maps_the_pick_like_invoke(self):
        text = (ROOT / "Gui" / "preview.py").read_text(encoding="utf-8")
        show = text[text.index("def show(command_id, params):"):text.index("def show_in_lane(")]
        self.assertIn("component_base(params, document", show)
        self.assertLess(show.index("component_base("), show.index("show_in_lane("))


class TreePickedComponent(unittest.TestCase):
    """BUG-3686 (Suppress component) / BUG-4228 (Edit joint): a component or joint picked in the Structure tree is
    selected as the assembly with a sub-path. `getSelection()` resolves it to the end of the path, for a component
    its part's Body in another file, which no member list holds: Suppress said 'Select the components'."""

    def test_the_path_names_the_component_and_the_joint(self):
        asm_doc, part_doc = _Doc("A1"), _Doc("M7")
        body = _Obj(part_doc, "Body", "PartDesign::Body")
        assembly = _Obj(asm_doc, "Asm", "Assembly::AssemblyObject")
        link = _Obj(asm_doc, "Shaft", "App::Link", LinkedObject=body)
        joints = _Obj(asm_doc, "Joints", "Assembly::JointGroup")
        joint = _Obj(asm_doc, "J2", "App::FeaturePython")
        rows = [types.SimpleNamespace(Object=assembly, SubElementNames=("Shaft.",)),
                types.SimpleNamespace(Object=assembly, SubElementNames=("Joints.J2.",))]
        selection = types.SimpleNamespace(getSelection=lambda: [body, joint],
                                          getSelectionEx=lambda *_a: list(rows))
        gui = types.SimpleNamespace(Selection=selection)
        commands = types.ModuleType("Gui.commands")
        commands._FoamCADCommand, commands.invoke = object, lambda *_a, **_k: None
        with patch_modules({"FoamApp": types.SimpleNamespace(ActiveDocument=asm_doc), "FoamGui": gui,
                            "Gui.commands": commands}):
            for name in ("Gui.commands_assembly", "Gui.open_part"):
                sys.modules.pop(name, None)
            try:
                module = importlib.import_module("Gui.commands_assembly")
                picked = module._picked_path_objects()
            finally:
                for name in ("Gui.commands_assembly", "Gui.open_part"):
                    sys.modules.pop(name, None)
        self.assertIn(link, picked)
        self.assertIn(joint, picked)
        self.assertEqual(picked.count(joint), 1)
        self.assertIn(joints, picked)

    def test_suppress_lightweight_and_joint_commands_read_the_path(self):
        scale = (ROOT / "Gui" / "commands_assembly_scale.py").read_text(encoding="utf-8")
        self.assertEqual(scale.count("_occurrences_in(assembly, _picked_path_objects())"), 2)
        source = (ROOT / "Gui" / "commands_assembly.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("for obj in _picked_path_objects() if is_joint(obj)"), 2)


class ComponentScaleCombine(unittest.TestCase):
    """BUG-3882: Scale and Combine of assembly components built a top-level body outside the assembly and hid the
    components. They now refuse by name with the way to edit the part (D17)."""

    def setUp(self):
        from foamcad.cad import linked_edit
        self.le = linked_edit
        self.asm, self.part = _Doc("A1", "C:/w/A1.foamcad"), _Doc("M7", "C:/w/M7.foamcad")
        self.body = _Obj(self.part, "Body", "PartDesign::Body")
        self.assembly = _Obj(self.asm, "Asm", "Assembly::AssemblyObject")
        self.assembly.isDerivedFrom = lambda name: name == "Assembly::AssemblyObject"
        self.shaft = _Obj(self.asm, "Shaft", "App::Link", LinkedObject=self.body)
        self.shaft.InList = [self.assembly]
        self.loose = _Obj(self.asm, "Box", "Part::Box")

    def test_scale_of_a_component_is_refused_with_open_part(self):
        with self.assertRaises(ValueError) as caught:
            self.le.refuse_components(self.asm, "CAD.SCALE", {"target": ["Box", "Shaft"]})
        text = str(caught.exception)
        self.assertIn("Shaft is a component of Asm; Scale changes bodies", text)
        self.assertIn("Open Part", text)
        self.assertIn("M7.foamcad", text)

    def test_combine_tool_component_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.le.refuse_components(self.asm, "DIRECT.COMBINE.MERGE", {"base": "Box", "tools": ["Shaft"]})
        self.assertIn("Combine changes bodies", str(caught.exception))

    def test_plain_bodies_pass(self):
        self.le.refuse_components(self.asm, "DIRECT.COMBINE.MERGE", {"base": "Box", "tool": "Box"})
        self.le.refuse_components(self.asm, "CAD.SCALE", {"target": "Box"})

    def test_run_checks_before_the_handler(self):
        source = (ROOT / "foamcad" / "cad" / "linked_edit.py").read_text(encoding="utf-8")
        body = source[source.index("def run(ctx, handler)"):]
        self.assertLess(body.index("refuse_components("), body.index("_run_scale(ctx, handler)"))


class ViewPickedJointReference(unittest.TestCase):
    """BUG-3687: a face picked in the view on a component whose part is in another file comes as
    'A1_Assembly' + 'Housing.PolarPattern001.;#1f2:1;:H.Face14': PolarPattern001 is an object of the part's file
    and the mapped element name holds dots. `native_joint_reference` looked every name up in the assembly's
    document and said "'PolarPattern001' ... does not resolve"."""

    def test_names_past_a_component_are_read_in_its_part_file(self):
        from foamcad.cad.assembly_operations import native_joint_reference
        asm_doc, part_doc = _Doc("A1"), _Doc("M9")
        body = _Obj(part_doc, "Body", "PartDesign::Body", Shape=object())
        feature = _Obj(part_doc, "PolarPattern001", "PartDesign::PolarPattern", Shape=object())
        assembly = _Obj(asm_doc, "A1_Assembly", "Assembly::AssemblyObject")
        housing = _Obj(asm_doc, "Housing", "App::Link", LinkedObject=body, Shape=object())
        ref = native_joint_reference(assembly, assembly, "Housing.PolarPattern001.;#1f2:1;:H1f2,F.Face14")
        self.assertIs(ref[0], housing)
        self.assertEqual(ref[1], ["PolarPattern001.Face14", "PolarPattern001.Face14"])
        self.assertIs(feature.Document, part_doc)

    def test_a_typed_reference_is_unchanged(self):
        from foamcad.cad.assembly_operations import native_joint_reference
        asm_doc, part_doc = _Doc("A1"), _Doc("M9")
        body = _Obj(part_doc, "Body", "PartDesign::Body", Shape=object())
        assembly = _Obj(asm_doc, "A1_Assembly", "Assembly::AssemblyObject")
        housing = _Obj(asm_doc, "Housing", "App::Link", LinkedObject=body, Shape=object())
        self.assertEqual(native_joint_reference(assembly, assembly, "Housing.Face4"), [housing, ["Face4", "Face4"]])


class SceneAttachAfterClose(unittest.TestCase):
    """BUG-4229: the zero-delay Scene attach kept the document proxy; a document closed before the timer (a
    preview copy) raised ReferenceError into a crash report, 26 in 20 minutes. It now looks the document up by name."""

    def test_a_closed_document_is_skipped(self):
        attached = []
        app = types.SimpleNamespace(listDocuments=lambda: {"Open": "doc-open"})
        with patch_modules({"FoamApp": app}):
            module = importlib.import_module("Gui.scene_fx.pb_scene")
            with unittest.mock.patch.object(module, "attach_view_providers", attached.append):
                module.attach_named("Gone")
                module.attach_named("Open")
        self.assertEqual(attached, ["doc-open"])

    def test_no_timer_keeps_a_document_proxy(self):
        source = (ROOT / "Gui" / "scene_fx" / "pb_scene.py").read_text(encoding="utf-8")
        self.assertNotIn("lambda: attach_view_providers(doc)", source)
        self.assertIn("lambda: attach_named(name)", source)
        populate = source[source.index("def _populate("):source.index("def _new_document(")]
        self.assertIn("live = FoamApp.listDocuments().get(name)", populate)


class CylinderAxis(unittest.TestCase):
    """BUG-4209: the concentric Relation refused a Part::Cylinder ('has no axis'). A primitive cylinder or cone has
    its axis along its local Z through Placement.Base; that point is what the relation drives."""

    def test_cylinder_axis_is_its_placement_z(self):
        from foamcad.cad import feature_relations as fr

        class Vec(tuple):
            def __new__(cls, *xyz):
                return super().__new__(cls, xyz[0] if len(xyz) == 1 else xyz)

        rotation = types.SimpleNamespace(multVec=lambda _v: Vec(1.0, 0.0, 0.0))  # turned onto X
        cylinder = types.SimpleNamespace(TypeId="Part::Cylinder", Name="Pin",
                                         Placement=types.SimpleNamespace(Base=Vec(5.0, 6.0, 7.0), Rotation=rotation))
        with patch_modules({"FoamApp": types.SimpleNamespace(Vector=Vec)}):
            axis = fr.feature_axis(cylinder)
        self.assertEqual(axis["owners"], [(cylinder, "Placement.Base")])
        self.assertEqual(tuple(axis["point"]), (5.0, 6.0, 7.0))
        self.assertEqual(tuple(axis["direction"]), (1.0, 0.0, 0.0))
        self.assertEqual(axis["direction_expr"], ["1.0", "0.0", "0.0"])
        self.assertIn("Part::Cylinder", fr.AXIS_TYPES)


class PanelRefusalWording(unittest.TestCase):
    """BUG-4185: a tool panel's refusal reads 'Not applied: <reason>', not 'refused: <reason>'."""

    def test_options_host_uses_uniform_prefix(self):
        text = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertNotIn('tr("refused: {exc}")', text)
        self.assertNotIn('f"refused: {user_words', text)
        self.assertIn('tr("Not applied: {exc}")', text)

    def test_not_ready_reason_uses_uniform_prefix(self):
        """BUG-4188: Enter on an armed tool with nothing picked reads 'Not applied: ...', no '--'."""
        text = (ROOT / "Gui" / "toolmode.py").read_text(encoding="utf-8")
        self.assertNotIn("not applied -- ", text)
        self.assertGreaterEqual(text.count('tr("Not applied: '), 4)

    def test_draft_warning_has_no_spec_clause(self):
        """BUG-4182: the Draft / prep warnings shown on the status line hold no spec clause numbers."""
        for rel in ("foamcad/cad/handlers.py", "foamcad/prep/handlers.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("3.8 requires it to be reported", text)
            self.assertNotIn("needs review (12.14)", text)
            self.assertNotIn("mm characteristic). This is", text)


class MateSides(unittest.TestCase):
    """BUG-4225: Coincident planes seat flush and Tangent puts a cylinder outside the face; BUG-4226: the Flip of
    an orientation-only mate keeps the part where it is."""

    def setUp(self):
        from foamcad.cad import assembly_mates as am
        self.am = am
        self.plate = am.describe_kind("plane", (0, 0, 8), (0, 0, 1))

    def test_coincident_inside_is_wrong_side(self):
        am = self.am
        inside = am.describe_kind("plane", (5, 0, 8), (0, 0, 1))  # hinge face aligned with the plate top
        flush = am.describe_kind("plane", (5, 0, 8), (0, 0, -1))
        self.assertTrue(am._sided("Coincident", self.plate, inside))
        self.assertIn("inside", am.wrong_side("Coincident", self.plate, inside))
        self.assertEqual(am.wrong_side("Coincident", self.plate, flush), "")
        self.assertEqual(am.wrong_side("Coincident", self.plate, inside, flip=True), "")
        self.assertIn("Flip", am.wrong_side("Coincident", self.plate, flush, flip=True))
        # the residual alone accepts both: that is why the solve seated the hinge inside
        self.assertLess(am.residual("Coincident", self.plate, inside), 1e-9)

    def test_tangent_cylinder_side(self):
        am = self.am
        below = am.describe_kind("cylinder", (0, 0, 3), (1, 0, 0), 5.0)  # knuckle axis z 3: inside the plate
        above = am.describe_kind("cylinder", (0, 0, 13), (1, 0, 0), 5.0)
        bore = am.describe_kind("cylinder", (0, 0, 3), (1, 0, 0), 5.0, True)
        self.assertIn("inside", am.wrong_side("Tangent", self.plate, below))
        self.assertEqual(am.wrong_side("Tangent", self.plate, above), "")
        self.assertEqual(am.wrong_side("Tangent", above, self.plate), "")
        self.assertFalse(am._sided("Tangent", self.plate, bore))
        self.assertFalse(am._sided("Parallel", self.plate, self.plate))

    def test_orientation_only_flip_keeps_position(self):
        am = self.am
        self.assertEqual(am.kept_point_shift((10, 0, 3), (57.7, -30, 3)), (10 - 57.7, 30, 0))
        self.assertIn("Parallel", am.ORIENTATION_ONLY)
        text = (ROOT / "foamcad" / "cad" / "assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn("flip_part(ctx, joint, ref1, ref2)  # BUG-4226", text)
        self.assertIn("if params.get(\"flip\") and not (seated or flip_after or aside):", text)  # aside: BUG-4965


class CompactCapabilities(unittest.TestCase):
    """BUG-3540: capabilities(compact=true) lists id, availability and one line per op."""

    def test_one_line_and_compact(self):
        from foamcad.agent import discovery

        def handler(ctx):
            """CAD.CURVE.PROJECT (SM-13): project a curve onto faces; report the parts that miss.

            More text."""

        self.assertEqual(discovery.one_line("CAD.CURVE.PROJECT", handler), "project a curve onto faces")
        self.assertEqual(discovery.one_line("X", None), "")
        view = types.SimpleNamespace(operation_id="CAD.CURVE.PROJECT", available=True)
        rows = discovery.compact([view], {"CAD.CURVE.PROJECT": handler})
        self.assertEqual(rows, [{"operation_id": "CAD.CURVE.PROJECT", "available": True,
                                 "summary": "project a curve onto faces"}])
        mcp = (ROOT / "foamcad" / "agent" / "mcp.py").read_text(encoding="utf-8")
        self.assertIn("\"compact\": {\"type\": \"boolean\"", mcp)
        self.assertIn("compact(views, facade._handlers)", mcp)

    def test_assembly_cards_use_user_words(self):
        """BUG-4171: the Mate and other assembly cards show `_execute`'s refusal without the facade op id."""
        text = (ROOT / "Gui" / "commands_assembly.py").read_text(encoding="utf-8")
        self.assertIn("raise _Reported(_user_words(", text)  # BUG-4399: a RuntimeError that _run does not re-warn
        self.assertIn("class _Reported(RuntimeError):", text)

    def test_move_component_untouched_values_refused(self):
        """BUG-4232: Move Component whose values place the part where it already is writes nothing; the target is
        reported modified so the facade's D20 no-change note (no undo step) judges it."""
        from foamcad.cad import features
        from foamcad.direct import handlers

        class Pose:
            def __init__(self, at):
                self.at = at

            def isSame(self, other, _tol):
                return self.at == other.at

        target = types.SimpleNamespace(Name="Shaft", Placement=Pose((0, 0, 0)))
        app = types.SimpleNamespace(Placement=lambda p: Pose(p.at))
        placed, recorded = [], []
        for pose, refused in ((Pose((0, 0, 0)), True), (Pose((5, 0, 0)), False)):
            ctx = types.SimpleNamespace(command=types.SimpleNamespace(
                command_id="DIRECT.MOVE.COMPONENT", params={"base": "Shaft", "position": [0, 0, 0]}))
            with unittest.mock.patch.object(handlers, "_object", lambda _c, _n: target), \
                    unittest.mock.patch.object(handlers, "_feature_body", lambda _t: None), \
                    unittest.mock.patch.object(handlers, "_foamcad", lambda: app), \
                    unittest.mock.patch.object(features, "pose_as_shown",
                                               lambda t, *_a: pose.isSame(t.Placement, 0)), \
                    unittest.mock.patch.object(features, "assembly_place", lambda c: placed.append(c)):
                with unittest.mock.patch.object(handlers, "_record", lambda c, t, created: recorded.append(t)):
                    handlers.move_body(ctx)
            self.assertEqual(len(placed), 0 if refused else 1)
            self.assertEqual(bool(getattr(ctx, "no_change", "")), refused)  # BUG-4232 R12: the D20 note itself
        self.assertEqual(recorded, [target])

    def test_tree_suppressed_toggle_is_one_undo_step(self):
        """BUG-4254: the tree's Suppressed toggle (C++, needs a build) runs inside a document transaction."""
        text = (ROOT.parents[2] / "src" / "Gui" / "ViewProviderSuppressibleExtension.cpp").read_text(encoding="utf-8")
        start = text.index('addAction(QObject::tr("Suppressed"))')
        block = text[start:text.index("});", start)]
        self.assertLess(block.index("openTransaction"), block.index("Suppressed.setValue"))
        self.assertIn("commitTransaction", block)

    def test_recovery_tell_after_client_left(self):
        """BUG-4176: the ready line to a stream that is no longer valid does not raise."""
        from foamcad.agent.recovery import Recovery

        class Gone:
            def write(self, _text):
                raise OSError(22, "Invalid argument")

            def flush(self):
                raise OSError(22, "Invalid argument")

        recovery = Recovery(".")
        recovery.target = Gone()
        recovery._tell("ready", {"document": None})

    def test_import_step_search_after_export(self):
        """BUG-4196: "import step" ranks the STEP import first even when Export was used last."""
        from Gui import command_search
        ranked = command_search.rank("import step", command_search.catalog(), ["FoamCAD_Export"])
        self.assertEqual(ranked[0].action, "FoamCAD_ImportStep")

    def test_app_quit_missing_argument_says_nothing_closed(self):
        """BUG-3629: app_quit with no discard_unsaved is refused by the schema check; it says nothing closed."""
        from foamcad.agent import mcp
        row = next(r for r in mcp.TOOLS if r[0] == "app_quit")
        message, _data = mcp.argument_problem(row, {})
        self.assertIn("missing required argument 'discard_unsaved'", message)
        self.assertIn("nothing was closed", message)


class FitObjectsCamera(unittest.TestCase):
    """BUG-3570: view_set camera=right fit=objects frames the prop seen edge-on by its diameter, with the camera
    turned before the fit reads its axes (no animation in between)."""

    def test_edge_on_disk_framed_by_diameter(self):
        from Gui import agent_session as session
        axes = session._camera_axes((-1.0, 0.0, 0.0))  # the right view looks along -X
        box = (-120.0, -120.0, 0.0, 120.0, 120.0, 10.0)  # a 240 mm prop, 10 mm thick, lying flat
        _position, _distance, height = session._fit_camera(box, axes, 1.5, True)
        self.assertGreater(height, 240.0 / 1.5)
        text = (ROOT / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        self.assertIn("with _without_animation(view):", text)


class RefusalWordingFamily(unittest.TestCase):
    """BUG-4171: refusals say the reason in the user's words: no OCC class names, the failing feature named once,
    no 'reduce the size' when the reason is known, no shared step's tool name, no batch step ids, no 50-name lists."""

    def _text(self, command_id, message):
        from foamcad.facade.messages import leaks, user_text
        from foamcad.facade.params import add_next_action
        text = user_text(add_next_action(message), command_id=command_id)
        self.assertEqual(leaks(text), [], text)
        return text

    def test_recompute_reason_said_once_without_size_hint(self):
        text = self._text("CAD.MIRROR", "CAD.MIRROR: Mirror failed to recompute (state: ['Invalid']) -- Mirror: "
                          "Mirror: Mirror plane face must be planar. The previous revision is preserved.")
        self.assertEqual(text, "Mirror could not be built: Mirror plane face must be planar. The model is unchanged.")
        text = self._text("CAD.PAD", "CAD.PAD: Pad004 failed to recompute (state: ['Invalid']) -- Pad004: Wire is "
                          "not closed.. The previous revision is preserved.")
        self.assertEqual(text, "Pad004 could not be built: Wire is not closed. The model is unchanged.")

    def test_kernel_failure_keeps_size_hint(self):
        text = self._text("CAD.LOFT", "CAD.LOFT: Loft failed to recompute (state: ['Invalid']) -- Loft: BRep_API: "
                          "command not done. The previous revision is preserved.")
        self.assertTrue(text.startswith("Loft could not be built by the geometry kernel"), text)
        self.assertIn("reduce the size", text)

    def test_occ_class_names_hidden(self):
        for message in ("DIRECT.COMBINE.SUBTRACT: Boolean failed: BOPAlgo_AlertBOPNotAllowed",
                        "DIRECT.PROJECT: NCollection_List::First", "MultiFusion failed",
                        "CAD.SWEEP: BRepOffsetAPI_MakePipeShell::MakeSolid failed"):
            text = self._text("DIRECT.COMBINE.MERGE", message)
            self.assertIn("geometry kernel", text)
            self.assertNotRegex(text, r"_[A-Z]\w*|::|MultiFusion")
        self.assertEqual(self._text("X", "A1_Assembly has K15_surface"), "A1_Assembly has K15_surface")

    def test_shared_step_said_as_the_users_tool(self):
        from foamcad.facade.messages import tool_text
        self.assertEqual(self._text("DIRECT.OFFSET.FACE", "DIRECT.OFFSET.FACE: Pull requires exactly one solid base"),
                         "Offset face requires exactly one solid base")
        self.assertTrue(self._text("DIRECT.MOVE", "Fill cannot remove every face of the body: nothing would be left.")
                        .startswith("Move cannot remove every face"))
        self.assertTrue(self._text("DIRECT.FILL", "Fill cannot remove every face of the body.").startswith("Fill "))
        self.assertEqual(tool_text("Pull requires one solid", "DIRECT.PULL.PLANAR"), "Pull requires one solid")
        self.assertEqual(tool_text("Fill: select faces", "CAD.BATCH"), "Fill: select faces")

    def test_batch_step_and_long_lists(self):
        text = self._text("CAD.BATCH", "CAD.BATCH failed at step 's1'; the whole batch was rolled back: "
                          "DIRECT.FILL: select faces, not the whole object")
        self.assertEqual(text, "Select faces, not the whole object")
        names = ", ".join("Face%d" % i for i in range(1, 51))
        text = self._text("DIRECT.PULL.PLANAR", "faces %s do not bound one region" % names)
        self.assertEqual(text, "Faces Face1, Face2, Face3, Face4 and 46 more do not bound one region")

    def test_worker_exception_class_hidden(self):
        """BUG-4230: Project in Normal mode: 'Preview failed: FoamCADError: NCollection_List::First'."""
        text = self._text("CAD.CURVE.PROJECT", "Preview failed: FoamCADError: NCollection_List::First")
        self.assertEqual(text, "Preview failed: the geometry kernel could not build it")

    def test_stale_commit_report(self):
        """BUG-4190: the carried commit report is dropped after an undo (another model stamp) and on a new pick."""
        from Gui.result_text import after_commit
        carry = ("pull", "Pull applied (one undo step)", 100.0, "S1")
        self.assertEqual(after_commit(carry, "pull", "No change", False, 101.0, "S1"), "Pull applied (one undo step)")
        self.assertEqual(after_commit(carry, "pull", "No change", False, 101.0, "S0"), "No change")
        self.assertEqual(after_commit(carry[:3], "pull", "No change", False, 101.0, "S0"),
                         "Pull applied (one undo step)")
        text = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn("_COMMIT_CARRY[0] = None  # BUG-4190", text)
        self.assertEqual(text.count("stamp=model_stamp(document))"), 5)  # BUG-4330: a refused first preview too;
        # BUG-4658: and the next-point text of a curve drawn by clicking; M7 D-B041-3: a form with no preview
        # M7 D-B040-4: the targeting form re-armed after the commit is named by the commit form's title
        titled = ("SurfaceRuled", "Ruled Surface applied (one undo step)", 100.0, "S1", "Ruled Surface")
        self.assertEqual(after_commit(titled, "Ruled Surface", "", False, 101.0, "S1"),
                         "Ruled Surface applied (one undo step)")
        self.assertEqual(after_commit(titled, "Pull", "", False, 101.0, "S1"), "")

    def test_targeting_panel_and_scale_wording(self):
        """BUG-4191: the targeting panel (Combine after a commit) names no value; Scale says when faces become
        B-splines."""
        host = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertNotIn("Pick the target, then set the value", host)
        tools = (ROOT / "Gui" / "commands_solid_features.py").read_text(encoding="utf-8")
        self.assertNotIn("per-axis scale (faces become B-splines).", tools)
        self.assertIn("a per-axis scale turns curved", tools)

    def test_gui_paths_apply_tool_wording(self):
        for rel in ("Gui/options_host.py", "Gui/result_text.py"):
            self.assertIn("tool_text(text, getattr(result, \"command_id\"", (ROOT / rel).read_text(encoding="utf-8"))


class InspectUnits(unittest.TestCase):
    """BUG-3650: after Units -> US customary the chip, status and Measure followed, but Inspect still read
    "volume 73177.14 mm^3" and "Mass 0.574441 kg": its headline and report lines had the units written in."""

    def setUp(self):
        from Gui import measure_zone, result_text
        self.zone, self.text = measure_zone, result_text
        self.addCleanup(lambda: measure_zone.UNIT.__setitem__(0, measure_zone._millimetres))

    def test_without_a_schema_the_stored_units_stay(self):
        self.assertEqual(self.text._measurement({"volume_mm3": 1000.0})[0], "Volume 1000 mm^3")
        self.assertEqual(self.text.mass_lines({"mass_kg": 0.5, "density_kg_m3": 7850})[0],
                         "Mass 0.5 kg (density 7850 kg/m^3)")

    def test_the_unit_system_in_force_is_used(self):
        factors = {"volume": (16387.064, "in³"), "area": (645.16, "in²"), "mass": (0.45359237, "lb")}
        self.zone.UNIT[0] = lambda value, dimension: (value / factors[dimension][0], factors[dimension][1])
        self.assertEqual(self.text._measurement({"volume_mm3": 16387.064})[0], "Volume 1 in³")
        self.assertEqual(self.text.mass_lines({"mass_kg": 0.45359237, "density_kg_m3": 7850})[0],
                         "Mass 1 lb (density 7850 kg/m^3)")

    def test_inspect_headline_and_panel_install_the_schema(self):
        text = (ROOT / "Gui" / "panel_query.py").read_text(encoding="utf-8")
        self.assertIn('in_units(tr("%s: %s solid(s), %s face(s), volume %s mm^3")', text)
        self.assertEqual(text.count("measure_zone._use_user_units()"), 2)


class PreviewChildClosesLinkedParts(unittest.TestCase):
    """BUG-4245: the long-lived preview child kept the part documents an assembly snapshot's links opened. After
    Open Part, an edit and Save of M5, A1's Housing follows the part's new body (M5#Pull); the child's stale M5 had
    no Pull, so Mirror of Housing was refused 'Housing has no resolved source'. Headless (one process) it mirrors."""

    def test_documents_a_request_opened_are_closed(self):
        closed = []
        docs = {"Warm": 1, "A1snap": 1, "M5": 1, "M7": 1}
        app = types.SimpleNamespace(listDocuments=lambda: dict(docs),
                                    closeDocument=lambda name: (closed.append(name), docs.pop(name)))
        with patch_modules({"FoamApp": app}):
            spec = importlib.util.spec_from_file_location("p27_preview_entry", ROOT / "Host" / "preview_entry.py")
            entry = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(entry)
            entry.close_opened({"Warm"})
        self.assertEqual(sorted(closed), ["A1snap", "M5", "M7"])
        self.assertEqual(list(docs), ["Warm"])

    def test_every_snapshot_request_closes_them(self):
        text = (ROOT / "Host" / "preview_entry.py").read_text(encoding="utf-8")
        self.assertIn("before = set(FoamApp.listDocuments())\n        doc = FoamApp.openDocument(", text.replace("\r\n", "\n"))
        self.assertIn("FoamApp.closeDocument(doc.Name)\n            close_opened(before)", text.replace("\r\n", "\n"))


class BoltHoleConcentric(unittest.TestCase):
    """BUG-4253: with Housing already Concentric to the bracket bore, Concentric of a Housing bolt hole to the
    bracket's D9 hole (same 47.5 mm bolt circle) diverged in every order. The part is first turned about the bore
    axis until the holes line up."""

    def setUp(self):
        from foamcad.cad import assembly_mates as am
        self.am = am

    def test_angle_about_the_held_axis(self):
        am = self.am
        axis_o, axis_d = (0.0, -30.0, 40.0), (1.0, 0.0, 0.0)  # bore axis along X at y -30, z 40
        hole = (5.0, -30.0 + 47.5, 40.0)                       # housing hole at +Y on the bolt circle
        target = (0.0, -6.25, 81.1393)                         # bracket D9 hole, 47.5 mm from the axis
        angle = am.turn_about(axis_o, axis_d, hole, target)
        self.assertAlmostEqual(angle, math.degrees(math.atan2(41.1393, 23.75)), places=3)
        self.assertAlmostEqual(am.turn_about(axis_o, axis_d, hole, (9.0, -30.0, 87.5)), 90.0, places=6)
        self.assertAlmostEqual(am.turn_about(axis_o, axis_d, hole, (0.0, -30.0, -7.5)), -90.0, places=6)

    def test_holes_on_different_circles_are_not_turned(self):
        am = self.am
        self.assertIsNone(am.turn_about((0, 0, 0), (0, 0, 1), (47.5, 0, 0), (0, 40.0, 0)))
        self.assertIsNone(am.turn_about((0, 0, 0), (0, 0, 1), (0, 0, 5), (0, 0, 9)))  # on the axis itself

    def test_concentric_turns_before_the_joint(self):
        text = (ROOT / "foamcad" / "cad" / "assembly_mates.py").read_text(encoding="utf-8")
        create = text[text.index("_turn_onto_held_axis(assembly, ref1, ref2, d1, d2)  # BUG-4253"):]
        self.assertLess(create.index("BUG-4253"), create.index("_new_joint(ctx, assembly, joint_type"))


class CurvePointsWithUnits(unittest.TestCase):
    """BUG-3535 (lead ruling Q2): CAD.CURVE.CREATE points as "12 mm" strings are taken as length Quantities,
    also nested in the point lists; bare numbers stay refused (Contract A.3); the MCP text says so and names
    view_capture's plain pixel sizes as the exception."""

    def test_unit_strings_in_points_become_quantities(self):
        from foamcad.facade import params
        from foamcad.facade.envelope import Quantity
        p = {"kind": "polyline", "points": [["12 mm", "0 mm", "0 mm"], ["-111 mm", "0.5 in", "0 mm"]]}
        params.check("CAD.CURVE.CREATE", p)
        self.assertEqual(p["points"][1][0], Quantity(-111.0, "mm"))
        self.assertEqual(p["points"][1][1], Quantity(0.5, "in"))

    def test_bare_numbers_are_refused_with_the_form(self):
        from foamcad.facade import params
        with self.assertRaises(ValueError) as caught:
            params.check("CAD.CURVE.CREATE", {"kind": "polyline", "points": [[-111, 0, 0], [1, 2, 3]]})
        self.assertIn('"$type": "quantity", "value": -111, "unit": "mm"', str(caught.exception))
        with self.assertRaises(ValueError):
            params.check("CAD.CURVE.CREATE", {"kind": "polyline", "points": [["12 deg", "0 mm", "0 mm"],
                                                                            ["1 mm", "2 mm", "3 mm"]]})

    def test_mcp_text_documents_the_rule_and_the_pixel_exception(self):
        text = (ROOT / "foamcad" / "agent" / "mcp.py").read_text(encoding="utf-8")
        self.assertIn('text with its unit (\\"12 mm\\"', text)
        self.assertIn("pixels are the exception to Contract A.3 (BUG-3535)", text)


class DofHeaderOnReopen(unittest.TestCase):
    """BUG-4227: the assembly DOF header ("part file missing: Shaft") was read only on a tree selection, so it
    stayed stale after the part file was restored and the assembly reopened. Bringing a document to the front
    now reads it again on the next event loop turn."""

    def test_activating_a_document_rereads_the_header(self):
        timers, refreshed = [], []
        qtcore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda ms, fn: timers.append((ms, fn))))
        assembly_ui = types.ModuleType("Gui.assembly_ui")
        assembly_ui.qt = lambda: (qtcore, None)
        assembly_tree = types.ModuleType("Gui.assembly_tree")
        assembly_tree.refresh_dof = lambda *a, **k: refreshed.append((a, k))
        commands = types.ModuleType("Gui.commands")
        commands._FoamCADCommand, commands.invoke = object, lambda *_a, **_k: None
        with patch_modules({"FoamApp": types.SimpleNamespace(ActiveDocument=None), "FoamGui": types.SimpleNamespace(),
                            "Gui.commands": commands}):
            sys.modules.pop("Gui.commands_assembly", None)
            try:
                module = importlib.import_module("Gui.commands_assembly")
                with patch_modules({"Gui.assembly_ui": assembly_ui, "Gui.assembly_tree": assembly_tree}):
                    import Gui
                    with unittest.mock.patch.object(Gui, "assembly_ui", assembly_ui, create=True), \
                            unittest.mock.patch.object(Gui, "assembly_tree", assembly_tree, create=True):
                        module._ActivationObserver().slotActivateDocument(object())
                        self.assertEqual([ms for ms, _fn in timers], [0])
                        timers[0][1]()
            finally:
                sys.modules.pop("Gui.commands_assembly", None)
        self.assertEqual(refreshed, [((), {})])


class LinkedPartCloseKeepsComponent(unittest.TestCase):
    """BUG-4231 (MCP document_close of a part an open assembly links made the component vanish) and BUG-4247
    (Ctrl+F4 on the last tab of a modified linked part closed it with no save prompt)."""

    def test_linked_part_file_names_a_part_an_assembly_shows(self):
        import tempfile
        from Gui.agent_session import linked_part_file
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "M5.foamcad")
            Path(path).write_bytes(b"x")
            part = types.SimpleNamespace(FileName=path, Objects=[])
            body = types.SimpleNamespace(Document=part)
            part.Objects = [body]
            link = types.SimpleNamespace(TypeId="App::Link", LinkedObject=body)
            asm = types.SimpleNamespace(FileName="", Objects=[link])
            alone = types.SimpleNamespace(FileName="", Objects=[types.SimpleNamespace(TypeId="Part::Box")])
            app = types.SimpleNamespace(listDocuments=lambda: {"M5": part, "A1": asm})
            self.assertEqual(linked_part_file(app, "M5"), path)
            self.assertEqual(linked_part_file(app, "A1"), "")  # nothing links the assembly
            app = types.SimpleNamespace(listDocuments=lambda: {"M5": part, "X": alone})
            self.assertEqual(linked_part_file(app, "M5"), "")
            part.FileName = str(Path(folder) / "gone.foamcad")
            app = types.SimpleNamespace(listDocuments=lambda: {"M5": part, "A1": asm})
            self.assertEqual(linked_part_file(app, "M5"), "")  # never saved there: nothing to load again

    def test_close_reloads_the_part_hidden(self):
        text = (ROOT / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        self.assertIn("if close_document(name) and path:", text)
        self.assertIn("FoamApp.openDocument(path, True)", text)

    def test_tab_close_of_a_modified_linked_part_asks(self):
        source = (ROOT.parents[2] / "src" / "Gui" / "Document.cpp").read_text(encoding="utf-8")
        block = source[source.index("FoamCAD BUG-4247"):]
        block = block[:block.index("getDocument()->testStatus(App::Document::TempDoc)")]
        self.assertIn("QMessageBox::Save | QMessageBox::Discard | QMessageBox::Cancel", block)
        self.assertIn("return ret == QMessageBox::Save ? save() : true;", block)
        self.assertIn("!checkModify || !isModified()", block)


class SurfaceFormIsTheArmedToolsOwn(unittest.TestCase):
    """BUG-4234 (partial): a surface tool's form is keyed by its class name ('SurfacePlanar') and its armed mode
    by its label ('Planar Surface'), so Enter in the view re-ran the command (a fresh form, preview only)
    instead of applying the open form. The form's title now matches the mode as well."""

    def test_title_or_tool_id_names_the_mode(self):
        from Gui.toolmode import is_own_form
        mode = types.SimpleNamespace(tool_id="Planar Surface")
        dock = types.SimpleNamespace(_foamcad_tool_id="SurfacePlanar", _foamcad_title="Planar Surface")
        self.assertTrue(is_own_form(dock, mode))
        self.assertTrue(is_own_form(types.SimpleNamespace(_foamcad_tool_id="Sew", _foamcad_title="Sew"),
                                    types.SimpleNamespace(tool_id="Sew")))
        self.assertFalse(is_own_form(types.SimpleNamespace(_foamcad_tool_id="Thicken", _foamcad_title="Thicken"),
                                     mode))
        summary = types.SimpleNamespace(_foamcad_tool_id="Planar Surface", _foamcad_context_summary=True)
        self.assertFalse(is_own_form(summary, mode))
        self.assertFalse(is_own_form(None, mode))
        self.assertFalse(is_own_form(types.SimpleNamespace(), types.SimpleNamespace(tool_id="")))

    def test_both_enter_and_pick_paths_use_it(self):
        text = (ROOT / "Gui" / "toolmode.py").read_text(encoding="utf-8")
        self.assertIn("if apply is not None and is_own_form(dock, mode):", text)
        self.assertIn("own_form = is_own_form(dock, mode)", text)
        self.assertIn("dock._foamcad_title = title", (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8"))


class EditJointDropsMissingMark(unittest.TestCase):
    """BUG-4251: after the bracket was edited and saved, Edit joint on J2 prefilled 'BodyLink.?Face1' (the
    missing-element mark) and Done refused 'Invalid shape name ?Face1'."""

    def test_card_reference_has_no_missing_mark(self):
        commands = types.ModuleType("Gui.commands")
        commands._FoamCADCommand, commands.invoke = object, lambda *_a, **_k: None
        cards = []
        with patch_modules({"FoamApp": types.SimpleNamespace(ActiveDocument=None), "FoamGui": types.SimpleNamespace(),
                            "Gui.commands": commands}):
            sys.modules.pop("Gui.commands_assembly", None)
            try:
                module = importlib.import_module("Gui.commands_assembly")
                self.assertEqual(module.shown_sub("?Face1"), "Face1")
                self.assertEqual(module.shown_sub("Body.?Face1"), "Body.Face1")
                self.assertEqual(module.shown_sub("Face6"), "Face6")
                self.assertEqual(module.shown_sub(""), "")
                hinge, link = types.SimpleNamespace(Name="Hinge"), types.SimpleNamespace(Name="BodyLink")
                joint = types.SimpleNamespace(Name="J2", Reference1=(hinge, ["Face6", "Vertex1"]),
                                              Reference2=(link, ["?Face1", "?Vertex2"]))
                with unittest.mock.patch.object(module.assembly_ui, "joint_card",
                                                lambda *a, **k: cards.append(k["references"])):
                    module.edit_joint(types.SimpleNamespace(Name="A1"), joint)
            finally:
                sys.modules.pop("Gui.commands_assembly", None)
        self.assertEqual(cards, [["Hinge.Face6", "BodyLink.Face1"]])


class ViewValueKeysWithToolOpen(unittest.TestCase):
    """BUG-4266: with Pull armed and nothing picked, "2.5" typed in the view reached the 0-6 view accelerators
    (2 = Top) and moved the camera. While a tool is open a value key never reaches them."""

    def test_rule(self):
        from Gui.toolmode import view_value_key_action as act
        self.assertEqual(act("2", canvas=True, tool_open=True), "hint")  # armed, no form: consumed, hint
        self.assertEqual(act(".", canvas=True, tool_open=True, form=True), "hold")  # the form's field takes it
        self.assertEqual(act("5", canvas=True, tool_open=False), "")  # no tool: the view key works
        self.assertEqual(act("2", held=True, canvas=True, tool_open=True), "")  # Ctrl/Alt chords stay
        self.assertEqual(act("2", pill=True, canvas=True, tool_open=True), "")  # the in-canvas box has it
        self.assertEqual(act("2", canvas=False, tool_open=True), "")  # a field or the tree has the focus
        self.assertEqual(act("p", canvas=True, tool_open=True), "")  # tool letters are not values
        self.assertEqual(act("", canvas=True, tool_open=True), "")

    def test_hint_names_the_tool_and_the_pick(self):
        from Gui.toolmode import typed_before_pick
        mode = types.SimpleNamespace(prompt="Pull — pick a face or an edge")
        self.assertEqual(typed_before_pick(mode), "Pull: pick a face or an edge, then type the value")

    def test_key_filter_runs_it_for_both_key_events(self):
        text = (ROOT / "Gui" / "toolmode.py").read_text(encoding="utf-8")
        self.assertIn("if _view_value_key(watched, event, kind == QtCore.QEvent.ShortcutOverride):", text)


class CameraFitReadsTheDisplayMesh(unittest.TestCase):
    """BUG-4268: MCP view_set / view_capture fit held the GUI thread 5 s (hang-177328-140820/-140840: BRepMesh in
    a fresh tessellation and BoxOptimal, under world_bounds -> optimal_bounds -> _clamp_to_trimmed). The camera
    box now reads the faces' existing mesh: optimalBoundingBox(True, False), no tessellation."""

    def setUp(self):
        from foamcad.cad import handlers
        self.handlers = handlers

    def test_view_box_uses_the_mesh_and_never_tessellates(self):
        calls = []

        class Shape:
            BoundBox = "loose"

            def optimalBoundingBox(self, *flags):
                calls.append(flags)
                return "meshed"

            def tessellate(self, *_a):  # pragma: no cover - must not run
                raise AssertionError("tessellated")

        self.assertEqual(self.handlers.view_box(Shape()), "meshed")
        self.assertEqual(calls, [(True, False)])

    def test_view_box_falls_back_to_the_loose_box(self):
        class Shape:
            BoundBox = "loose"

            def optimalBoundingBox(self, *_flags):
                raise RuntimeError("no box")

        self.assertEqual(self.handlers.view_box(Shape()), "loose")
        self.assertEqual(self.handlers.view_box(types.SimpleNamespace(BoundBox="plain")), "plain")

    def test_world_bounds_has_no_inspection_box(self):
        import inspect
        source = inspect.getsource(self.handlers.world_bounds)
        self.assertIn("view_box(shape)", source)
        self.assertNotIn("optimal_bounds(", source)


class FollowedRefreshIsNoUndoStep(unittest.TestCase):
    """BUG-4246 (lead ruling Q3): every automatic A1 refresh after a part edit added a 'FoamCAD: Assembly Solve'
    undo step, so the first Ctrl+Z in A1 undid a solve the user never made. `Facade.follow` runs it as
    DOC.RECOMPUTE runs: no transaction, no revision; `open_part.refresh` calls invoke(..., follow=True)."""

    def setUp(self):
        from test_history_ops import _Fixture
        self.fixture = _Fixture("run")
        self.fixture.setUp()

    def _command(self):
        from foamcad.facade import Actor, Command, Quantity, Source
        f = self.fixture
        return Command(command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
                       expected_revision=f.graph.head, idempotency_key=f"k{len(f.journal)}",
                       params={"kind": "box", "length": Quantity(10.0, "mm")})

    def test_follow_changes_the_model_with_no_undo_step_and_no_revision(self):
        from foamcad.facade import LifecycleState
        f = self.fixture
        f._edit()
        head, undo = f.graph.head, list(f.document.UndoNames)
        result = f.facade.follow(self._command())
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(sorted(f.document.objects), ["Box1", "Box2"])  # the rebuild happened
        self.assertEqual(f.document.UndoNames, undo)  # ... and is no undo step
        self.assertEqual(f.graph.head, head)
        self.assertIn("outside the undo history", result.message)
        # the next ordinary command is an undo step again
        self.assertIs(f.facade.execute(self._command()).status, LifecycleState.COMMITTED)
        self.assertEqual(len(f.document.UndoNames), len(undo) + 1)

    def test_refresh_and_invoke_route_it(self):
        self.assertIn('invoke("CAD.ASSEMBLY.SOLVE", follow=True, assembly=assembly.Name)',
                      (ROOT / "Gui" / "open_part.py").read_text(encoding="utf-8"))
        text = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("result = facade.follow(command) if follow else facade.execute(command)", text)
        self.assertIn("and not _replaying() and not follow:", text)  # inline, never a worker
        self.assertIn("_finish_committed(command_id, params, result, record=not follow)", text)


class InspectMeasuresOffTheOwnerThread(unittest.TestCase):
    """BUG-4270: MCP document_inspect measured every shape (tight box, adaptive volume, BRepCheck) on the GUI
    thread; the owner thread now only reads the document and the session thread measures."""

    def _document(self, log):
        import threading

        class Shape:
            Solids, Faces, Edges = (), (), ()
            BoundBox = None

            def isNull(self):
                return False

            def isClosed(self):
                return True

            def isValid(self):
                log.append(threading.current_thread().name)
                return True

            @property
            def Volume(self):
                log.append(threading.current_thread().name)
                return 8.0

            @property
            def Area(self):
                log.append(threading.current_thread().name)
                return 24.0

        objects = [types.SimpleNamespace(Name=n, Label=n, TypeId="Part::Feature", State=[], OutList=[], InList=[],
                                         Shape=Shape()) for n in ("A", "B")]
        return types.SimpleNamespace(Name="DocInspect4270", Label="Doc", FileName="", Restoring=False,
                                     Objects=objects, getObject=lambda name: None)

    def test_a_live_session_measures_on_its_own_thread(self):
        from concurrent.futures import ThreadPoolExecutor

        from foamcad.agent.inspection import inspect_document
        from foamcad.agent.session import SessionService
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.semantic.region import RegionTable

        log: list = []
        document = self._document(log)
        facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(), document=document)
        owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-gui")
        self.addCleanup(owner.shutdown)
        service = SessionService(facade, owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: owner.submit(callback).result())
        live = service.inspect()
        self.assertTrue(log)
        self.assertFalse([name for name in log if name.startswith("owner-gui")], log)
        entries = {e["id"]: e for e in live["objects"]}
        self.assertEqual(entries["A"]["volume_mm3"], 8.0)
        self.assertEqual(entries["B"]["geometry"]["area_mm2"], 24.0)
        here = inspect_document(self._document([]))  # headless: measured in the call, the same answer
        self.assertEqual({k: v for k, v in live.items() if k != "revision"},
                         {k: v for k, v in here.items() if k != "revision"})


class CosmeticEdgeFormatLineNumber(unittest.TestCase):
    """BUG-4154: CosmeticEdge.Format reads and writes the line number, as upstream (C++, TechDraw build)."""

    def test_format_dict_has_line_number(self):
        text = (ROOT.parents[1] / "Mod" / "TechDraw" / "App" / "CosmeticEdgePyImp.cpp").read_text(encoding="utf-8")
        self.assertIn('dict.setItem("lineNumber", Py::Long(format->getLineNumber()));', text)
        self.assertIn('"style", "weight", "color", "visible", "lineNumber", nullptr', text)
        self.assertIn("format->setLineNumber(lineNumber);", text)


class MeasureEndsTheArmedTool(unittest.TestCase):
    """BUG-4249: Measure run from Find command while Fill was armed left Fill armed beside the Measure form; it now
    ends the armed tool first, as every _SelectionCommand does (BUG-3514)."""

    def test_measure_ends_a_replaced_tool_first(self):
        text = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        body = text[text.index("class Measure(_FoamCADCommand):"):]
        body = body[body.index("def Activated(self):"):body.index("fields = (")]
        self.assertIn("_end_replaced_tool(self)", body)

    def test_rule_ends_another_tool_not_measure_itself(self):
        from Gui.toolmode import replaces_armed
        self.assertTrue(replaces_armed("FoamCAD_FillHole", "FoamCAD_Measure"))
        self.assertFalse(replaces_armed("FoamCAD_Measure", "FoamCAD_Measure"))


def _function_from(rel, name):
    """A module-level function of a GUI module (which needs the application to import), run on its own."""
    import ast
    text = (ROOT / rel).read_text(encoding="utf-8")
    node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)
    space: dict = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), rel, "exec"), space)  # noqa: S102 - our own source
    return space[name]


class DoneClosesAnEmptyPickList(unittest.TestCase):
    """BUG-4255: Boundary (a pick-list tool) with no picks: Done said "refused: pick at least two boundary edges"
    and never closed. With nothing picked on any list Done closes the tool, as Cancel does."""

    def test_rule(self):
        closes = _function_from("Gui/options_host.py", "done_closes_empty")
        self.assertTrue(closes(types.SimpleNamespace(_foamcad_nothing_picked=lambda: True)))
        self.assertFalse(closes(types.SimpleNamespace(_foamcad_nothing_picked=lambda: False)))
        self.assertFalse(closes(types.SimpleNamespace()))  # every other form: Done applies as before

        def broken():
            raise RuntimeError("gone")
        self.assertFalse(closes(types.SimpleNamespace(_foamcad_nothing_picked=broken)))

    def test_done_button_and_list_tools_use_it(self):
        host = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        body = host[host.index("    def apply_by_hand():"):]
        self.assertLess(body.index("if done_closes_empty(dock):"), body.index("apply_values()"))
        surface = (ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        self.assertIn("dock._foamcad_nothing_picked = lambda: not any(model.rows.values())", surface)


class PullZeroIsANoChangeCommit(unittest.TestCase):
    """BUG-4186: Pull at distance 0, Enter twice (or Done), closed the tool in silence although Keep tool open was
    ticked. It is now a commit that changes nothing, as Move body: "No change", no undo step, the tool stays."""

    def test_zero_commit_is_committed_not_a_cancel(self):
        text = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        body = text[text.index("class Pull(_FaceCommand):"):text.index("class PullRadius(")]
        self.assertNotIn("dock.request_cancel()", body)
        self.assertIn("return CommandResult(LifecycleState.COMMITTED, operation, message=tr(\"No change\"))", body)

    def test_the_host_reports_it_as_no_change(self):
        from Gui.result_text import truthful_text
        self.assertEqual(truthful_text("No change", "COMMITTED", ("s", 3), ("s", 3)),
                         "No change: the model is as it was and no undo step was added.")


class PatternMemberCount(unittest.TestCase):
    """BUG-4178: Replace face on a 4-element pattern changed all 4 but said "Applied to the 2 linked members"."""

    def test_counts_the_elements_on_screen(self):
        from foamcad.cad.linked_edit import members_shown
        array = types.SimpleNamespace(Count=4)  # a Draft array: its Count includes the hidden source's place
        self.assertEqual(members_shown([array], source_shown=False), 4)
        self.assertEqual(members_shown([types.SimpleNamespace(Count=3)], source_shown=False), 3)
        mirror = types.SimpleNamespace()  # a mirror: one copy beside the shown source
        self.assertEqual(members_shown([mirror], source_shown=True), 2)


class OpenSurfaceEdgeBlend(unittest.TestCase):
    """BUG-4168: Pull edge round / chamfer on an edge of the one-face K15 surface blamed the size ("No radius down to
    0.2 mm blends the whole selection"); only one face meets that edge, so no size can round it, and it says so."""

    def test_open_edge_is_named_not_the_size(self):
        part = types.ModuleType("Part")
        part.Face = object
        sheet = types.SimpleNamespace(Edges=["e1", "e2"], ancestorsOfType=lambda edge, kind: ["only face"])
        with patch_modules({"Part": part}):
            from foamcad.cad.handlers import _blend_diagnosis
            found: dict = {}
            note = _blend_diagnosis(sheet, "Part::Fillet", [2], 2.0, 2.0, "radius", found)
        self.assertIn("Edge2: only one face meets it", note)
        self.assertIn("no corner to round at any size", note)
        self.assertNotIn("blends the whole selection", note)
        self.assertEqual(found, {"scope": "alone", "edges": [2]})
        from foamcad.facade.messages import blend_text
        shown = blend_text("DIRECT.PULL.EDGE_ROUND", "DIRECT.PULL.EDGE_ROUND: command not done. " + note)
        self.assertTrue(shown.startswith("The round could not be built: Edge2: only one face meets it"), shown)
        self.assertNotIn("too large", shown)


def _tool_slots(name):
    """The `slots` of a surface tool class in Gui/commands_surface.py (which needs the application to import)."""
    import ast
    from Gui import pick_list as pl
    text = (ROOT / "Gui/commands_surface.py").read_text(encoding="utf-8")
    cls = next(n for n in ast.parse(text).body if isinstance(n, ast.ClassDef) and n.name == name)
    value = next(n.value for n in cls.body if isinstance(n, ast.Assign) and n.targets[0].id == "slots")
    return eval(compile(ast.Expression(value), "commands_surface.py", "eval"), {"pl": pl})  # noqa: S307 - own source


class SurfaceFaceAsSection(unittest.TestCase):
    """BUG-4183 / BUG-4244: a face of the one-face K15 surface body picked in Loft or Sweep did not list: Sections and
    Profiles took bodies and edges only, so the pick went on to the next list that takes faces (Loft: Face tangent to
    first guide; Sweep: Cut from body). The section / profile lists take a face as its whole object."""

    def test_loft_section_from_a_face(self):
        from Gui import pick_list as pl
        model = pl.PickList(_tool_slots("Loft"))
        self.assertEqual(model.add("K15_surface.Face1"), "sections")
        self.assertEqual(model.add("K15_top.Face1"), "sections")
        self.assertEqual(model.refs("sections"), ["K15_surface", "K15_top"])
        self.assertEqual(model.refs("guide_first_face"), [])

    def test_sweep_profile_from_a_face(self):
        from Gui import pick_list as pl
        model = pl.PickList(_tool_slots("Sweep"))
        self.assertEqual(model.add("K15_surface.Face1"), "profiles")
        self.assertEqual(model.refs("cut_from"), [])


class SweepSecondPickIsThePath(unittest.TestCase):
    """BUG-4184: in Sweep every pick after the profile went to Profiles (no limit) until the Path radio was clicked,
    then Enter said "pick the path". One profile hands the next pick to Path; a further click on the profile is not
    a path pick, and Profiles still takes more sections when it is made active again."""

    def test_profile_then_path(self):
        from Gui import pick_list as pl
        model = pl.PickList(_tool_slots("Sweep"))
        self.assertEqual(model.add("Profile.Edge1"), "profiles")
        self.assertEqual(model.active, "path")
        self.assertIsNone(model.add("Profile.Edge2"))
        self.assertEqual(model.add("Spine.Edge1"), "path")
        self.assertEqual(model.add("Spine.Edge2"), "path")
        model.active = "profiles"
        self.assertEqual(model.add("Profile2.Edge1"), "profiles")
        self.assertEqual(model.active, "profiles")
        self.assertEqual(model.refs("profiles"), ["Profile", "Profile2"])
        self.assertEqual(model.refs("path"), ["Spine.Edge1", "Spine.Edge2"])


class PullKeepRelationsInView(unittest.TestCase):
    """BUG-4224: Pull's Keep relations switch sat in the collapsed Advanced group at the bottom of the panel, below
    the fold, so turning neighbour growth off took a scroll. It is shown with Pull's main options (planar and
    cylindrical); Relations to keep stays in Advanced, and the field order (the evidence suites') is unchanged."""

    def test_keep_relations_is_a_main_option(self):
        direct = (ROOT / "Gui/commands_direct.py").read_text(encoding="utf-8")
        self.assertIn('def relation_fields(group="Advanced", keep_group=None):', direct)
        self.assertIn("group=group if keep_group is None else keep_group", direct)
        pull = (ROOT / "Gui/commands.py").read_text(encoding="utf-8")
        block = pull[pull.index('if default_mode == "Planar":  # 3-A'):pull.index('if default_mode == "Sketch region":  # AFU')]
        self.assertEqual(block.count('relation_fields(keep_group="")'), 2)
        self.assertNotIn("relation_fields()", block)


if __name__ == "__main__":
    unittest.main()


class MeasureWholeBody(unittest.TestCase):
    """BUG-4250 (ruling Q4): Measure's "Body" control was a group of report options, so a face picked in the view
    was always measured as a face; a body volume needed a tree pick. The form now has a "Measure the whole body"
    switch: on, every canvas pick reads as its body, in the live reading and at Done."""

    def setUp(self):
        with patch_modules({"FoamApp": types.SimpleNamespace(), "FoamGui": types.SimpleNamespace()}):
            sys.modules.pop("Gui.measure_live", None)
            self.ml = importlib.import_module("Gui.measure_live")
            sys.modules.pop("Gui.measure_live", None)

    @staticmethod
    def picked(name, *subs):
        return types.SimpleNamespace(Object=types.SimpleNamespace(Name=name), SubElementNames=subs)

    def test_done_reads_a_face_as_its_body(self):
        done = self.ml.done_refs
        self.assertEqual(done([self.picked("Box", "Face3")]), ["Box.Face3"])  # switch off: as before
        self.assertEqual(done([self.picked("Box", "Face3")], whole_body=True), [])  # one body: its body report
        self.assertEqual(done([self.picked("Box", "Face3", "Edge1"), self.picked("Cyl", "Face1")], whole_body=True),
                         ["Box", "Cyl"])  # two bodies, each once

    def test_switch_sets_the_flag_and_reads_the_picks_again(self):
        wire = _function_from("Gui/commands.py", "wire_whole_body")

        class Signal:
            def __init__(self):
                self.slots = []

            def connect(self, slot):
                self.slots.append(slot)

        box = types.SimpleNamespace(checked=False, toggled=Signal())
        box.isChecked = lambda: box.checked
        calls = []
        reading = types.SimpleNamespace(_foamcad_refresh=lambda: calls.append(flag[0]))
        flag = [None]
        wire(types.SimpleNamespace(_foamcad_fields={"whole_body": (box, "bool")}), flag, [reading])
        self.assertEqual((flag, calls), ([False], [False]))
        box.checked = True
        box.toggled.slots[0](True)
        self.assertEqual((flag, calls), ([True], [False, True]))

    def test_measure_form_has_the_switch(self):
        text = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        body = text[text.index("class Measure(_FoamCADCommand):"):text.index("class _Boolean(")]
        self.assertIn('OptionField("whole_body", "Measure the whole body", "bool"', body)
        self.assertIn('done_refs(FoamGui.Selection.getSelectionEx(), whole_body=bool(values.get("whole_body")))', body)
        self.assertIn("live_reading(body, whole_body)", body)
        self.assertIn("wire_whole_body(dock, whole_body, readings)", body)
        live = (ROOT / "Gui" / "measure_live.py").read_text(encoding="utf-8")
        self.assertIn("selection_picks(bool(whole_body[0]))", live)


class DoneAfterCommitUnedited(unittest.TestCase):
    """BUG-4197 (ruling Q5): Create Cylinder with Keep tool open kept its values after a commit, and Done made a
    second, identical cylinder. Done on a form not edited since its last commit now closes the tool; Enter, an edit
    or (for Measure, which reads the selection) a new pick still commits."""

    def test_rule(self):
        closes = _function_from("Gui/options_host.py", "done_closes_unedited")
        self.assertFalse(closes(None, (), False))  # no commit yet: Done applies as before (D5)
        self.assertTrue(closes((), (), False))  # kept after a commit, nothing edited: Done closes
        self.assertFalse(closes((), (), True))  # an edit since the commit: Done commits it
        self.assertFalse(closes((("D", "Box", ("Face1",)),), (("D", "Box", ("Face2",)),), False))  # a new pick

    def test_form_records_the_commit_and_done_reads_it(self):
        host = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        stay = host[host.index("    def stay_on_result(result, after):"):host.index("    def reopen(mode")]
        self.assertIn("after_commit[0] = commit_picks()", stay)  # a form kept as it is (Cylinder)
        self.assertIn("reopen(mode, on_result=after is None)", stay)  # a form re-opened on its result
        self.assertIn("after_commit[0] = commit_picks()", host[host.index("    def loop_again():"):])
        self.assertIn("_CARRY[0] = (opening or carry_key(tool_id), changed, keep, initial, committed, on_result)", host)
        done = host[host.index("    def apply_by_hand():"):host.index("    apply_button.clicked.connect")]
        self.assertLess(done.index("done_closes_unedited(after_commit[0], commit_picks(), touched_since_open())"),
                        done.index("apply_values()"))
        enter = host[host.index("    def enter_values():"):host.index("    def clear_field_error(")]
        self.assertNotIn("after_commit[0]", enter)  # Enter still commits (kept_after_commit is D5, lane A BUG-4187)


class UndoToSavedState(unittest.TestCase):
    """BUG-4280: paste a body, then Ctrl+Z back to the saved state: the tab kept "*" (the core never clears the mark
    once set) and the Move the paste opened stayed open on nothing. The history observer now counts the undo steps
    from the last save (or the open) and clears the mark when an undo or redo lands there; the paste's Move ends
    when an undo takes the paste back."""

    class _Mark:
        def __init__(self):
            self.modified, self.cleared = {}, []

        def is_modified(self, name):
            return self.modified.get(name, False)

        def clear(self, name):
            self.cleared.append(name)

    def setUp(self):
        from Gui.history_observer import HistoryObserver
        from foamcad.observer import DocumentSnapshot

        self.doc = types.SimpleNamespace(Name="House", FileName="C:/w/House.foamcad", UndoCount=0, RedoCount=0,
                                         Restoring=False, HasPendingTransaction=False, Transacting=False,
                                         Recomputing=False)
        self.observer = HistoryObserver(lambda _doc: None, lambda _doc: DocumentSnapshot())
        self.observer.reconcile = lambda *_a: None
        self.observer._sync_semantics = lambda *_a: None
        self.mark = self.observer.modified_mark = self._Mark()
        self.observer.state(self.doc)['loading'] = True  # the open's restore
        self.observer.finish_restores()

    def commit(self):
        self.doc.UndoCount += 1
        self.observer.slotCommitTransaction(self.doc)

    def save(self):
        self.observer.slotFinishSaveDocument(self.doc, "C:/w/House.foamcad")
        self.assertEqual(self.mark.cleared, ["House"])  # BUG-5030: the save itself clears it
        self.mark.cleared.clear()

    def test_undo_of_a_paste_after_the_open_clears_the_mark(self):
        self.commit()  # Paste
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, ["House"])

    def test_undo_short_of_the_saved_state_keeps_it_and_redo_back_clears_it(self):
        self.commit()
        self.save()
        self.commit()
        self.commit()
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, [])
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, ["House"])
        self.observer.slotUndoDocument(self.doc)  # before the save: modified again
        self.observer.slotRedoDocument(self.doc)
        self.assertEqual(self.mark.cleared, ["House", "House"])

    def test_a_new_step_after_undoing_past_the_save_loses_it(self):
        self.commit()
        self.save()
        self.observer.slotUndoDocument(self.doc)
        self.commit()  # drops the redo list holding the saved state
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, [])

    def test_a_change_outside_the_undo_history_loses_it(self):
        obj = types.SimpleNamespace(Document=self.doc, Name="Box", getPropertyStatus=lambda prop: [])
        self.commit()
        self.observer.slotChangedObject(obj, "Placement")  # no transaction open: no undo takes it back
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, [])

    def test_changes_undo_can_take_back_or_the_mark_ignores_keep_it(self):
        hidden = types.SimpleNamespace(Document=self.doc, Name="Box", getPropertyStatus=lambda prop: ["NoModify"])
        self.observer.slotChangedObject(hidden, "Visibility")
        self.doc.HasPendingTransaction = True
        self.observer.slotChangedObject(types.SimpleNamespace(Document=self.doc, Name="Box"), "Placement")
        self.commit()
        self.doc.HasPendingTransaction = False
        self.doc.Recomputing = True
        self.observer.slotChangedObject(types.SimpleNamespace(Document=self.doc, Name="Box"), "Shape")
        self.doc.Recomputing = False
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, ["House"])

    def test_a_document_opened_with_the_mark_or_never_saved_is_not_tracked(self):
        self.mark.modified["Other"] = True
        other = types.SimpleNamespace(Name="Other", FileName="C:/w/O.foamcad", UndoCount=0, RedoCount=0,
                                      Restoring=False)
        self.observer.state(other)['loading'] = True
        new = types.SimpleNamespace(Name="Unnamed", FileName="", UndoCount=0, RedoCount=0, Restoring=False)
        self.observer.state(new)['loading'] = True
        self.observer.finish_restores()
        self.assertNotIn("Other", self.observer.saved_at)
        self.assertNotIn("Unnamed", self.observer.saved_at)

    def test_the_mark_is_cleared_after_the_history_recompute(self):
        queued = []
        self.observer.defer = lambda _ms, fn: queued.append(fn)
        self.commit()
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.mark.cleared, [])
        self.assertEqual(len(queued), 2)  # the history recompute first, then the mark
        queued[1]()
        self.assertEqual(self.mark.cleared, ["House"])

    def test_the_paste_move_ends_with_the_paste(self):
        ends = _function_from("Gui/commands_display.py", "paste_move_ends")
        move, form = object(), object()
        held = ("House", ("Body001",), "Body", move, form)
        self.assertTrue(ends(held, ["Body"], move, None, []))  # armed Move, paste undone
        self.assertTrue(ends(held, ["Body"], None, form, []))  # the Move form, paste undone
        self.assertFalse(ends(held, ["Body", "Body001"], move, form, []))  # the paste is still there
        self.assertFalse(ends(held, ["Body"], move, form, ["Body"]))  # something else picked since
        self.assertFalse(ends(held, ["Body"], object(), object(), []))  # another tool or form since
        self.assertFalse(ends(None, ["Body"], move, form, []))

    def test_show_pasted_holds_the_move_it_opened(self):
        text = (ROOT / "Gui" / "commands_display.py").read_text(encoding="utf-8")
        shown = text[text.index("def _show_pasted("):text.index("#: BUG-4280")]
        self.assertIn("_hold_paste_move(doc_name, [obj.Name for obj in tops], body.Label, toolmode.armed(), "
                      "options_host._find())", shown)
        self.assertIn("after_history(_after_paste_history)", text)


class PullCommitWording(unittest.TestCase):
    """BUG-4283: after a Pull kept open, the status read "committed" (the bare status word put above the commit's
    warnings) and "carries a 1.254 mm tolerance it inherited; ... recompute it on a build with the refine fix
    (BUG-2474)". The kept-open report drops the bare word; the tolerance note is in plain words."""

    def test_kept_open_report_has_no_bare_committed_line(self):
        from Gui.result_text import kept_open_text

        text = kept_open_text("Pull", "committed\nPullRadius already had a 1.254 mm edge tolerance")
        self.assertNotIn("committed", text)
        self.assertIn("Pull applied (one undo step)", text)
        self.assertTrue(text.endswith("PullRadius already had a 1.254 mm edge tolerance"))
        self.assertNotIn("committed", kept_open_text("Pull", "committed"))

    def test_inherited_tolerance_note_in_plain_words(self):
        from Gui.result_text import plain_message

        source = (ROOT / "foamcad" / "facade" / "dispatch.py").read_text(encoding="utf-8")
        start = source.index("if damaged(shape):")
        warning = source[start:source.index("continue", start)]
        self.assertNotIn("BUG-", warning)
        self.assertNotIn("build", warning)
        shown = plain_message("DIRECT.PULL.CYLINDRICAL: PullRadius already had a 1.254 mm edge tolerance (looser than "
                              "its shape needs) from an earlier step; this step kept it as it was")
        self.assertNotIn("DIRECT.", shown)
        self.assertIn("PullRadius already had a 1.254 mm edge tolerance", shown)


class CommitValidityInInventory(unittest.TestCase):
    """BUG-4288: a Pull (505 faces) and a Hole (Body, 507 faces) on the M10b body committed valid results (the commit's
    `_checked_valid` / worker attest ran isValid on them), but the inventory lists a shape past 500 faces as unchecked
    (None, `on_request`), and the audit read that as invalid. The commit's verdict is now carried into the inventory
    row: the result's own shape, or a Body's Tip shape, known valid in this process."""

    class _Shape:
        def __init__(self, tshape, faces):
            self.tshape, self.faces, self.Orientation = tshape, faces, "Forward"
            self.Matrix = types.SimpleNamespace(A=(1.0,))

        def isPartner(self, other):
            return getattr(other, "tshape", None) == self.tshape

        def isEqual(self, other):
            return other is self

        def countElement(self, kind):
            return self.faces if kind == "Face" else 0

    def setUp(self):
        from foamcad.direct import stack
        from foamcad.query import read_models
        self.stack, self.rm = stack, read_models
        self.saved = (list(stack._VALID), list(read_models._VALIDITY))
        stack._VALID[:] = []
        read_models._VALIDITY[:] = []

    def tearDown(self):
        self.stack._VALID[:], self.rm._VALIDITY[:] = self.saved

    def test_committed_pull_result_reads_valid(self):
        result = self._Shape("pull", 505)
        self.stack.mark_valid(result)  # what the commit's `_checked_valid` (or the worker's attest) records
        obj = types.SimpleNamespace(Name="Pull004", isDerivedFrom=lambda t: False)
        self.rm.carry_commit_validity(obj, result, result)
        self.assertIs(self.rm.known_validity(result), True)

    def test_body_reads_its_validated_tip(self):
        tip = self._Shape("hole", 507)
        self.stack.mark_valid(tip)
        body_shape = self._Shape("body", 507)  # PartDesign builds the Body's shape anew: no partner of the tip's
        body = types.SimpleNamespace(Name="Body", Tip=types.SimpleNamespace(Shape=tip),
                                     isDerivedFrom=lambda t: t == "PartDesign::Body")
        self.rm.carry_commit_validity(body, body_shape, body_shape)
        self.assertIs(self.rm.known_validity(body_shape), True)
        framed = self._Shape("hole-in-frame", 507)  # a feature in a Body is read through a moved copy
        self.rm.carry_commit_validity(types.SimpleNamespace(isDerivedFrom=lambda t: False), tip, framed)
        self.assertIs(self.rm.known_validity(framed), True)

    def test_unchecked_and_small_shapes_are_not_carried(self):
        unknown = self._Shape("old", 505)  # nothing validated it in this process: stays on request
        self.rm.carry_commit_validity(types.SimpleNamespace(isDerivedFrom=lambda t: False), unknown, unknown)
        self.assertIsNone(self.rm.known_validity(unknown))
        small = self._Shape("small", 500)  # the inventory checks it itself
        self.stack.mark_valid(small)
        self.rm.carry_commit_validity(types.SimpleNamespace(isDerivedFrom=lambda t: False), small, small)
        self.assertEqual(self.rm._VALIDITY, [])

    def test_inventory_rows_carry_it(self):
        source = (ROOT / "foamcad" / "query" / "read_models.py").read_text(encoding="utf-8")
        self.assertIn("carry_commit_validity(obj, shape, framed)", source)

    def test_gui_commit_adopted_from_a_worker_reads_valid(self):
        """BUG-4288 (R12-C1b reopen): the GUI runs Hole and Pull in a pool worker (scheduled mode). The worker's
        commit guard validated the results there; the master adopts exact copies (new TShapes) that nothing had
        recorded valid, so the inventory still listed Hole and Pull005 as None / on_request."""
        import dataclasses
        from foamcad.facade.envelope import LifecycleState
        from foamcad.sched import adopt as adopt_mod

        ref = lambda name: types.SimpleNamespace(kind="object", identifier=name)  # noqa: E731

        @dataclasses.dataclass
        class Result:
            status: LifecycleState = LifecycleState.COMMITTED
            findings: list = dataclasses.field(default_factory=list)
            timings: dict = dataclasses.field(default_factory=dict)
            created: list = dataclasses.field(default_factory=list)
            modified: list = dataclasses.field(default_factory=list)
            new_revision: object = None
            journal_entry: object = None

        def doc(shapes):
            objects = {name: types.SimpleNamespace(Name=name, Shape=shape, isDerivedFrom=lambda t: False)
                       for name, shape in shapes.items()}
            return types.SimpleNamespace(getObject=objects.get)

        # worker side: the commit validated Pull005's result; Body001 (unchanged geometry) was not checked
        pull_w = self._Shape("pull-worker", 521)
        self.stack.mark_valid(pull_w)
        result = Result(created=[ref("Pull005")], modified=[ref("Body001")])
        names = adopt_mod.validated_names(doc({"Pull005": pull_w, "Body001": self._Shape("body-w", 506)}), result)
        self.assertEqual(names, ["Pull005"])

        # master side: the change set installed a copy with its own TShape
        self.stack._VALID[:] = []
        pull_m, body_m = self._Shape("pull-master", 521), self._Shape("body-master", 506)
        facade = unittest.mock.MagicMock()
        facade._document = doc({"Pull005": pull_m, "Body001": body_m})
        facade._finalize_commit.return_value = types.SimpleNamespace(entry_id="e1")
        child = {"regions": {}, "regions_before": {}, "row": {}, "inventory": {}}
        with unittest.mock.patch.object(adopt_mod, "state_mirror", unittest.mock.MagicMock()), \
                unittest.mock.patch.object(adopt_mod, "_context", lambda *a: types.SimpleNamespace(timings={})), \
                unittest.mock.patch.object(adopt_mod, "POST_APPLY", []):
            adopt_mod.adopt(facade, unittest.mock.MagicMock(cancellation_token=None), result,
                            {"child": child, "valid_shapes": names}, merge=lambda: None)
        obj = types.SimpleNamespace(Name="Pull005", isDerivedFrom=lambda t: False)
        self.rm.carry_commit_validity(obj, pull_m, pull_m)  # what the inventory row does next
        self.assertIs(self.rm.known_validity(pull_m), True)
        self.assertFalse(self.stack.known_valid(body_m))  # only what the worker validated

    def test_worker_reports_what_it_validated(self):
        source = (ROOT / "foamcad" / "sched" / "worker_facade.py").read_text(encoding="utf-8")
        self.assertIn('outcome["valid_shapes"] = adopt.validated_names(doc, result)', source)


class ToolAndGrammarWording(unittest.TestCase):
    """BUG-4293: (a) a Move Body commit kept open read "Move Face applied" (the Move form's title); (b) "Face6 is a
    offset surface"; (c) the Thicken refusal named "OCCT thick solid"; (d) the Pull tolerance note (BUG-4283)."""

    def test_move_body_commit_names_the_move_made(self):
        from Gui.result_text import kept_open_text

        self.assertTrue(kept_open_text("Move Face", "committed", "DIRECT.MOVE.BODY").startswith(
            "Move Body applied (one undo step)"))
        self.assertTrue(kept_open_text("Move Face", "committed", "DIRECT.MOVE.COMPONENT").startswith(
            "Move Component applied"))
        self.assertTrue(kept_open_text("Move Face", "committed", "DIRECT.MOVE.FACE").startswith("Move Face applied"))
        self.assertTrue(kept_open_text("Pull", "committed", "DIRECT.PULL.PLANAR").startswith("Pull applied"))
        source = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn('getattr(result, "command_id", "") or "", removed=removed),\n', source)  # M7 D-B074-3

    def test_vowel_kind_takes_an(self):
        from foamcad.facade import messages

        shown = messages.user_text("DIRECT.MOVE.FACE: Face6 is a offset surface, not a plane. DIRECT.MOVE.FACE is "
                                   "certified for planar faces only.")
        self.assertIn("Face6 is an offset surface, not a plane", shown)
        self.assertEqual(messages.leaks(shown), [], shown)
        self.assertIn("article", messages.leaks("Face6 is a offset surface"))
        for kind in ("ellipse", "OffsetSurface", "arc", "involute"):
            self.assertIn("is an " + kind, messages.user_text("Edge1 is a %s" % kind))
        self.assertTrue(messages.user_text("Edge1 is a %s" % "extruded surface").endswith("an extruded surface"))
        for kept in ("a unit vector", "a one-sided offset", "a uniform wall", "faces a and b", "a U-bend",
                     "a cylinder", "Area offset"):
            self.assertEqual(messages.leaks(kept), [], kept)

    def test_thicken_route_in_plain_words(self):
        source = (ROOT / "foamcad" / "cad" / "thicken_robust.py").read_text(encoding="utf-8")
        self.assertNotIn('ThickenFailed(f"OCCT', source)
        self.assertEqual(source.count('ThickenFailed(f"one-piece offset'), 4)

    def test_pull_tolerance_note_has_no_internal_advice(self):
        source = (ROOT / "foamcad" / "facade" / "dispatch.py").read_text(encoding="utf-8")
        start = source.index("if damaged(shape):")
        warning = source[start:source.index("continue", start)]
        self.assertNotIn("refine fix", warning)
        self.assertNotIn("inherited", warning)


class UntouchedPoseAsShown(unittest.TestCase):
    """BUG-4232 (R12-C2b reopen) and R12-C2 P1: an untouched Move Body / Move Component / Place Component panel
    sends the current position rounded to 4 decimals (-46.3626 for Shaft's -46.362582). The exact-pose test missed
    it, so a 1.8e-5 mm move was committed as an undo step on every Enter. Values within half a shown step of the
    current pose are no change (the D20 note, no undo step); any other typed value still moves."""

    class _Vec:
        def __init__(self, x, y, z):
            self.x, self.y, self.z = x, y, z

        def __sub__(self, other):
            return type(self)(self.x - other.x, self.y - other.y, self.z - other.z)

        @property
        def Length(self):  # noqa: N802 - FoamCAD API
            return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)

    def _pose(self, q=(0.0, 0.0, 0.0, 1.0)):
        return types.SimpleNamespace(Base=self._Vec(-46.362582, -30.0, 44.0), Rotation=types.SimpleNamespace(Q=q))

    def _shown(self, position, rotation=None, relative=True, posed_q=(0.0, 0.0, 0.0, 1.0)):
        from foamcad.cad import features, reference_frames
        from foamcad.facade.envelope import Quantity

        unit = position[3] if len(position) == 4 else "mm"
        params = {"position": [Quantity(v, unit) for v in position[:3]], "relative_rotation": relative}
        if rotation is not None:
            params["rotation"] = Quantity(rotation, "deg")
        target = types.SimpleNamespace(Name="Shaft", Label="Shaft", Placement=self._pose())
        with unittest.mock.patch.object(features, "place_pose", lambda *_a, **_k: self._pose(posed_q)), \
                unittest.mock.patch.object(features, "_place_frame", lambda *_a, **_k: (None, None)), \
                unittest.mock.patch.object(reference_frames, "world_placement", lambda _t: None), \
                unittest.mock.patch.object(reference_frames, "anchor_in_frame",
                                           lambda *_a: self._Vec(-46.362582, -30.0, 44.0)):
            return features.pose_as_shown(target, params, None)

    def test_the_rounded_current_position_is_no_change(self):
        self.assertTrue(self._shown((-46.3626, -30.0, 44.0)))
        self.assertTrue(self._shown((-46.3626, -30.0, 44.0), rotation=0.0))  # Place: Rotate by 0, relative

    def test_a_typed_step_still_moves(self):
        self.assertFalse(self._shown((-46.3627, -30.0, 44.0)))
        self.assertFalse(self._shown((-46.3625, -30.0, 44.0)))
        self.assertFalse(self._shown((-46.3626, -30.0001, 44.0)))
        self.assertFalse(self._shown((-46.3626, -30.0, 44.0), rotation=5.0))
        self.assertFalse(self._shown((-46.3626, -30.0, 44.0), rotation=0.0, relative=False,
                                     posed_q=(0.0, 0.0, 0.7071067811865476, 0.7071067811865476)))

    def test_the_step_is_in_the_shown_unit(self):
        self.assertTrue(self._shown((-1.8253, -1.1811, 1.7323, "in")))
        self.assertFalse(self._shown((-1.8254, -1.1811, 1.7323, "in")))

    def test_place_component_writes_nothing_and_gives_the_note(self):
        from foamcad.cad import features
        from foamcad.facade.envelope import Quantity

        pose = self._pose()
        target = types.SimpleNamespace(Name="Shaft", Label="Shaft", Placement=pose)
        ctx = types.SimpleNamespace(no_change="", command=types.SimpleNamespace(
            command_id="CAD.ASSEMBLY.PLACE", params={"target": "Shaft", "position": [Quantity(-46.3626, "mm")] * 3}))
        with unittest.mock.patch.object(features, "_object", lambda _c, _n: target), \
                unittest.mock.patch.object(features, "pose_as_shown", lambda *_a: True), \
                unittest.mock.patch.object(features, "place_pose", side_effect=AssertionError("posed")):
            features.assembly_place(ctx)
        self.assertIs(target.Placement, pose)
        self.assertIn("No change: Shaft is already at these values", ctx.no_change)

    def test_the_facade_answers_the_handler_note_as_d20(self):
        from foamcad.facade import dispatch

        ctx = types.SimpleNamespace(no_change="CAD.ASSEMBLY.PLACE: No change: x", created=[], deleted=[],
                                    command=types.SimpleNamespace(command_id="CAD.ASSEMBLY.PLACE", params={}))
        self.assertEqual(dispatch.Facade._noop_rule(types.SimpleNamespace(_document=None), ctx, {}),
                         "CAD.ASSEMBLY.PLACE: No change: x")
        self.assertIn("no_change: str = \"\"", (ROOT / "foamcad" / "facade" / "dispatch.py").read_text(
            encoding="utf-8"))


class DerivedChangesKeepTheSavedState(unittest.TestCase):
    """BUG-4280 (R12-C2b reopen): paste -> Ctrl+Z / Ctrl+Y / Ctrl+Z back to the saved state kept "*" (also Pull Planar
    on House_c). The paste's closing recompute is a DOC.RECOMPUTE applied from a worker outside any transaction, under
    the observer's governed section; it counted as a change outside the undo history and dropped the saved position,
    so no undo could clear the mark. And a derived change after the clear (the history recompute's rebuilt shapes, a
    preview, an aborted step) set the core's mark again with nothing to clear it."""

    _Mark = UndoToSavedState._Mark
    commit = UndoToSavedState.commit

    def setUp(self):
        UndoToSavedState.setUp(self)
        self.doc.Objects = []  # nothing Touched: the history recompute has nothing to do
        self.queued = []
        self.observer.defer = lambda _ms, fn: self.queued.append(fn)

    def run_queued(self):
        while self.queued:
            self.queued.pop(0)()

    def box(self, status=()):
        return types.SimpleNamespace(Document=self.doc, Name="Box", getPropertyStatus=lambda _p: list(status))

    def test_a_governed_refresh_outside_any_transaction_keeps_the_saved_position(self):
        self.commit()  # Paste (stock command, one undo step)
        with self.observer.suspend(self.doc):  # the worker's DOC.RECOMPUTE applied on the GUI thread
            self.observer.slotChangedObject(self.box(), "Shape")
        self.observer.slotUndoDocument(self.doc)
        self.observer.slotRedoDocument(self.doc)
        self.observer.slotUndoDocument(self.doc)
        self.run_queued()
        self.assertEqual(self.observer.saved_at["House"], 0)
        self.assertIn("House", self.mark.cleared)

    def test_a_derived_change_after_the_clear_is_cleared_again(self):
        self.commit()
        self.observer.slotUndoDocument(self.doc)
        self.run_queued()
        cleared = len(self.mark.cleared)
        self.doc.Recomputing = True  # the history recompute (or a later worker rebuild) sets the mark again
        self.observer.slotChangedObject(self.box(), "Shape")
        self.observer.slotChangedObject(self.box(), "Placement")
        self.doc.Recomputing = False
        self.assertEqual(len(self.queued), 1)  # one queued clear per document
        self.run_queued()
        self.assertEqual(len(self.mark.cleared), cleared + 1)
        self.observer.slotAbortTransaction(self.doc)  # an aborted preview step leaves the document as saved
        self.run_queued()
        self.assertEqual(len(self.mark.cleared), cleared + 2)

    def test_an_edit_away_from_the_saved_state_is_not_cleared(self):
        self.doc.HasPendingTransaction = True  # a real edit in its transaction at the saved state
        self.observer.slotChangedObject(self.box(), "Placement")
        self.doc.HasPendingTransaction = False
        self.commit()
        self.run_queued()
        self.assertEqual(self.mark.cleared, [])
        self.observer.slotChangedObject(self.box(), "Placement")  # a script edit outside the history: still lost
        self.assertIsNone(self.observer.saved_at["House"])


class PerpendicularFlip(unittest.TestCase):
    """BUG-4307: Mate Perpendicular + Flip failed "the native solver did not hold the Perpendicular mate (residual
    90)": the native flip turned the free part's face against the other one (180 deg), where the Perpendicular
    constraint has no slope, so the solver did not move it. Flip is now applied after the solve: the free part turns
    half a turn about the other face's normal, through its own face, so its face points the other way at 90 deg."""

    def setUp(self):
        from foamcad.cad import assembly_mates as am

        self.am = am
        self.fixed = am.describe_kind("plane", (0, 0, 8), (0, 0, 1))
        self.moving = am.describe_kind("plane", (55, 0, 5.5), (1, 0, 0))
        self.ref1 = (types.SimpleNamespace(Label="Housing"), "Face1")
        self.ref2 = (types.SimpleNamespace(Label="Hinge"), "Face1")
        self.assembly = types.SimpleNamespace(Document=types.SimpleNamespace(recompute=lambda: None))

    def flip(self, after_dir, mover=True):
        am, turned = self.am, []
        after = am.describe_kind("plane", (55, 0, 5.5), after_dir)
        with unittest.mock.patch.object(am, "_mover", lambda *_a: (self.ref2[0], 1) if mover else (None, 0)), \
                unittest.mock.patch.object(am, "_turn_mover", lambda *a: turned.append(a[2:])), \
                unittest.mock.patch.object(am, "_verify_or_raise", lambda *_a, **_k: (self.fixed, after, 0.0)):
            result = am._flip_perpendicular(None, self.assembly, "Perpendicular", self.ref1, self.ref2, self.fixed,
                                            self.moving, distance=None, angle_deg=None)
        return result, turned

    def test_flip_turns_the_free_part_half_about_the_other_normal(self):
        (d1, d2, res), turned = self.flip((-1, 0, 0))
        self.assertEqual(turned, [((55, 0, 5.5), (0, 0, 1), 180.0)])  # through its own face: it stays in place
        self.assertEqual(res, 0.0)
        self.assertLess(self.am.residual("Perpendicular", d1, d2), 1e-9)

    def test_flip_turned_back_or_nothing_free_is_refused_in_words(self):
        from foamcad.cad.handlers import GeometryError

        with self.assertRaisesRegex(GeometryError, "Flip cannot turn Housing or Hinge"):
            self.flip((1, 0, 0))  # the solve turned it back: other relations hold it
        with self.assertRaisesRegex(GeometryError, "Flip cannot turn"):
            self.flip((-1, 0, 0), mover=False)

    def test_perpendicular_flips_after_the_solve(self):
        self.assertIn("Perpendicular", self.am.FLIP_AFTER_SOLVE)
        text = (ROOT / "foamcad" / "cad" / "assembly_mates.py").read_text(encoding="utf-8")
        body = text[text.index("def create_mate("):text.index("def _refusal_hint(")]
        self.assertLess(body.index("_verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2),"),
                        body.index("_flip_perpendicular(ctx, assembly, mate, ref1, ref2"))


class LateSyncAckAfterClose(unittest.TestCase):
    """BUG-4308: a document closed with a pool sync in flight: the late ack reached `_sync_failed`, whose read of the
    master's ChangeSeq raised ReferenceError ("deleted object") and wrote a crash report. The ack is now dropped, with
    a debug log line only."""

    def executor(self, gone):
        from foamcad.sched.pool_executor import PoolExecutor

        def seq():
            if gone:
                raise ReferenceError("Cannot access attribute 'ChangeSeq' of deleted object")
            return 7

        executor = PoolExecutor.__new__(PoolExecutor)
        record = types.SimpleNamespace(acked_seq=5)
        executor.master = types.SimpleNamespace(seq=seq, replicas={"w1": record}, note_ack=lambda *_a: True)
        executor.file_synced = set()
        return executor, record

    def test_a_late_ack_for_a_closed_document_is_dropped(self):
        executor, record = self.executor(gone=True)
        plan = types.SimpleNamespace(cleanup=None)
        with self.assertLogs("foamcad.sched.pool_executor", level="DEBUG") as logged:
            executor._ack("w1", plan, RuntimeError("worker gone"))
            executor._ack("w1", plan, object())
        self.assertEqual(record.acked_seq, 5)
        self.assertIn("after its document closed", logged.output[0])

    def test_an_ack_for_an_open_document_is_still_counted(self):
        executor, record = self.executor(gone=False)
        executor._ack("w1", types.SimpleNamespace(cleanup=None), RuntimeError("worker gone"))
        self.assertIsNone(record.acked_seq)
        self.assertEqual((executor.sync_failures, executor.failed_seq), (1, 7))


class LightweightKeepsFaceJoints(unittest.TestCase):
    """BUG-4316: CAD.ASSEMBLY.LIGHTWEIGHT on A1 Shaft rolled back with "R3_shaft_concentric_bore004: Shape index 9
    out of bound 6": the joint re-read Face9 from the 6-face box. Its connector now keeps the exact shape's placement
    (Detach) while the part is a box, and a Distance joint, which measures from the part's own faces, is refused."""

    def setUp(self):
        import test_assembly_scale as ts  # noqa: PLC0415

        self.ts = ts
        self.scale = ts.scale
        self.doc = ts.Doc()
        self.assembly = self.doc.add(ts.Obj("Assembly", "Assembly::AssemblyObject"))
        self.group = self.doc.add(ts.Obj("Joints", "Assembly::JointGroup"))
        part = self.doc.add(ts.Obj("ShaftPart"))
        housing_part = self.doc.add(ts.Obj("HousingPart"))
        self.shaft = self.doc.add(ts.Link("Shaft", part))
        self.housing = self.doc.add(ts.Link("Housing", housing_part))
        self.assembly.Group = [self.shaft, self.housing, self.group]
        self.r3 = self.joint("R3_shaft_concentric_bore004", (self.shaft, ["Face9"]), (self.housing, ["Face1"]))
        for original, patch in (("_bbox_of", lambda src: (0.0, 0.0, 0.0, 1.0, 1.0, 1.0)),
                                ("_box_shape", lambda bbox: ("box", tuple(bbox)))):
            previous = getattr(self.scale, original)
            setattr(self.scale, original, patch)
            self.addCleanup(setattr, self.scale, original, previous)

    def joint(self, name, ref1, ref2, kind="Revolute", detach2=False):
        joint = self.doc.add(self.ts.Obj(name, "App::FeaturePython"))
        joint.Reference1, joint.Reference2 = ref1, ref2
        joint.JointType, joint.Detach1, joint.Detach2, joint.Suppressed = kind, False, detach2, False
        self.group.Group.append(joint)
        return joint

    def run_op(self, **params):
        ctx = self.ts.context(self.doc, "CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Assembly", targets=["Shaft"], **params)
        self.scale.HANDLERS["CAD.ASSEMBLY.LIGHTWEIGHT"](ctx)
        return ctx

    def test_the_shafts_connector_keeps_its_exact_placement_and_is_given_back(self):
        other = self.joint("J1_flange_flip", (self.housing, ["Face4"]), (self.shaft, ["Face20"]), detach2=False)
        self.run_op()
        self.assertTrue(self.scale.is_lightweight(self.shaft))
        self.assertEqual((self.r3.Detach1, self.r3.Detach2), (True, False))   # only the Shaft side
        self.assertEqual((other.Detach1, other.Detach2), (False, True))
        self.run_op(enabled=False)
        self.assertFalse(self.scale.is_lightweight(self.shaft))
        self.assertEqual((self.r3.Detach1, other.Detach2), (False, False))
        self.assertEqual(getattr(self.shaft, self.scale.DETACH_PROPERTY), "")

    def test_a_connector_the_user_detached_stays_detached(self):
        self.r3.Detach1 = True
        self.run_op()
        self.run_op(enabled=False)
        self.assertTrue(self.r3.Detach1)

    def test_a_distance_joint_is_refused_naming_the_joint(self):
        self.joint("D1_gap", (self.shaft, ["Face3"]), (self.housing, ["Face2"]), kind="Distance")
        with self.assertRaises(Exception) as caught:
            self.run_op()
        self.assertIn("D1_gap", str(caught.exception))
        self.assertIn("Shaft", str(caught.exception))
        self.assertFalse(self.scale.is_lightweight(self.shaft))
        self.assertFalse(self.r3.Detach1)


class SectionFacesStayPickable(unittest.TestCase):
    """BUG-4323: with a section on, a face seen through the cut is the click's hit, not the clip jack's in-plane
    slab. The slab (a wireframe cube as wide as the scene box, on the plane) took every ray pick behind the plane,
    so a real click selected nothing while input_probe (which skips nodes outside a view provider) named the face.
    Built as `panel._apply_section` builds it, with Coin's own ray pick, as the viewer picks."""

    def setUp(self):
        try:
            from pivy import coin
        except ImportError:  # pragma: no cover - the pixi env has pivy
            self.skipTest("pivy is not available")
        self.coin = coin
        app = types.SimpleNamespace(Console=types.SimpleNamespace(PrintMessage=print, PrintWarning=print,
                                                                  PrintError=print, PrintLog=print),
                                    ActiveDocument=None, Version=lambda: ("1", "0", "0"))
        gui = types.SimpleNamespace(Selection=types.SimpleNamespace(getSelection=lambda: []),
                                    addCommand=lambda *a: None, getMainWindow=lambda: None)
        with patch_modules({"FoamApp": app, "FoamGui": gui}):
            sys.modules.pop("Gui.panel", None)
            self.panel = importlib.import_module("Gui.panel")
        self.root = coin.SoSeparator()
        self.root.ref()
        cube = coin.SoCube()
        cube.width = cube.height = cube.depth = 20.0
        self.root.addChild(cube)
        self.clip = coin.SoClipPlaneManip()
        self.root.insertChild(self.clip, 0)
        self.panel.unpickable_plane_handles(self.clip)
        half = 10.0
        self.clip.setValue(coin.SbBox3f(-half, -half, -half, half, half, half), coin.SbVec3f(1, 0, 0),
                           self.panel.SECTION_DRAGGER_SCALE)  # keeps x > 0; the camera looks in from x < 0

    def tearDown(self):
        self.root.unref()

    def front(self, start, direction):
        coin = self.coin
        pick = coin.SoRayPickAction(coin.SbViewportRegion(500, 500))
        pick.setRay(coin.SbVec3f(*start), coin.SbVec3f(*direction))
        pick.apply(self.root)
        hit = pick.getPickedPoint()
        if hit is None:
            return None, ()
        path = coin.cast(hit.getPath(), "SoFullPath")
        names = tuple(path.getNode(i).getTypeId().getName().getString() for i in range(path.getLength()))
        return tuple(round(v, 3) for v in hit.getPoint().getValue()), names

    def test_a_face_seen_through_the_cut_is_the_front_hit(self):
        for y, z in ((5, 5), (8, -3), (2, 7), (-6, -6)):
            point, names = self.front((-100, y, z), (1, 0, 0))
            self.assertFalse([n for n in names if "Dragger" in n], (y, z, point, names))
            self.assertEqual(point, (10.0, y, z))   # the kept back wall, behind the plane

    def test_the_plane_is_still_dragged_along_its_normal(self):
        # the jack's one-axis translator bar along the normal (BUG-2610's handle) still takes a press
        point, names = self.front((-5, 0, 100), (0, 0, -1))
        self.assertIn("Translate1Dragger", names, (point, names))


class SectionJackIsSlim(SectionFacesStayPickable):
    """BUG-4240: the section jack's normal bar (stock 0.1 jack units thick, near-white) read as a white square
    beam along the part on the clipped side. It is drawn 0.04 thick and mid grey, keeps its length past the scene
    box and still takes a press; the scale cubes shrink too; other jacks keep Coin's stock geometry."""

    def setUp(self):
        super().setUp()
        self.panel.slim_section_jack(self.clip)   # as `_apply_section` does after unpickable_plane_handles

    def test_the_bar_is_thinner(self):
        # jack unit = half the box (10): stock bar +-0.5 world, slim +-0.2
        self.assertIn("Translate1Dragger", self.front((-5, 0.15, 100), (0, 0, -1))[1])
        self.assertNotIn("Translate1Dragger", self.front((-5, 0.35, 100), (0, 0, -1))[1])

    def test_the_bar_still_reaches_past_the_box_and_is_grabbed(self):
        self.assertIn("Translate1Dragger", self.front((-10.6, 0, 100), (0, 0, -1))[1])   # box ends at -10
        self.assertIn("Translate1Dragger", self.front((-5, 0, 100), (0, 0, -1))[1])

    def test_the_scale_cubes_are_smaller_and_pickable(self):
        self.assertIn("ScaleUniformDragger", self.front((0.2, 0, 100), (0, 0, -1))[1])   # cube at z = +15
        self.assertNotIn("ScaleUniformDragger", self.front((0.4, 0, 100), (0, 0, -1))[1])

    def test_resting_colour_is_grey_and_the_dragged_look_is_stock(self):
        translator = self.clip.getDragger().getPart("translator", False)
        resting = translator.getPart("xTranslator.translator", False).getChild(0)
        active = translator.getPart("xTranslator.translatorActive", False).getChild(0)
        self.assertEqual(tuple(round(v, 2) for v in resting.diffuseColor[0].getValue()), (0.45, 0.45, 0.45))
        self.assertEqual(tuple(round(v, 2) for v in active.diffuseColor[0].getValue()), (0.5, 0.5, 0.0))

    def test_other_jacks_keep_the_stock_parts(self):
        other = self.coin.SoClipPlaneManip()
        part = other.getDragger().getPart("translator", False).getPart("xTranslator.translator", False)
        self.assertAlmostEqual(part.getChild(1).height.getValue(), 0.1, places=5)

    def test_apply_section_slims_its_jack(self):
        import inspect

        source = inspect.getsource(self.panel._apply_section)
        self.assertIn("unpickable_plane_handles(clip)\n        slim_section_jack(clip)", source)


class PickingLiftsAConflictingFilter(unittest.TestCase):
    """BUG-4322: a Face selection filter left on (view_select filter=Face, or the chip) dropped every edge click,
    so Ruled Surface's First / Second curve boxes stayed empty with no word why. A pick session whose lists take a
    kind the filter drops lifts it to Smart while it picks, says so after the pick prompt, and puts it back when it
    closes (as `toolmode.arm` / `disarm` set and restore an armed tool's filter)."""

    def setUp(self):
        from Gui import pick_list as pl
        self.pl = pl
        self.ruled = (pl.Slot("first", "First curve", ("Edge", "Body"), 1),
                      pl.Slot("second", "Second curve", ("Edge", "Body"), 1))

    def test_a_face_filter_is_lifted_for_edge_lists(self):
        self.assertEqual(self.pl.filter_lift("Face", self.ruled), ("Edge",))
        boundary = (self.pl.Slot("edges", "Boundary edges", ("Edge",)),)  # Boundary Surface's list
        self.assertEqual(self.pl.filter_lift("Face+Vertex", boundary), ("Edge",))

    def test_a_filter_that_passes_the_kinds_is_kept(self):
        for current in ("Smart", "Edge", "Face+Edge"):
            self.assertEqual(self.pl.filter_lift(current, self.ruled), (), current)
        self.assertEqual(self.pl.filter_lift("Face", (self.pl.Slot("faces", "Faces", ("Face",)),)), ())

    def session(self, current):
        bar = types.SimpleNamespace(value=current, sets=[])
        bar.selection_filter = lambda: bar.value

        def set_filter(mode):
            bar.sets.append(mode)
            bar.value = mode
            return mode

        bar.set_selection_filter = set_filter
        session = object.__new__(self.pl.PickSession)  # the Qt / selection-observer half needs the GUI
        session.model = self.pl.PickList(self.ruled)
        session.lifted = None
        session._statusbar = lambda: bar
        return session, bar

    def test_the_session_lifts_says_and_restores(self):
        session, bar = self.session("Face")
        session._lift_filter()
        self.assertEqual(bar.value, "Smart")
        self.assertIn("Selection filter Face is off while picking", session.filter_note)
        self.assertIn("edge", session.filter_note)
        session._drop_lift()
        self.assertEqual((bar.value, bar.sets), ("Face", ["Smart", "Face"]))
        self.assertEqual(session.filter_note, "")

    def test_a_filter_the_user_changed_meanwhile_is_left(self):
        session, bar = self.session("Face")
        session._lift_filter()
        bar.value = "Vertex"
        session._drop_lift()
        self.assertEqual(bar.value, "Vertex")

    def test_no_conflict_no_change(self):
        session, bar = self.session("Edge")
        session._lift_filter()
        session._drop_lift()
        self.assertEqual((bar.sets, session.filter_note), ([], ""))

    def test_the_forms_show_the_note(self):
        host = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertEqual(host.count('getattr(session, "filter_note", "")'), 2)  # a stub session has none
        self.assertIn('state["say"] = getattr(state["session"], "filter_note", "")',
                      (ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8"))
        text = (ROOT / "Gui" / "pick_list.py").read_text(encoding="utf-8")
        session = text[text.index("class PickSession"):text.index("def _enter_filter(")]
        self.assertIn("self._lift_filter()", session[:session.index("    def picked(")])
        self.assertIn("self._drop_lift()", session[session.index("    def close(self):"):])


class SaveWaitsOutAHeldFile(unittest.TestCase):
    """BUG-4333: the first document_save of a fresh copy failed EXPORT_FAILURE ("another program held it open"); a
    retry seconds later worked. The 0.8 s retry window was shorter than the workers' and the virus scanner's reads of
    a new file, and a Save As over an existing file was not retried at all."""

    def setUp(self):
        import os
        import tempfile

        handle, self.path = tempfile.mkstemp(suffix=".foamcad")
        os.close(handle)
        self.addCleanup(os.remove, self.path)

    def _held(self, fails, result="saved"):
        tries = []

        def save():
            tries.append(1)
            if len(tries) <= fails:
                raise OSError("Unable to save document because file is marked as read-only or write permission is "
                              "not available.")
            return result
        return save, tries

    def test_the_wait_grows_to_seconds(self):
        from Gui import save_driver

        pauses = save_driver.SAVE_RETRY_PAUSES_S
        self.assertGreaterEqual(sum(pauses), 3.0)
        self.assertEqual(list(pauses), sorted(pauses))
        save, tries = self._held(len(pauses))
        slept = []
        self.assertEqual(save_driver.save_retrying(save, self.path, sleep=slept.append), "saved")
        self.assertEqual((len(tries), slept), (len(pauses) + 1, list(pauses)))
        save, tries = self._held(len(pauses) + 1)
        with self.assertRaisesRegex(OSError, "read-only"):
            save_driver.save_retrying(save, self.path, sleep=lambda _s: None)

    def test_save_as_over_a_held_file_is_retried(self):
        with patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")}):
            from Gui import agent_session, save_driver
        save, tries = self._held(2)
        document = types.SimpleNamespace(Name="Doc", FileName="C:/w/old.foamcad", Label="old")

        def save_as(path):
            document.FileName, document.Label = path, "renamed"
            save()
        document.saveAs = save_as
        foam = types.ModuleType("FoamApp")
        foam.getDocument = lambda _name: document
        gui = types.ModuleType("FoamGui")
        gui.getDocument = lambda _name: None
        host = agent_session._GuiAppHost.__new__(agent_session._GuiAppHost)
        with patch_modules({"FoamApp": foam, "FoamGui": gui}), \
                unittest.mock.patch.object(save_driver, "add_recent_file", lambda _p: None), \
                unittest.mock.patch("time.sleep", lambda _s: None):
            self.assertEqual(host.save_document("Doc", self.path), self.path)
            self.assertEqual(len(tries), 3)
            save, tries = self._held(99)
            document.FileName, document.Label = "C:/w/old.foamcad", "old"
            with self.assertRaisesRegex(OSError, "read-only"):
                host.save_document("Doc", self.path)
        self.assertEqual((document.FileName, document.Label), ("C:/w/old.foamcad", "old"))   # BUG-149 still holds


class BringADrawingTabToTheFront(unittest.TestCase):
    """BUG-4336: no MCP route brought a TechDraw page tab to the front (tab click, Std_ActivateNextWindow and a
    tree double-click left the 3D view there), so drawing-sheet rows could not be replayed. ui_state now lists the
    main window's tabs (`windows`) and `activate_window` brings one to the front, found by title or objectName."""

    @classmethod
    def setUpClass(cls):
        import os

        from PySide6 import QtWidgets

        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with unittest.mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM",
                                                                                              "offscreen")}):
                cls.app = QtWidgets.QApplication([])

    def setUp(self):
        from PySide6 import QtWidgets

        stubs = {"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")}
        with patch_modules(stubs):
            self.tools = importlib.import_module("Gui.input_tools")
        self.window = QtWidgets.QMainWindow()
        area = QtWidgets.QMdiArea()
        area.setViewMode(QtWidgets.QMdiArea.ViewMode.TabbedView)
        self.window.setCentralWidget(area)
        self.subs = []
        for title, name in (("B3-M5 : 1[*]", "View3D"), ("Drawing", "Page"), ("Drawing001", "Page001")):
            widget = QtWidgets.QWidget()
            widget.setObjectName(name)
            sub = area.addSubWindow(widget)
            sub.setWindowTitle(title)
            sub.show()
            self.subs.append(sub)
        self.window.show()
        area.setActiveSubWindow(self.subs[0])
        self.app.processEvents()
        self.area = area

    def tearDown(self):
        from PySide6 import QtCore

        self.window.close()
        self.window.deleteLater()   # unit-exit-segv: delete now, not at interpreter exit
        QtCore.QCoreApplication.sendPostedEvents(self.window, QtCore.QEvent.Type.DeferredDelete)

    def test_tabs_are_listed_with_the_one_in_front(self):
        listed = [info for _sub, info in self.tools._tabs(self.window)]
        self.assertEqual([(t["title"], t["objectName"], t["front"]) for t in listed],
                         [("B3-M5 : 1", "View3D", True), ("Drawing", "Page", False), ("Drawing001", "Page001", False)])

    def test_a_page_comes_to_the_front_by_title_or_name(self):
        brought = self.tools._bring_tab(self.window, "Drawing")
        self.assertIs(self.area.currentSubWindow(), self.subs[1])
        self.assertEqual((brought["objectName"], brought["front"]), ("Page", True))
        self.tools._bring_tab(self.window, "page001")   # objectName, case folded
        self.assertIs(self.area.currentSubWindow(), self.subs[2])
        self.tools._bring_tab(self.window, "B3-M5 : 1")  # the title without Qt's modified mark
        self.assertIs(self.area.currentSubWindow(), self.subs[0])

    def test_unknown_or_ambiguous_names_are_refused(self):
        from foamcad.agent.errors import CadApiError, ErrorCode

        with self.assertRaises(CadApiError) as caught:
            self.tools._bring_tab(self.window, "Sheet")
        self.assertIs(caught.exception.code, ErrorCode.MISSING_REFERENCE)
        self.assertIn("Drawing001", caught.exception.message)
        self.subs[2].setWindowTitle("Drawing")
        with self.assertRaises(CadApiError) as caught:
            self.tools._bring_tab(self.window, "Drawing")
        self.assertIs(caught.exception.code, ErrorCode.INVALID_INPUT)
        self.assertIs(self.area.currentSubWindow(), self.subs[0])

    def test_the_schema_takes_it_and_no_mdiarea_call(self):
        import inspect

        from foamcad.agent.input_tools import TOOLS, validate
        from foamcad.agent.errors import CadApiError

        schema = next(row for row in TOOLS if row[0] == "ui_state")[2]
        self.assertIn("activate_window", schema)
        self.assertEqual(validate("ui_state", {"activate_window": "Drawing"}), {"activate_window": "Drawing"})
        with self.assertRaisesRegex(CadApiError, "activate_window"):
            validate("ui_state", {"activate_window": " "})
        for function in (self.tools._tabs, self.tools._bring_tab):
            self.assertNotIn("mdiArea()", inspect.getsource(function).replace("QMdiSubWindow.mdiArea()", ""))


class ProbeReportsAFrontDragger(unittest.TestCase):
    """BUG-4337: input_probe read `getObjectsInfo`, which skips nodes outside a view provider, so with the Section
    View jack in front it named the face behind while a click took the jack. The probe now picks the whole scene as
    the viewer does: a dragger in front is `blocked_by`, `hit` is None and the face is `behind`."""

    def setUp(self):
        try:
            from pivy import coin
        except ImportError:  # pragma: no cover - CPython without pivy
            self.skipTest("pivy is not available")
        coin.SoDB.init()
        coin.SoInteraction.init()
        self.coin = coin
        with patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")}):
            self.tools = importlib.import_module("Gui.input_tools")
        camera = coin.SoOrthographicCamera()
        camera.position, camera.height = (0, 0, 50), 40
        camera.nearDistance, camera.farDistance = 1, 200
        self.root = coin.SoSeparator()
        self.root.ref()
        self.addCleanup(self.root.unref)
        move = coin.SoTranslation()
        move.translation = (0, 0, -20)
        for node in (camera, move, coin.SoCube()):
            self.root.addChild(node)
        manager = types.SimpleNamespace(getViewportRegion=lambda: coin.SbViewportRegion(200, 200),
                                        getSceneGraph=lambda: self.root)
        viewer = types.SimpleNamespace(getSoRenderManager=lambda: manager, getPickRadius=lambda: 5.0)
        self.view = types.SimpleNamespace(getViewer=lambda: viewer, getSize=lambda: (200, 200))
        self.viewport = types.SimpleNamespace(devicePixelRatioF=lambda: 1.0)

    def front(self):
        return self.tools._front_dragger(self.view, self.viewport, (100.0, 100.0))

    def test_no_dragger_no_block(self):
        self.assertIsNone(self.front())   # the cube is the front hit, as getObjectsInfo says

    def test_the_section_jack_in_front_is_named(self):
        clip = self.coin.SoClipPlaneManip()
        self.root.insertChild(clip, 1)
        clip.setValue(self.coin.SbBox3f(-5, -5, -25, 5, 5, 5), self.coin.SbVec3f(0, 0, -1), 1.0)
        self.assertEqual(self.front(), {"class": "JackDragger", "name": "section_plane"})

    def test_any_dragger_in_front_is_reported(self):
        self.root.insertChild(self.coin.SoTrackballDragger(), 1)
        self.assertEqual(self.front(), {"class": "TrackballDragger", "name": "TrackballDragger"})

    def test_the_probe_reply_moves_the_hit_behind(self):
        import inspect

        source = inspect.getsource(self.tools._probe)
        self.assertIn('"hit": None if blocked_by else hit', source)
        self.assertIn('"behind": hit if blocked_by else None', source)


class ProbeSeesTheSketchInEdit(unittest.TestCase):
    """BUG-4338: in sketch edit input_probe said hit null for every sketch edge, point and dimension: it read
    `getObjectsInfo`, which never reports the Sketcher's edit-mode nodes. The probe now picks the scene as the
    viewer does and names the element under the sketch edit root as the Sketcher's selection does."""

    def test_names_follow_the_sketcher(self):
        from Gui.input_tools import sketch_element

        root = ["Root", "Sketch_EditRoot"]
        self.assertIsNone(sketch_element(["Root", "Body"], None, (0, 0), [], []))
        self.assertEqual(sketch_element(root + ["ConstraintGroup", "x"], 4, (0, 0), [], [])["sub_element"],
                         "Constraint5")
        self.assertEqual(sketch_element(root + ["CurvesLineSet10"], None, (3, 1),
                                        [("Edge1", 2.0), ("Edge3", 0.1), ("ExternalEdge1", 0.5)], [])
                         ["sub_element"], "Edge3")
        self.assertEqual(sketch_element(root + ["PointSet0"], None, (3, 1), [],
                                        [("RootPoint", 3.2), ("Vertex1", 1.0), ("Vertex2", 0.0)])
                         ["sub_element"], "Vertex2")
        self.assertEqual(sketch_element(root + ["CurvesLineSet0"], None, (0, 0), [], [])["sub_element"], "")
        self.assertEqual(sketch_element(root + ["OriginPointSet"], None, (0, 0), [], [])["sub_element"],
                         "RootPoint")
        self.assertEqual(sketch_element(root + ["RootCrossLineSet"], None, (9, 0.01), [], [])["sub_element"],
                         "H_Axis")
        self.assertEqual(sketch_element(root + ["RootCrossLineSet"], None, (0.01, 9), [], [])["sub_element"],
                         "V_Axis")
        other = sketch_element(root + ["InformationGroup"], None, (0, 0), [], [])
        self.assertEqual((other["kind"], other["sub_element"]), ("other", ""))
        self.assertIn("cannot name", other["note"])   # said plainly, not a silent null

    def test_a_pick_on_the_edit_nodes_is_read(self):
        try:
            from pivy import coin
        except ImportError:  # pragma: no cover - CPython without pivy
            self.skipTest("pivy is not available")
        coin.SoDB.init()

        class Vec:
            def __init__(self, x, y, z=0.0):
                self.x, self.y, self.z = x, y, z

            def __sub__(self, other):
                return Vec(self.x - other.x, self.y - other.y, self.z - other.z)

            @property
            def Length(self):
                return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)

        camera = coin.SoOrthographicCamera()
        camera.position, camera.height, camera.nearDistance, camera.farDistance = (0, 0, 50), 40, 1, 200
        scene = coin.SoSeparator()
        scene.ref()
        self.addCleanup(scene.unref)
        edit = coin.SoSeparator()
        edit.setName("Sketch_EditRoot")
        group = coin.SoSeparator()
        group.setName("ConstraintGroup")
        for offset in (30, 0):   # constraint 1 off to the side, constraint 2 under the probe
            label = coin.SoSeparator()
            move = coin.SoTranslation()
            move.translation = (offset, 0, 0)
            label.addChild(move)
            label.addChild(coin.SoCube())
            group.addChild(label)
        edit.addChild(group)
        for node in (camera, edit):
            scene.addChild(node)
        manager = types.SimpleNamespace(getViewportRegion=lambda: coin.SbViewportRegion(200, 200),
                                        getSceneGraph=lambda: scene)
        viewer = types.SimpleNamespace(getSoRenderManager=lambda: manager, getPickRadius=lambda: 5.0)
        view = types.SimpleNamespace(getViewer=lambda: viewer, getSize=lambda: (200, 200))
        viewport = types.SimpleNamespace(devicePixelRatioF=lambda: 1.0)
        placement = types.SimpleNamespace(multVec=lambda v: v)
        sketch = types.SimpleNamespace(TypeId="Sketcher::SketchObject", Name="Sketch", Label="RibSk", Geometry=[],
                                       getGlobalPlacement=lambda: types.SimpleNamespace(inverse=lambda: placement))
        gui_document = types.SimpleNamespace(getInEdit=lambda: types.SimpleNamespace(Object=sketch))
        foam_app = types.ModuleType("FoamApp")
        foam_app.Vector = Vec
        foam_gui = types.ModuleType("FoamGui")
        foam_gui.getDocument = lambda _name: gui_document
        with patch_modules({"FoamApp": foam_app, "FoamGui": foam_gui}):
            tools = importlib.import_module("Gui.input_tools")
            hit = tools._sketch_hit(types.SimpleNamespace(Name="B4"), view, viewport, (100.0, 100.0))
            self.assertEqual((hit["object"], hit["sub_element"], hit["sketch_edit"]["kind"]),
                             ("Sketch", "Constraint2", "constraint"))
            gui_document.getInEdit = lambda: None   # not in sketch edit: the document hit as before
            self.assertIsNone(tools._sketch_hit(types.SimpleNamespace(Name="B4"), view, viewport, (100.0, 100.0)))


class SketchCurveDistance(unittest.TestCase):
    """BUG-4338: the nearest sketch edge is measured with the curve's own projection (no Part import in GUI code,
    test_layering), clamped to a trimmed segment's ends."""

    def test_segment_and_point(self):
        from Gui.input_tools import _curve_distance

        class Vec:
            def __init__(self, x, y):
                self.x, self.y = x, y

            def __sub__(self, other):
                return Vec(self.x - other.x, self.y - other.y)

            @property
            def Length(self):
                return math.hypot(self.x, self.y)

        segment = types.SimpleNamespace(FirstParameter=0.0, LastParameter=10.0,   # (0,0)..(10,0)
                                        parameter=lambda p: p.x, value=lambda u: Vec(u, 0.0))
        self.assertAlmostEqual(_curve_distance(segment, Vec(4, 3)), 3.0)
        self.assertAlmostEqual(_curve_distance(segment, Vec(13, 4)), 5.0)   # past the end: to the end point
        self.assertAlmostEqual(_curve_distance(types.SimpleNamespace(X=1.0, Y=1.0), Vec(4, 5)), 5.0)

class MoveWithRelationsEnterIsTheForms(unittest.TestCase):
    """BUG-4170 (CP4-2): Move with Relations, Move X 5, Tab, Enter: K02/K06 applied nothing ("Nothing moved yet - no
    change"), K07 committed but showed the same text. The form is "Move" by tool id and "Move with Relations" by
    title, the armed mode "Move with Relations": Enter on the unit combo after Tab ran `complete`, which did not
    see the form as the tool's own, re-ran the command (the old form left, a new one at X 0) and applied the new
    form: "Nothing moved yet". Fixed by be16b757a7 (BUG-4233: the form also answers to its title, a form combo
    leaves Enter to the form), after the audit build 81597b957c."""

    def test_the_relations_form_is_the_armed_tools_own(self):
        from Gui import toolmode

        mode = toolmode.mode_for_command("FoamCAD_DirectEditRelations")
        self.assertEqual(mode.tool_id, "Move with Relations")
        dock = types.SimpleNamespace(_foamcad_tool_id="Move", _foamcad_title="Move with Relations")
        self.assertTrue(toolmode.is_own_form(dock, mode))
        self.assertFalse(toolmode.is_own_form(types.SimpleNamespace(_foamcad_tool_id="Move", _foamcad_title="Move"),
                                              mode))
        self.assertEqual(toolmode.armed_key_action("enter", focus="text", form=True), "pass")

    def test_the_form_passes_its_title(self):
        text = (ROOT / "Gui" / "commands_direct.py").read_text(encoding="utf-8")
        body = text[text.index("class EditWithRelations("):]
        self.assertIn('"Move", self.menu_text, fields, apply,', body)


class DraftKeptOpenReport(unittest.TestCase):
    """BUG-4182 (CM2): Draft kept open, untouched default, second Enter: the status read "Draft applied ...", then
    "committed", then the operation record with "(deviation .. mm characteristic) ... 3.8 requires it to be
    reported". The record text is plain since 6868eaf0f2; the bare "committed" line is dropped by
    `kept_open_text` (67ef293401, BUG-4283), which `commit_status` and the reopened tool's carry both use."""

    def test_the_cm2_report_reads_plain(self):
        from Gui.result_text import commit_status, kept_open_text

        report = "committed\nDraft moved 209.525 mm3 of material on K01_box."
        for text in (kept_open_text("Draft", report, "CAD.DRAFT"), commit_status("Draft", report, "CAD.DRAFT", True)):
            self.assertEqual(text.splitlines()[0],"Draft applied (one undo step); the tool stays open for the next one.")
            self.assertNotIn("committed", text)
            self.assertTrue(text.endswith("Draft moved 209.525 mm3 of material on K01_box."))

    def test_the_draft_record_is_plain(self):
        text = (ROOT / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn('f"{operation} moved {moved:.6g} mm3 of material on {base.Name}."', text)
        self.assertNotIn("characteristic). This is", text)


class ResolveReadsOneObject(unittest.TestCase):
    """BUG-4195/4239: the GUI-thread stalls of 2026-11-30 (fault.log pid 164568 10:05, a 5 s volume; pid 194668
    12:15, tight box then BRepCheck) were MCP calls measuring the whole document on the owner thread:
    document_inspect (moved off it by BUG-4270) and reference_resolve, which ran a full `inspect_document` (every
    body's BRepCheck, adaptive volume and tight box) for one body's faces. It now reads that body's elements."""

    def _document(self, touched):
        class Vec:
            def __init__(self, x, y, z):
                self.x, self.y, self.z = x, y, z

        def face(z):
            return types.SimpleNamespace(Surface=type("GeomPlane", (), {})(), ParameterRange=(0.0, 1.0, 0.0, 1.0),
                                         normalAt=lambda u, v, z=z: Vec(0.0, 0.0, 1.0 if z else -1.0),
                                         Area=100.0, CenterOfMass=Vec(5.0, 5.0, z))

        class Shape:
            def __init__(self, name):
                self.name, self.Faces, self.Edges = name, [face(0.0), face(10.0)], []

            def isNull(self):
                return False

            def __getattr__(self, attr):  # isValid, Volume, BoundBox, Solids, check...: a measurement
                touched.append((self.name, attr))
                raise AttributeError(attr)

        objects = {n: types.SimpleNamespace(Name=n, Label=n, TypeId="Part::Feature", Shape=Shape(n), InList=[],
                                            OutList=[], PropertiesList=[]) for n in ("A", "B")}
        return types.SimpleNamespace(Name="DocResolve4195", Objects=list(objects.values()), getObject=objects.get)

    def test_resolve_reads_the_named_body_only(self):
        from foamcad.agent import references as R

        touched: list = []
        document = self._document(touched)
        with unittest.mock.patch.object(R, "inspect_document", side_effect=AssertionError("whole document"),
                                        create=True):
            answer = R.resolve_reference(document, {"body": "A", "type": "face", "normal": "+Z"})
        self.assertEqual((answer["body"], answer["reference"]), ("A", "Face2"))
        self.assertEqual(touched, [])  # no validity, volume or box read; B not read at all

    def test_a_cached_summary_of_the_same_shape_is_reused(self):
        from foamcad.agent import inspection as I

        shape = types.SimpleNamespace(isEqual=lambda other: other is shape)
        faces = [{"reference": "Face1", "surface_type": "plane", "normal": [0, 0, 1], "area_mm2": 1.0}]
        I._SUMMARIES["DocCache4195"] = {"A": (shape, {"faces": faces, "edges": []})}
        self.addCleanup(I._SUMMARIES.pop, "DocCache4195", None)
        self.assertEqual(I.object_elements("DocCache4195", "A", shape), {"faces": faces, "edges": []})


class ThickenClockAcrossAPoolCap(unittest.TestCase):
    """BUG-4150: the thicken budget clock divided the other threads' whole past CPU time by today's OCCT pool size,
    so a pool capped on a busy machine (`load_limited`) moved the clock forward by more than the 30 s budget at
    once: w4_n924's dependent Thick was refused as a time-out under --jobs 4 load only. The other threads' time
    now counts at the pool size in force while it was used."""

    def test_a_pool_cap_does_not_jump_the_clock(self):
        import threading
        import time as real_time

        from foamcad.cad import occt_threads, thicken_robust as R

        now = {"own": 10.0, "process": 410.0, "workers": 16}   # 400 s of other threads' CPU before the thicken
        fake = types.SimpleNamespace(thread_time=lambda: now["own"], process_time=lambda: now["process"],
                                     perf_counter=real_time.perf_counter)
        results = []

        def run():  # a thread of its own: the clock's state is per thread
            with unittest.mock.patch.object(R, "time", fake), \
                    unittest.mock.patch.object(occt_threads, "worker_count", lambda: now["workers"]):
                start = R.clock()
                now["workers"] = 4                            # load_limited caps the pool
                now["process"] += 1.0                         # one more second on the other threads
                results.append(R.clock() - start)
                now["own"] += 2.0
                now["process"] += 2.0                         # the thread's own work counts in full
                results.append(R.clock() - start)

        worker = threading.Thread(target=run)
        worker.start()
        worker.join()
        self.assertAlmostEqual(results[0], 0.25)   # was 400 / 4 - 400 / 16 + 0.25 = 75.25 s: past the budget
        self.assertAlmostEqual(results[1], 2.25)


class InspectMeasuresConvertedShapesOffTheGuiThread(unittest.TestCase):
    """BUG-4346: the Inspect dock measured a shape of few faces on the GUI thread, and a revolved face sent the
    adaptive volume through `toNurbs` (BRepBuilderAPI_NurbsConvert) inside a Qt slot. Such a shape now goes to the
    measuring worker like a large one."""

    @staticmethod
    def _query_jobs():
        from importlib import util  # noqa: PLC0415

        spec = util.spec_from_file_location("query_jobs_4346", ROOT / "Gui" / "query_jobs.py")
        module = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    @staticmethod
    def _shape(*kinds):
        surfaces = [type(kind, (), {})() for kind in kinds]
        face = lambda name: types.SimpleNamespace(Surface=surfaces[int(name[4:]) - 1])  # noqa: E731
        return types.SimpleNamespace(countElement=lambda _kind: len(surfaces), getElement=face)

    def test_a_revolved_face_is_measured_off_the_gui_thread(self):
        query_jobs = self._query_jobs()
        self.assertTrue(query_jobs._large(self._shape("Plane", "SurfaceOfRevolution", "Plane")))
        self.assertTrue(query_jobs._large(self._shape("OffsetSurface")))

    def test_analytic_and_spline_faces_stay_on_the_gui_thread(self):
        query_jobs = self._query_jobs()
        self.assertFalse(query_jobs._large(self._shape("Plane", "Cylinder", "BSplineSurface", "Toroid")))
        self.assertTrue(query_jobs._large(self._shape(*["Plane"] * (query_jobs.LARGE_FACES + 1))))

    def test_the_collect_pass_asks_the_worker_for_it(self):
        query_jobs = self._query_jobs()
        jobs = types.SimpleNamespace(record=lambda _key: None)
        collect = query_jobs.Measurements(jobs, collect=True, stamper=lambda _shape: "k")
        self.assertIs(collect.measured(self._shape("SurfaceOfExtrusion")), query_jobs.STAND_IN)
        self.assertEqual(collect.wants["k"]["summary"], True)


class SaveNeverSilent(unittest.TestCase):
    """BUG-4344: a Save or Save As that writes nothing says so, and a recovery checkpoint in flight never swallows
    the user's Save (it returned True: "this one is that one", and nothing was written)."""

    def setUp(self):
        from Gui import save_driver  # noqa: PLC0415

        self.sd = save_driver
        self.printed, self.status = [], []
        bar = types.SimpleNamespace(showMessage=lambda text, ms: self.status.append(text))
        window = types.SimpleNamespace(statusBar=lambda: bar)
        app = types.SimpleNamespace(Console=types.SimpleNamespace(
            PrintMessage=self.printed.append, PrintWarning=self.printed.append, PrintLog=self.printed.append))
        self.modules = patch_modules({"FoamApp": app, "FoamGui": types.SimpleNamespace(getMainWindow=lambda: window)})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.driver = save_driver.SaveDriver()
        self.doc = types.SimpleNamespace(Name="Pav", Label="Pavilion", FileName="C:/m/Pavilion.foamcad")
        patcher = unittest.mock.patch.object(save_driver.SaveDriver, "eligible", lambda _self, _doc, linked=False: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_checkpoint_in_flight_lets_the_save_run_inline(self):
        self.driver.jobs["Pav"] = types.SimpleNamespace(kind="checkpoint")
        self.assertFalse(self.driver._on_save(self.doc, False))   # False: the stock save writes the file now

    def test_a_save_ends_the_background_worker_copy_first(self):
        """BUG-4773: that copy held the save-copy session, `eligible` refused, and the save blocked the window."""
        copying = [True]
        with unittest.mock.patch.object(self.sd, "_end_worker_copy", lambda _name: copying.clear()), \
                unittest.mock.patch.object(self.sd.SaveDriver, "eligible",
                                           lambda _self, _doc, linked=False: not copying), \
                unittest.mock.patch.object(self.driver, "backend_for", return_value=None) as backend:
            self.driver._on_save(self.doc, False)
        backend.assert_called_once_with(self.doc)

    def test_a_save_that_falls_back_as_it_starts_is_written_once_and_forgotten(self):
        """BUG-4773: inside Std_Save the stock save asked the hook again (90 worker saves within each other), and the
        ended job stayed in `jobs`: every later Save said "its save is still being written" and wrote nothing."""
        driver, doc, hooked, started = self.driver, self.doc, [], []

        class Job:
            name, kind, state, reason, seq, clean, aborts, timings = doc.Name, "save", "new", "", 0, False, 0, {}

            def __init__(self, *_args, on_fallback, **_kwargs):
                self.fell = on_fallback

            def start(self):
                started.append(self)
                if len(started) < 5:
                    self.fell("sidecar could not start")
                return True

        sys.modules["FoamGui"].getDocument = lambda _name: types.SimpleNamespace(
            save=lambda: hooked.append(driver._on_save(doc, False)))
        with unittest.mock.patch.object(self.sd, "WorkerSave", Job), \
                unittest.mock.patch.object(driver, "backend_for", return_value=object()):
            self.assertTrue(driver._on_save(doc, False))
        self.assertEqual((hooked, len(started), driver.jobs, len(driver.history)), ([False], 1, {}, 1))

    def _save_twice(self, clean=False, closed=False, modified=True):
        """A second Save while a worker writes the first: (the job, [the Saves that ran after it])."""
        follows = []
        job = types.SimpleNamespace(name="Pav", kind="save", again=False, clean=clean, closed=closed, doc=self.doc,
                                    state="finished", reason="", seq=1, aborts=0, timings={})
        self.driver.jobs["Pav"] = job
        self.assertTrue(self.driver._on_save(self.doc, False))
        gui = types.SimpleNamespace(Modified=modified, save=lambda: follows.append("inline"))
        sys.modules["FoamGui"].getDocument = lambda _name: gui
        sys.modules["FoamApp"].listDocuments = lambda: {} if closed else {"Pav": self.doc}
        self.driver.on_save = lambda doc, save_as: follows.append("worker") or True
        return job, follows

    def test_a_second_save_says_that_it_follows_and_is_written(self):
        """BUG-4967: it was dropped with "Saving aborted", so the edits made after the first Save were in no file."""
        job, follows = self._save_twice()
        self.assertIn("Saving Pavilion: the newest changes are written", self.status[0])
        self.driver._finished(job)
        self.assertEqual((follows, self.driver.jobs), (["worker"], {}))

    def test_a_second_save_follows_a_save_whose_result_was_not_wanted(self):
        job, follows = self._save_twice()
        self.driver._dropped(job)
        self.assertEqual(follows, ["worker"])

    def test_a_second_save_that_no_worker_takes_is_written_inline(self):
        job, follows = self._save_twice()
        self.driver.on_save = lambda doc, save_as: False
        self.driver._finished(job)
        self.assertEqual(follows, ["inline"])

    def test_a_second_save_without_newer_edits_or_of_a_closed_document_writes_nothing(self):
        for end, state in ((self.driver._finished, {"clean": True}), (self.driver._dropped, {"closed": True}),
                           (self.driver._dropped, {"modified": False})):
            job, follows = self._save_twice(**state)
            end(job)
            self.assertEqual((follows, self.driver.jobs), ([], {}), state)

    def test_a_save_that_cannot_start_is_forgotten(self):
        """BUG-4967: it stayed in `jobs`, and every later Save waited for it."""
        class Job:
            name, kind = "Pav", "save"

            def __init__(self, *_args, **_kwargs):
                pass

            def start(self):
                raise OSError("no temporary folder")
        with unittest.mock.patch.object(self.sd, "WorkerSave", Job), \
                unittest.mock.patch.object(self.driver, "backend_for", return_value=object()):
            self.assertFalse(self.driver.on_save(self.doc, False))     # False: the stock save writes the file now
        self.assertEqual(self.driver.jobs, {})

    def test_a_legacy_file_with_a_checkpoint_in_flight_still_goes_to_save_as(self):
        self.doc.FileName = "C:/m/Pavilion.FCStd"
        self.driver.jobs["Pav"] = types.SimpleNamespace(kind="checkpoint")
        seen = []
        with unittest.mock.patch.object(self.sd, "redirect_to_save_as",
                                        lambda doc, reason, ask=True: seen.append(ask) or True):
            self.assertTrue(self.driver._on_save(self.doc, False))
        self.assertEqual(seen, [True])   # was: the stock Save wrote over the legacy file

    def test_a_save_as_with_no_name_says_saving_aborted(self):
        backend = types.SimpleNamespace(usable=lambda: True, disabled=lambda: False)
        sys.modules["FoamApp"].listDocuments = lambda: {self.doc.Name: self.doc}
        with unittest.mock.patch.object(self.sd.SaveDriver, "backend_for", lambda _s, _d: backend), \
                unittest.mock.patch.object(self.sd, "choose_save_as_path", lambda doc: None):
            self.assertTrue(self.driver._on_save_as(self.doc))
        self.assertEqual(self.status, ["Saving aborted"])
        self.assertIn("Pavilion was not saved: no file name was chosen", self.printed[0])

    def test_a_document_closed_under_the_save_as_dialog_is_named_and_not_written(self):
        """BUG-5046: the hook raised on the deleted document, and the stock Save As then ran on freed memory."""
        backend = types.SimpleNamespace(usable=lambda: True, disabled=lambda: False)
        sys.modules["FoamApp"].listDocuments = dict
        for path in (None, "new.foamcad"):
            with unittest.mock.patch.object(self.sd.SaveDriver, "backend_for", lambda _s, _d: backend), \
                    unittest.mock.patch.object(self.sd, "choose_save_as_path", lambda doc, p=path: p):
                self.assertTrue(self.driver._on_save_as(self.doc))
        self.assertEqual((self.status, self.driver.jobs), (["Not saved: the document was closed"] * 2, {}))


class CheckpointWaitsForTheWorkerJob(unittest.TestCase):
    """BUG-4344: the autosave tick began a sliced checkpoint while a worker job of the same document held its
    save-copy sidecar, and printed "A save-copy session is already open"; it now waits for the job."""

    def test_an_open_worker_job_is_seen(self):
        from Gui import save_driver  # noqa: PLC0415

        with patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")}):
            sys.modules.pop("Gui.autosave", None)
            try:
                autosave = importlib.import_module("Gui.autosave")
            finally:
                sys.modules.pop("Gui.autosave", None)
        document = types.SimpleNamespace(Name="Pav")
        driver = save_driver.SaveDriver()
        with unittest.mock.patch.object(save_driver, "_DRIVER", [driver]):
            self.assertFalse(autosave._worker_job_open(document))
            driver.jobs["Pav"] = types.SimpleNamespace(kind="checkpoint")
            self.assertTrue(autosave._worker_job_open(document))
        with unittest.mock.patch.object(save_driver, "_DRIVER", [None]):
            self.assertFalse(autosave._worker_job_open(document))


class LegacySaveAsOffTheGuiThread(unittest.TestCase):
    """BUG-4347: Save As of an opened legacy .FCStd (the pavilion) wrote the new .foamcad inline on the GUI thread
    (`doc.saveAs` -> PropertyPartShape::SaveDocFile -> exportBrep, minutes). The redirect now hands the chosen path
    to the worker Save As route of BUG-1483; with no worker it still writes inline under the old name rules."""

    def setUp(self):
        import tempfile  # noqa: PLC0415

        from Gui import save_driver  # noqa: PLC0415

        self.sd = save_driver
        folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        self.legacy = str(Path(folder) / "Pavilion.FCStd")
        Path(self.legacy).write_bytes(b"zip")
        self.doc = types.SimpleNamespace(Name="Pav", Label="Pavilion", FileName=self.legacy, Restoring=False,
                                         isSavingCopy=lambda: False, getDependentDocuments=lambda: [])
        self.driver = save_driver.SaveDriver()
        env = unittest.mock.patch.dict("os.environ", {"FOAMCAD_WORKER_SAVE": "", "FOAMCAD_EXECUTION": "",
                                                      "FOAMCAD_WORKER_SAVE_AS": ""})
        env.start()
        self.addCleanup(env.stop)

    def _run(self, starts):
        started = []

        class Job:
            def __init__(job, doc, backend, **kwargs):  # noqa: N805
                job.doc = doc
                job.state = "sidecar"

            def start(job):  # noqa: N805
                started.append(job.doc.FileName)
                return starts

        backend = types.SimpleNamespace(usable=lambda: True, disabled=lambda: False, master=None)
        with unittest.mock.patch.object(self.sd, "WorkerSave", Job), \
                unittest.mock.patch.object(self.sd.SaveDriver, "backend_for", lambda _s, _d: backend):
            result = self.driver.worker_save_as(self.doc, self.legacy[:-6] + ".foamcad")
        return result, started

    def test_a_legacy_document_is_written_by_the_worker(self):
        self.assertFalse(self.driver.eligible(self.doc))              # its own Save never goes to a worker
        self.assertTrue(self.driver.eligible(self.doc, legacy=True))
        result, started = self._run(True)
        self.assertTrue(result)
        self.assertEqual(started, [self.legacy[:-6] + ".foamcad"])    # the job writes the new name
        self.assertIn("Pav", self.driver.jobs)

    def test_no_worker_leaves_the_name_for_the_inline_write(self):
        result, _started = self._run(False)
        self.assertFalse(result)
        self.assertEqual((self.doc.FileName, self.doc.Label), (self.legacy, "Pavilion"))
        self.assertNotIn("Pav", self.driver.jobs)

    def test_the_redirect_asks_the_worker_first(self):
        source = (ROOT / "Gui" / "save_driver.py").read_text(encoding="utf-8")
        body = source[source.index("def redirect_to_save_as"):source.index("def say_not_saved")]
        self.assertLess(body.index("driver().worker_save_as(doc, path)"), body.index("doc.saveAs(path)"))



class FormFilterNoteKept(unittest.TestCase):
    """BUG-4322 (R13-C2 replay): Ruled Surface's role-pick form showed no filter note: opened on a selection it
    started no pick session (nothing lifted, nothing said), and its preview refusal "pick the two curves" replaced
    the session's note in the status line."""

    def setUp(self):
        from Gui import pick_list as pl
        self.pl = pl
        self.edges = (pl.Slot("first", "First curve", ("Edge", "Body"), 1),)

    def test_without_a_session_the_form_says_how_to_pick(self):
        note = self.pl.form_filter_note(None, "Face", self.edges)
        self.assertIn("Face", note)
        self.assertIn("Pick", note)
        self.assertEqual(self.pl.form_filter_note(None, "Smart", self.edges), "")
        self.assertEqual(self.pl.form_filter_note(None, "Face", ()), "")

    def test_a_session_gives_its_own_note(self):
        session = types.SimpleNamespace(filter_note="lifted")
        self.assertEqual(self.pl.form_filter_note(session, "Face", self.edges), "lifted")

    def test_the_note_follows_the_refusal_once(self):
        self.assertEqual(self.pl.with_filter_note("Not applied: pick the two curves", "N."),
                         "Not applied: pick the two curves N.")
        self.assertEqual(self.pl.with_filter_note("A N.", "N."), "A N.")
        self.assertEqual(self.pl.with_filter_note("", "N."), "N.")
        self.assertEqual(self.pl.with_filter_note("A", ""), "A")

    def test_every_preview_refusal_keeps_it(self):
        host = (ROOT / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(host.count("noted("), 4)  # the helper and its three uses
        self.assertIn("status.setText(noted(shown) if new_state == lifecycle.PREVIEW_ERROR else shown)", host)


class BomRowNamesAndMissingParts(unittest.TestCase):
    """BUG-3696 (R13-C2 replay): row 4 'Cut' (the hinge part's last feature, used once) did not say which component
    it is; a component whose part was not loaded failed the whole BOM ("Unresolved occurrence ...; STEP export
    refused")."""

    def test_a_part_used_once_is_named_by_its_occurrence(self):
        from foamcad.cad.assembly_export import occurrence_names
        rows = [{"name": "Body", "occurrence": "Housing", "source_document": "M5", "source_object": "Body",
                 "source_label": "Body", "total_quantity": 1},
                {"name": "Body", "occurrence": "Shaft", "source_document": "M7", "source_object": "Body",
                 "source_label": "Body", "total_quantity": 1},
                {"name": "Cut", "occurrence": "Hinge", "source_document": "M9", "source_object": "Cut",
                 "source_label": "Cut", "total_quantity": 1},
                {"name": "Bolt", "occurrence": "Bolt001", "source_document": "M2", "source_object": "Bolt",
                 "source_label": "Bolt", "total_quantity": 2},
                {"name": "PN-7", "occurrence": "Pin", "source_document": "M3", "source_object": "Pin",
                 "source_label": "Pin", "total_quantity": 1}]
        names = [row["name"] for row in occurrence_names(rows, "name")]
        self.assertEqual(names, ["Body (Housing)", "Body (Shaft)", "Cut (Hinge)", "Bolt", "PN-7"])

    def test_a_part_used_once_under_its_numbered_name_stays_plain(self):
        """BUG-4383 (q12 regression): Base inserted once as 'Base_1' is BOM row 'Base', not 'Base (Base_1)'; a
        shared name still takes the occurrence even when it is numbered."""
        from foamcad.cad.assembly_export import occurrence_names
        from foamcad.drawing import bom as B

        def row(name, occurrence, document):
            return {"name": name, "occurrence": occurrence, "source_document": document, "source_object": name,
                    "source_label": name, "total_quantity": 1}
        rows = [row("Base", "Base_1", "Assy"), row("Plate", "Plate001", "Assy"), row("Cut", "Cut1", "Assy"),
                row("Body", "Body001", "M5"), row("Body", "Body002", "M6"), row("Cut", "Cutter", "M9")]
        names = [r["name"] for r in occurrence_names(rows, "name")]
        self.assertEqual(names, ["Base", "Plate", "Cut (Cut1)", "Body (Body001)", "Body (Body002)", "Cut (Cutter)"])
        node = {"path": "A/Base_1", "label": "Base_1", "leaf_part": True, "metadata": {},
                "source": {"document": "Assy", "object": "Base", "label": "Base"}}
        self.assertEqual(B.bom_rows({"nodes": [node]})[0]["part"], "Base")

    def test_an_unloaded_part_is_a_row_not_a_failure(self):
        from foamcad.cad import assembly_export as ex

        class Plc:
            Base = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
            Rotation = types.SimpleNamespace(Q=(0.0, 0.0, 0.0, 1.0))

            def __mul__(self, other):
                return self

        doc = types.SimpleNamespace(Name="A1")
        link = types.SimpleNamespace(Name="BodyLink", Label="BodyLink", TypeId="App::Link", LinkedObject=None,
                                     Placement=Plc(), Document=doc)
        assembly = types.SimpleNamespace(Name="Asm", Label="Asm", Document=doc, Placement=Plc(), Group=[link],
                                         InList=[], isDerivedFrom=lambda kind: kind == "Assembly::AssemblyObject")
        with self.assertRaisesRegex(ValueError, "Unresolved occurrence Asm/BodyLink"):
            ex.assembly_manifest(assembly)
        missing = []
        manifest = ex.assembly_manifest(assembly, missing=missing)
        self.assertEqual(missing, ["Asm/BodyLink"])
        self.assertEqual(manifest["bom"][0]["source_label"], "BodyLink")
        self.assertTrue(manifest["nodes"][0]["unresolved"])
        tools = (ROOT / "foamcad" / "cad" / "assembly_tools.py").read_text(encoding="utf-8")
        self.assertIn("export.assembly_manifest(assembly, missing=missing)", tools)
        dialog = (ROOT / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn('payload.get("missing")', dialog)


class AgentOpenOfAnAssembly(unittest.TestCase):
    """BUG-4357: document_open of an assembly (a file that links other documents) answered INVALID_INPUT "links
    other documents" while it went on to open; BUG-4354: an assembly opened without its part files said nothing."""

    def _reply(self, states, missing=()):
        import os
        import tempfile
        import threading

        from foamcad.agent.app_endpoint import AppEndpoint
        from test_p27ar_rows import _SteppedHost

        host = _SteppedHost()
        sequence = list(states)

        def open_state(opening):
            state = sequence.pop(0) if sequence else "done"
            if state == "done":
                host.docs[Path(opening.path).stem] = opening.path
                return "done", Path(opening.path).stem, ""
            return state, "", "the file links other documents" if state == "fallback" else ""

        host.open_state = open_state
        rows = [{"owner": "BodyLink", "name": "M5", "file": "M5.foamcad", "expected_path": "C:/w/M5.foamcad",
                 "reason": "missing"} for _ in missing]
        with tempfile.TemporaryDirectory() as folder, unittest.mock.patch(
                "foamcad.cad.pack_and_go.missing_references", lambda path: rows):
            path = os.path.join(folder, "A1.foamcad")
            Path(path).write_bytes(b"x")
            out = {}
            message = {"type": "app", "method": "open", "args": {"path": path}}
            worker = threading.Thread(target=lambda: out.update(reply=AppEndpoint(host).handle_message(message)))
            worker.start()
            worker.join(10)
            return out["reply"]

    def test_the_fallback_open_is_waited_for(self):
        reply = self._reply(["running", "fallback", "fallback", "done"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["document"], "A1")
        self.assertNotIn("missing_parts", reply["result"])

    def test_missing_part_files_are_named(self):
        reply = self._reply(["fallback", "done"], missing=[1])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["missing_parts"][0]["owner"], "BodyLink")
        self.assertIn("1 linked part(s) did not load: BodyLink -> C:/w/M5.foamcad", reply["result"]["warning"])


class ExplodeKeepsTheGroundedPart(unittest.TestCase):
    """BUG-3842 (R13 replay): the radial explode moved the grounded BodyLink too, so after Done the grounded part
    had moved. FoamCADCmd on the A1 fixture: exploded ['Hinge', 'Housing', 'Shaft'], BodyLink not moved."""

    def test_grounded_names(self):
        from foamcad.cad.assembly_configs import grounded_names
        body, hinge = types.SimpleNamespace(Name="BodyLink"), types.SimpleNamespace(Name="Hinge")
        joints = [types.SimpleNamespace(PropertiesList=["ObjectToGround"], ObjectToGround=body, Suppressed=False),
                  types.SimpleNamespace(PropertiesList=["ObjectToGround"], ObjectToGround=hinge, Suppressed=True),
                  types.SimpleNamespace(PropertiesList=["Reference1"])]
        assembly = types.SimpleNamespace(Document=types.SimpleNamespace(Objects=joints))
        self.assertEqual(grounded_names(assembly), {"BodyLink"})

    def test_the_radial_spread_skips_them(self):
        text = (ROOT / "foamcad" / "cad" / "assembly_configs.py").read_text(encoding="utf-8")
        body = text[text.index("def exploded_placements"):text.index("def grounded_names")]
        self.assertIn("fixed = grounded_names(assembly)", body)
        self.assertIn("if name in fixed:", body)


class PoseWithUnresolvedElement(unittest.TestCase):
    """BUG-3884 (R13 replay): A1_alt opens with R3's reference '?Face9'; UtilsAssembly reads any '?' reference as
    invalid and places it at the origin, so R3 read 44 mm off and pose_satisfied false. FoamCADCmd on A1_alt:
    pose_satisfied true on open."""

    def test_known_elements(self):
        from foamcad.cad.assembly_diagnostics import known_elements
        shaft = object()
        self.assertEqual(known_elements((shaft, ["?Face9", "?Face9"])), (shaft, ["Face9", "Face9"]))
        ref = (shaft, ["Face9", "Face9"])
        self.assertIs(known_elements(ref), ref)
        self.assertIsNone(known_elements(None))

    def test_collect_uses_them(self):
        text = (ROOT / "foamcad" / "cad" / "assembly_diagnostics.py").read_text(encoding="utf-8")
        self.assertIn("r1, r2 = known_elements(r1), known_elements(r2)  # BUG-3884", text)


class TangentOnTheFaceSide(unittest.TestCase):
    """BUG-4252 (R13 replay): Tangent of Hinge.Face3 to the plate top. The plate face's connector points into the
    part, so the native solve seated the hinge axis at z 3 (inside the 8 mm plate); the whole-part flip then stood
    the hinge on end (residual 35) and the mate was refused. Flip seated it inside with no word. FoamCADCmd on A1:
    no Flip, axis z 13, residual 0; Flip, axis z 3 and the warning."""

    def setUp(self):
        from foamcad.cad import assembly_mates as am
        self.am = am
        self.plate = am.describe_kind("plane", (0, 0, 8), (0, 0, 1))

    def test_flip_inside_is_said(self):
        am = self.am
        below = am.describe_kind("cylinder", (0, 0, 3), (1, 0, 0), 5.0)
        above = am.describe_kind("cylinder", (0, 0, 13), (1, 0, 0), 5.0)
        self.assertIn("clear Flip", am.flipped_inside("Tangent", below, self.plate, True))
        self.assertIn("inner side", am.flipped_inside("Tangent", self.plate, below, True))
        self.assertEqual(am.flipped_inside("Tangent", below, self.plate, False), "")
        self.assertEqual(am.flipped_inside("Tangent", above, self.plate, True), "")
        bore = am.describe_kind("cylinder", (0, 0, 3), (1, 0, 0), 5.0, True)
        self.assertEqual(am.flipped_inside("Tangent", bore, self.plate, True), "")
        self.assertEqual(am.flipped_inside("Coincident", self.plate, self.plate, True), "")

    def test_the_retry_turns_the_plane_connector(self):
        text = (ROOT / "foamcad" / "cad" / "assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn('if mate == "Tangent" and _flip_plane_connector(joint, d1, d2, ref1, ref2):', text)
        self.assertIn('ctx.warnings.append("CAD.ASSEMBLY.MATE.CREATE: " + inside)', text)


class InputPumpSurvivesADeletedField(unittest.TestCase):
    """BUG-4348 (R13-B crash files): after a Spreadsheet alias commit the kept QTableView was deleted between the
    alive check and ``kept.window()``; the RuntimeError in the timer callback left the call unanswered and every later
    input call queued behind it (the BUG-3090 replay FAIL)."""

    def test_the_pump_answers(self):
        text = (ROOT / "Gui" / "input_tools.py").read_text(encoding="utf-8")
        nxt = text[text.index("    def _next(self)"):text.index("    def _advance(self)")]
        self.assertIn("return self._advance()", nxt)
        self.assertIn("return self._finish()", nxt)
        advance = text[text.index("    def _advance(self)"):text.index("    def _keep_focus(self)")]
        self.assertIn("except RuntimeError:", advance)
        self.assertIn("self.keep[0] = None", advance)


class FieldRectsClippedToTheDock(unittest.TestCase):
    """BUG-4349 (R13-B): ui_state's field rect and visible ignored the Options dock's scroll viewport, so a click at
    the Hole form's Diameter centre hit the sticky Reset button."""

    def test_clip_rect(self):
        sys.modules.pop("Gui.input_tools", None)
        with patch_modules({"FoamApp": types.SimpleNamespace(), "FoamGui": types.SimpleNamespace()}):
            tools = importlib.import_module("Gui.input_tools")
        self.assertEqual(tools.clip_rect([10, 280, 200, 40], [[0, 0, 300, 400], [0, 20, 300, 280]]),
                         [10, 280, 200, 20])
        self.assertIsNone(tools.clip_rect([10, 320, 200, 40], [[0, 0, 300, 400], [0, 20, 300, 280]]))
        self.assertEqual(tools.clip_rect([10, 30, 200, 40], [[0, 0, 300, 400]]), [10, 30, 200, 40])

    def test_fields_report_the_shown_part(self):
        text = (ROOT / "Gui" / "input_tools.py").read_text(encoding="utf-8")
        self.assertIn("shown = clip_rect(full, _clips(widget, panel)) if widget.isVisible() else None", text)
        self.assertIn('"full_rect": full', text)

    def test_a_field_straddling_the_fold_reports_its_shown_part(self):
        """R15-C2: the straddle case cannot be set up in the GUI (the splitter's minimum), so it is built here: a
        short Options panel whose scroll area cuts a field in two above a sticky Reset button."""
        try:
            from PySide6 import QtWidgets
        except ImportError:
            self.skipTest("PySide6 is not available")
        import os

        app = QtWidgets.QApplication.instance()
        if app is None:
            with unittest.mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM",
                                                                                             "offscreen")}):
                app = QtWidgets.QApplication([])
        sys.modules.pop("Gui.input_tools", None)
        with patch_modules({"FoamApp": types.SimpleNamespace(), "FoamGui": types.SimpleNamespace()}):
            tools = importlib.import_module("Gui.input_tools")
        panel = QtWidgets.QWidget()
        self.addCleanup(panel.deleteLater)
        outer = QtWidgets.QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(150)
        inner = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(inner)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(0)
        for index in range(6):
            field = QtWidgets.QDoubleSpinBox()
            field.setObjectName("Field%d" % index)
            field.setFixedHeight(40)
            form.addWidget(field)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        reset = QtWidgets.QPushButton("Reset")
        reset.setFixedHeight(50)
        outer.addWidget(reset)
        panel.resize(300, 200)
        panel.show()
        app.processEvents()
        port = scroll.viewport()
        fold = port.mapTo(panel, port.rect().topLeft()).y() + port.height()
        rows = {row["objectName"]: row for row in tools._fields(panel) if row["kind"] == "spin"}
        straddling = [name for name, row in rows.items()
                      if row["full_rect"][1] < fold < row["full_rect"][1] + row["full_rect"][3]]
        self.assertEqual(len(straddling), 1, rows)
        row = rows[straddling[0]]
        field = panel.findChild(QtWidgets.QDoubleSpinBox, straddling[0])
        x, y, width, height = row["rect"]
        self.assertEqual(y + height, fold)  # the part above the fold, not the whole field
        self.assertEqual(row["full_rect"][3], 40)
        hit = panel.childAt(x + width // 2, y + height // 2)
        self.assertTrue(hit is field or field.isAncestorOf(hit), hit)  # a click at its centre lands on the field
        fx, fy, fw, fh = row["full_rect"]
        self.assertIs(panel.childAt(fx + fw // 2, fy + fh // 2 + 15), reset)  # the whole rect's lower part: Reset
        below = [r for r in rows.values() if r["full_rect"][1] >= fold]
        self.assertTrue(below and all(r["rect"] == r["full_rect"] for r in below))  # wholly hidden: full rect


class ClosedSessionDocument(unittest.TestCase):
    """BUG-4358 (R12-C1b, R13-C1): after Ctrl+F4 closed an unsaved document its session still answered, and every
    ui_state was INTERNAL_FAILURE "Cannot access attribute 'Name' of deleted object" until session_attach."""

    def test_document_gone(self):
        text = (ROOT / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        start, end = text.index("def document_gone"), text.index("def stop_live_agent_session")
        space = {"Any": object}
        exec(text[start:end], space)  # noqa: S102 - the pure helper alone; the module needs the GUI
        document_gone = space["document_gone"]

        class Deleted:
            @property
            def Name(self):
                raise ReferenceError("Cannot access attribute 'Name' of deleted object")

        self.assertTrue(document_gone(Deleted()))
        self.assertTrue(document_gone(None))
        self.assertFalse(document_gone(types.SimpleNamespace(Name="A1")))

    def test_the_gui_tools_refuse_it_by_name(self):
        text = (ROOT / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        self.assertIn("return apply(self._live_document(), tool, args)  # BUG-4358", text)
        self.assertIn("_keeping_active_document(apply, self._live_document(), tool, args)", text)


class LightweightOfALinkedPart(unittest.TestCase):
    """BUG-4367 (R14-C1): Lightweight then Exact on A1's Shaft (an App::Link to Body of the part document Shaft)
    failed "the exact definition 'Body' of Shaft no longer exists in the document": the exact source was recorded
    by bare name and looked up in the assembly document only. Shaft's and BodyLink's Body also shared one box."""

    def setUp(self):
        import test_assembly_scale as fakes
        from foamcad.cad import assembly_export, assembly_scale

        self.fakes, self.scale = fakes, assembly_scale
        self.doc = fakes.Doc()
        self.doc.Name = "A1"
        self.parts = {}
        for name in ("Shaft", "BodyLink"):
            part = fakes.Doc()
            part.Name = name
            body = part.add(fakes.Obj("Body"))
            body.Document = part
            self.parts[name] = part
        self.links = [self.doc.add(fakes.Link(n, self.parts[n].getObject("Body"))) for n in ("Shaft", "BodyLink")]
        self.assembly = self.doc.add(fakes.Obj("Assembly", "Assembly::AssemblyObject"))
        self.assembly.Group = list(self.links)
        boxes = {"Shaft": (0.0, 0.0, 0.0, 1.0, 1.0, 1.0), "BodyLink": (0.0, 0.0, 0.0, 9.0, 9.0, 9.0)}
        patches = (
            (assembly_scale, "_bbox_of", lambda src: boxes[src.Document.Name]),
            (assembly_scale, "_box_shape", lambda bbox: ("box", tuple(bbox))),
            (assembly_scale, "open_documents", lambda: (self.doc, *self.parts.values())),
            (assembly_export, "open_documents", lambda: (self.doc, *self.parts.values())),
        )
        for module, name, value in patches:
            previous = getattr(module, name)
            setattr(module, name, value)
            self.addCleanup(setattr, module, name, previous)

    def run_op(self, **params):
        ctx = self.fakes.context(self.doc, "CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Assembly", **params)
        self.scale.HANDLERS["CAD.ASSEMBLY.LIGHTWEIGHT"](ctx)
        return ctx

    def test_exact_restores_the_body_of_the_part_document(self):
        self.run_op(targets=["Shaft", "BodyLink"])
        self.assertEqual(self.scale.exact_source_name(self.links[0]), "Shaft#Body")
        shaft_box, link_box = (link.LinkedObject for link in self.links)
        self.assertIsNot(shaft_box, link_box)  # two sources named Body, two boxes
        self.assertEqual(shaft_box.Shape, ("box", (0.0, 0.0, 0.0, 1.0, 1.0, 1.0)))
        self.assertEqual(link_box.Shape, ("box", (0.0, 0.0, 0.0, 9.0, 9.0, 9.0)))
        self.run_op(targets=["Shaft", "BodyLink"], enabled=False)
        self.assertIs(self.links[0].LinkedObject, self.parts["Shaft"].getObject("Body"))
        self.assertIs(self.links[1].LinkedObject, self.parts["BodyLink"].getObject("Body"))
        self.assertFalse(self.scale.is_lightweight(self.links[0]))

    def test_the_bom_row_of_a_lightweight_linked_part_is_the_part(self):
        from foamcad.cad import assembly_export

        self.run_op(targets=["Shaft"])
        self.links[0].Document = self.doc
        self.assertIs(assembly_export.exact_source(self.links[0], self.links[0].LinkedObject),
                      self.parts["Shaft"].getObject("Body"))

    def test_a_closed_part_document_is_named(self):
        self.run_op(targets=["Shaft"])
        delattr(self.links[0].LinkedObject, self.scale.PART_PROPERTY)  # a box of before the link to the part's file
        del self.parts["Shaft"]
        with self.assertRaises(Exception) as caught:
            self.run_op(targets=["Shaft"], enabled=False)
        self.assertIn("its part document Shaft, which is not open", str(caught.exception))


class SessionListOfABoundServer(unittest.TestCase):
    """BUG-4369 (R14-C1): session_list on a server bound to one FoamCAD window (FOAMCAD_MCP_BIND_PID) listed the
    sessions of every other window too, although session_attach refuses them (BUG-3999)."""

    def _sessions(self, bound):
        import test_p27_par_concurrent_sessions as concurrent

        server = concurrent._server(bound)
        server.initialized, server.launch, server.unavailable, server.inflight = True, None, None, None
        with concurrent._Discovery(("mine", 41468, "live_gui"), ("theirs", 7608, "live_gui")):
            reply = server.dispatch({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                     "params": {"name": "session_list", "arguments": {}}})["result"]
        self.assertFalse(reply["isError"], reply)
        return sorted(s["session_id"] for s in reply["structuredContent"]["sessions"])

    def test_a_bound_server_lists_its_window_only(self):
        self.assertEqual(self._sessions(41468), ["mine"])

    def test_an_unbound_server_lists_every_window(self):
        self.assertEqual(self._sessions(None), ["mine", "theirs"])


class JointDiagnosticsWords(unittest.TestCase):
    """BUG-4371 (R14-C1): the Joint diagnostics button finished "Assembly dof: done" and the Inspect header showed
    only "Assembly Relations": neither said the DOF or whether the pose holds (the BUG-3884 pose_satisfied words)."""

    @staticmethod
    def _result(operation, **payload):
        artifact = types.SimpleNamespace(kind="assembly_operation", payload={"operation": operation, **payload})
        status = types.SimpleNamespace(value="COMMITTED")
        return types.SimpleNamespace(command_id="CAD.ASSEMBLY.DOF", status=status, artifacts=[artifact],
                                     message="", created=(), modified=(), deleted=())

    def test_the_status_line_says_the_dof_and_the_pose(self):
        from Gui.result_text import report_line

        line = report_line(self._result("dof", message="Fully constrained (0 DOF)", pose_satisfied=True,
                                        pose_satisfied_after_solve=True))
        self.assertIn("Fully constrained (0 DOF)", line)
        self.assertIn("The current pose satisfies the joints", line)
        self.assertNotIn("done", line)
        unsolved = report_line(self._result("dof", message="Under-constrained: 2 DOF", pose_satisfied=False,
                                            pose_satisfied_after_solve=True))
        self.assertIn("does not satisfy the joints yet; Solve places the parts", unsolved)

    def test_the_inspect_header_carries_the_relations_and_the_dof(self):
        from Gui.result_text import dof_lines, header_lines

        relations = {"artifacts": [{"kind": "assembly_operation", "payload": {
            "operation": "joint.query", "relations": [{"name": "J1", "type": "Fixed"}]}}]}
        dof = self._result("dof", message="Fully constrained (0 DOF)", pose_satisfied=True)
        lines = header_lines("Assembly Relations", relations, "\n".join(dof_lines(dof)))
        self.assertEqual(lines[:3], ["Assembly Relations", "1 joint(s)", "J1 (Fixed)"])
        self.assertIn("Fully constrained (0 DOF)", lines[3])

    def test_other_assembly_operations_still_say_done(self):
        from Gui.result_text import report_line

        self.assertTrue(report_line(self._result("joint.create", joint="J1")).endswith("done"))

    def test_the_command_passes_the_dof_words_and_reports_a_failure(self):
        text = (ROOT / "Gui" / "commands_assembly.py").read_text(encoding="utf-8")
        self.assertIn(r'show_result_in_inspect("Assembly Relations", relations, "\n".join(dof_lines(dof)))', text)
        self.assertIn("Joint diagnostics could not show its report", text)


class ClosedSessionDocumentDispatch(unittest.TestCase):
    """BUG-4358 reopened (R14-C2): document_create, session_attach, Ctrl+F4, ui_state still answered INTERNAL_FAILURE
    "Cannot access attribute 'Name' of deleted object": the owner-thread dispatch reconciled native history on the
    closed document before the tool reached `_live_document`."""

    def test_the_dispatch_refuses_a_closed_document_by_name(self):
        from Gui import agent_session
        from foamcad.agent.errors import CadApiError, ErrorCode

        class Deleted:
            @property
            def Name(self):
                raise ReferenceError("Cannot access attribute 'Name' of deleted object")

        reconciled, ran = [], []
        history = types.ModuleType("Gui.history_observer")
        history.install = lambda: types.SimpleNamespace(reconcile=lambda doc, why: reconciled.append(doc.Name))
        history.suspend = lambda doc: unittest.mock.MagicMock()
        session = agent_session.LiveAgentSession.__new__(agent_session.LiveAgentSession)
        session.facade = types.SimpleNamespace(document=Deleted())
        session._dispatcher = types.SimpleNamespace(call=lambda fn: fn())
        with patch_modules({"Gui.history_observer": history}):
            with self.assertRaises(CadApiError) as refused:
                session._dispatch(lambda: ran.append(1))
        self.assertEqual(refused.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
        self.assertIn("the document of this session was closed", str(refused.exception))
        self.assertEqual((reconciled, ran), ([], []))


class ProbeVertexOnTheOrigin(unittest.TestCase):
    """BUG-4373 (R14-C2): in sketch edit, at the sketch corner on the origin, input_probe said RootPoint while a
    click selects Vertex1: RootPoint was the first candidate of the point layer, so it won the tie at distance 0."""

    def test_a_vertex_on_the_origin_is_the_vertex(self):
        from Gui.input_tools import sketch_element

        root = ["Root", "Sketch_EditRoot", "PointSet0"]
        self.assertEqual(sketch_element(root, None, (0, 0), [], [("Vertex1", 0.0), ("Vertex2", 40.0),
                                                                  ("RootPoint", 0.0)])["sub_element"], "Vertex1")
        self.assertEqual(sketch_element(root, None, (0.1, 0), [], [("Vertex1", 5.0), ("RootPoint", 0.1)])
                         ["sub_element"], "RootPoint")  # the origin alone is still RootPoint

    def test_the_probe_lists_the_root_point_after_the_vertices(self):
        text = (ROOT / "Gui" / "input_tools.py").read_text(encoding="utf-8")
        start = text.index("def _sketch_hit")
        body = text[start:text.index("def _probe", start)]
        self.assertLess(body.index('"Vertex%d"'), body.index('("RootPoint", local.Length)'))


class ConsoleTyposAreNotCrashes(unittest.TestCase):
    """BUG-4378 (R14-B): a SyntaxError or a FileNotFoundError from a line typed in the Python console wrote a
    crash-*.txt report (17 for one session); the console already prints them."""

    def _hook(self):
        from foamcad.support import diagnostics
        from foamcad.support.diagnostics import make_excepthook

        patch = unittest.mock.patch.object(diagnostics, "render_report", lambda env, when, text: text)
        patch.start()
        self.addCleanup(patch.stop)

        written, chained = [], []
        hook = make_excepthook(lambda: types.SimpleNamespace(product="FoamCAD"), "D:/diag",
                               chain=lambda *exc: chained.append(exc[0]), clock=lambda: "t",
                               writer=lambda path, text: written.append(path))
        return hook, written, chained

    @staticmethod
    def _raised(source, filename):
        try:
            exec(compile(source, filename, "exec"), {})  # noqa: S102 - the console runs typed lines like this
        except BaseException:
            kind, value, tb = sys.exc_info()
            return kind, value, tb.tb_next  # from the run line down, as PyEval_EvalCode's error has it
        raise AssertionError("no error")

    def test_console_errors_write_no_report(self):
        hook, written, chained = self._hook()
        try:
            compile("exec(open(N:/x.py).read())", "<input>", "single")
        except SyntaxError:
            hook(*sys.exc_info())
        hook(*self._raised("open('N:/no/such/file.py')", "<input>"))
        self.assertEqual(written, [])
        self.assertEqual(chained, [SyntaxError, FileNotFoundError])  # still printed by the hook before it

    def test_other_errors_still_write_a_report(self):
        hook, written, chained = self._hook()
        hook(*self._raised("1 / 0", "N:/macro.py"))
        self.assertEqual(len(written), 1)
        self.assertEqual(chained, [ZeroDivisionError])


class JointDiagnosticsStatusLine(unittest.TestCase):
    """BUG-4385 (R15-C2): Joint diagnostics runs CAD.ASSEMBLY.DOF, then CAD.ASSEMBLY.JOINT.QUERY for the relation
    list; the query reported last, so the status bar ended on "Assembly joint query: done" and the DOF words were
    only in the Report view and Inspect. The report now puts the DOF line back on the status bar."""

    def _report(self, relations, dof):
        shown, notices = [], []
        commands = types.ModuleType("Gui.commands")
        commands._FoamCADCommand, commands.invoke = object, lambda *_a, **_k: None
        commands.show_result_in_inspect = lambda title, payload, summary: shown.append((title, payload, summary))
        statusbar = types.ModuleType("Gui.statusbar")
        statusbar.notify = lambda text, level="message": notices.append((text, level))
        statusbar.user_error = statusbar.user_warning = None  # options_host imports them; not used here
        app = types.SimpleNamespace(ActiveDocument=None, Console=types.SimpleNamespace(
            PrintWarning=lambda text: notices.append((text, "console-warning"))))
        with patch_modules({"FoamApp": app, "FoamGui": types.SimpleNamespace(), "Gui.commands": commands,
                            "Gui.statusbar": statusbar}):
            sys.modules.pop("Gui.commands_assembly", None)
            try:
                importlib.import_module("Gui.commands_assembly")._show_joint_report(relations, dof)
            finally:
                sys.modules.pop("Gui.commands_assembly", None)
        return shown, notices

    def test_the_status_bar_ends_on_the_dof_words(self):
        dof = JointDiagnosticsWords._result("dof", message="Under-constrained: 2 DOF", pose_satisfied=True)
        relations = {"artifacts": [{"kind": "assembly_operation", "payload": {
            "operation": "joint.query", "relations": [{"name": "J1", "type": "Fixed"}]}}]}
        shown, notices = self._report(relations, dof)
        self.assertEqual([(title, payload) for title, payload, _s in shown], [("Assembly Relations", relations)])
        self.assertIn("Under-constrained: 2 DOF", shown[0][2])
        self.assertEqual(len(notices), 1)
        text, level = notices[0]
        self.assertEqual(level, "message")
        self.assertIn("Under-constrained: 2 DOF", text)
        self.assertIn("The current pose satisfies the joints", text)
        self.assertNotIn("joint query", text.lower())

    def test_without_the_relation_list_the_dof_result_is_shown_and_still_reported(self):
        dof = JointDiagnosticsWords._result("dof", message="Fully constrained (0 DOF)", pose_satisfied=True)
        shown, notices = self._report(None, dof)
        self.assertEqual(shown, [("Assembly Relations", dof, "")])
        self.assertIn("Fully constrained (0 DOF)", notices[0][0])


class ExactRemovesTheLightweightBoxes(unittest.TestCase):
    """BUG-4387 (R15-C1): after Lightweight then Exact on A1, four hidden "Body (lightweight box)" Part::Features
    (Body_LW .. Body_LW4) stayed in the document and the tree. Exact removes a box no occurrence links any more."""

    def setUp(self):
        LightweightOfALinkedPart.setUp(self)

    run_op = LightweightOfALinkedPart.run_op

    def boxes(self):
        return sorted(o.Name for o in self.doc.Objects if self.scale._proxy_record(o) is not None)

    def test_exact_removes_the_boxes_it_no_longer_needs(self):
        self.run_op(targets=["Shaft", "BodyLink"])
        self.assertEqual(len(self.boxes()), 2)
        ctx = self.run_op(targets=["Shaft", "BodyLink"], enabled=False)
        self.assertEqual(self.boxes(), [])
        self.assertEqual(sorted(ref.identifier for ref in ctx.deleted), ["Body_LW", "Body_LW2"])

    def test_a_box_still_linked_stays(self):
        self.run_op(targets=["Shaft", "BodyLink"])
        self.run_op(targets=["Shaft"], enabled=False)
        self.assertEqual(len(self.boxes()), 1)
        self.assertIs(self.links[1].LinkedObject, self.doc.getObject(self.boxes()[0]))

    def test_lightweight_again_makes_a_fresh_box(self):
        self.run_op(targets=["Shaft"])
        self.run_op(targets=["Shaft"], enabled=False)
        self.run_op(targets=["Shaft"])
        self.assertEqual(len(self.boxes()), 1)
        self.assertTrue(self.scale.is_lightweight(self.links[0]))


class LightweightUnderADrawingDimension(unittest.TestCase):
    """BUG-4384 (R15-C2): Lightweight on A1_alt's Shaft rolled back with "broke N dependent object(s)": the drawing
    dimensions A1ShaftRad (Edge21) and A1Auto1 (Vertex28) measure the Shaft's own elements, which the box does not
    have. It is refused up front, naming them; a drawing view of the whole part does not stop it."""

    def setUp(self):
        LightweightKeepsFaceJoints.setUp(self)
        self.radius = self.ts.Obj("A1ShaftRad", "TechDraw::DrawViewDimension")
        self.radius.References3D = [(self.shaft, ("Edge21",))]
        self.view = self.ts.Obj("A1Front", "TechDraw::DrawViewPart")
        self.view.Source = [self.shaft, self.housing]
        for obj in (self.radius, self.view):
            obj.PropertiesList = [p for p in ("References3D", "Source") if hasattr(obj, p)]
            self.doc.add(obj)
        self.shaft.InList = [self.assembly, self.r3, self.view, self.radius]
        from foamcad.cad import assembly_export  # noqa: PLC0415 - the views keep their lines (F-6-21)

        self.addCleanup(setattr, assembly_export, "placed_compound", assembly_export.placed_compound)
        assembly_export.placed_compound = lambda objects: ("lines", [o.Name for o in objects])
        self.housing.InList = [self.assembly, self.r3, self.view]

    joint = LightweightKeepsFaceJoints.joint
    run_op = LightweightKeepsFaceJoints.run_op

    def test_refused_naming_the_dimension(self):
        with self.assertRaises(Exception) as caught:
            self.run_op()
        text = str(caught.exception)
        self.assertIn("A1ShaftRad refers to its own edges, faces or vertices", text)
        self.assertIn("Keep Shaft exact", text)
        self.assertNotIn("A1Front", text)
        self.assertFalse(self.scale.is_lightweight(self.shaft))
        self.assertFalse(self.r3.Detach1)

    def test_a_part_only_drawn_goes_lightweight(self):
        ctx = self.ts.context(self.doc, "CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Assembly", targets=["Housing"])
        self.scale.HANDLERS["CAD.ASSEMBLY.LIGHTWEIGHT"](ctx)
        self.assertTrue(self.scale.is_lightweight(self.housing))

    def test_large_mode_leaves_the_measured_part_exact(self):
        ctx = self.ts.context(self.doc, "CAD.ASSEMBLY.LARGE_MODE", assembly="Assembly", threshold=1)
        self.scale.HANDLERS["CAD.ASSEMBLY.LARGE_MODE"](ctx)
        self.assertFalse(self.scale.is_lightweight(self.shaft))
        self.assertTrue(self.scale.is_lightweight(self.housing))


class LightweightBesideJointsSavedBroken(unittest.TestCase):
    """BUG-4384 (R16-C1 reopen): Lightweight on A1_alt's Hinge rolled back with "A1_Assembly broke 3 dependent
    object(s): R3_shaft_concentric_bore004 ... Broken link in: Reference1". A1_alt was saved with those joints'
    Shaft/BodyLink references already lost ("?Face9", "?Face1", "?Face20"); the GUI opens them Touched, not yet
    failed, so the rebuild Lightweight runs failed them and the check blamed it. Joints found with a lost reference
    before the change no longer roll it back; they are named in a warning when they fail."""

    def setUp(self):
        LightweightKeepsFaceJoints.setUp(self)
        hinge_part = self.doc.add(self.ts.Obj("Cut"))
        self.hinge = self.doc.add(self.ts.Link("Hinge", hinge_part))
        self.assembly.Group.insert(0, self.hinge)
        self.r3.Reference1 = (self.shaft, ["?Face9", "?Face9"])
        self.j2 = self.joint("J2_hinge_on_plate", (self.hinge, ["Face6"]), (self.housing, ["?Face1"]))
        for obj in self.doc.Objects:
            obj.State = ["Touched"]
        self.passed = []

        def recompute(ctx, assembly, unchanged=None, known_broken=()):
            self.passed.append(set(known_broken))
            broken = [o for o in self.doc.Objects if hasattr(o, "Reference1")
                      and any("?" in str(r[1][0]) for r in (o.Reference1, o.Reference2))]
            for obj in broken:
                obj.State = ["Invalid"]
            new = [o.Name for o in broken if o.Name not in known_broken]
            if new:
                raise RuntimeError(f"{assembly.Name} broke {len(new)} dependent object(s): {new}")

        self.doc.recompute = lambda: None
        helpers = self.scale._helpers
        self.scale._helpers = lambda: (*helpers()[:4], recompute, *helpers()[5:])
        self.addCleanup(setattr, self.scale, "_helpers", helpers)

    joint = LightweightKeepsFaceJoints.joint

    def test_hinge_commits_and_the_broken_joints_are_named(self):
        ctx = self.ts.context(self.doc, "CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Assembly", targets=["Hinge"])
        self.scale.HANDLERS["CAD.ASSEMBLY.LIGHTWEIGHT"](ctx)
        self.assertTrue(self.scale.is_lightweight(self.hinge))
        self.assertEqual(self.passed, [{"R3_shaft_concentric_bore004", "J2_hinge_on_plate"}])
        text = " ".join(ctx.warnings)
        self.assertIn("R3_shaft_concentric_bore004, J2_hinge_on_plate already named a face", text)
        self.assertIn("this change did not cause it", text)

    def test_a_joint_the_change_breaks_still_rolls_it_back(self):
        self.r3.Reference1 = (self.shaft, ["Face9"])
        self.j2.Reference2 = (self.housing, ["Face1"])
        original = self.scale._set_lightweight

        def breaking(ctx, occurrence, *args, **kwargs):
            self.j2.Reference1 = (self.hinge, ["?Face6"])  # the swap itself loses the Hinge face
            return original(ctx, occurrence, *args, **kwargs)

        self.scale._set_lightweight = breaking
        self.addCleanup(setattr, self.scale, "_set_lightweight", original)
        ctx = self.ts.context(self.doc, "CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Assembly", targets=["Hinge"])
        with self.assertRaises(RuntimeError) as caught:
            self.scale.HANDLERS["CAD.ASSEMBLY.LIGHTWEIGHT"](ctx)
        self.assertIn("J2_hinge_on_plate", str(caught.exception))

    def test_the_rollback_check_skips_what_the_caller_found_broken(self):
        source = (ROOT / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        body = source[source.index("def _recompute(ctx: HandlerContext"):source.index("def _stale_model_objects(")]
        self.assertIn("| set(known_broken)", body)


class AssemblyRefusalNoticedOnce(unittest.TestCase):
    """BUG-4399 (R16-C1): the Lightweight refusal was listed twice in the Notices popup: `invoke` reports every
    refusal itself (an error, "Assembly lightweight: Not applied: ..."), and `_run_async`'s follow-up warned the raw
    message again ("CAD.ASSEMBLY.LIGHTWEIGHT: ..."). `_run` and the pending path of `_execute` did the same."""

    def setUp(self):
        source = (ROOT / "Gui" / "commands_assembly.py").read_text(encoding="utf-8")
        start, end = source.index("def _execute("), source.index("def _run_panel(")
        self.warned = []
        refusal = types.SimpleNamespace(succeeded=False, message="CAD.ASSEMBLY.LIGHTWEIGHT: Hinge broke ...")
        self.refusal = refusal

        class Pending:
            done, result = False, refusal

            def add_done_callback(self, callback):
                callback(self)

        self.space = {"invoke": lambda *a, **k: refusal, "tr": str, "_user_words": str, "kernel_words": str,
                      "pending": lambda value: isinstance(value, Pending),
                      "assembly_ui": types.SimpleNamespace(warn=self.warned.append),
                      "invoke_then": lambda op, then, **k: then(refusal), "Pending": Pending,
                      "FoamApp": types.SimpleNamespace(ActiveDocument=None)}
        exec(source[start:end] + "\n" + source[source.index("def _run_async("):  # noqa: S102
                                                source.index("def _owned(")], self.space)
        self.space["_user_words"] = str  # the module's own needs the GUI package

    def test_run_async_leaves_the_refusal_to_invoke(self):
        self.space["_run_async"]("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="A1_Assembly", targets=["Hinge"])
        self.assertEqual(self.warned, [])

    def test_run_leaves_the_refusal_to_invoke(self):
        self.assertIsNone(self.space["_run"]("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="A1_Assembly"))
        self.assertEqual(self.warned, [])

    def test_a_pending_refusal_is_not_warned_again(self):
        self.space["invoke"] = lambda *a, **k: self.space["Pending"]()
        self.space["_execute"]("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="A1_Assembly")
        self.assertEqual(self.warned, [])

    def test_an_error_invoke_did_not_report_is_still_warned(self):
        def broken(*_a, **_k):
            raise ValueError("Hinge is not an occurrence")

        self.space["invoke"] = broken
        self.space["_run"]("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="A1_Assembly")
        self.assertEqual(self.warned, ["Hinge is not an occurrence"])


class MatePreviewLeavesNoUndoStep(unittest.TestCase):
    """BUG-4400 (R16-C1): the first Mate after opening W4a-A1 showed two "Assembly Mate Create" undo entries. The
    card's live preview runs the Mate on a private copy that links to the same part documents; M6_bracket was opened
    with its features waiting for a rebuild, the copy's recompute rebuilt them inside the preview's transaction, and
    the commit on the copy left that step in M6_bracket and in the assembly (its joints followed the rebuilt part).
    Reproduced through the GUI (_lane/h6/probe2-3). The part documents are now rebuilt before the copy, outside it."""

    class Doc:
        def __init__(self, name, stale, rebuilt):
            self.Name, self.stale, self.rebuilt = name, stale, rebuilt

        def mustExecute(self):  # noqa: N802 - FoamApp API
            return self.stale

        def recompute(self):
            self.rebuilt.append(self.Name)
            self.stale = False

    def test_stale_part_documents_are_rebuilt_first(self):
        from foamcad.facade import preview

        rebuilt = []
        part, fresh = self.Doc("W4a_M6_bracket", True, rebuilt), self.Doc("W4a_M5", False, rebuilt)
        assembly = self.Doc("W4a_A1", True, rebuilt)
        assembly.getDependentDocuments = lambda: [assembly, part, fresh]
        self.assertEqual(preview.settle_linked_documents(assembly), ["W4a_M6_bracket"])
        self.assertEqual(rebuilt, ["W4a_M6_bracket"])  # the assembly itself is the copy's business

    def test_geometry_preview_settles_before_it_copies(self):
        source = (ROOT / "foamcad" / "facade" / "preview.py").read_text(encoding="utf-8")
        body = source[source.index("def geometry_preview("):]
        self.assertLess(body.index("settle_linked_documents(facade.document)"),
                        body.index("isolated_facade(facade, scope)"))


class LightweightFormSaysTheRefusal(unittest.TestCase):
    """BUG-4388 (R15-C1): after the Distance-joint refusal the Lightweight form read "no active document" (``_run``
    warns and returns None, which the form reads as no document) and the status line cut the refusal off."""

    def test_the_forms_raise_the_refusal(self):
        text = (ROOT / "Gui" / "commands_assembly_scale.py").read_text(encoding="utf-8")
        self.assertIn("return _execute(operation_id, assembly=assembly.Name, targets=", text)
        self.assertIn("result = _execute(operation_id, assembly=assembly.Name, **params)", text)
        self.assertNotIn("_run(operation_id", text)

    def test_execute_raises_the_refusal_in_the_users_words(self):
        source = (ROOT / "Gui" / "commands_assembly.py").read_text(encoding="utf-8")
        start, end = source.index("def _execute("), source.index("def _user_words(")
        refused = types.SimpleNamespace(succeeded=False, message="CAD.ASSEMBLY.LIGHTWEIGHT: Shaft cannot be shown "
                                                                  "as a lightweight box: its Distance joint D1 ...")
        space = {"invoke": lambda *a, **k: refused, "pending": lambda value: False, "tr": str,
                 "_user_words": lambda text: text.split(": ", 1)[1], "assembly_ui": None}
        exec(source[start:end], space)  # noqa: S102 - the function alone; the module needs the GUI
        with self.assertRaises(RuntimeError) as caught:
            space["_execute"]("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="A1_Assembly")
        self.assertTrue(str(caught.exception).startswith("Shaft cannot be shown as a lightweight box"))

    def test_a_refusal_said_as_a_warning_gets_room_in_the_status_bar(self):
        source = (ROOT / "Gui" / "statusbar.py").read_text(encoding="utf-8")
        notify = source[source.index("def notify("):source.index("_WARNINGS_PENDING = []")]
        self.assertIn("# BUG-4384/4388", notify)  # M7 D-B052-5: every notice with text gets room now
        self.assertIn("        if text:\n            try:\n                _make_room(", notify)
        self.assertIn('"warning":', source[source.index("_NOTICE_STYLE = {"):source.index("def _notice_style")])


class DelayedAnnotationsFromTheShadowMaps(unittest.TestCase):
    """BUG-4386: opening an assembly with shadows on crashed (SoSeparator::GLRenderInPath). The shadow maps draw
    the model from their own scene, so its So3DAnnotation paths start there; the view replayed them, and Coin's
    SoAnnotation joint-marker paths queued below them were walked with another head's indices. The runtime proof
    is Test/bug4386_assembly_shadows_gui_check.py (five opens, shadows and joint markers drawn)."""

    CORE = ROOT.parents[1] / "Gui"

    def test_a_the_view_replays_only_annotation_paths_through_its_own_scene(self):
        source = (self.CORE / "View3DInventorViewer.cpp").read_text(encoding="utf-8")
        start = source.index("So3DAnnotation::render = true;")  # the replay; BUG-5118: a lost frame resets it earlier
        redraw = source[start:source.index("So3DAnnotation::render = false;", start)]
        drop = redraw.index("dropPathsOutside(state, selectionRoot)")
        self.assertLess(drop, redraw.index("processDelayedPathsWithPriority"))
        self.assertLess(drop, redraw.index("getDelayedPaths(state)"))

    def test_b_the_element_drops_and_frees_paths_outside_a_node(self):
        source = (self.CORE / "Inventor" / "So3DAnnotation.cpp").read_text(encoding="utf-8")
        body = source[source.index("void SoDelayedAnnotationsElement::dropPathsOutside"):
                      source.index("void SoDelayedAnnotationsElement::processDelayedPathsWithPriority")]
        self.assertIn("containsNode(node)", body)
        self.assertIn("unref()", body)
        self.assertIn("static void dropPathsOutside(SoState* state, SoNode* node);",
                      (self.CORE / "Inventor" / "So3DAnnotation.h").read_text(encoding="utf-8"))

    def test_c_coin_delayed_paths_under_a_path_list_keep_the_list_head(self):
        source = (self.CORE / "Selection" / "SoFCSelectionAction.cpp").read_text(encoding="utf-8")
        body = source[source.index("void SoBoxSelectionRenderAction::apply(const SoPathList& pathlist"):
                      source.index("void SoBoxSelectionRenderAction::setColor")]
        self.assertIn("SoAction::PATH_LIST", body)
        self.assertIn("(*this->getPathListAppliedTo())[0]->getHead()", body)
        self.assertIn("pathlist[i]->getHead() == root", body)


class FramingOnADrawingPage(unittest.TestCase):
    """BUG-4393: opening a document whose active view is a TechDraw page raised AttributeError ('getSize') in
    native_calls.framing. A view without a camera is not measured and the frame is skipped (the page fits itself)."""

    def setUp(self):
        from Gui import native_calls
        self.N = native_calls

    def test_a_a_page_view_is_not_measured(self):
        page = types.SimpleNamespace(fitAll=lambda: None)  # MDIViewPage: fitAll, no getSize/getCameraNode
        self.assertIsNone(self.N.framing(page, (0, 0, 0, 1, 1, 1)))

    def test_b_frame_now_skips_a_view_without_a_camera(self):
        fits = []
        page = types.SimpleNamespace(fitAll=lambda: fits.append(1))
        host = types.SimpleNamespace(
            has_document=lambda name: True, document=lambda name: "doc", active_view=lambda name: page,
            visible_bounds=lambda doc: (0, 0, 0, 1, 1, 1), framing=self.N.framing)
        guard = self.N.LifecycleGuard()
        self.assertFalse(self.N.frame_now("D", host=host, guard=guard))
        self.assertEqual(fits, [])
        self.assertEqual(guard.ring[-1]["phase"], "skipped-no-camera")


class DrawingCloseDoesNotWaitForHlr(unittest.TestCase):
    """BUG-4406: closing A1_alt right after it opened blocked the GUI thread 2.5-5 s: each TechDraw view's
    destructor waited for its hidden-line run (QtConcurrent). The run now uses only its own copies (the view's line
    settings are read when the GeometryObject is made, on the GUI thread), and a deleted view hands a running HLR to
    a list the application waits for when it quits."""

    TD = ROOT.parents[0] / "TechDraw" / "App"

    def _between(self, text, start, end):
        return text[text.index(start):text.index(end, text.index(start))]

    def test_a_the_view_destructor_does_not_wait_for_hlr(self):
        source = (self.TD / "DrawViewPart.cpp").read_text(encoding="utf-8")
        body = self._between(source, "DrawViewPart::~DrawViewPart()", "removeAllReferencesFromGeom();")
        self.assertNotIn("m_hlrFuture.waitForFinished", body)
        self.assertIn("keepUntilQuit(m_hlrFuture)", body)
        self.assertIn("m_faceFuture.waitForFinished", body)  # face finding uses the view: still waited for
        self.assertIn("QCoreApplication::aboutToQuit", source)
        self.assertIn("auto lambda = [go, shape, viewAxis]", source)  # the HLR run captures no view pointer

    def test_b_the_hlr_run_reads_no_view_property(self):
        source = (self.TD / "GeometryObject.cpp").read_text(encoding="utf-8")
        body = self._between(source, "void GeometryObject::makeTDGeometry()", "void GeometryObject::projectShapeWithPolygonAlgo")
        self.assertNotIn("m_parent", body)
        self.assertNotIn("getValue()", body)
        project = self._between(source, "void GeometryObject::projectShape(", "void GeometryObject::makeTDGeometry()")
        self.assertNotIn("m_parent", project)
        ctor = self._between(source, "GeometryObject::GeometryObject(", "GeometryObject::~GeometryObject()")
        for prop in ("SmoothVisible", "SeamVisible", "IsoVisible", "HardHidden", "SmoothHidden", "SeamHidden",
                     "IsoHidden", "IsoCount"):
            self.assertIn("dvp->%s.getValue()" % prop, ctor)
