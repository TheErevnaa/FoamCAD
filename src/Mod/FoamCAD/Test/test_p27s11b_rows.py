# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane B: one test per fixed register row (sketch, PartDesign features, parametric edits,
drawings, import/export)."""
import inspect
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands  # noqa: E402
    from Gui import result_text as rt  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

MODULE = Path(__file__).resolve().parents[1]


def _source(*parts):
    return (MODULE.joinpath(*parts)).read_text(encoding="utf-8")


class TestBug3597RearmedToolKeepsTheReport(unittest.TestCase):
    """BUG-3597: a Pocket sealed inside the material commits with the facade's enclosed-void warning, but the
    kept-open tool re-armed for a new pick showed only 'Pick the target...' and the warning was never on screen."""

    WARNING = ("CAD.POCKET: the result encloses 1 void inside the material, not visible from outside (for example "
               "a keyway or pocket sealed off). Undo if that was not intended.")

    def test_the_kept_open_report_holds_the_warning(self):
        report = rt.kept_open_text("Pocket", "committed\n" + self.WARNING)
        self.assertIn("encloses 1 void", report)

    def test_the_rearmed_summary_reads_the_fresh_carry_only(self):
        report = rt.kept_open_text("Pocket", "committed\n" + self.WARNING)
        carry = ("Pocket", report, 100.0)
        self.assertEqual(rt.after_commit(carry, "Pocket", "", False, 101.0), report)
        self.assertEqual(rt.after_commit(carry, "Pull", "", False, 101.0), "")
        self.assertEqual(rt.after_commit(carry, "Pocket", "", False, 100.0 + rt.CARRY_SECONDS + 1), "")

    def test_show_context_summary_shows_the_carried_report(self):
        source = _source("Gui", "options_host.py")
        body = source.split("def show_context_summary(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('report = _carried(tool_id, "", False)', body)
        self.assertIn("dock._foamcad_status.setText(report)", body)


class _Obj:
    def __init__(self, name, type_id="PartDesign::Pad", group=None):
        self.Name, self.TypeId, self._group = name, type_id, group

    def getParentGeoFeatureGroup(self):
        return self._group


class TestBug3624MirrorOfAViewPickedBody(unittest.TestCase):
    """BUG-3624: a face of a PartDesign Body clicked in the view resolves to the Body's Tip feature, so Mirror
    built a PartDesign Mirrored of that feature fused into the source Body (24000 -> 48000) instead of the
    separate copy ADR-DM-001 asks for."""

    def setUp(self):
        self.commands = commands
        self.body = _Obj("K03_extrude", "PartDesign::Body")
        self.pad = _Obj("Pad", group=self.body)

    def test_a_view_pick_on_a_body_feature_is_the_body(self):
        self.assertIs(self.commands.view_pick_body(self.pad, True), self.body)

    def test_a_tree_pick_of_a_feature_stays_the_feature(self):
        self.assertIs(self.commands.view_pick_body(self.pad, False), self.pad)

    def test_an_object_outside_a_body_stays(self):
        loose = _Obj("Box", "Part::Box", group=None)
        self.assertIs(self.commands.view_pick_body(loose, True), loose)
        in_part = _Obj("Box", "Part::Box", group=_Obj("Part", "App::Part"))
        self.assertIs(self.commands.view_pick_body(in_part, True), in_part)

    def test_the_plane_face_is_named_on_the_body(self):
        self.assertEqual(self.commands.body_face_ref("Pad.Face6", "Pad", "K03_extrude"), "K03_extrude.Face6")
        self.assertEqual(self.commands.body_face_ref("Other.Face2", "Pad", "K03_extrude"), "Other.Face2")
        self.assertEqual(self.commands.body_face_ref("XY", "Pad", "K03_extrude"), "XY")
        self.assertEqual(self.commands.body_face_ref("Box.Face1", "Box", "Box"), "Box.Face1")

    def test_mirror_reads_the_view_pick(self):
        source = _source("Gui", "commands.py")
        body = source.split("class Mirror(_SelectionCommand):", 1)[1].split("\nclass ", 1)[0]
        self.assertIn("base = view_pick_body(selection[0], in_view).Name", body)
        self.assertIn('return dict(base=feature, **values)', body)  # Picked feature scope keeps the feature


class TestBug3672HoleOnACurvedFaceFromThePanel(unittest.TestCase):
    """BUG-3672: the Hole panel's default-on "In PartDesign Body" box sends body=True, which skipped the curved-face
    route (BUG-3672's first fix covered body left out only): K02_cyl Face1 went to a PartDesign Hole and 'removed
    no material'. Headless (worktree code on the main build): Part cylinder r15 Face1, d6 through all, body=True ->
    committed, 843.9 mm3 removed, with the curved-face warning; the same on a PartDesign Body's cylinder face."""

    PANEL = {"base": "K02_cyl", "face": "Face1", "hole_type": "simple", "end_condition": "through_all",
             "diameter": 6.0, "body": True}

    def test_the_panel_request_on_a_curved_face_takes_the_part_hole(self):
        from foamcad.cad.features import curved_part_hole
        self.assertTrue(curved_part_hole(self.PANEL, lambda: False))
        self.assertTrue(curved_part_hole(dict(self.PANEL, body=None), lambda: False))

    def test_a_flat_face_or_a_standard_hole_stays_in_the_body(self):
        from foamcad.cad.features import curved_part_hole
        self.assertFalse(curved_part_hole(self.PANEL, lambda: True))
        self.assertFalse(curved_part_hole(dict(self.PANEL, size="M6"), lambda: False))
        self.assertFalse(curved_part_hole(dict(self.PANEL, cut_type="ISO 4762"), lambda: False))
        self.assertFalse(curved_part_hole(dict(self.PANEL, body="Body"), lambda: False))  # a named Body is asked for
        self.assertFalse(curved_part_hole(dict(self.PANEL, body=False), lambda: False))  # the Part hole anyway

    def test_the_handler_says_so(self):
        source = _source("foamcad", "cad", "features.py")
        self.assertIn("if curved and params.get(\"body\") is True:", source)


class _Shape:
    def __init__(self, edges):
        self.Edges = [object()] * edges


class _Profile:
    def __init__(self, name, type_id, derived=(), boundary=None, edges=4):
        self.Name, self.TypeId, self._derived, self.Shape = name, type_id, derived, _Shape(edges)
        if boundary is not None:
            self.Boundary = boundary

    def isDerivedFrom(self, type_id):
        return type_id in self._derived


class TestBug3799RevolveOfAPlanarSurface(unittest.TestCase):
    """BUG-3799 / BUG-3806: Revolve on the K15 surface (CAD.SURFACE.PLANAR filled from sketch K15_surface_bnd)
    went to the Body path and failed with 'Body: object is not allowed'. Headless (worktree code on the main
    build): rectangle 40x30, surface, CAD.REVOLVE body=True 90 deg about X -> 28274.33 mm3 (pi*30^2*40/4); about
    K15_surface.Edge1 -> committed; auto -> committed; about Z (normal to the sketch) -> plain refusal."""

    def setUp(self):
        self.sketch = _Profile("K15_surface_bnd", "Sketcher::SketchObject", derived=("Part::Part2DObject",))

    def test_a_surface_from_a_whole_sketch_stands_for_the_sketch(self):
        from foamcad.cad.partdesign import boundary_sketch
        surface = _Profile("K15_surface", "Part::FeaturePython", boundary=[(self.sketch, ("",))])
        self.assertIs(boundary_sketch(surface), self.sketch)
        every_edge = _Profile("S", "Part::FeaturePython",
                              boundary=[(self.sketch, ("Edge1", "Edge2", "Edge3", "Edge4"))])
        self.assertIs(boundary_sketch(every_edge), self.sketch)

    def test_part_of_a_sketch_or_other_curves_do_not(self):
        from foamcad.cad.partdesign import boundary_sketch
        self.assertIsNone(boundary_sketch(_Profile("S", "Part::FeaturePython", boundary=[(self.sketch, ("Edge1",))])))
        other = _Profile("Wire", "Part::Feature")
        self.assertIsNone(boundary_sketch(_Profile("S", "Part::FeaturePython", boundary=[(other, ("",))])))
        self.assertIsNone(boundary_sketch(_Profile("S", "Part::FeaturePython",
                                                   boundary=[(self.sketch, ("",)), (other, ("",))])))
        self.assertIsNone(boundary_sketch(_Profile("Box", "Part::Box")))

    def test_any_other_surface_is_refused_in_plain_words(self):
        source = _source("foamcad", "cad", "partdesign.py")
        self.assertIn("so it cannot \"\n            f\"go into a PartDesign Body. Pass the sketch it was made from", source)


class _Vec:
    def __init__(self, *xyz):
        self.xyz = xyz

    def __sub__(self, other):
        return _Vec(*(a - b for a, b in zip(self.xyz, other.xyz)))

    @property
    def Length(self):
        return sum(a * a for a in self.xyz) ** 0.5


class Plane:  # the face's surface type name is what the signature compares
    pass


class _Face:
    def __init__(self, area, contains, centre=(0.0, 0.0, 0.0)):
        self.Surface, self.Area, self._contains, self.CenterOfMass = Plane(), area, contains, _Vec(*centre)

    def distToShape(self, _point):
        return (0.0 if self._contains else 5.0,)


class TestBug4204TubeSketchEditKeepsTheRing(unittest.TestCase):
    """BUG-4204: a Pull of the ring region of a sketch (O40/O34) followed the edit O34 -> O30 to the inner disc,
    since the ring's centroid lies in its hole: the tube became a solid O30 rod (141371.67). Headless (worktree
    code on the main build): ring 200 mm -> 69743.36; edit to O30 + region sync -> 109955.74 (exact
    pi*(400-225)*200); pulling the disc instead still follows the disc (141371.67)."""

    def _pick(self, faces, area, reference):
        from foamcad.direct import stack
        from foamcad.direct.anchor import FaceSignature
        signature = FaceSignature("Plane", area, (0.0, 0.0, 0.0), None)
        shape = mock.Mock(Faces=faces)
        part = mock.Mock(Vertex=lambda *xyz: xyz)
        with patch_modules({"Part": part, "FoamApp": mock.Mock(Vector=_Vec)}), \
                mock.patch.object(stack, "_on_sketch", return_value=True):
            return stack._sketch_region_face(shape, object(), signature, reference)

    def test_the_ring_is_followed_not_the_disc_in_its_hole(self):
        faces = [_Face(549.78, contains=False), _Face(706.86, contains=True)]  # ring O40/O30, disc O30
        self.assertEqual(self._pick(faces, 348.72, "Face1"), 1)
        self.assertEqual(self._pick(faces, 348.72, "Face9"), 1)  # no usable name: the nearer area

    def test_the_disc_is_still_followed(self):
        faces = [_Face(549.78, contains=False), _Face(706.86, contains=True)]
        self.assertEqual(self._pick(faces, 907.92, "Face2"), 2)

    def test_one_region_off_centre_is_unchanged(self):
        faces = [_Face(100.0, contains=True, centre=(3.0, 0.0, 0.0)), _Face(50.0, contains=False, centre=(9.0, 0, 0))]
        self.assertEqual(self._pick(faces, 80.0, "Face2"), 1)
        self.assertIsNone(self._pick([_Face(50.0, contains=False, centre=(9.0, 0, 0))], 80.0, "Face1"))


class TestBug4215EditAHoleUnderAFillet(unittest.TestCase):
    """BUG-4215: the re-edit of HoleL was refused ("HoleL is used by Fillet, Fillet"). The re-run now goes first,
    CAD.DELETE ``replace_with`` hands the Fillet over to the new hole and the new hole takes the old label. Headless
    (worktree code on the main build): Block 60x40x20, Part hole d11 through, Fillet R3 on a box edge (46060.71);
    re-edit d11 -> d9 in one CAD.BATCH -> Fillet on the new hole, 46689.03 (+628.32 = pi*(5.5^2-4.5^2)*20 exact),
    valid; one undo restores HoleL and 46060.71."""

    def test_the_steps_hand_the_users_over(self):
        with _STUBS:
            from Gui import feature_edit
        from foamcad.agent.codec import OutputRef
        used = mock.Mock(Name="HoleL", Label="HoleL original", InList=[types_ns(Name="Fillet", TypeId="Part::Fillet")])
        steps = feature_edit.rerun_steps(used, "CAD.HOLE", {"diameter": 9.0})
        self.assertEqual([s["operation"] for s in steps], ["CAD.HOLE", "CAD.DELETE", "CAD.OBJECT.RENAME"])
        self.assertEqual(steps[1]["params"], {"objects": ["HoleL"], "replace_with": OutputRef("s1", -1)})
        self.assertEqual(steps[2]["params"], {"object": OutputRef("s1", -1), "label": "HoleL original"})
        free = mock.Mock(Name="HoleL", Label="HoleL", InList=[])
        self.assertEqual([s["operation"] for s in feature_edit.rerun_steps(free, "CAD.HOLE", {})],
                         ["CAD.DELETE", "CAD.HOLE"])

    def test_links_to_the_old_result_point_at_the_new(self):
        from foamcad.cad.assembly_operations import swapped_link
        old, new, other = object(), object(), object()
        self.assertIs(swapped_link(old, old, new), new)
        self.assertEqual(swapped_link((old, ("Edge3",)), old, new), (new, ("Edge3",)))
        self.assertEqual(swapped_link([other, old], old, new), [other, new])
        value = [other, (other, ("Face1",))]
        self.assertIs(swapped_link(value, old, new), value)
        self.assertIs(swapped_link(other, old, new), other)

    def test_the_batch_may_rename_and_delete_takes_replace_with(self):
        from foamcad.facade import batch
        from foamcad.facade.param_spec import SPEC
        self.assertIn("CAD.OBJECT.RENAME", batch.BATCH_EDIT)
        self.assertIn("replace_with", SPEC["CAD.DELETE"])
        self.assertIn('"CAD.DELETE": {"objects": "object", "replace_with": "object"}',
                      _source("foamcad", "facade", "params.py"))

    def test_the_rerun_batch_crosses_the_worker_codec(self):
        """R14-B: Done said "Not applied: internal error" (CAD.BATCH: "ValueError: Invalid output reference"). The
        GUI's invoke sends the batch to a worker through result_codec.encode_command / decode_command, and the
        params codec refused OutputRef("s1", -1). The round trip now keeps it, and the batch's resolve reads it as
        the step's last created object (the Cut, not its tool)."""
        import json
        from foamcad.agent.codec import OutputRef, resolve
        from foamcad.facade import Actor, Command, EntityRef, Source
        from foamcad.facade import result_codec as rc
        from foamcad.semantic.ids import new_revision_id
        with _STUBS:
            from Gui import feature_edit
        used = mock.Mock(Name="HoleL", Label="HoleL", InList=[types_ns(Name="Fillet", TypeId="Part::Fillet")])
        steps = feature_edit.rerun_steps(used, "CAD.HOLE", {"base": "Block", "diameter": 11.0, "body": False})
        command = Command(command_id="CAD.BATCH", actor=Actor.USER, source=Source.GUI,
                          expected_revision=new_revision_id(), idempotency_key="k-4215", params={"steps": steps})
        wire = json.loads(json.dumps(rc.encode_command(command)))
        decoded = rc.decode_command(wire).params["steps"]
        self.assertEqual(decoded, steps)
        outputs = {"s1": [EntityRef("object", "HoleTool"), EntityRef("object", "HoleL001")]}
        self.assertEqual(resolve(decoded[1]["params"], outputs), {"objects": ["HoleL"], "replace_with": "HoleL001"})
        self.assertEqual(resolve(decoded[2]["params"], outputs)["object"], "HoleL001")
        self.assertEqual(resolve(OutputRef("s1", 0), outputs), "HoleTool")
        with self.assertRaises(ValueError):
            resolve(OutputRef("s1", -3), outputs)


class _Sketch:
    def __init__(self, name):
        self.Name, self.MapMode, self.lost = name, "FlatFace", False
        self.AttachmentSupport = [(mock.Mock(Shape=mock.Mock(isNull=lambda: False), State=[]), ("?Face10",))]
        self.AttachmentOffset = self.Placement = mock.Mock(isSame=lambda *_a: True)
        self.State = []

    def positionBySupport(self):
        pass


class TestBug4219LeavingTheFlangeSketchHealsTheHoleSketches(unittest.TestCase):
    """BUG-4219: SkFl H 80 -> 90 on the W1f2 housing renamed the flange face HoleSketch003 stands on; the
    Leave Sketch guard refused before DOC.RECOMPUTE re-attached it, and that heal re-attached one sketch only, so
    HoleSketch004 (on Hole003, rebuilt after 003) was still lost (two redos needed). Headless (worktree code on a
    W1f2-step36 copy): setDatum H 90 -> HoleSketch003 '?Face10'; the heal re-attaches HoleSketch003, HoleSketch004
    and Sketch in one call; Body 146258.4996 (+12000 = 120 x 10 x 10 exact), nothing invalid."""

    def test_the_guard_heals_once_before_refusing(self):
        from Gui import sketch_close_guard as guard
        broken = [types_ns(Name="HoleSketch003")]
        self.assertTrue(guard.heal_first(broken, ["HoleSketch003"], None))
        self.assertFalse(guard.heal_first(broken, ["HoleSketch003"], True))  # once only, then the refusal
        self.assertFalse(guard.heal_first(broken, ["Fillet"], None))  # nothing the heal knows: refuse as before

    def test_the_heal_follows_the_chain(self):
        from foamcad.cad import feature_repair
        first, second = _Sketch("HoleSketch003"), _Sketch("HoleSketch004")
        first.lost = True

        def recompute():
            if not first.lost:  # re-attaching 003 rebuilt Hole002, and 004's face went
                second.lost = second.lost or not getattr(second, "_healed", False)

        doc = mock.Mock(Objects=[first, second], recompute=recompute)
        original_set = _Sketch.__setattr__

        def mark(obj, name, value):
            original_set(obj, name, value)
            if name == "AttachmentSupport" and "Face5" in str(value):
                original_set(obj, "lost", False)
                original_set(obj, "_healed", True)

        with mock.patch.object(feature_repair, "_lost_attachment", side_effect=lambda o: o.lost), \
                mock.patch.object(feature_repair, "_coplanar_face", return_value=5), \
                mock.patch.object(_Sketch, "__setattr__", mark):
            healed = feature_repair.heal_lost_attachments(doc)
        self.assertEqual([name for name, *_rest in healed], ["HoleSketch003", "HoleSketch004"])


def types_ns(**kw):
    import types
    return types.SimpleNamespace(**kw)


class TestBug3604SketchFilletPanelSaysItInWords(unittest.TestCase):
    """BUG-3604 (reopened, audit-8 W1c M8:2): the status bar was plain, but the Sketch Fillet panel's refusal line
    showed the internal id: "refused: CAD.SKETCH.FILLET: cannot fillet curves 0 and 2 ..."."""

    MESSAGE = ("CAD.SKETCH.FILLET: cannot fillet curves 0 and 2 with radius 2 mm: the two lines must share a point "
               "(add a Coincident constraint between their ends) or cross, and the radius must fit both")

    def test_the_panel_line_has_no_operation_id(self):
        with _STUBS:
            from Gui import sketch_fillet
        text = sketch_fillet.refused_text(self.MESSAGE)
        self.assertTrue(text.startswith("refused: "))
        self.assertNotIn("CAD.SKETCH.FILLET", text)
        self.assertIn("must share a point", text)

    def test_apply_uses_it(self):
        self.assertIn("else refused_text(result.message)", _source("Gui", "sketch_fillet.py"))


class _P3:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _TurnAboutZ:
    """A placement: 90 degrees about Z through (cx, cy) (what Move Body leaves on a turned Part::Mirroring)."""

    def __init__(self, cx, cy):
        self.cx, self.cy = cx, cy

    def isIdentity(self):
        return False

    def multVec(self, v):
        return _P3(self.cx - (v.y - self.cy), self.cy + (v.x - self.cx), v.z)


class TestBug4167EditOnATurnedMirrorCopy(unittest.TestCase):
    """BUG-4167: K09_mirror_tilt (a Part::Mirroring turned by Move Body) refused every edge and face: 'the picked
    edges is not on the source'. Part::Mirroring bakes the mirror image and then places it by its own Placement;
    the resolver mapped source points by the mirror alone. Headless (worktree code, fresh bodies-p27 copy): all 12
    edges and 6 faces of K09_mirror_tilt map to the source; a fresh mirror turned 30/30 like the fixture takes Edge
    round 2 on the copy -> committed on both members, 17.168 mm3 removed."""

    SOURCE = [((10.0, 0.0, 5.0), 1.0), ((0.0, 4.0, 5.0), 2.0)]

    def _copy(self, placement):
        from foamcad.cad import linked_edit as le

        base, normal = (20.0, 0.0, 0.0), (1.0, 0.0, 0.0)
        copy = mock.Mock(Base=_P3(*base), Normal=_P3(*normal), Placement=placement)
        picked = []
        for centre, size in self.SOURCE:
            m = _P3(*le.mirror_point(centre, base, normal))
            moved = placement.multVec(m) if placement is not None else m
            picked.append(((moved.x, moved.y, moved.z), size))
        return le, copy, picked

    def test_a_turned_copy_maps_back_to_the_source(self):
        le, copy, picked = self._copy(_TurnAboutZ(25.0, 0.0))
        with mock.patch.object(le, "_vector", lambda p: _P3(*p)):
            self.assertEqual(le.match_elements(picked, self.SOURCE, le._mirror_transforms(copy)), [1, 2])

    def test_the_mirror_alone_misses_it(self):
        le, copy, picked = self._copy(_TurnAboutZ(25.0, 0.0))
        plain = [lambda p: le.mirror_point(p, (20.0, 0.0, 0.0), (1.0, 0.0, 0.0))]
        self.assertEqual(le.match_elements(picked, self.SOURCE, plain), [None, None])

    def test_an_unplaced_copy_is_unchanged(self):
        le, copy, picked = self._copy(None)
        self.assertEqual(le.match_elements(picked, self.SOURCE, le._mirror_transforms(copy)), [1, 2])


class _Member:
    def __init__(self, name, type_id="Part::Feature", base=None):
        self.Name, self.TypeId, self.Base, self.InList = name, type_id, base, []


class TestBug3625PullOnAPatternCopy(unittest.TestCase):
    """BUG-3625 (audit-8 CP1b): Pull on a face of K10_linpat / K11_circpat (a Pattern group copy, 3 / 4 solids)
    stopped at the modal 'holds 3 separate solids ... Split into bodies' before the facade could carry the pick to
    the source. Headless (worktree code, fresh bodies-p27 copy): DIRECT.PULL.PLANAR 5 mm on K10_linpat_tilt Face3
    -> committed on the group, V 18095.57 -> 21111.50 (+3 x pi 8^2 5); K11_circpat Face6 -> 13571.68 -> 15833.63."""

    def _group(self):
        source = _Member("K10_src", "Part::Box")
        copy = _Member("K10", "Part::FeaturePython", base=source)
        group = mock.Mock(FoamCADRelation="pattern", Group=[source, copy])
        source.InList, copy.InList = [group, copy], [group]
        return source, copy, group

    def test_a_group_copy_skips_the_split_offer(self):
        _, copy, _ = self._group()
        self.assertTrue(commands.linked_group_copy(copy))

    def test_the_source_and_a_copy_moved_out_do_not(self):
        source, copy, group = self._group()
        self.assertFalse(commands.linked_group_copy(source))
        group.Group = [source]
        copy.InList = []
        self.assertFalse(commands.linked_group_copy(copy))

    def test_pull_asks_before_the_offer(self):
        self.assertIn("not linked_group_copy(obj) and offer_split_for_multi_solid(obj)", _source("Gui", "commands.py"))


class _StaleSketch:
    """Two free lines added inside an open sketch: the solver last ran on the empty sketch (DoF 0)."""

    Name, GeometryCount, ConstraintCount, FullyConstrained, Constraints = "Sk", 2, 0, True, []

    def __init__(self):
        self.DoF = 0

    def solve(self):
        self.DoF = 8
        return 0

    def getGeometryWithDependentParameters(self):
        return []


class TestBug3785SketchStatusSolvesFirst(unittest.TestCase):
    """BUG-3785 (audit-8 W1b w1-M6): inside an open sketch CAD.SKETCH.STATUS said fully / 0 DOF while the sketch
    showed 2 DOF; they agreed after Leave Sketch. DoF is the solver's last answer and adding geometry does not
    solve. Headless (worktree code): two free lines, DoF property 0 -> CAD.SKETCH.STATUS 8 / under, geometry
    unchanged; the recompute after agrees (8)."""

    def test_the_report_solves_before_it_reads(self):
        from foamcad.cad import sketch_edit

        sketch, ctx = _StaleSketch(), mock.Mock(artifacts=[])
        with mock.patch.object(sketch_edit, "_sketch", return_value=sketch):
            sketch_edit.sketch_status_report(ctx)
        payload = ctx.artifacts[0].payload
        self.assertEqual((payload["dof"], payload["state"], payload["fully_constrained"]), (8, "under", False))


class TestBug3966ProjectCurveNamesTheSecondSketch(unittest.TestCase):
    """BUG-3966 (reopened, audit-8 CP13 A419): K16_sketch + K16_sketch_r90 + a target box in Project Curve put the
    second sketch under Onto and made one ProjectedCurve with no message (D3: never drop a pick in silence)."""

    TYPES = {"K16_sketch": "Sketcher::SketchObject", "K16_sketch_r90": "Sketcher::SketchObject",
             "K01_box": "Part::Box"}

    def _sp(self):
        with _STUBS:
            from Gui import surface_params as sp
        return sp

    def test_a_second_sketch_is_refused_by_name(self):
        picks = [("K16_sketch", "", None), ("K16_sketch_r90", "", None), ("K01_box", "Face6", None)]
        with self.assertRaises(ValueError) as caught:
            self._sp().refuse_extra_sketches(picks, self.TYPES.get)
        self.assertIn("K16_sketch_r90", str(caught.exception))

    def test_one_curve_and_faces_pass(self):
        self._sp().refuse_extra_sketches([("K16_sketch", "", None), ("K01_box", "Face6", None)], self.TYPES.get)

    def test_the_tool_checks_outside_curve_mode(self):
        self.assertIn("sp.refuse_extra_sketches(picks", _source("Gui", "commands_surface.py"))


class Line:  # Edge.Curve type names are what _spline_edges compares
    pass


class Circle:
    pass


class BSplineCurve:
    pass


class TestBug4205StepExportOfABentTube(unittest.TestCase):
    """BUG-4205 (audit-8 W1c2 M8:15): STEP export of the merged-and-cut M8 manifold (cylinders, planes, tori fused,
    B-spline intersection edges) was refused for 0.0029 % volume drift against the 2 ppm limit. Headless on a
    W1c2-step30c copy: BRep volume 99762.52 in the model and 99765.39 read back (28.75 ppm), equal-deflection
    meshes 99753.375 / 99753.406 (0.31 ppm): the file is right, the BRep integral is not. Such a model is now judged
    on meshes, as freeform faces were: _check_export -> mesh, 0.14 mm3, passes (worktree code)."""

    @staticmethod
    def _shape(*curves):
        return mock.Mock(Edges=[mock.Mock(Curve=c()) for c in curves])

    def test_spline_edges_send_the_check_to_meshes(self):
        from foamcad.publish import handlers

        self.assertTrue(handlers._spline_edges([self._shape(Line, Circle, BSplineCurve)]))
        self.assertFalse(handlers._spline_edges([self._shape(Line, Circle)]))

    def test_the_check_uses_it(self):
        text = _source("foamcad", "publish", "handlers.py")
        self.assertIn("(_freeform(shapes) or _spline_edges(shapes))", text)
        self.assertIn("_mesh_volume(shapes, tessellate_all=analytic)", text)


class _Solid:
    def __init__(self, volume, common):
        self.Volume, self._common = volume, common

    def common(self, _tool):
        return mock.Mock(Volume=self._common)

    def distToShape(self, _tool):
        return (0.0,)


class TestBug4206ModifyPullOfARibOverAWall(unittest.TestCase):
    """BUG-4206 (audit-8 W1e): a sketch region drawn over a boss wall, Pull 25 with Result Modify, cut the overlap
    (dV -982) instead of adding the rib (Join +2018). Modify on a sheet cut whenever the tool met one body. Now a
    tool mostly outside the body joins it. Headless (worktree code): 8x15 rib over a 40x30x20 wall (800 of 3000 mm3
    in it), Pull 25 Modify -> 24000 -> 26200; an 8x10 region on the top pulled -5 still cuts (23600)."""

    def _policy(self, inside):
        from foamcad.direct import pull_result

        body = mock.Mock(Name="Wall", Label="Wall")
        with mock.patch.object(pull_result, "extrusion", return_value=mock.Mock(Volume=3000.0)),                 mock.patch.object(pull_result, "world_shape", return_value=_Solid(24000.0, inside)):
            return pull_result.automatic_policy(None, mock.Mock(Name="Rib"), [], None, 25.0, hint=body)[0]

    def test_a_rib_that_clips_the_wall_joins(self):
        self.assertEqual(self._policy(800.0), "join")

    def test_a_region_pulled_into_the_body_still_cuts(self):
        self.assertEqual(self._policy(3000.0), "cut")


class TestBug42423DModeFromADrawingPage(unittest.TestCase):
    """BUG-4242 (audit-8 W4e): Design > 3D Mode with a drawing page active wrote a crash report (AttributeError
    viewAxonometric in ribbon._leave_to_3d) and did nothing: the active view was the page. The 3D view is now
    brought forward first."""

    def test_the_3d_view_is_activated_and_turned(self):
        with _STUBS:
            from Gui import ribbon
        page, view3d = object(), mock.Mock()
        doc = mock.Mock()
        doc.getInEdit.return_value = None
        doc.activeView.side_effect = [page, view3d]
        with patch_modules({"PySide": mock.MagicMock()}), mock.patch.object(ribbon, "FoamGui") as gui:
            self.assertTrue(ribbon._leave_to_3d(doc))
        gui.activateView.assert_called_once_with("Gui::View3DInventor", True)
        view3d.viewAxonometric.assert_called_once_with()
        view3d.fitAll.assert_called_once_with()


class TestBug4236SectionThatHasNoRoom(unittest.TestCase):
    """BUG-4236 (audit-8 W4d): on the M7 sheet a Section from View_Right committed with 'runs off the sheet' and
    hung off the paper. With no free place at the base scale the section now takes the largest standard scale that
    fits (as a detail does, D35). Headless on a W4d M7 copy (worktree code): New Sheet, Base 2:1, Projected right,
    Section y (300 x 60 at 2:1, nearest free paper) then Section z -> 'section scale reduced from 2:1 to 1:2', on
    the sheet."""

    def test_the_largest_scale_that_fits(self):
        from foamcad.drawing import bom

        tried = []

        def place(size):
            tried.append(size)
            return (100.0, 50.0) if size[0] <= 160.0 else None

        self.assertEqual(bom.section_fit(2.0, (600.0, 120.0), place), (0.5, (100.0, 50.0)))
        self.assertEqual(tried, [(300.0, 60.0), (150.0, 30.0)])

    def test_nothing_fits(self):
        from foamcad.drawing import bom

        self.assertEqual(bom.section_fit(1.0, (600.0, 120.0), lambda size: None), (1.0, None))

    def test_the_handler_uses_it(self):
        self.assertIn("BOM.section_fit(scale, (width, height)", _source("foamcad", "drawing", "assembly_handlers.py"))


class TestBug4214CleanSheetFromMakeDrawing(unittest.TestCase):
    """BUG-4214 (audit): Make Drawing left 'A. Nemesis' / 'B. Hecate' / 'X / Y' in the title block, a section across
    the frame line and no A-A caption. A section on the paper but over the 12 mm frame margin now moves to free
    paper inside the frame; the first fill clears the stock sample names; the section gets a SECTION A-A caption."""

    def test_a_section_over_the_frame_line_moves_inside(self):
        from foamcad.drawing import assembly_handlers as A
        from foamcad.drawing import layout as LY

        sheet, base = (420.0, 297.0), (80.0, 190.0, 200.0, 242.0)
        rect, moved = A.on_paper((300.0, 240.0, 415.0, 292.0), sheet, [base])  # on the paper, past the frame
        self.assertTrue(moved)
        self.assertTrue(LY.inside(rect, sheet))

    def test_first_fill_clears_the_stock_sample_entries(self):
        import types
        from unittest import mock

        from foamcad.drawing import titleblock as TB

        texts = {"creator": "A. Nemesis", "approval_person": "B. Hecate", "legal_owner_1": "Owner",
                 "sheet_number": "X / Y", "title": "Title"}
        page = types.SimpleNamespace(Template=types.SimpleNamespace(EditableTexts=dict(texts)), PropertiesList=[])
        page.addProperty = lambda *a: setattr(page, "FcTitleBlock", "")
        with mock.patch("foamcad.cad.assembly_export.part_metadata", lambda part: {}):
            TB.fill_sheet(page, [types.SimpleNamespace(Label="Body", Name="Body")], first_only=True, today="2026-11-30")
        got = page.Template.EditableTexts
        self.assertEqual((got["creator"], got["approval_person"], got["legal_owner_1"], got["sheet_number"]),
                         ("", "", "", "1 / 1"))

    def test_the_section_gets_a_caption(self):
        self.assertIn('view.Caption = "SECTION %s-%s"', _source("foamcad", "drawing", "assembly_handlers.py"))


class TestBug4216HoleCentreOffTheFace(unittest.TestCase):
    """BUG-4216 (audit-8 W1f c:B4): the centre typed for the flange top, (45, -25), with a side face picked was
    dropped 15 mm onto that face and Through All cut 7618 mm3 sideways with no word. A given centre farther than
    OFF_FACE_MM from the face is now refused (Part and PartDesign hole); a stored seat still follows a moved face.
    Headless (worktree code, 120x80x10 box): side face + (45,-25,5) -> 'the hole centre is 15 mm off the selected
    face'; top face + (45,-25,10) commits; a7_hole_check, a3_history_check, body_in_part_check and
    bug3023_body_default_p24_check pass."""

    class _V:
        def __init__(self, x, y, z):
            self.x, self.y, self.z = x, y, z

        def __sub__(self, o):
            return type(self)(self.x - o.x, self.y - o.y, self.z - o.z)

        def __mul__(self, k):
            return type(self)(self.x * k, self.y * k, self.z * k)

        def normalize(self):
            pass

        @property
        def Length(self):
            return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5

    def _side_face(self):
        V = self._V
        face = mock.MagicMock()
        face.Surface.parameter = lambda p: (p.y, p.z)  # the plane x = 60
        face.valueAt = lambda u, v: V(60.0, u, v)
        face.isInside = lambda *a: True
        face.normalAt = lambda u, v: V(1.0, 0.0, 0.0)
        return face

    def test_a_centre_off_the_face_is_refused(self):
        from foamcad.cad import hole

        with self.assertRaisesRegex(ValueError, "15 mm off the selected face"):
            hole.face_frame(self._side_face(), self._V(45.0, -25.0, 5.0), hole.OFF_FACE_MM)

    def test_a_centre_on_the_face_and_a_stored_seat_pass(self):
        from foamcad.cad import hole

        point, _d = hole.face_frame(self._side_face(), self._V(60.0, -25.0, 5.0), hole.OFF_FACE_MM)
        self.assertEqual((point.x, point.y, point.z), (60.0, -25.0, 5.0))
        point, _d = hole.face_frame(self._side_face(), self._V(45.0, -25.0, 5.0))  # re-seat: no limit
        self.assertEqual(point.x, 60.0)

    def test_both_hole_paths_give_the_limit(self):
        self.assertIn("face_frame(face, picked, OFF_FACE_MM)", _source("foamcad", "cad", "features.py"))
        self.assertIn("face_frame(face, picked, OFF_FACE_MM)", _source("foamcad", "cad", "partdesign.py"))


class _HoleV:
    """A FreeCAD-like vector for the hole seat / snap tests."""

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, o):
        return _HoleV(self.x - o.x, self.y - o.y, self.z - o.z)

    def __add__(self, o):
        return _HoleV(self.x + o.x, self.y + o.y, self.z + o.z)

    def __mul__(self, k):
        return _HoleV(self.x * k, self.y * k, self.z * k)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def normalize(self):
        pass

    @property
    def Length(self):
        return self.dot(self) ** 0.5


class _HolePlane:
    """A flat surface z = ``height`` facing +Z (``side``: x = height facing +X); its class name is what
    hole.reseat reads."""

    def __init__(self, height, side=False):
        self.height, self.side = height, side

    def parameter(self, p):
        return (p.y, p.z) if self.side else (p.x, p.y)


def _plane_face(height, side=False, inside=lambda u, v: True):
    face = mock.Mock(Surface=_HolePlane(height, side))
    face.valueAt = (lambda u, v: _HoleV(height, u, v)) if side else (lambda u, v: _HoleV(u, v, height))
    face.isInside = lambda p, *_a: inside(p.x, p.y)
    face.normalAt = lambda u, v: _HoleV(1, 0, 0) if side else _HoleV(0, 0, 1)
    return face


_HolePlane.__name__ = "Plane"


class _Ident:
    def multVec(self, v):  # noqa: N802 - FreeCAD API
        return _HoleV(v.x, v.y, v.z)


class TestBug4215ReEditTheHoleOnItsOwnSeat(unittest.TestCase):
    """BUG-4215 reopened (R12-B2, W1f-M11_c1c copy): double-clicking HoleL showed Face = HoleR.Face10 and every Done
    was refused 'The hole centre is 21.48 mm off the selected face' (BUG-4216 check): later features had renumbered
    HoleR's faces, so the stored Face10 named another face, while the recompute re-found the flange top (Face5) on
    the drill axis. The re-edit form now loads the face and centres the hole stands on now
    (`feature_edit.hole_record_on_seat` over `HoleToolFeature.seats`, the recompute's own `hole.seat`). Headless
    (worktree code, fixture copy): stored record -> CAD.BATCH refused '21.48 mm off'; seated record (Face5) ->
    committed, HoleL 165196.858 -> 164568.539 (d9 -> d11 through 10 mm, two holes, exact), Fillet re-seated on the
    new hole, one undo step restores HoleL."""

    RECORD = {"base": "HoleR", "face": "Face10", "diameter": {"__quantity__": [9.0, "mm"]}, "through": True,
              "positions": [[{"__quantity__": [-45.0, "mm"]}, {"__quantity__": [25.0, "mm"]},
                             {"__quantity__": [10.0, "mm"]}],
                            [{"__quantity__": [-45.0, "mm"]}, {"__quantity__": [-25.0, "mm"]},
                             {"__quantity__": [10.0, "mm"]}]]}

    def _hole(self):
        faces = [mock.Mock(Surface=mock.Mock()) for _ in range(10)]
        faces[4] = _plane_face(10.0)  # Face5: the flange top the hole really stands on
        faces[9] = _plane_face(-60.0, side=True)  # Face10 now: a side face, drilling sideways
        shape = mock.Mock(Faces=faces)
        shape.getElement = lambda name: faces[int(name[4:]) - 1]
        placement = mock.Mock(Rotation=_Ident())
        placement.multVec = _Ident().multVec
        base = mock.Mock(Shape=shape, Placement=placement)
        base.Name = "HoleR"
        tool = types_ns(HoleBase=base, HoleFace="Face10", LocalPoint=_HoleV(-45, 25, 10),
                        LocalDirection=_HoleV(0, 0, -1), ExtraPoints=[_HoleV(-45, -25, 10)])
        return types_ns(Name="HoleL", Label="HoleL", Tool=tool)

    def test_the_stored_face_refuses_the_rerun(self):
        from foamcad.cad import hole
        with self.assertRaisesRegex(ValueError, "mm off the selected face"):
            hole.face_frame(_plane_face(-60.0, side=True), _HoleV(-45, 25, 10), hole.OFF_FACE_MM)

    def test_the_form_loads_the_face_the_hole_stands_on(self):
        with _STUBS:
            from Gui import feature_edit
        seated = feature_edit.hole_record_on_seat(self._hole(), dict(self.RECORD))
        self.assertEqual(seated["face"], "Face5")
        self.assertEqual([[c["__quantity__"][0] for c in p] for p in seated["positions"]],
                         [[-45.0, 25.0, 10.0], [-45.0, -25.0, 10.0]])
        self.assertEqual(self.RECORD["face"], "Face10")  # the stored record itself is not changed

    def test_the_seated_centres_pass_the_centre_check(self):
        from foamcad.cad import hole
        with _STUBS:
            from Gui import feature_edit
        obj = self._hole()
        seated = feature_edit.hole_record_on_seat(obj, dict(self.RECORD))
        face = obj.Tool.HoleBase.Shape.getElement(seated["face"])
        for point in seated["positions"]:
            hole.face_frame(face, _HoleV(*(c["__quantity__"][0] for c in point)), hole.OFF_FACE_MM)

    def test_a_moved_seat_moves_the_centre(self):
        with _STUBS:
            from Gui import feature_edit
        obj = self._hole()
        obj.Tool.HoleBase.Shape.Faces[4] = _plane_face(15.0)  # the flange top pulled up 5 mm
        seated = feature_edit.hole_record_on_seat(obj, dict(self.RECORD))
        self.assertEqual([p[2]["__quantity__"][0] for p in seated["positions"]], [15.0, 15.0])

    def test_another_base_or_no_tool_keeps_the_record(self):
        with _STUBS:
            from Gui import feature_edit
        record = dict(self.RECORD, base="Pad")
        self.assertIs(feature_edit.hole_record_on_seat(self._hole(), record), record)
        self.assertIs(feature_edit.hole_record_on_seat(types_ns(Name="X"), self.RECORD), self.RECORD)

    def test_the_recorded_editor_and_the_recompute_share_the_seat(self):
        edit = _source("Gui", "feature_edit.py").split("def open_recorded_edit(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("record = hole_record_on_seat(obj, record)", edit)
        execute = _source("foamcad", "cad", "hole.py").split("    def execute(self, obj):", 1)[1]
        self.assertIn("found = seat(base.Shape, face_name, point, here)", execute)


class TestBug4320PickedCentreOnACurvedFace(unittest.TestCase):
    """BUG-4320 (R12-B2): a Hole at a clicked point of the drone's FilletFinBoom.Face27 (B-spline) was refused 'The
    hole centre is 0.03436 mm off the selected face': the view picks the display mesh, which lies up to its
    deflection off a curved face, over the BUG-4216 0.01 mm limit. The Hole panel now puts a view-picked centre on
    the exact face (`commands.hole_pick_on_face` -> `hole.snap_pick`, within the object's mesh deflection,
    `hole.pick_deflection`); typed centres are not moved, so 40 mm off is still refused. Headless (worktree code,
    Pusher_Drone copy, Face27, d2 blind 10): raw pick 0.03436 off refused, snapped committed in 2.4 s; 40 mm off
    refused raw and after the snap (deflection 10.4 mm)."""

    def _app(self, face):
        box = types_ns(XLength=100.0, YLength=100.0, ZLength=10.0)  # deflection 210 / 300 * 0.5 = 0.35 mm
        obj = types_ns(Shape=types_ns(getElement=lambda sub: face, BoundBox=box), ViewObject=types_ns(Deviation=0.5))
        doc = mock.Mock()
        doc.getObject = lambda name: obj if name == "FilletFinBoom" else None
        return types_ns(ActiveDocument=doc, Vector=_HoleV)

    def test_a_mesh_pick_is_put_on_the_face_and_passes_the_check(self):
        from foamcad.cad import hole
        face = _plane_face(0.0)
        with mock.patch.object(commands, "FoamApp", self._app(face)):
            point = commands.hole_pick_on_face((12.0, 7.0, 0.03436), "FilletFinBoom.Face27")
        self.assertEqual(point, (12.0, 7.0, 0.0))
        hole.face_frame(face, _HoleV(*point), hole.OFF_FACE_MM)
        with self.assertRaisesRegex(ValueError, "0.03436 mm off"):
            hole.face_frame(face, _HoleV(12.0, 7.0, 0.03436), hole.OFF_FACE_MM)

    def test_a_point_far_off_or_off_the_face_is_left_to_the_check(self):
        face = _plane_face(0.0, inside=lambda x, y: x < 50)
        with mock.patch.object(commands, "FoamApp", self._app(face)):
            self.assertEqual(commands.hole_pick_on_face((12.0, 7.0, 40.0), "FilletFinBoom.Face27"), (12.0, 7.0, 40.0))
            self.assertEqual(commands.hole_pick_on_face((60.0, 7.0, 0.01), "FilletFinBoom.Face27"), (60.0, 7.0, 0.01))
            self.assertEqual(commands.hole_pick_on_face((1.0, 2.0, 0.01), ""), (1.0, 2.0, 0.01))

    def test_the_deflection_is_the_display_mesh_one(self):
        from foamcad.cad import hole
        self.assertAlmostEqual(hole.pick_deflection(1450.0, 1196.0, 487.0), 3133.0 / 600.0)
        self.assertEqual(hole.pick_deflection(0.1, 0.1, 0.1), hole.OFF_FACE_MM)

    def test_the_centre_box_snaps_view_picks_only(self):
        body = _source("Gui", "commands.py").split("class Hole(_SelectionCommand):", 1)[1].split("\nclass ", 1)[0]
        self.assertIn("pick_frame=centre_frame", body)
        self.assertIn("picked = centre_frame(picked, None, {})[0]", body)
        self.assertIn("hole_pick_on_face(point,", body)


class TestBug4193SketchFilletNumbersFromOne(unittest.TestCase):
    """BUG-4193 (audit-8 BP2): Sketch Fillet refusals named curves from 0 ("curves 0 and 2") while the sketch's
    Edge numbers start at 1. Every message of `fillet_sketch` now adds 1 to the geometry index."""

    def test_messages_are_one_based(self):
        text = _source("foamcad", "cad", "sketch_operations.py")
        self.assertIn("cannot fillet curves {job[0] + 1} and {job[1] + 1}", text)
        self.assertIn("corner at line {job[0] + 1}", text)
        self.assertIn("{index + 1}", text)
        self.assertNotIn("cannot fillet curves {job[0]} and", text)


class TestBug3537AppearanceInsideABatch(unittest.TestCase):
    """BUG-3537: CAD.BATCH refused CAD.APPEARANCE.SET as if it were a file/application op. It is display state the
    batch rollback restores, so it joins CAD.VISIBILITY.SET in BATCH_DISPLAY. Headless (worktree code): CAD.BATCH
    [box Bx, CAD.APPEARANCE.SET Bx red] -> committed."""

    def test_the_batch_admits_it(self):
        from foamcad.facade import batch

        self.assertIn("CAD.APPEARANCE.SET", batch.BATCH_DISPLAY)


class TestBug4237AutoDimensionOnTheActiveSheet(unittest.TestCase):
    """BUG-4237 (audit-8 W4d): on a new sheet with nothing selected, Auto Dimension's In view opened on the first
    view of the old sheet (A1Front / M7Front), so the dimensions landed there. With nothing selected the panel now
    opens on the sheet shown in the active window and its newest view."""

    def test_the_active_sheet_wins(self):
        with _STUBS:
            from Gui import drawing_panels_ext as E

        pages = {"A1Front": "Page", "A1Top": "Page", "NewFront": "Page001"}.get
        views, sheets = ["A1Front", "A1Top", "NewFront"], ["Page", "Page001"]
        self.assertEqual(E.selection_targets([], views, sheets, pages, "Page001"),
                         {"view": "NewFront", "sheet": "Page001"})
        self.assertEqual(E.selection_targets([], views[:2], sheets, pages, "Page001"), {"view": "", "sheet": "Page001"})
        self.assertEqual(E.selection_targets(["A1Top"], views, sheets, pages, "Page001"),
                         {"view": "A1Top", "sheet": "Page"})  # a selection still wins
        self.assertEqual(E.selection_targets([], views, sheets, pages), {"view": "", "sheet": ""})  # no page shown


class TestBug4259SilhouettePickSaysWhy(unittest.TestCase):
    """BUG-4259 (audit-8 W4d-2 M5:D7c): an angular dimension on a cone outline was refused with "no model element of
    the view's sources projects onto the picked one (closest is Body.Edge46 ...)". The refusal now says the line is
    a silhouette a dimension cannot follow and what to pick instead."""

    def test_the_refusal_names_the_silhouette(self):
        from foamcad.drawing import sheet_refs

        with self.assertRaises(sheet_refs.SheetRefError) as caught:
            sheet_refs.match_view_edge((0.0, 0.0), 10.0, [("Body.Edge46", (12.5, 0.0), 10.0)], 1.0)
        self.assertIn("silhouette", str(caught.exception))
        self.assertNotIn("Body.Edge46", str(caught.exception))


class TestBug4208SketchViewSectionPointsToTheDrawingOne(unittest.TestCase):
    """BUG-4208 (narrowed by W1e-2): command search for "section" armed the sketch View Section, which only said
    "select a sketch first"; the Drawing tab's Section View needs no sketch. The reason now says both."""

    def test_the_reason_names_the_drawing_section(self):
        text = _source("Gui", "ribbon.py")
        self.assertIn("clips the 3D view at a sketch", text)
        self.assertIn("Drawing > Section View", text)


class _V3:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Box3:
    def __init__(self, lo, hi):
        self.XMin, self.YMin, self.ZMin = lo
        self.XMax, self.YMax, self.ZMax = hi
        self.DiagonalLength = sum((b - a) ** 2 for a, b in zip(lo, hi)) ** 0.5
        self.Center = _V3(*((a + b) / 2 for a, b in zip(lo, hi)))


class _Placed:
    def __init__(self, base):
        self.Base = _V3(*base)

    def inverse(self):
        base = self.Base
        return mock.Mock(multVec=lambda v: _V3(v.x - base.x, v.y - base.y, v.z - base.z))


class TestBug3538MoveOfAMirroredBody(unittest.TestCase):
    """BUG-3538 (Mavic 3 demo): DIRECT.MOVE.BODY position on a CAD.MIRROR body (shape baked in world coordinates,
    origin at the world origin) placed the origin, so the prop landed at (0,0,174) instead of (-144,124,74), with no
    word. Without an anchor, a body whose origin lies well outside its shape now gets a warning naming the anchor
    (its bounding-box centre) that places the shape, as the Move Body panel sends."""

    def _body(self, lo, hi, base=(0, 0, 0)):
        shape = mock.Mock(BoundBox=_Box3(lo, hi), isNull=lambda: False)
        return mock.Mock(Shape=shape, Placement=_Placed(base), Label="PropMirror")

    def test_a_mirror_far_from_its_origin_is_named(self):
        from foamcad.direct import handlers as DH

        note = DH.origin_off_shape_note(self._body((134, -134, 64), (154, -114, 84)))
        self.assertIn("PropMirror's own origin lies", note)
        self.assertIn("anchor=[144.000, -124.000, 74.000]", note)

    def test_an_ordinary_body_says_nothing(self):
        from foamcad.direct import handlers as DH

        self.assertEqual(DH.origin_off_shape_note(self._body((0, 0, 0), (60, 40, 20))), "")
        self.assertEqual(DH.origin_off_shape_note(self._body((5, 5, 5), (65, 45, 25))), "")  # near the corner
        self.assertEqual(DH.origin_off_shape_note(self._body((100, 0, 0), (120, 20, 20), base=(100, 0, 0))), "")


class _Con:
    def __init__(self, kind, first, second=-2000, name="", driving=True):
        self.Type, self.First, self.Second, self.Third, self.Name, self.Driving = kind, first, second, -2000, name, driving


class _MergeSketch:
    def __init__(self, document, links=(), externals=0, geometry=(), constraints=(), expressions=()):
        self.Document, self.ExternalGeometry = document, list(links)
        self.ExternalGeo = [None, None] + [None] * externals
        self.Geometry, self.Constraints, self.ExpressionEngine = list(geometry), list(constraints), list(expressions)
        self.set = {}

    def addExternal(self, name, sub):
        self.ExternalGeo.append((name, sub))

    def addGeometry(self, geometry):
        self.Geometry.extend(geometry)

    def getConstruction(self, i):
        return False

    def setConstruction(self, i, on):
        pass

    def addConstraint(self, constraints):
        self.Constraints.extend(constraints)

    def setExpression(self, path, expression):
        self.set[path] = expression


class TestBug4032FacadeMergeKeepsExternals(unittest.TestCase):
    """BUG-4032 (PLAN-029 C1): CAD.SKETCH.MERGE dropped external geometry, the constraints on it and the
    expressions of driving dimensions, which the stock Merge Sketches (P29 port) carries. The facade now links the
    sources' external geometry (reusing a link already made, not across Bodies/documents), remaps the constraints
    on it and copies the expressions. Headless (worktree code): S1 line Coincident to Box.Edge2 with Distance
    = 2 * 3 mm, S2 circle on Box.Edge2 (its -4) with Radius r = 4 mm -> merged links Edge2, Edge4; the circle's
    PointOnObject names -3 (Edge2); expressions kept; values 6 and 4."""

    def test_externals_constraints_and_expressions_follow(self):
        from foamcad.cad import sketch_native as N

        doc, box = object(), mock.Mock(Name="Box")
        box.Document = doc
        body_of = lambda obj: None  # noqa: E731
        merged = _MergeSketch(doc)
        s1 = _MergeSketch(doc, [(box, ("Edge2",))], 1, ["line"],
                          [_Con("Distance", 0), _Con("Coincident", 0, -3)], [("Constraints[0]", "2 * 3 mm")])
        s2 = _MergeSketch(doc, [(box, ("Edge4", "Edge2"))], 2, ["circle"],
                          [_Con("Radius", 0, name="r"), _Con("PointOnObject", 0, -4)], [(".Constraints.r", "4 mm")])
        linked = {}
        self.assertEqual(N._merge_one(merged, s1, 0, N._merge_externals(merged, s1, linked, body_of)), (1, 0))
        ext = N._merge_externals(merged, s2, linked, body_of)
        self.assertEqual(ext, {-3: -4, -4: -3}, "Edge2 is reused, Edge4 is linked new")
        self.assertEqual(N._merge_one(merged, s2, 1, ext), (1, 0))
        self.assertEqual([(c.First, c.Second) for c in merged.Constraints], [(0, -2000), (0, -3), (1, -2000), (1, -3)])
        self.assertEqual(merged.set, {"Constraints[0]": "2 * 3 mm", "Constraints[2]": "4 mm"})

    def test_a_link_into_another_body_is_dropped_with_its_constraints(self):
        from foamcad.cad import sketch_native as N

        doc, pad = object(), mock.Mock(Name="Pad")
        pad.Document = doc
        merged = _MergeSketch(doc)
        source = _MergeSketch(doc, [(pad, ("Edge1",))], 1, ["line"], [_Con("Coincident", 0, -3)])
        ext = N._merge_externals(merged, source, {}, lambda obj: "Body" if obj is pad else None)
        self.assertEqual(ext, {})
        self.assertEqual(N._merge_one(merged, source, 0, ext), (1, 1))


class TestBug4144DeletedFilletDropsAnUnmatchedEdge(unittest.TestCase):
    """BUG-4144 (C++, needs a build): deleting a fillet a later fillet stands on, when the later fillet's edge has no
    match on the earlier solid, moved the later fillet there keeping the edge name, so it could round another edge
    silently. DressUp::onBaseFeatureRerouted (Removal) now relinks with `dropped`: matched edges are renamed,
    unmatched ones are dropped with a warning; the stock test is no longer an expected failure."""

    def test_the_relink_drops_and_warns(self):
        if not MODULE.joinpath("..", "PartDesign", "App", "FeatureDressUp.cpp").is_file():
            self.skipTest("PartDesign sources are not beside this module (a build tree)")
        dressup =_source("..", "PartDesign", "App", "FeatureDressUp.cpp")
        self.assertIn("relinkToMatchingSubelements(Base, oldBase, newBase, &dropped)", dressup)
        self.assertIn("has no match on %s and was dropped; pick it again", dressup)
        feature = _source("..", "PartDesign", "App", "Feature.cpp")
        self.assertIn("dropped->push_back(sub);", feature)
        test = _source("..", "PartDesign", "PartDesignTests", "TestFillet.py")
        self.assertNotIn("expectedFailure", test.split("def testDeletingPreviousFeatureDoesNotRelinkUnsafeBaseEdge")[0][-200:])
        self.assertIn("self.assertNotIn(old_edge, list(followup.Base[1]))", test)


class TestBug4152NativeIfcSelftestHeadless(unittest.TestCase):
    """BUG-4152: nativeifc.ifc_selftest under FoamCADCmd: 5 errors, 1 failure; now 16/16 (headless probe, worktree
    BIM package). Harness: mkstemp handles left open (saveAs could not replace the file: test03, so 05/06), the text
    diff flagged every real IfcOpenShell 0.9 writes at full precision (06), IfcObject004 is the Roof (11). Product:
    the IFC observer switched the File menu without a GUI (12); a Coin-mode object headless kept its "initial
    placement" flag, so the user's first move never reached the IFC file (10)."""

    def _bim(self, name):
        path = MODULE.joinpath("..", "BIM", "nativeifc", name)
        if not path.is_file():
            self.skipTest("BIM sources are not beside this module (a build tree)")
        return path.read_text(encoding="utf-8")

    def test_the_headless_guards_and_harness_fixes(self):
        self.assertIn("if FoamApp.GuiUp:  # BUG-4152", self._bim("ifc_observer.py"))
        self.assertIn("obj.Proxy.virgin_placement = False", self._bim("ifc_generator.py"))
        selftest = self._bim("ifc_selftest.py")
        self.assertIn("os.close(handle)", selftest)
        self.assertIn('"%.6g" % float(m.group(0))', selftest)
        self.assertIn('getObjectsByLabel("South wall")', selftest)


import test_batch as _batch_tests  # noqa: E402


class TestBug3536BatchTakesWorkflowSteps(_batch_tests._BatchFixture):
    """BUG-3536 (lead ruling 2026-11-30): CAD.BATCH refused workflow JobStep dicts ({step_id, command_id,
    schema_version, encoded params}); a recipe step could not move into a batch. check_steps now translates
    them with agent.job (JobStep.from_dict, codec.decode) and refuses `confirmed: true` steps."""

    def test_job_steps_run_with_their_encoded_params(self):
        from foamcad.agent.job import JobStep

        steps = [JobStep("CAD.PRIMITIVE.CREATE", {"name": "Base"}, step_id="box").to_dict(),
                 JobStep("CAD.FILLET", {"base": _batch_tests.OutputRef("box"),
                                        "radius": _batch_tests.Quantity(1.0, "mm")}, step_id="round").to_dict()]
        import json
        steps = json.loads(json.dumps(steps))  # the recipe form is plain JSON (encoded params)
        result = self.run_batch(steps)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([c[0] for c in self.calls], ["CAD.PRIMITIVE.CREATE", "CAD.FILLET"])
        self.assertEqual(self.calls[1][1]["base"], "Base")
        self.assertEqual(self.calls[1][1]["radius"], _batch_tests.Quantity(1.0, "mm"))

    def test_a_confirmed_step_is_refused(self):
        from foamcad.agent.job import JobStep

        step = JobStep("CAD.PRIMITIVE.CREATE", {"name": "Base"}, step_id="box").to_dict()
        step["confirmed"] = True
        result = self.run_batch([step])
        self.assertFalse(result.succeeded)
        self.assertIn("its own review", result.message)
        self.assertEqual(self.calls, [])

    def test_a_bad_schema_is_refused(self):
        result = self.run_batch([{"command_id": "CAD.PRIMITIVE.CREATE", "schema_version": 2, "params": {}}])
        self.assertFalse(result.succeeded)
        self.assertIn("schema", result.message)


class TestBug4192ConflictingDimensionSaysItWasRemoved(unittest.TestCase):
    """BUG-4192: a new dimension typed to a conflicting value was taken out by the abort with only 'Value Error'
    in the notification area, and the status line then read 'constraint conflicts resolved'. The in-place box now
    says the new dimension was removed and why (C++, needs a build), and the resolved line names the removal."""

    def test_the_resolved_line_names_the_removal(self):
        with _STUBS:
            from Gui import draw_session
        text = draw_session.resolved_text("Sketch", 5, 4)
        self.assertIn("1 constraint(s) removed", text)
        self.assertIn("make it a reference", text)
        self.assertNotIn("removed", draw_session.resolved_text("Sketch", 4, 4))

    def test_the_value_box_names_the_drop(self):
        path = MODULE.joinpath("..", "Sketcher", "Gui", "EditDatumDialog.cpp")
        if not path.is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        source = path.read_text(encoding="utf-8")
        self.assertIn("The new dimension was removed: %1.", source)


class TestBug4200ChipFollowsTheSolverPanel(unittest.TestCase):
    """BUG-4200: the status chip read 'Under-defined - 10 DOF' while the solver panel said 'Solver failed to
    converge' (the DoF of a failed solve is not an answer), and it ignored a negative DoF that the panel reads as
    over-constrained. The chip now follows the panel's order: over (blamed constraints or DoF < 0), then failed
    (the new SketchObject.SolverStatus, C++: needs a build), then fully / under."""

    @staticmethod
    def _sketch(**values):
        import types
        base = dict(ConflictingConstraints=[], MalformedConstraints=[], RedundantConstraints=[],
                    PartiallyRedundantConstraints=[], GeometryCount=4, DoF=10, ConstraintCount=4)
        base.update(values)
        return types.SimpleNamespace(**base)

    def test_a_failed_solve_is_not_under_defined(self):
        from foamcad.cad.sketch_edit import sketch_status
        with _STUBS:
            from Gui import sketch_status_chip
        status = sketch_status(self._sketch(SolverStatus=-1))
        self.assertEqual(status["state"], "failed")
        self.assertEqual(sketch_status_chip.model(status)["text"], "Solver failed to converge")
        self.assertEqual(sketch_status(self._sketch())["state"], "under")  # no accessor (old build): as before

    def test_a_negative_dof_is_over(self):
        from foamcad.cad.sketch_edit import sketch_status
        self.assertEqual(sketch_status(self._sketch(DoF=-1, SolverStatus=-4))["state"], "over")

    def test_the_accessor_exists(self):
        path = MODULE.joinpath("..", "Sketcher", "App", "SketchObjectPyImp.cpp")
        if not path.is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        self.assertIn("SketchObjectPy::getSolverStatus()", path.read_text(encoding="utf-8"))


class TestBug4203TrimPieceIsPicked(unittest.TestCase):
    """BUG-4203: Keep / Discard picked piece could not be finished by clicking: after With was set a canvas click
    went to With, and More pieces was text only. A Piece point field (click in it, then on the piece) feeds the
    keep / discard points; the untouched (0, 0, 0) default adds nothing."""

    def test_the_piece_field_is_a_point_and_feeds_keep(self):
        with _STUBS:
            from Gui import commands_surface, surface_params as sp
        fields = {f.name: f for f in commands_surface.SurfaceTrim().fields([])}
        self.assertEqual(fields["piece"].kind, "pick")
        self.assertIn("Point", fields["piece"].kinds)
        picks = [("Plate", "Face1", None), ("Cutter", "Face2", None)]
        values = {"mode": "Keep picked piece", "direction": "Normal", "piece": (5.0, 2.0, 0.0), "points": ""}
        keep = sp.trim(picks, values)["keep"]
        self.assertEqual([[float(q.value) for q in p] for p in keep], [[5.0, 2.0, 0.0]])
        with self.assertRaises(ValueError):  # the untouched default is not a piece
            sp.trim(picks, dict(values, piece=(0.0, 0.0, 0.0)))



class TestBug4213DimensionToolStartsEmpty(unittest.TestCase):
    """BUG-4213: after a Done / Enter commit the Drawing Dimension panel (Keep tool open) kept the old edge pick, and
    the dimensioned edge, still selected on the sheet, came back as the next pick. Only a sheet-click commit cleared
    the picks. Any successful commit now clears the picks and the selection of a panel that stays open; a closed
    panel re-opens only after a sheet click."""

    def test_next_step(self):
        with _STUBS:
            from Gui import drawing_panels as D
        self.assertEqual(D.dimension_next_step(True, False, True), "clear")  # Done / Enter, panel open
        self.assertEqual(D.dimension_next_step(True, True, True), "clear")
        self.assertEqual(D.dimension_next_step(True, True, False), "reopen")  # sheet click, panel closed
        self.assertIsNone(D.dimension_next_step(True, False, False))  # Done with Keep tool open off
        self.assertIsNone(D.dimension_next_step(False, True, True))  # a failed commit changes nothing


class TestBug3789ConstructionModeShownAndReset(unittest.TestCase):
    """BUG-3789 (lead ruling): the stock Construction toggle is a session-wide mode, so every later sketch drew
    construction and the ribbon never showed it on. It stays sticky within one sketch edit, a new sketch edit
    (ViewProviderSketch::setEdit, C++ built by the lead) resets it to normal, and the ribbon reads the new
    SketcherGui.isConstructionMode() accessor to show the button checked. Only the Python side runs here."""

    def test_the_ribbon_shows_the_mode(self):
        with _STUBS:
            from Gui import ribbon
        self.assertTrue(ribbon.sketcher_construction_checked(mock.Mock(isConstructionMode=lambda: True)))
        self.assertFalse(ribbon.sketcher_construction_checked(mock.Mock(isConstructionMode=lambda: False)))
        self.assertIsNone(ribbon.sketcher_construction_checked(None))  # SketcherGui not loaded
        self.assertIsNone(ribbon.sketcher_construction_checked(object()))  # a build without the accessor
        with patch_modules({"SketcherGui": mock.Mock(isConstructionMode=lambda: True)}):
            self.assertTrue(ribbon._native_toggle_checked("Sketcher_ToggleConstruction"))

    def test_the_cxx_resets_and_exposes_it(self):
        if not MODULE.joinpath("..", "Sketcher", "Gui", "ViewProviderSketch.cpp").is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        app = _source("..", "Sketcher", "Gui", "AppSketcherGui.cpp")
        self.assertIn('"isConstructionMode"', app)
        view = _source("..", "Sketcher", "Gui", "ViewProviderSketch.cpp")
        reset = view.split("bool ViewProviderSketch::setEdit(int ModNum)", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("geometryCreationMode = GeometryCreationMode::Normal;", reset)


class TestBug3776HiddenSketchIsNamed(unittest.TestCase):
    """BUG-3776 (lead ruling: by design, the consumed sketch stays hidden): the commit now says the sketch was
    hidden and where to find it (Part features, PartDesign features and Pull of a sketch)."""

    def test_the_note(self):
        from types import SimpleNamespace as NS
        from foamcad.cad.handlers import _hide_consumed, hidden_sketch_note
        sketch = NS(TypeId="Sketcher::SketchObject", Name="Sketch", Label="Profile", Visibility=True, InList=[])
        note = hidden_sketch_note(sketch)
        self.assertIn("Profile is hidden", note)
        self.assertIn("Structure tree", note)
        self.assertIn("Space", note)
        self.assertEqual(hidden_sketch_note(NS(TypeId="Sketcher::SketchObject", Name="S", Visibility=False)), "")
        self.assertEqual(hidden_sketch_note(NS(TypeId="Part::Feature", Name="Box", Visibility=True)), "")
        ctx = NS(warnings=[], modified=[])
        with mock.patch("foamcad.cad.region_surfaces.hide_region_surfaces", return_value=[]):
            _hide_consumed(ctx, sketch)
        self.assertFalse(sketch.Visibility)
        self.assertEqual(ctx.warnings, [note])

    def test_partdesign_and_pull_say_it(self):
        self.assertIn("hidden_sketch_note(profile)", _source("foamcad", "cad", "partdesign.py"))
        self.assertIn("hidden_sketch_note(source)", _source("foamcad", "direct", "pull_result.py"))


class TestBug4238PageDoubleClickOpensNoEditStep(unittest.TestCase):
    """BUG-4238 (C++, needs a build): a tree double-click on a drawing page only opens its tab, but the tree wrapped
    it in the view provider's "Edit" transaction, so showing the page left an undo step. ViewProviderPage now opens
    no transaction (as ViewProviderSketch does)."""

    def test_the_page_returns_no_transaction_text(self):
        if not MODULE.joinpath("..", "TechDraw", "Gui", "ViewProviderPage.h").is_file():
            self.skipTest("TechDraw sources are not beside this module (a build tree)")
        header = _source("..", "TechDraw", "Gui", "ViewProviderPage.h")
        body = header.split("const char* getTransactionText() const override", 1)[1].split("}", 1)[0]
        self.assertIn("return nullptr;", body)


class TestBug4267RepeatedDimensionIsNotAdded(unittest.TestCase):
    """BUG-4267 / BUG-4257: with Auto remove redundants on (D33) a repeated dimension or constraint was committed
    and then removed: an undo step that changed nothing, and a status line that said "conflicts resolved". A new
    in-place dimension the solver calls redundant is now dropped by aborting its command (no undo step) with a
    notification (C++, needs a build); every auto removal is announced (C++); the status line says "redundant"."""

    def test_the_status_line_says_redundant(self):
        with _STUBS:
            from Gui import draw_session
        text = draw_session.resolved_text("Sketch", 10, 9, redundant=True)
        self.assertIn("1 redundant constraint(s) removed", text)
        self.assertNotIn("conflict", text)
        self.assertTrue(text.endswith("\n"))
        self.assertIn("conflicts resolved", draw_session.resolved_text("Sketch", 10, 9))

    def test_the_cxx_drops_and_announces(self):
        gui = MODULE.joinpath("..", "Sketcher", "Gui")
        if not gui.joinpath("EditDatumDialog.cpp").is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        dialog = gui.joinpath("EditDatumDialog.cpp").read_text(encoding="utf-8")
        drop = dialog.split("bool EditDatumDialog::dropRedundantNewDimension()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("getLastRedundant()", drop)
        self.assertIn("ConstrNbr + 1", drop)
        self.assertIn("Gui::Command::abortCommand();", drop)
        self.assertEqual(dialog.count("inPlacePlaced && dropRedundantNewDimension()"), 2)
        utils = gui.joinpath("Utils.cpp").read_text(encoding="utf-8")
        self.assertEqual(utils.count("removeRedundantsAndSay(obj);"), 3)  # + BUG-4257 commitConstraintCommand
        self.assertNotIn("    obj->autoRemoveRedundants();", utils)


class TestBug4260DrawingToolArmedBeforeAnyPick(unittest.TestCase):
    """BUG-4260: a drawing Dimension / Centre-line panel opened with nothing selected refused every run with "Still
    targeting Pick a target...", because the sheet picks changed the selection; a form opened on nothing holds no
    target, so only a form opened on a target refuses a run aimed at another pick."""

    def test_no_target_holds_nothing(self):
        with _STUBS:
            from Gui import options_host as oh
        edge = (("Doc", "View", ("Edge3",)),)
        self.assertFalse(oh.still_targeting((), edge))  # armed first, then picked on the sheet
        self.assertTrue(oh.still_targeting((("Doc", "Box", ("Face1",)),), edge))  # a held target still refuses
        self.assertFalse(oh.still_targeting((("Doc", "Box", ("Face1",)),), edge, follows_selection=True))
        self.assertFalse(oh.still_targeting((("Doc", "Box", ()),), (("Doc", "Box", ("Face6",)),)))  # BUG-3822
        self.assertFalse(oh.still_targeting(edge, ()))  # an empty selection keeps the target


class TestBug4214DimensionOpensOnAnAxisView(unittest.TestCase):
    """BUG-4214 (iso leaders): with nothing selected the Dimension panel opened "In view" on the newest view, which on
    a Make Drawing sheet is the isometric one; dimensions placed there ran long crossing diagonals. It now opens on
    the newest view that looks along an axis."""

    def test_default_view(self):
        with _STUBS:
            from Gui import drawing_panels as D
        dirs = {"Front": (0, -1, 0), "Top": (0, 0, 1), "Right": (1, 0, 0), "Iso": (1.0, -1.0, 1.0)}
        # M7 D-B073-4: the first axis view (the front view of a Make Drawing sheet), in every drawing panel
        self.assertEqual(D.default_view(["Front", "Top", "Right", "Iso"], dirs.get), "Front")
        self.assertEqual(D.default_view(["Iso", "Top", "Front"], dirs.get), "Top")
        self.assertEqual(D.default_view(["Iso"], dirs.get), "Iso")  # only an iso view: still that one
        self.assertEqual(D.default_view(["A", "B"], lambda v: None), "A")  # unknown: the first

    def test_wired(self):
        self.assertIn("_default_view(", _source("Gui", "drawing_panels.py").split("def open_dimension")[1])


class TestBug4261CalloutTextHasSheetSize(unittest.TestCase):
    """BUG-4261: a callout / note text had no font size, which TechDraw draws about a millimetre tall (a tiny empty
    box); its HTML now carries the sheet label size in whole points, the form QGIRichAnno scales."""

    def test_html_carries_a_point_size(self):
        with _STUBS:
            from foamcad.drawing import dims_ext
        html = dims_ext.rich_html("M6 THRU", size_mm=5.0)
        self.assertEqual(html, '<p style="font-size:14pt;">M6 THRU</p>')
        self.assertRegex(html, r"font-size:[0-9]+pt;")  # QGIRichAnno's own pattern: integer points only
        self.assertEqual(dims_ext.rich_html("a<b", size_mm=3.5), '<p style="font-size:10pt;">a&lt;b</p>')
        self.assertIn('"LabelSize", 5.0', inspect.getsource(dims_ext.label_points))  # the stock preference

    def test_export_text_unchanged(self):
        with _STUBS:
            from foamcad.drawing import dims_ext, render_ext
        self.assertEqual(render_ext._html_text(dims_ext.rich_html("2X 45° x 1")), ["2X 45° x 1"])


class TestBug4218HolePositionFromEdges(unittest.TestCase):
    """BUG-4218 (lead ruling 2026-11-30): the Hole panel's Centre "From edges" takes two picked edges and two
    distances; the HoleTool keeps them (PositionEdge1/2, EdgeDistance1/2) and measures the centre again on every
    recompute, so the holes follow a flange resize. Part hole only (a Body's Hole is placed in its sketch)."""

    TOP = (0.0, 0.0, 1.0)
    RIGHT = ((120.0, 0.0, 10.0), (0.0, 80.0, 0.0))  # the flange top's right edge, along Y at x = 120
    FRONT = ((0.0, 0.0, 10.0), (120.0, 0.0, 0.0))  # its front edge, along X at y = 0

    def test_the_centre_is_measured_inward_from_both_edges(self):
        from foamcad.cad import hole

        centre = hole.centre_from_lines(self.TOP, (60.0, 40.0, 10.0), [self.RIGHT, self.FRONT], [15.0, 25.0])
        self.assertEqual(tuple(round(c, 9) for c in centre), (105.0, 25.0, 10.0))

    def test_a_resized_flange_moves_the_centre_with_its_edge(self):
        from foamcad.cad import hole

        wider = ((140.0, 0.0, 10.0), (0.0, 80.0, 0.0))  # Length 120 -> 140
        centre = hole.centre_from_lines(self.TOP, (70.0, 40.0, 10.0), [wider, self.FRONT], [15.0, 25.0])
        self.assertEqual(tuple(round(c, 9) for c in centre), (125.0, 25.0, 10.0))

    def test_parallel_and_square_edges_are_refused_in_words(self):
        from foamcad.cad import hole

        back = ((0.0, 80.0, 10.0), (120.0, 0.0, 0.0))
        with self.assertRaisesRegex(ValueError, "parallel"):
            hole.centre_from_lines(self.TOP, (60.0, 40.0, 10.0), [self.FRONT, back], [10.0, 10.0])
        upright = ((120.0, 0.0, 0.0), (0.0, 0.0, 10.0))
        with self.assertRaisesRegex(ValueError, "edge 1 stands square to the face"):
            hole.centre_from_lines(self.TOP, (60.0, 40.0, 10.0), [upright, self.FRONT], [10.0, 10.0])

    def test_the_panel_sends_from_edges_and_never_the_body_hole(self):
        values = {"edge1": "Flange.Edge6", "edge1_distance": 15.0, "edge2": ["Flange.Edge1"], "edge2_distance": 25.0}
        rows = commands.hole_edges(values)
        self.assertEqual([r["edge"] for r in rows], ["Flange.Edge6", "Flange.Edge1"])
        self.assertEqual(commands.hole_centres("From edges", (0, 0, 0), edges=rows), {"from_edges": rows})
        with self.assertRaisesRegex(ValueError, "More centres do not combine"):
            commands.hole_centres("From edges", (0, 0, 0), [(1, 2, 3)], edges=rows)
        with mock.patch.object(commands, "_field_error", lambda name, text: ValueError(name, text)):
            with self.assertRaises(ValueError) as caught:
                commands.hole_edges({"edge1": "", "edge2": "Flange.Edge1"})
        self.assertEqual(caught.exception.args[0], "edge1")  # shown beside the From edge 1 box
        self.assertIn("From edge 1", caught.exception.args[1])
        self.assertIn("From edges", commands.HOLE_CENTRES)
        body = inspect.getsource(commands.Hole.Activated)
        self.assertIn('extra = "positions" in centres or from_edges', body)  # body_can is False: the Part hole
        self.assertIn("HOLE_EDGE_FIELDS", body)  # shown only for From edges

    def test_the_facade_keeps_the_edges_on_the_hole(self):
        from foamcad.cad import partdesign
        from foamcad.facade.param_spec import SPEC

        self.assertIn("from_edges", SPEC["CAD.HOLE"])
        self.assertFalse(partdesign.hole_body_by_default(
            {"face": "Face6", "hole_type": "simple", "from_edges": [{"edge": "B.Edge1", "distance": 1}] * 2}))
        features = _source("foamcad", "cad", "features.py")
        self.assertIn("edges=[(ref, distance) for ref, _e, distance in edges]", features)
        execute = _source("foamcad", "cad", "hole.py").split("def execute(self, obj):")[1]
        self.assertIn("self.edge_centre(obj, base.Shape.getElement(face_name))", execute)

    def test_a_re_edit_sends_the_stored_edges_back_as_quantities(self):
        with _STUBS:
            from Gui import feature_edit
        stored = [{"edge": "Flange.Edge6", "distance": {"__quantity__": [15.0, "mm"]}}]
        row = feature_edit.decode_stored(stored)[0]
        self.assertEqual(row["edge"], "Flange.Edge6")
        self.assertEqual((float(row["distance"].value), str(row["distance"].unit)), (15.0, "mm"))


class TestBug3916PullUpToFacePreselected(unittest.TestCase):
    """BUG-3916: K01 Face6 + K02 Face3 pre-selected, P: refused 'K02_cyl.Face3 is not used; Pull acts on one body
    at a time' with only 'Pull each body in turn...', no word that the stop face is picked in the tool's Up to box.
    One unused face now gets that hint (the refusal itself stays: Pull acts on one body)."""

    def test_one_unused_face_says_how_to_pull_up_to_it(self):
        from Gui import pick_set

        class _O:
            def __init__(self, name):
                self.Name = self.Label = name
                self.TypeId = "Part::Feature"

        class _E:
            def __init__(self, obj, *subs):
                self.Object, self.SubElementNames = obj, subs

        picks = pick_set.PickSet.from_selection([_E(_O("K01_box"), "Face6"), _E(_O("K02_cyl"), "Face3")])
        unused = commands.pull_unused(picks, "K01_box", has_faces=True)
        self.assertEqual(unused, ["K02_cyl.Face3"])
        hint = commands.pull_unused_hint(picks, unused)
        self.assertIn("To pull up to K02_cyl.Face3, select only the face to pull, open Pull, click in Up to", hint)
        self.assertIn("Offset Face or Fill", hint)
        two = commands.pull_unused_hint(picks, ["K02_cyl.Face3", "K03.Face1"])
        self.assertNotIn("Up to", two)


class TestR12bBug4267RefusedDimensionIsNotReportedRemoved(unittest.TestCase):
    """BUG-4267 (R12-B replay): the earlier test checked resolved_text's wording and that the C++ source called
    dropRedundantNewDimension; the GUI still showed "redundant constraint(s) removed ... (Auto remove redundants)".
    The drop's C++ notification never reached FoamCAD's notices, and the solver-feedback tick reported the cleared
    redundancy as a removal. This drives the tick's decision through the GUI sequence: the redundant report while
    the new dimension is placed, the tool's refusal, then the report clearing with one constraint fewer."""

    REPORT = ("warning", "[FoamCAD] Sketch: redundant constraints 4 (DistanceX, 25 mm). Delete one ...", ())

    def _step(self):
        with _STUBS:
            from Gui import draw_session
        return draw_session.solver_feedback_step

    def test_a_refused_dimension_is_not_then_reported_removed(self):
        step, shown, key = self._step(), {}, ("Doc", "Sketch")
        self.assertEqual(step(shown, key, self.REPORT, 5, "Sketch", refusals=0)[0], "warning")
        self.assertIsNone(step(shown, key, None, 4, "Sketch", refusals=1))  # the tool's own notice said why

    def test_without_a_refusal_the_removal_is_still_reported(self):
        step, shown, key = self._step(), {}, ("Doc", "Sketch")
        step(shown, key, self.REPORT, 5, "Sketch", refusals=3)
        level, text = step(shown, key, None, 4, "Sketch", refusals=3)
        self.assertEqual(level, "message")
        self.assertIn("Auto remove redundants", text)

    def test_the_drop_reaches_foamcad_notices_and_settles_the_sketch(self):
        dialog = _source("..", "Sketcher", "Gui", "EditDatumDialog.cpp")
        helper = dialog.split("static void refuseDimension(", 1)[1].split("\n}", 1)[0]
        self.assertIn('setProperty("foamcadRefusal", text)', helper)
        drop = dialog.split("bool EditDatumDialog::dropRedundantNewDimension()", 1)[1].split("\n}", 1)[0]
        self.assertIn("refuseDimension(", drop)
        self.assertLess(drop.index("abortCommand()"), drop.index("settleAfterAbort(sketch)"))
        bar = _source("Gui", "statusbar.py")
        self.assertIn("_REFUSALS[0] += 1", bar.split("def _watch_refusals(", 1)[1].split("\ndef ", 1)[0])


class TestR12bBug4192ConflictingDimensionSaysItConflicts(unittest.TestCase):
    """BUG-4192 (R12-B replay): a 30 mm dimension on a line already fixed at 25 mm gave no conflict message; the
    catch path's C++ notification stayed in the notification area and the tick then said "removed". The catch path
    now names the conflict and hands it to FoamCAD's notices; the tick stays quiet after it."""

    def test_the_catch_path_names_the_conflict_and_refuses_through_foamcad(self):
        dialog = _source("..", "Sketcher", "Gui", "EditDatumDialog.cpp")
        catch = dialog.split("void EditDatumDialog::applyInPlace()", 1)[1].split("catch (const Base::Exception& e)", 1)[1]
        catch = catch.split("\nvoid EditDatumDialog::", 1)[0]
        self.assertLess(catch.index("getLastHasConflicts()"), catch.index("abortCommand()"))  # read before the abort
        self.assertIn("conflicts with the constraints already on the sketch", catch)
        self.assertIn("refuseDimension(sketch, why)", catch)
        self.assertIn("settleAfterAbort(sketch)", catch)

    def test_a_refused_conflict_is_not_then_reported_resolved(self):
        with _STUBS:
            from Gui import draw_session
        shown, key = {}, ("Doc", "Sketch")
        report = ("error", "[FoamCAD] Sketch: over-constrained, conflicting constraints 4 ...", (4,))
        draw_session.solver_feedback_step(shown, key, report, 5, "Sketch", refusals=0)
        self.assertIsNone(draw_session.solver_feedback_step(shown, key, None, 4, "Sketch", refusals=1))


class TestR12bBug4237AutoDimensionOpensOnTheNewestView(unittest.TestCase):
    """BUG-4237 (R12-B replay): the earlier test fed selection_targets an active sheet; in the GUI the 3D view was
    in front (BUG-4315), the view came back "" and the choice box fell to its first entry (A1Front). The field
    default itself is tested now: with no view found it is the newest view, as Section View's From view."""

    def test_an_unresolved_view_defaults_to_the_newest(self):
        with _STUBS:
            from Gui import drawing_panels_ext as E
        ctx = {"view": "", "views": ["A1Front", "A1Top", "NewFront"]}
        self.assertEqual(E.context_default("view", ctx), "NewFront")
        self.assertEqual(E.context_default("view", {**ctx, "view": "A1Top"}), "A1Top")  # a selection still wins
        self.assertEqual(E.context_default("view+none", ctx), E.NO_PICK)  # annotations keep "(none)"


class _SketchStub:
    TypeId = "Sketcher::SketchObject"

    def __init__(self, name):
        self.Name, self.solved = name, 0

    def solve(self):
        self.solved += 1
        return 0


class TestR12bBug4314RoutedGeometryRedrawsTheSketchInEdit(unittest.TestCase):
    """BUG-4314: geometry a routed facade command added to the sketch open in edit arrived as a worker's change set;
    nothing solved the master's sketch, and the edit view redraws only after a solve."""

    def test_the_sketch_in_edit_is_solved_when_the_result_changed_it(self):
        from types import SimpleNamespace

        with _STUBS:
            from Gui import draw_session
        sketch = _SketchStub("Sketch")
        facade = SimpleNamespace(_document=object())
        changed = SimpleNamespace(created=(), modified=(SimpleNamespace(kind="object", identifier="Sketch"),))
        other = SimpleNamespace(created=(SimpleNamespace(kind="object", identifier="Pad"),), modified=())
        hook = draw_session.redraw_sketch_in_edit
        self.assertEqual(hook(facade, None, changed, in_edit=lambda _doc: sketch), "Sketch")
        self.assertIsNone(hook(facade, None, other, in_edit=lambda _doc: sketch))
        self.assertIsNone(hook(facade, None, changed, in_edit=lambda _doc: None))
        self.assertEqual(sketch.solved, 1)

    def test_the_hook_is_registered_with_the_scheduler(self):
        self.assertIn("POST_APPLY.append(redraw_sketch_in_edit)", _source("Gui", "job_host.py"))


class TestR12bBug4315DimensionCommitKeepsTheSheetInFront(unittest.TestCase):
    """BUG-4315: after Return in Drawing Dimension the 3D view came forward instead of the sheet."""

    def test_the_sheet_window_comes_back(self):
        with _STUBS:
            from Gui import drawing_panels as D
        sheet, model = object(), object()
        self.assertIs(D.sheet_window_to_raise(sheet, model, [sheet, model]), sheet)
        self.assertIsNone(D.sheet_window_to_raise(sheet, sheet, [sheet, model]))  # still in front
        self.assertIsNone(D.sheet_window_to_raise(sheet, model, [model]))  # the sheet was closed
        self.assertIsNone(D.sheet_window_to_raise(None, model, [model]))

    def test_the_dimension_panel_remembers_and_raises_the_sheet(self):
        body = _source("Gui", "drawing_panels.py").split("def open_dimension():", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('state["sheet"] = _sheet_window()', body)
        self.assertIn('_raise_sheet_window(state["sheet"])', body)


if __name__ == "__main__":
    unittest.main()


class TestBug4279IfcExportReportsLikeTheOtherExports(unittest.TestCase):
    """BUG-4279: IFC Export Done left the panel's stale text in the status bar (its line was written before the
    Options dock closed and reset the prompt) and always made an Undo step, even when nothing was stored."""

    @classmethod
    def setUpClass(cls):
        with _STUBS:
            from Gui import commands_publish_ifc  # noqa: PLC0415
        cls.ifc = commands_publish_ifc

    def _result(self, succeeded=True, path="C:/out/house.ifc"):
        from types import SimpleNamespace  # noqa: PLC0415

        payload = {"counts": {"objects": 3, "classified": 1, "proxies": 2}}
        return SimpleNamespace(succeeded=succeeded, status="REJECTED", message="the file exists",
                               artifacts=(SimpleNamespace(kind="ifc_export", path=path, payload=payload),))

    def test_done_says_where_it_wrote(self):
        text, failed = self.ifc.export_outcome_text(self._result())
        self.assertFalse(failed)
        self.assertIn("Exported C:/out/house.ifc", text)
        self.assertIn("house.ifc.report.json", text)
        self.assertIn("3 objects written", text)

    def test_a_refusal_says_so_and_no_run_says_nothing(self):
        text, failed = self.ifc.export_outcome_text(self._result(succeeded=False))
        self.assertTrue(failed)
        self.assertIn("refused: the file exists", text)
        self.assertEqual(self.ifc.export_outcome_text(None), ("", False))

    def test_the_line_is_shown_after_the_dock_resets_the_prompt(self):
        source = inspect.getsource(self.ifc.show_ifc_panel)
        self.assertIn("singleShot(0, lambda: (user_error if failed else user_message)(text))", source)

    def test_an_export_that_stores_nothing_is_no_undo_step(self):
        from foamcad.facade import dispatch  # noqa: PLC0415

        self.assertIn("PUB.IFC_EXPORT", dispatch.READ_ONLY_OPERATIONS)
        self.assertTrue("PUB.IFC_EXPORT".startswith(dispatch.EXTERNAL_EXPORT_PREFIXES))


class TestBug4284HoleThatSplitsTheBody(unittest.TestCase):
    """BUG-4284 (audit-8 W3f M9 w4): a Through All Hole d4.7 on MoveFace003.Face2 committed and left Body001 as 3
    solids (4 -> 6 in the document) with no word. A hole whose result holds more solids than the body had is now
    refused on the Part and the PartDesign path, as Pull refuses a split (direct/stack `_finish`)."""

    def test_a_split_is_refused_and_names_the_body(self):
        from foamcad.cad import partdesign  # noqa: PLC0415
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415

        with self.assertRaisesRegex(GeometryError, r"cut Body001 into 3 separate solids \(it had 1\); not applied"):
            partdesign.refuse_hole_split("Body001", 1, 3)

    def test_a_hole_that_keeps_the_solids_passes(self):
        from foamcad.cad import partdesign  # noqa: PLC0415

        partdesign.refuse_hole_split("Body", 1, 1)
        partdesign.refuse_hole_split("Pair", 2, 2)  # a hole through a two-solid body leaves two

    def test_both_hole_paths_check(self):
        self.assertIn("refuse_hole_split(base.Label, len(base.Shape.Solids), len(obj.Shape.Solids))",
                      _source("foamcad", "cad", "features.py"))
        self.assertIn("refuse_hole_split(body.Label, before_solids, len(body.Shape.Solids))",
                      _source("foamcad", "cad", "partdesign.py"))


class TestBug4282MoveBodyOnAMirrorCopy(unittest.TestCase):
    """BUG-4282 (audit-8 W3b m2c:A8): Move Body Y +10 on Pusher_Drone's mirror copy moved only the copy (the source
    stayed, the Symmetry group still listed both) and the line said "Move Face applied". ADR-DM-001 point 2: the
    motion goes to the group's source, mirrored, so the copy lands where it was asked and stays its mirror image.
    Headless (worktree code): YZ mirror, copy Y +10 -> source and copy both y 0..20; copy X +5 -> copy +5, source -5;
    a mirror in a face of the source: both move by the same step; a 90 deg turn about Z: source turned -90."""

    def _apply(self, m, p):
        return tuple(sum(m[i][k] * v for k, v in enumerate(p + (1.0,))) for i in range(3))

    def _shift(self, x, y, z):
        return [[1.0, 0.0, 0.0, x], [0.0, 1.0, 0.0, y], [0.0, 0.0, 1.0, z], [0.0, 0.0, 0.0, 1.0]]

    def test_the_source_moves_by_the_mirror_of_the_copys_motion(self):
        from foamcad.cad import linked_edit as le  # noqa: PLC0415

        along = le.mirrored_motion(self._shift(0, 10, 0), (0, 0, 0), (1, 0, 0))
        self.assertEqual(self._apply(along, (1.0, 2.0, 3.0)), (1.0, 12.0, 3.0))  # in the plane: the same step
        across = le.mirrored_motion(self._shift(5, 0, 0), (40, 0, 0), (1, 0, 0))
        self.assertEqual(self._apply(across, (1.0, 2.0, 3.0)), (-4.0, 2.0, 3.0))  # across it: the opposite step
        turn = [[0.0, -1.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
        back = le.mirrored_motion(turn, (0, 0, 0), (1, 0, 0))
        self.assertEqual(self._apply(back, (1.0, 0.0, 0.0)), (0.0, -1.0, 0.0))  # +90 about Z on the copy: -90

    def test_a_plane_taken_from_the_source_moves_with_it(self):
        from foamcad.cad import linked_edit as le  # noqa: PLC0415

        source = mock.MagicMock(TypeId="Part::Feature")
        self.assertTrue(le.plane_moves_with(mock.MagicMock(MirrorPlane=(source, ["Face2"])), source))
        self.assertFalse(le.plane_moves_with(mock.MagicMock(MirrorPlane=None), source))

    def test_the_facade_routes_the_move_and_the_line_names_move_body(self):
        source = _source("foamcad", "cad", "linked_edit.py")
        self.assertIn("if command_id == MOVE_BODY and hasattr(doc, \"getObject\"):", source)
        self.assertEqual(rt.commit_title("Move Face", "DIRECT.MOVE.BODY"), "Move Body")
        self.assertEqual(rt.commit_title("Move Face", "DIRECT.MOVE.FACE"), "Move Face")
        line = rt.kept_open_text("Move Face", "committed", "DIRECT.MOVE.BODY")
        self.assertIn("Move Body applied (one undo step)", line)
        self.assertIn('getattr(result, "command_id", "") or "", removed=removed),',  # M7 D-B074-3
                      _source("Gui", "options_host.py"))


class TestBug4286MoveBodyOnAPatternCopy(unittest.TestCase):
    """BUG-4286: Move Body on a linked Pattern copy (a Draft array) moved only the array, off its source. ADR-DM-001
    point 2, as BUG-4282 did for mirror copies: the move goes to the group's source when moving the source moves
    every copy by it (a shift of a linear pattern; a shift along, or a turn about, a circular pattern's axis); any
    other move is refused, since no motion of the source keeps the copies in their pattern."""

    @staticmethod
    def _shift(x, y, z):
        return [[1.0, 0.0, 0.0, x], [0.0, 1.0, 0.0, y], [0.0, 0.0, 1.0, z], [0.0, 0.0, 0.0, 1.0]]

    @staticmethod
    def _turn_z(degrees, cx=0.0, cy=0.0):
        import math  # noqa: PLC0415

        c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
        return [[c, -s, 0.0, cx - c * cx + s * cy], [s, c, 0.0, cy - s * cx - c * cy], [0.0, 0.0, 1.0, 0.0],
                [0.0, 0.0, 0.0, 1.0]]

    def _close(self, a, b):
        for row_a, row_b in zip(a, b):
            for x, y in zip(row_a, row_b):
                self.assertAlmostEqual(x, y, places=9)

    def test_a_linear_pattern_moves_its_source_by_a_shift_and_refuses_a_turn(self):
        from foamcad.cad import linked_edit as le  # noqa: PLC0415

        steps = [self._shift(0, 0, 0), self._shift(30, 0, 0), self._shift(60, 0, 0)]
        self._close(le.pattern_motion(self._shift(0, 10, 0), self._shift(0, 0, 0), steps), self._shift(0, 10, 0))
        # the array's own placement: the source moves by the step in the array's frame
        self._close(le.pattern_motion(self._shift(0, 10, 0), self._turn_z(90), steps), self._shift(10, 0, 0))
        self.assertIsNone(le.pattern_motion(self._turn_z(90), self._shift(0, 0, 0), steps))

    def test_a_circular_pattern_moves_along_or_about_its_axis_only(self):
        from foamcad.cad import linked_edit as le  # noqa: PLC0415

        steps = [self._turn_z(a, 50.0, 0.0) for a in (0, 120, 240)]
        a = self._shift(0, 0, 0)
        self._close(le.pattern_motion(self._shift(0, 0, 7), a, steps), self._shift(0, 0, 7))
        self._close(le.pattern_motion(self._turn_z(30, 50.0, 0.0), a, steps), self._turn_z(30, 50.0, 0.0))
        self.assertIsNone(le.pattern_motion(self._shift(10, 0, 0), a, steps))
        self.assertIsNone(le.pattern_motion(self._turn_z(30), a, steps))

    def test_the_move_routes_pattern_copies(self):
        source = _source("foamcad", "cad", "linked_edit.py")
        self.assertIn("not (_linked_mirror(copy) or _linked_pattern(copy))", source)
        self.assertIn("_refuse_pattern_move(member, source)", source)


class TestBug4287HorizontalOnAVerticalLineAddsNothing(unittest.TestCase):
    """BUG-4287 (audit-8 W3a-3): a box-selected vertical line (its two ends come with it) and Horizontal said the line
    is already vertical, then aligned its two ends horizontally anyway (Constraint3, solver failed to converge, one
    undo step). A refused line now ends the command; two ends of a line whose own constraint conflicts are refused
    the same way, from a selection and in pick mode. C++ (Sketcher Gui), checked by source until the build."""

    def setUp(self):
        path = MODULE.joinpath("..", "Sketcher", "Gui", "CommandConstraints.cpp")
        if not path.is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        self.cpp = path.read_text(encoding="utf-8")

    def test_a_refused_line_does_not_fall_through_to_its_ends(self):
        activated = self.cpp.split("void horVerActivated(", 1)[1].split("\n}\n", 1)[0]
        guard = activated.index("if (edgegeoids.empty() && refusedEdge) {\n        return;\n    }")
        self.assertLess(guard, activated.index("Add horizontal alignment"))
        self.assertLess(activated.index("canAlignLineEnds("), activated.index("Gui::Command::openCommand(QT_TRANSLATE_NOOP(\"Command\", cmdName));\n        std::vector<int>::iterator it;"))

    def test_line_ends_are_refused_against_the_lines_own_constraint(self):
        helper = self.cpp.split("bool canAlignLineEnds(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('type == "Horizontal" && constr->Type == Sketcher::Vertical', helper)
        self.assertIn('type == "Vertical" && constr->Type == Sketcher::Horizontal', helper)
        self.assertIn("return canHorVerBlock(Obj, geoId1);", helper)
        apply = self.cpp.split("void horVerApplyConstraint(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("canAlignLineEnds(Obj, typeToApply, GeoId1, PosId1, GeoId2, PosId2)", apply)


class TestBug4291HoleOnAPartBodyFace(unittest.TestCase):
    """BUG-4291 (audit-8 W3b-2 m2:2.4a): Hole on Pusher_Drone's fin-bottom Face40 (a Part::Fillet airframe) with the
    default-on "In PartDesign Body" box refused "Hole removed no material from Body003". The hole did cut (46 -> 48
    faces; its tool inside the airframe is 32.05 mm3), but OCCT's volume of the large filleted solid read 2721 mm3
    MORE after it, so the before/after volume test failed; and the refusal named the Body the call had just made
    around the Part body. The removed material is now the tool inside the shape it cuts; a refusal names the pick."""

    def test_removed_material_is_the_tool_inside_its_base(self):
        from foamcad.cad import partdesign  # noqa: PLC0415

        feature = mock.MagicMock()
        feature.BaseFeature.Shape.common.return_value.Volume = 32.045
        # the body volumes say material was ADDED (the airframe's imprecise volume), the tool says 32 mm3 went
        self.assertAlmostEqual(partdesign.hole_removed_volume(feature, 14103203.71, 14105924.64), 32.045)
        tool = feature.AddSubShape.copy.return_value
        feature.BaseFeature.Shape.common.assert_called_once_with(tool)
        # the tool is stored in the feature's frame; it is placed by the feature's Placement before the common
        self.assertIs(tool.Placement, feature.Placement.multiply.return_value)

    def test_a_hole_pointing_out_of_the_body_still_removes_nothing(self):
        from foamcad.cad import partdesign  # noqa: PLC0415

        feature = mock.MagicMock()
        feature.BaseFeature.Shape.common.return_value.Volume = 0.0
        self.assertEqual(partdesign.hole_removed_volume(feature, 100.0, 100.0), 0.0)

    def test_an_unmeasurable_tool_falls_back_to_the_volumes(self):
        from foamcad.cad import partdesign  # noqa: PLC0415

        feature = mock.MagicMock()
        feature.BaseFeature.Shape.common.side_effect = RuntimeError("no tool")
        self.assertAlmostEqual(partdesign.hole_removed_volume(feature, 100.0, 68.0), 32.0)

    def test_the_refusal_names_the_pick_not_a_made_body(self):
        hole = _source("foamcad", "cad", "partdesign.py").split("\ndef hole(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("hole_removed_volume(feature, before, body.Shape.Volume) <= 1e-7", hole)
        self.assertIn("target = body.Name if body.Name in known else base.Label", hole)
        self.assertNotIn("after >= before - 1e-7", hole)


class TestBug4292PatternOfAPickedHoleFace(unittest.TestCase):
    """BUG-4292 (audit-8 W3b-2 m2:2.4b): a click on the BUG-4291 hole's drill-tip cone (Face48, 3.67 mm2), Pattern:
    "Pattern picked faces" stayed off (the cone meets only the hole wall's outer outline), so the pattern ran ~8 min
    on the whole airframe at the body's 1800 mm spacing and was refused. One curved face now grows to the hole it
    belongs to (wall + tip, stopped at the face the hole opens into); the tip's degenerated apex edge no longer
    blocks closing that hole into a volume; and a Body pattern's removed/added material is measured from its shapes,
    not the airframe's imprecise volume (it refused a pattern of the PartDesign hole as removing nothing)."""

    @staticmethod
    def _edge():
        edge = mock.MagicMock(Vertexes=[])  # BUG-4474: no end points, so every face is a candidate
        edge.isSame = lambda other, me=edge: other is me
        edge.hashCode = lambda me=edge: id(me)
        return edge

    @staticmethod
    def _face(edges, outer):
        face = mock.MagicMock(Edges=edges)
        face.OuterWire.Edges = outer
        face.BoundBox = mock.MagicMock(XMin=0, YMin=0, ZMin=0, XMax=1, YMax=1, ZMax=1)
        face.countElement = lambda kind: len(edges) if kind == "Edge" else 1 + (len(outer) < len(edges))
        face.findSubShape = lambda some: [("Edge", next((i for i, e in enumerate(edges, 1) if e is x), 0))
                                          for x in some]
        return face

    def _hole(self):
        rim, tip_circle, seam, apex = (self._edge() for _ in range(4))
        square = [self._edge() for _ in range(4)]
        side = [self._edge() for _ in range(4)]
        bottom = self._face(square + [rim], square)           # the face the hole opens into (rim on its inner outline)
        wall = self._face([rim, tip_circle, seam], [rim, tip_circle, seam])
        cone = self._face([tip_circle, apex], [tip_circle, apex])
        flank = self._face(square[:1] + side, square[:1] + side)  # the rest of the body, beside the bottom
        return mock.MagicMock(Faces=[bottom, wall, cone, flank])

    def test_the_tip_cone_grows_to_the_hole(self):
        self.assertEqual(commands._feature_around(self._hole(), 3), [2, 3])

    def test_a_face_whose_growth_takes_the_whole_body_means_the_body(self):
        rim1, joint, rim2 = self._edge(), self._edge(), self._edge()
        leg1 = self._face([rim1, joint], [rim1, joint])
        leg2 = self._face([joint, rim2], [joint, rim2])
        caps = [self._face([rim1], [rim1]), self._face([rim2], [rim2])]
        self.assertEqual(commands._feature_around(mock.MagicMock(Faces=[leg1, leg2] + caps), 1), [])

    def test_the_panels_tick_and_send_the_grown_faces(self):
        source = _source("Gui", "commands.py")
        self.assertEqual(source.count("grown = feature_face_picks(base, faces)  # BUG-4292"), 3)
        self.assertIn("feature, faces = bool(grown), grown or faces", source)
        self.assertEqual(source.count('"Pattern picked faces", "bool", bool(grown)'), 2)
        self.assertIn("else _feature_around(shape, faces[0], near)", source)

    def test_a_drill_tip_apex_is_not_an_open_boundary(self):
        self.assertIn("not edge.isSeam(owners[0]) and not edge.Degenerated", _source("foamcad", "cad", "pattern_ext.py"))

    def test_body_pattern_change_is_measured_from_its_shapes(self):
        from foamcad.cad import features  # noqa: PLC0415

        obj = mock.MagicMock()
        obj.BaseFeature.Shape.cut.return_value.Volume = 64.09
        # the airframe volume reads MORE after two 32 mm3 holes; the shapes say 64 mm3 went
        self.assertAlmostEqual(features.transform_change(obj, 14105924.6, 14108000.0, cut=True), 64.09)
        obj.BaseFeature.Shape.cut.assert_called_once_with(obj.Shape)
        obj.Shape.cut.return_value.Volume = 12.0
        self.assertAlmostEqual(features.transform_change(obj, 0.0, 0.0, cut=False), 12.0)
        obj.BaseFeature.Shape.cut.side_effect = RuntimeError("no base")
        self.assertAlmostEqual(features.transform_change(obj, 100.0, 90.0, cut=True), 10.0)
        finish = _source("foamcad", "cad", "features.py").split("def _finish_transform(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("transform_change(obj, before, body.Shape.Volume, cut=True) <= 1e-9", finish)
        self.assertIn("transform_change(obj, before, body.Shape.Volume, cut=False) <= 1e-9", finish)

    def test_the_part_hole_measures_its_tool_inside_the_body(self):
        self.assertIn("removed = base.Shape.common(tool.Shape).Volume", _source("foamcad", "cad", "features.py"))


class TestBug4290RuledSurfaceSecondEnter(unittest.TestCase):
    """BUG-4290 (audit-8 W3b-2 m2b:12): with Keep tool open, Ruled Surface re-opened on its two curves after the
    commit (they stay: the surface is a new object), so a second Enter made a duplicate "Surface Ruled" step. Like
    Pattern, Mirror and Thicken (BUG-3719 / 3955, D14) it now goes back to targeting for the next pair of curves."""

    def test_ruled_surface_does_not_reopen_on_its_curves(self):
        with _STUBS:
            from Gui import options_host  # noqa: PLC0415
        self.assertFalse(options_host.stays_on_result("SurfaceRuled"))
        self.assertTrue(options_host.stays_on_result("Pull"))
        self.assertIn("class SurfaceRuled(_SurfaceTool):", _source("Gui", "commands_surface_b3.py"))
        self.assertIn("dock = show_options(self.__class__.__name__,", _source("Gui", "commands_surface.py"))

    def test_it_stays_armed_for_the_next_pair(self):
        with _STUBS:
            from Gui import toolmode  # noqa: PLC0415
        self.assertIsNotNone(toolmode.mode_for_command("FoamCAD_SurfaceRuled"))


class _Turn:
    def __init__(self, angle=0.0):
        self.Angle = angle

    def inverted(self):
        return _Turn(-self.Angle)

    def multiply(self, other):
        return _Turn(self.Angle + other.Angle)


class _Box:
    def __init__(self, box):
        self.XMin, self.YMin, self.ZMin, self.XMax, self.YMax, self.ZMax = box


class _PatternCopy:
    """A shape for pattern_ext.fuse_copies with a box, faces and a placement; fusing it is recorded."""

    def __init__(self, box, kinds=("Part::GeomBSplineSurface", "Part::GeomPlane"), angle=0.0):
        self.BoundBox = _Box(box)
        self.Faces = [mock.Mock(Surface=mock.Mock(TypeId=kind)) for kind in kinds]
        self.Placement = mock.Mock(Rotation=_Turn(angle))
        self.fused = []

    def multiFuse(self, others):
        self.fused.append(len(others))
        raise RuntimeError("fused")


def _shifted(count, spacing, length=1450.0, **kwargs):
    return [_PatternCopy((spacing * i, -1196.0, -180.0, spacing * i + length, 1196.0, 202.0), **kwargs)
            for i in range(count)]


class TestBug4299StackedPatternCopiesRefusedAtOnce(unittest.TestCase):
    """BUG-4299 (lane B run 10): a whole-body Linear Pattern of the Pusher_Drone airframe, Spacing 5, ran about
    8 min before its refusal: one multi-fuse of three near-coincident free-form copies took 126 s headless and gave
    a 4-face shell, then two fallbacks ran. Three or more copies that nearly coincide on a free-form base are now
    refused before any fuse; two copies (valid in 18 s), analytic bases and turned copies still fuse."""

    def setUp(self):
        from foamcad.cad import pattern_ext  # noqa: PLC0415
        self.pe = pattern_ext

    def test_box_overlap(self):
        self.assertAlmostEqual(self.pe.box_overlap((0, 0, 0, 10, 10, 10), (2, 0, 0, 12, 10, 10)), 0.8)
        self.assertEqual(self.pe.box_overlap((0, 0, 0, 10, 10, 10), (20, 0, 0, 30, 10, 10)), 0.0)
        self.assertEqual(self.pe.box_overlap((0, 0, 0, 10, 10, 0), (5, 0, 0, 15, 10, 0)), 0.5)  # a flat axis

    def test_three_near_copies_of_a_free_form_body_are_refused_before_any_fuse(self):
        parts = _shifted(3, 5.0)
        with self.assertRaises(self.pe.PatternExtError) as caught:
            self.pe.fuse_copies(parts)
        text = str(caught.exception)
        self.assertIn("5 mm apart on a body 1450 mm long", text)
        self.assertIn("spacing of at least 1450 mm", text)
        self.assertIn("Pattern picked faces", text)
        self.assertEqual(parts[0].fused, [])

    def test_two_copies_analytic_bodies_spread_and_turned_copies_still_fuse(self):
        cases = (_shifted(2, 1800.0), _shifted(3, 5.0, kinds=("Part::GeomPlane", "Part::GeomCylinder")),
                 _shifted(3, 1800.0), _shifted(3, 5.0, angle=0.0)[:1] + _shifted(3, 5.0, angle=0.5)[1:])
        for parts in cases:
            with self.assertRaises(self.pe.PatternExtError):  # the stub's fuse fails: the fuse was tried
                self.pe.fuse_copies(parts)
            self.assertEqual(parts[0].fused, [len(parts) - 1])

    def test_shapes_without_boxes_are_left_to_the_fuse(self):
        self.assertIsNone(self.pe.stacked_copies([object(), object(), object()]))

    def test_two_near_copies_are_refused_by_the_same_rule(self):
        """R12-B2: Count 2 Spacing 5 of the airframe ran 92.7 s on ERE-3 and then failed with the 'meet only on a line'
        text; it is now refused at once, in the Count 3 words."""
        parts = _shifted(2, 5.0)
        with self.assertRaises(self.pe.PatternExtError) as caught:
            self.pe.fuse_copies(parts)
        text = str(caught.exception)
        self.assertIn("5 mm apart on a body 1450 mm long", text)
        self.assertIn("copy 2 still covers", text)
        self.assertIn("spacing of at least 1450 mm", text)
        self.assertNotIn("meet only on a line", text)
        self.assertNotIn("three or more", text)
        self.assertEqual(parts[0].fused, [])


class _GridNode:
    """A Coin node with a name and a reference count (grid_view's view of an ObjectGroup child)."""

    def __init__(self, name):
        self.name, self.refs = name, 0

    def getName(self):  # noqa: N802 - Coin API
        return mock.Mock(getString=lambda: self.name)

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1


class _GridGroup:
    def __init__(self, *children):
        self.children = list(children)

    def getNumChildren(self):  # noqa: N802 - Coin API
        return len(self.children)

    def getChild(self, i):  # noqa: N802
        return self.children[i]

    def addChild(self, node):  # noqa: N802
        self.children.append(node)

    def removeChild(self, node):  # noqa: N802
        self.children.remove(node)


class TestBug4297AutosaveKeepsTheGrid(unittest.TestCase):
    """BUG-4297: the dynamic grid vanished from the active view, about once per 4-minute autosave, until another
    document was opened. grid_view took its switch out of the view on every StartSave (for the thumbnail) and put
    it back only on FinishSave; a sliced recovery checkpoint aborted by an edit (Document.stepSaveCopy) and a worker
    checkpoint (save_driver, beginExternalSave + os.replace) end without a FinishSave. Now only a save of the
    document's own file takes the grid out, and a save that is over without FinishSave puts it back."""

    OWN = str(Path("C:/models/PD_box.foamcad").resolve())
    RECOVERY = str(Path("C:/Users/u/AppData/Recovery/PD_box/1764540794000000000.foamcad").resolve())

    def setUp(self):
        with _STUBS:
            from Gui.scene_fx import grid_view  # noqa: PLC0415
        self.gv = grid_view
        self.grid = _GridNode(grid_view.NODE_NAME)
        self.group = _GridGroup(_GridNode("Body"), self.grid)
        self.doc = mock.Mock(Name="PD_box", FileName=self.OWN)
        self.doc.isSavingCopy.return_value = False
        self.queue = []
        app = mock.MagicMock()
        app.listDocuments.return_value = {"PD_box": self.doc}
        for patcher in (mock.patch.object(grid_view, "_views", lambda doc: ["view"]),
                        mock.patch.object(grid_view, "_object_group", lambda view: self.group),
                        mock.patch.object(grid_view, "_later", lambda ms, fn: self.queue.append(fn), create=True),
                        mock.patch.object(grid_view, "FoamApp", app),
                        mock.patch.dict(grid_view._state, {"saving": {}})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.observer = grid_view._SceneObserver()

    def shown(self):
        return self.group.children.count(self.grid)

    def run_queue(self):
        while self.queue:
            self.queue.pop(0)()

    def test_an_aborted_autosave_never_takes_the_grid_out(self):
        self.observer.slotStartSaveDocument(self.doc, self.RECOVERY)  # beginSaveCopy of the recovery checkpoint
        self.assertEqual(self.shown(), 1)  # the slices run while the user works: the grid stays
        self.run_queue()  # an edit aborts the session: no FinishSave ever comes
        self.assertEqual((self.shown(), self.grid.refs), (1, 0))

    def test_a_save_of_the_own_file_without_finish_save_puts_the_grid_back(self):
        self.observer.slotStartSaveDocument(self.doc, self.OWN)
        self.assertEqual(self.shown(), 0)  # out of the thumbnail
        self.doc.isSavingCopy.return_value = True  # the sidecar slices (thumbnail) still run
        self.queue.pop(0)()
        self.assertEqual(self.shown(), 0)
        self.doc.isSavingCopy.return_value = False  # over, and no FinishSave (worker fell back, or dropped)
        self.run_queue()
        self.assertEqual((self.shown(), self.grid.refs), (1, 0))

    def test_a_user_save_restores_on_finish_save_once(self):
        self.observer.slotStartSaveDocument(self.doc, self.OWN)
        self.observer.slotStartSaveDocument(self.doc, self.OWN)  # a nested save (fallback to the stock save)
        self.observer.slotFinishSaveDocument(self.doc, self.OWN)
        self.run_queue()
        self.observer.slotFinishSaveDocument(self.doc, self.OWN)
        self.assertEqual((self.shown(), self.grid.refs), (1, 0))

    def test_a_grid_drawn_again_meanwhile_is_not_doubled(self):
        self.observer.slotStartSaveDocument(self.doc, self.OWN)
        fresh = _GridNode(self.gv.NODE_NAME)
        self.group.addChild(fresh)  # update_document made a new switch while the save ran
        self.observer.slotFinishSaveDocument(self.doc, self.OWN)
        self.assertEqual([c for c in self.group.children if c.name == self.gv.NODE_NAME], [fresh])
        self.assertEqual(self.grid.refs, 0)


class TestR12b3Bug4329LineRelationsDoNotCollapseALine(unittest.TestCase):
    """BUG-4329/4331 (R12-B4): Parallel between a vertical line and a line far from vertical was met by the solver by
    shrinking the vertical line to a point (probe: 78 mm -> 1.3e-10 mm, the next solve failed); a Perpendicular or
    Tangent picked next was redundant on the collapsed line and Auto Remove Redundants took it out with a word in the
    notification area only. The three line relations now turn one line into the relation first, refuse (abort, no
    undo step, words on the status line) a relation met only by collapsing a line or that only repeats the sketch.
    C++ (Sketcher Gui), checked by source until the build."""

    RAW = ("addConstraint(Sketcher.Constraint('Parallel',%d,%d))",
           "addConstraint(Sketcher.Constraint('Perpendicular',%d,%d))",
           "addConstraint(Sketcher.Constraint('Tangent',%d,%d))")

    def setUp(self):
        path = MODULE.joinpath("..", "Sketcher", "Gui", "CommandConstraints.cpp")
        if not path.is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        self.cpp = path.read_text(encoding="utf-8")

    def test_every_two_curve_relation_goes_through_the_guard(self):
        for raw in self.RAW:
            self.assertNotIn(raw, self.cpp)
        self.assertEqual(self.cpp.count('addLineRelation(Obj, "Parallel", '), 2)
        self.assertEqual(self.cpp.count('addLineRelation(Obj, "Perpendicular", GeoId1, GeoId2)'), 2)
        self.assertEqual(self.cpp.count('addLineRelation(Obj, "Tangent", GeoId1, GeoId2)'), 2)

    def test_the_guard_turns_a_line_first_and_refuses_a_collapse_or_a_repeat(self):
        guard = self.cpp.split("static bool addLineRelation(", 1)[1].split("\n}\n", 1)[0]
        turn = guard.index("turnLineIntoRelation(Obj, geoId1, geoId2, perpendicular);")
        add = guard.index("addConstraint(Sketcher.Constraint('%s',%d,%d))")
        self.assertLess(turn, add)
        self.assertIn("lineLengths(Obj)", guard)
        self.assertIn('hGrp->GetBool("AutoRemoveRedundants", false)', guard)
        self.assertIn("Gui::Command::abortCommand();", guard)
        self.assertEqual(guard.count("refuseHorVer(Obj,"), 2)  # prompt zone + Notices, as BUG-4113
        self.assertIn("shrinking Edge%2 to a point", guard)

    def test_the_turned_line_is_one_whose_direction_is_free(self):
        turn = self.cpp.split("int turnLineIntoRelation(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("if (lineDirectionHeld(Obj, moving)) {\n        std::swap(moving, reference);", turn)
        self.assertIn('"moveGeometry(%d,%d,App.Vector(%.17g,%.17g,0),0)"', turn)
        held = self.cpp.split("bool lineDirectionHeld(", 1)[1].split("\n}\n", 1)[0]
        for kind in ("Sketcher::Horizontal", "Sketcher::Vertical", "Sketcher::Block", "isPointOrSegmentFixed"):
            self.assertIn(kind, held)


class TestR12b3Bug4330RefusedFirstPreviewKeepsTheCommitReport(unittest.TestCase):
    """BUG-4330 (R12-B4): Hole reopened on a Part hole's result has no face (the drilled object was consumed); its
    first preview raised "pick the face to drill", and the exception path wrote "Not applied: ..." over the commit's
    report (the result path already kept it, BUG-3571)."""

    def test_the_exception_path_reads_the_carried_report(self):
        source = _source("Gui", "options_host.py")
        branch = source.split("except Exception as exc:  # noqa: BLE001 - keep the form open for correction", 1)[1]
        branch = branch.split("finally:", 1)[0]
        self.assertIn("report = carried(text, True, stamp=model_stamp(document))", branch)  # M7 D-B040-4: local wrapper
        self.assertIn("status.setText(report)", branch)
        self.assertIn("if report == text:\n                user_error(", branch)

    def test_the_carried_report_replaces_the_refusal(self):
        report = "Hole applied (one undo step)"
        refused = "Not applied: pick the face to drill"
        self.assertEqual(rt.after_commit(("Hole", report, 100.0, "s"), "Hole", refused, True, 101.0, "s"), report)
        self.assertEqual(rt.after_commit(("Hole", report, 100.0, "s"), "Hole", refused, True, 101.0, "t"), refused)


class _NameEdit:
    def __init__(self):
        self.calls = []

    def setFocus(self):  # noqa: N802 - Qt name
        self.calls.append("focus")

    def selectAll(self):  # noqa: N802 - Qt name
        self.calls.append("select")


class TestR12b3Bug4335FileDialogTypesIntoTheNameBox(unittest.TestCase):
    """BUG-4335 (R12-B4): Qt's own file dialog opened with the keys on its file list, so a typed path went to the
    list's type-ahead and the first STEP export was written to the last folder under the suggested name."""

    def test_the_name_box_takes_the_keys_once_shown(self):
        with _STUBS:
            from Gui import options_host as oh
        edit, scheduled = _NameEdit(), []
        oh.focus_file_name(edit, lambda ms, fn: scheduled.append((ms, fn)))
        self.assertEqual([ms for ms, _ in scheduled], [0])
        scheduled[0][1]()
        self.assertEqual(edit.calls, ["focus", "select"])
        oh.focus_file_name(None, lambda ms, fn: scheduled.append((ms, fn)))
        self.assertEqual(len(scheduled), 1)

    def test_the_qt_dialog_focuses_it_before_exec(self):
        body = _source("Gui", "options_host.py").split("def _qt_file_dialog(", 1)[1].split("\ndef ", 1)[0]
        focus = body.index('focus_file_name(dialog.findChild(QtWidgets.QLineEdit, "fileNameEdit")')
        self.assertLess(focus, body.index("dialog.exec()"))
        self.assertIn('if mode != "folder":', body[:focus])


class TestParkedBug4201DimensionEscKeepsThePlacedDimension(unittest.TestCase):
    """BUG-4201 (parked rows run): after the placing click the armed Dimension tool reset itself and left the open
    "Dimension" transaction (with the new dimension) to the in-place value box, but did not refresh its hint, which
    still said "Click to place the dimension; Esc removes it". Esc on the view then ended the tool, and its
    deactivated() aborted the box's transaction: the placed dimension was taken out. The tool now finishes an open
    box first (as Esc in the box: kept as placed, nothing reopened) and refreshes the hint after placing.
    C++ (Sketcher Gui), checked by source until the build."""

    def setUp(self):
        gui = MODULE.joinpath("..", "Sketcher", "Gui")
        if not gui.joinpath("CommandConstraints.cpp").is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        self.cpp = gui.joinpath("CommandConstraints.cpp").read_text(encoding="utf-8")
        self.dlg = gui.joinpath("EditDatumDialog.cpp").read_text(encoding="utf-8")
        self.cpp_dim = self.cpp.split("class DrawSketchHandlerDimension", 1)[1]

    def test_ending_the_tool_finishes_the_box_before_the_abort(self):
        body = self.cpp_dim.split("void deactivated() override", 1)[1].split("\n    }\n", 1)[0]
        finish = body.index("EditDatumDialog::finishOpenInPlace();")
        self.assertLess(body.index("if (!keepTransactionOnExit)"), finish)
        self.assertLess(finish, body.index("Gui::Command::abortCommand();"))

    def test_finishing_keeps_the_dimension_and_reopens_nothing(self):
        body = self.dlg.split("void EditDatumDialog::finishOpenInPlace()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("box->finishInPlace(false);", body)
        self.assertNotIn("openCommand", body)
        self.assertIn("!box->inPlaceDone", body)
        self.assertIn("openInPlaceBox = editor;", self.dlg.split("bool EditDatumDialog::editInPlace(", 1)[1])

    def test_the_hint_is_refreshed_after_placing(self):
        body = self.cpp_dim.split("void finalizeCommand()", 1)[1].split("\n    }\n\n", 1)[0]
        self.assertIn("resetTool(true);\n                updateHint();", body)
        self.assertIn("resetTool();\n            updateHint();", body)


class _App:
    def __init__(self, active):
        self.active, self.calls = active, []

    def getActiveTransaction(self):  # noqa: N802 - kernel API name
        return self.active

    def closeActiveTransaction(self, abort=False):  # noqa: N802
        self.calls.append(("close", abort))
        self.active = None


class _UndoDoc:
    def __init__(self, app, pending=False):
        self.app, self.HasPendingTransaction = app, pending  # noqa: N815 - kernel name

    def openTransaction(self, name):  # noqa: N802
        self.app.calls.append(("open", name))
        self.app.active = (name, 99)


class TestParkedBug4212PdfExportKeepsTheRedoList(unittest.TestCase):
    """BUG-4212 (parked rows run): TechDraw's own PDF export redraws the page (PagePrinter::printPdf ->
    DrawPage::redrawCommand recomputes every view); with the facade's transaction name active those writes made the
    document open its transaction, and Document::_openTransaction clears the redo list. The export now runs with no
    transaction active while the command has nothing in the document's transaction, and the name is reopened."""

    def _run(self, doc, app):
        from foamcad.drawing.handlers import _outside_undo

        seen = []
        with _outside_undo(app, doc):
            seen.append(app.getActiveTransaction())
        return seen[0]

    def test_the_export_runs_with_no_transaction_and_the_name_comes_back(self):
        app = _App(("Export PDF", 7))
        doc = _UndoDoc(app)
        self.assertIsNone(self._run(doc, app))
        self.assertEqual(app.calls, [("close", False), ("open", "Export PDF")])
        self.assertEqual(app.active[0], "Export PDF")

    def test_a_command_already_in_the_document_transaction_is_left_alone(self):
        app = _App(("Export PDF", 7))
        self.assertEqual(self._run(_UndoDoc(app, pending=True), app), ("Export PDF", 7))
        self.assertEqual(app.calls, [])

    def test_no_active_name_nothing_to_do(self):
        app = _App(None)
        self.assertIsNone(self._run(_UndoDoc(app), app))
        self.assertEqual(app.calls, [])

    def test_the_techdraw_export_is_wrapped(self):
        body = _source("foamcad", "drawing", "handlers.py").split("def export_pdf(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("with _outside_undo(FoamApp, H._doc(ctx)):  # BUG-4212: keeps the redo list\n"
                      "                TechDrawGui.exportPageAsPdf(page, target)", body)


class TestBug4257RedundantConstraintLeavesNoEmptyStep(unittest.TestCase):
    """BUG-4257: about 40 constraint commands committed and then ran tryAutoRecompute, whose Auto Remove
    Redundants deleted a redundant new constraint outside any transaction: an undo step that changed nothing.
    The commit now goes through commitConstraintCommand, which removes redundant constraints inside the command
    and aborts (no step, refusal said) when every constraint the command added is redundant; the edited sketch's
    constraint count is recorded when the document's transaction opens. C++ (Sketcher Gui), checked by source."""

    def setUp(self):
        gui = MODULE.joinpath("..", "Sketcher", "Gui")
        if not gui.joinpath("CommandConstraints.cpp").is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        self.cpp = gui.joinpath("CommandConstraints.cpp").read_text(encoding="utf-8")
        self.utils = gui.joinpath("Utils.cpp").read_text(encoding="utf-8")
        self.app = gui.joinpath("AppSketcherGui.cpp").read_text(encoding="utf-8")

    def test_no_commit_is_followed_by_the_removal_outside_the_command(self):
        import re
        self.assertIsNone(re.search(r"commitCommand\(\);\s*tryAutoRecompute\(", self.cpp))
        self.assertGreaterEqual(self.cpp.count("commitConstraintCommand("), 43)

    def test_the_helper_removes_inside_the_command_or_aborts(self):
        body = self.utils.split("void SketcherGui::commitConstraintCommand(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('GetBool("AutoRemoveRedundants", false)', body)
        abort = body.index("Gui::Command::abortCommand();")
        remove = body.index("removeRedundantsAndSay(obj);")
        commit = body.index("Gui::Command::commitCommand();")
        self.assertLess(abort, remove)
        self.assertLess(remove, commit)
        self.assertLess(commit, body.index("tryAutoRecompute(obj);", commit))
        self.assertIn("static_cast<int>(redundant.size()) == added", body)
        self.assertIn("return i > before;", body)

    def test_the_count_is_taken_when_the_transaction_opens(self):
        body = self.utils.split("void SketcherGui::watchConstraintTransactions()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("signalOpenTransaction.connect", body)
        self.assertIn("sketch->Constraints.getSize()", body)
        self.assertIn("signalCommitTransaction.connect(forgetSnapshot)", body)
        self.assertIn("signalAbortTransaction.connect(forgetSnapshot)", body)
        self.assertIn("SketcherGui::watchConstraintTransactions();", self.app)


class TestBug4377And4372SheetView(unittest.TestCase):
    """BUG-4377: a typed key the cell editor did not take ran QAbstractItemView's type-to-jump search, which reads
    all 16384 rows of the column through SheetModel::data (getPropertyByName -> CellAddress::toString, an ostream
    under the C++ runtime's locale lock, MSVCP140 std::_Lockit) per key: a 5.1 s UI hang. SheetTableView now has
    no type-to-jump. BUG-4372: Undo restores the cells as a whole (PropertySheet::Paste); an undone alias changes
    no cell value property, so the Alias line kept it until the cell was reselected. The view now refreshes both
    lines when the cells property changes. C++ (SpreadsheetGui), checked by source."""

    def setUp(self):
        gui = MODULE.joinpath("..", "Spreadsheet", "Gui")
        if not gui.joinpath("SheetTableView.cpp").is_file():
            self.skipTest("Spreadsheet sources are not beside this module (a build tree)")
        self.table_h = gui.joinpath("SheetTableView.h").read_text(encoding="utf-8")
        self.table = gui.joinpath("SheetTableView.cpp").read_text(encoding="utf-8")
        self.view = gui.joinpath("SpreadsheetView.cpp").read_text(encoding="utf-8")

    def test_the_table_has_no_type_to_jump_search(self):
        self.assertIn("void keyboardSearch(const QString& search) override;", self.table_h)
        body = self.table.split("void SheetTableView::keyboardSearch(const QString& search)", 1)[1].split("\n}\n", 1)[0]
        code = [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("//")]
        self.assertEqual(code, ["{", "Q_UNUSED(search);"])

    def test_a_restored_cells_property_refreshes_the_lines(self):
        body = self.view.split("void SheetView::updateCell(const App::Property* prop)", 1)[1].split("\n}\n", 1)[0]
        branch = body.split("if (prop == sheet->getCells()) {", 1)[1].split("}", 1)[0]
        self.assertIn("updateAliasLine();", branch)
        self.assertIn("updateContentLine();", branch)
        self.assertLess(body.index("sheet->getCells()"), body.index("getCellAddress(prop, address)"))


class TestBug4376CloseGuardSaysItLast(unittest.TestCase):
    """BUG-4376 (R14-B): leaving the M7 sketch with Constraint13 15 -> 16 (it breaks the Revolution) was taken back by
    the close guard (BUG-3637, as designed), but its notice was posted before the rebuild after the undo, whose
    "Recompute: done" then took the status line: the edit looked silently reverted. The notice now goes out in the
    rebuild's ``then``, after the rebuild's own report."""

    def test_the_refusal_follows_the_rebuild_report(self):
        with _STUBS:
            from Gui import sketch_close_guard as guard
        said = []
        then = guard.said_after(lambda result: said.append(("report", result)), lambda: said.append(("notice",)))
        then("r")
        self.assertEqual(said, [("report", "r"), ("notice",)])

    def test_the_check_hands_the_notice_to_the_rebuild(self):
        body = _source("Gui", "sketch_close_guard.py").split("def _check(", 1)[1].split("def said_after", 1)[0]
        self.assertIn("then=said_after(report, lambda: user_error(notice))", body)
        self.assertLess(body.index("recompute_scheduled("), body.rindex("    user_error(notice)"))


class TestR15bBug4267And4375RefusedDimensionLeavesNoUndoStep(unittest.TestCase):
    """BUG-4267/4375 (R14-B, R15-B replays): each refused duplicate dimension left an empty 'Dimension' undo step
    (undo 4 -> 5 -> 6) that Esc kept. The in-place box reopened the armed tool's "Dimension" transaction after the
    refusal; the first write while the tool idled (a solve rewrites Geometry while Constraints is touched) opened it
    in the document, and the next transaction opened elsewhere committed it. Headless replay of the tool's
    transaction calls (_lane/r15b/probe4267c.py): old 2 -> 3 -> 4 with 'Dimension', 'Dimension' on top after Esc;
    without the reopen 2 -> 2 -> 2. The armed tool's next pick opens its own transaction (restartCommand)."""

    def setUp(self):
        gui = MODULE.joinpath("..", "Sketcher", "Gui")
        if not gui.joinpath("EditDatumDialog.cpp").is_file():
            self.skipTest("Sketcher sources are not beside this module (a build tree)")
        self.dlg = gui.joinpath("EditDatumDialog.cpp").read_text(encoding="utf-8")
        self.hdr = gui.joinpath("EditDatumDialog.h").read_text(encoding="utf-8")
        self.cpp = gui.joinpath("CommandConstraints.cpp").read_text(encoding="utf-8")

    def test_the_box_reopens_no_transaction_after_it_finishes(self):
        body = self.dlg.split("void EditDatumDialog::finishInPlace(bool apply)", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn("openCommand", body)
        self.assertNotIn("inPlaceResume", self.dlg + self.hdr)

    def test_the_refusal_aborts_the_placing_transaction(self):
        drop = self.dlg.split("bool EditDatumDialog::dropRedundantNewDimension()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("Gui::Command::abortCommand();", drop)
        self.assertNotIn("openCommand", drop)

    def test_every_dimension_the_tool_adds_opens_its_own_transaction(self):
        tool = self.cpp.split("class DrawSketchHandlerDimension", 1)[1]
        restart = tool.split("void restartCommand(const char* cstrName) {", 1)[1].split("\n    }\n", 1)[0]
        self.assertLess(restart.index("Gui::Command::abortCommand();"), restart.index("Gui::Command::openCommand(cstrName);"))
        self.assertIn("EditDatumDialog::editInPlace(Obj, toEdit.front(), true)", tool)


class TestBug4199HoleSizesBeforeTheCentre(unittest.TestCase):
    """BUG-4199: the Hole form opened with Diameter below the dock fold (Face, Centre, Hole centre X/Y/Z and their
    Pick rows came first); a click meant for it landed on Keep tool open and typed digits reached the view's
    camera shortcuts. Type, End and the sizes now come right after Face, before the centre rows."""

    def test_diameter_and_depth_come_before_the_centre_rows(self):
        source = inspect.getsource(commands.Hole.Activated)
        order = [source.index('OptionField("%s"' % name) for name in
                 ("face", "hole_type", "end_condition", "diameter", "depth", "centre", "position", "edge1")]
        self.assertEqual(order, sorted(order))


class TestBug4424DimensionCommitDropsItsTarget(unittest.TestCase):
    """BUG-4424: after a Done commit (Keep tool open) the Drawing Dimension form still held the edge it opened on.
    Its 200 ms selection poll took the view the commit had emptied for an empty click and selected that edge again,
    and the next pick went into the Edge box while the view went back to the old edge, so the tool pressed again
    dimensioned the old edge (R23 B6.2/B6.3, a 40 mm value twice). The commit now drops the form's target, and a
    form without one leaves the pick it took in the view."""

    def test_an_emptied_view_is_nothing_new_once_the_target_is_dropped(self):
        with _STUBS:
            from Gui.options_host import selection_response
        edge = (("Doc", "Post", ("Edge1",)),)
        self.assertEqual(selection_response(edge, (), edge), "keep")  # the old target came back on an empty view
        self.assertEqual(selection_response((), (), ()), "same")  # dropped: an empty view is the form's own state

    def test_the_commit_drops_the_target_before_it_clears_the_picks(self):
        rearm = _source("Gui", "drawing_panels.py").split("def rearm", 1)[1].split("\n    def ", 1)[0]
        self.assertLess(rearm.index("_foamcad_drop_target()"), rearm.index('for name in ("edge", "edge2")'))

    def test_the_form_can_drop_its_target_and_keeps_an_untargeted_pick(self):
        host = _source("Gui", "options_host.py")
        drop = host.split("    def drop_target():", 1)[1].split("\n    dock.", 1)[0]
        for line in ("selection_stamp = ()", "captured_picks[0] = None", "last_seen[0] = _selection_stamp()"):
            self.assertIn(line, drop)
        self.assertIn("dock._foamcad_drop_target = drop_target", host)
        take = host.split("    def take_unarmed_pick(current):", 1)[1].split("\n    def ", 1)[0]
        keep = take.split('if route == "fill" and not selection_stamp:', 1)[1]
        self.assertLess(keep.index("last_seen[0] = current"), keep.index("return True"))
