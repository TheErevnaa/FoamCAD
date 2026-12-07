# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane B: the form rules of PLAN-026 rows that live in tool forms (`Activated`, not run here).

Each rule is a module-level helper the form calls, tested on stand-ins. GUI replay for the lead: the row's own
replay in Plan/artifacts/plan-027-20261124/B/FIXES.md.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, commands_assembly_config, commands_direct, options_host, solid_options  # noqa: E402
    from Gui import surface_b3_params, surface_params  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Shape:
    Solids = [1]

    def __init__(self, gap=0.0):
        self.gap = gap
        self.BoundBox = types.SimpleNamespace(intersect=lambda other: True)

    def distToShape(self, other):  # noqa: N802 - OCC API
        return (self.gap,)


def _body(name, gap=0.0):
    return types.SimpleNamespace(Name=name, Label=name, TypeId="PartDesign::Body", Visibility=True,
                                 Shape=_Shape(gap))


def _sketch(group=None, support=(), objects=()):
    return types.SimpleNamespace(Name="Sketch", TypeId="Sketcher::SketchObject", AttachmentSupport=list(support),
                                 getParentGeoFeatureGroup=lambda: group, Shape=_Shape(),
                                 Document=types.SimpleNamespace(Objects=list(objects)))


class OwnSolid(unittest.TestCase):
    """BUG-3596 (Revolve Cut), BUG-3886 (Pad), BUG-3889 (Pocket): a lone sketch takes its own solid."""

    def test_its_body_then_its_support_then_the_one_body_it_touches(self):
        body, box = _body("Body"), types.SimpleNamespace(Name="Box", Shape=_Shape())
        self.assertIs(commands.own_solid(_sketch(group=body)), body)
        self.assertIs(commands.own_solid(_sketch(support=[(box, ("Face6",))])), box)
        self.assertIs(commands.own_solid(_sketch(objects=[_body("Far", 5.0), body])), body)
        self.assertIsNone(commands.own_solid(_sketch(objects=[_body("Far", 5.0)])))

    def test_a_profile_that_is_not_a_sketch_is_not_matched_by_touch(self):
        loose = _sketch(objects=[_body("Body")])
        loose.TypeId = "Part::Feature"
        self.assertIsNone(commands.own_solid(loose))


class PadBase(unittest.TestCase):
    """BUG-3886: the Pad form wiring. A pick is base and Up To default (BUG-1512); its own solid is base only."""

    def test_a_picked_body_is_base_and_limit(self):
        self.assertEqual(solid_options.pad_bases("Box", None), ("Box", "Box"))

    def test_the_sketch_own_solid_is_the_base_and_never_a_limit(self):
        self.assertEqual(solid_options.pad_bases(None, _body("Body")), ("Body", None))
        self.assertEqual(solid_options.pad_bases(None, None), (None, None))


class RevolveBody(unittest.TestCase):
    """BUG-3774: Revolve names the Body its sketch is in, which it merges with."""

    def test_the_body_is_named_and_a_part_is_not(self):
        body = _body("Body003")
        self.assertIs(commands.sketch_body(_sketch(group=body)), body)
        part = types.SimpleNamespace(TypeId="App::Part", Label="Part")
        self.assertIsNone(commands.sketch_body(_sketch(group=part)))
        self.assertIsNone(commands.sketch_body(_sketch()))
        self.assertEqual(commands.merges_note(body), "Merges with Body003. ")
        self.assertEqual(commands.merges_note(None), "")


class PullSketchLine(unittest.TestCase):
    """BUG-3775: P on a sketch's line pulls the sketch's region, not an edge round."""

    def test_a_sketch_edge_is_not_an_edge_round(self):
        self.assertFalse(commands.pull_edge_mode([3], [], is_sketch=True))
        self.assertTrue(commands.pull_edge_mode([3], [], is_sketch=False))
        self.assertFalse(commands.pull_edge_mode([3], [1], is_sketch=False))
        self.assertEqual(commands.pull_default_mode(True, commands.pull_edge_mode([3], [], True), []),
                         "Sketch region")


class PullDirectionEdge(unittest.TestCase):
    """BUG-3702: an edge lying in the pulled face's plane (left from a chamfer pick) is not Pull's direction."""

    def test_an_in_plane_edge_is_passed_over(self):
        class V:
            def __init__(self, *c):
                self.c = c

            def __sub__(self, other):
                return V(*(a - b for a, b in zip(self.c, other.c)))

            @property
            def Length(self):
                return sum(a * a for a in self.c) ** 0.5

            def normalize(self):
                return V(*(a / self.Length for a in self.c))

            def dot(self, other):
                return sum(a * b for a, b in zip(self.c, other.c))

        def edge(*end):
            return types.SimpleNamespace(Curve=type("Line", (), {})(),
                                         Vertexes=[types.SimpleNamespace(Point=V(0, 0, 0)),
                                                   types.SimpleNamespace(Point=V(*end))])

        edges = {"Edge1": edge(5, 0, 0), "Edge2": edge(0, 0, 5)}
        face = types.SimpleNamespace(normalAt=lambda u, v: V(0, 0, 1))
        body = types.SimpleNamespace(Name="Pull002", Shape=types.SimpleNamespace(Faces=[face], getElement=edges.get))
        pick = lambda *names: [types.SimpleNamespace(Object=body, SubElementNames=("Face1",) + names)]
        self.assertEqual(commands.pull_direction_edge(pick("Edge1"), body, [1]), "")
        self.assertEqual(commands.pull_direction_edge(pick("Edge1", "Edge2"), body, [1]), "Pull002.Edge2")


class ReplaceOntoTarget(unittest.TestCase):
    """BUG-3897: onto a target face the Offset is 0 until typed; a missing target is named at its box."""

    def test_an_untouched_offset_follows_the_mode(self):
        self.assertEqual(commands_direct.replace_offset(True, 5.0), 0.0)
        self.assertEqual(commands_direct.replace_offset(False, 0.0), 5.0)
        self.assertIsNone(commands_direct.replace_offset(True, 2.5), "a typed offset stays")
        self.assertIsNone(commands_direct.replace_offset(False, 2.5))

    def test_a_reopened_form_takes_the_offset_of_its_mode(self):
        # BUG-4072: Keep tool open re-opens the form with its kept mode set before the mode hook was connected, so
        # Target face showed Offset 5 again; the hook now runs once on the form as opened, without marking an edit
        import ast
        source = Path(commands_direct.__file__).read_text(encoding="utf-8")
        node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ClassDef) and n.name == "ReplaceFace")
        body = ast.get_source_segment(source, node)
        self.assertLess(body.index("mode.currentIndexChanged.connect(follow_mode)"),
                        body.index("follow_mode(opening=True)"))
        self.assertIn("box.blockSignals(True) if opening", body)

    def test_the_target_is_read_or_refused_at_its_box(self):
        self.assertEqual(commands_direct.replace_target(" K02.Face3 "), ("K02", 3))
        for ref in ("", None, "K02", "K02.Edge1", "K02.Face"):
            with self.assertRaises(options_host.FieldError) as caught:
                commands_direct.replace_target(ref)
            self.assertEqual(caught.exception.field, "target_ref")


class FillGrowInView(unittest.TestCase):
    """BUG-3836: Fill's Grow selection and Seed face are in view; a Fill that cannot heal asks for the whole
    feature, which they pick."""

    def test_grow_fields_are_not_under_advanced(self):
        fields = {field.name: field for field in commands.Fill.fields([(types.SimpleNamespace(Name="K08"), [3])])}
        self.assertEqual((fields["intent"].group, fields["seed"].group), ("", ""))
        self.assertEqual(fields["name"].group, "Advanced")
        many = commands.Fill.fields([(object(), [3]), (object(), [1])])
        self.assertNotIn("intent", {field.name for field in many}, "growing needs one body")


class ExplodeModeFields(unittest.TestCase):
    """BUG-3842 (lane C's row, form side): Radial from centre shows no Offset fields, which it ignores."""

    def test_each_mode_shows_only_its_fields(self):
        config = commands_assembly_config
        radial, offset = config.explode_shown(config.RADIAL), config.explode_shown(config.OFFSET)
        self.assertFalse(any(radial[key] for key in ("position_x", "position_y", "position_z")))
        self.assertTrue(radial["factor"] and radial["custom_center"])
        self.assertTrue(all(offset[key] for key in ("position_x", "position_y", "position_z")))
        self.assertFalse(offset["factor"] or offset["center_z"])
        names = {field.name for field in config.explode_fields(False)}
        self.assertLessEqual(set(radial), names)


class PadUpToFaceMerges(unittest.TestCase):
    """BUG-3803: a lone Pad run Up To Face made a separate Body with Merge on; it merges with the face's owner."""

    def setUp(self):
        self.solid_of = {"K03": "K03", "Pad001": "Body"}.get

    def test_the_face_owner_is_the_base(self):
        payload = {"end_condition": "up_to_face", "up_to_face": "K03.Face6"}
        self.assertEqual(solid_options.up_to_face_base(payload, self.solid_of), "K03")
        payload["up_to_face"] = "Pad001.Face2"
        self.assertEqual(solid_options.up_to_face_base(payload, self.solid_of), "Body")

    def test_merge_off_an_offset_or_another_end_does_not_merge(self):
        for payload in ({"end_condition": "up_to_face", "up_to_face": "K03.Face6", "merge": False},
                        {"end_condition": "up_to_face", "up_to_face": "K03.Face6", "up_to_offset": 2.0},
                        {"end_condition": "dimension", "length": 10.0},
                        {"end_condition": "up_to_face", "up_to_face": "Plane.Face1"}):
            self.assertIsNone(solid_options.up_to_face_base(payload, self.solid_of))

    def test_the_form_uses_it_only_without_a_base(self):
        source = Path(solid_options.__file__).read_text(encoding="utf-8")
        body = source[source.index("    def params(values):"):source.index("    def refusal(exc):")]
        self.assertRegex(body, r'elif kind == "pad" and not base_name:\s+target = up_to_face_base\(payload, '
                               r'_solid_named\)')


class BoundaryTakesTreeCurves(unittest.TestCase):
    """BUG-3875: Boundary Surface ignored curve objects selected in the tree (Loft, Sew took them)."""

    def test_a_curve_object_is_its_edges_and_other_picks_stay(self):
        shapes = {"Line": types.SimpleNamespace(Edges=[1], Faces=[]),
                  "Sketch": types.SimpleNamespace(Edges=[1, 2, 3], Faces=[]),
                  "Box": types.SimpleNamespace(Edges=[1] * 12, Faces=[1] * 6)}
        refs = surface_b3_params.curve_edge_refs(["Line", "Sketch", "Box", "Box.Edge3", "Gone"], shapes.get)
        self.assertEqual(refs, ["Line.Edge1", "Sketch.Edge1", "Sketch.Edge2", "Sketch.Edge3", "Box",
                                "Box.Edge3", "Gone"])

    def test_two_tree_lines_make_a_boundary_request(self):
        shapes = {"L1": types.SimpleNamespace(Edges=[1], Faces=[]), "L2": types.SimpleNamespace(Edges=[1], Faces=[])}
        picks = [(ref.split(".")[0], ref.split(".")[1], None)
                 for ref in surface_b3_params.curve_edge_refs(["L1", "L2"], shapes.get)]
        payload = surface_b3_params.boundary(picks, {"tolerance": 0.01})
        self.assertEqual(payload["boundary"], ["L1.Edge1", "L2.Edge1"])


class TrimKeepsTheClickPoint(unittest.TestCase):
    """BUG-3896: Trim's Keep picked piece sent [0, 0, 0]: a form's own re-selection replaced the click point."""

    ROLES = (("target", "Trim", ("Face", "Body"), 0), ("tool", "With", ("Face", "Edge", "Body"), 0))

    def test_a_reselection_at_the_origin_does_not_replace_the_click(self):
        known = [("Sheet", "Face1", (12.0, 5.0, 0.0)), ("Cutter", "Face1", (3.0, 4.0, 5.0)),
                 ("Sheet", "Face1", (0.0, 0.0, 0.0))]
        picks = surface_params.role_picks(self.ROLES, {"target": ("Sheet.Face1",), "tool": ("Cutter.Face1",)}, known)
        self.assertEqual(picks, [("Sheet", "Face1", (12.0, 5.0, 0.0)), ("Cutter", "Face1", (3.0, 4.0, 5.0))])

    def test_the_newest_real_click_wins_and_no_click_is_none(self):
        points = surface_params.clicked_points([("A", "Face1", (1.0, 0.0, 0.0)), ("A", "Face1", (2.0, 0.0, 0.0)),
                                                ("B", "Face2", (0.0, 0.0, 0.0)), ("C", "", None)])
        self.assertEqual(points, {"A.Face1": (2.0, 0.0, 0.0), "B.Face2": None, "C": None})
        payload_picks = [("Sheet", "Face1", None), ("Cutter", "Face1", None)]
        with self.assertRaises(ValueError):  # said honestly, not sent as a point 700 mm off
            surface_params.trim(payload_picks, {"mode": "Keep picked piece", "direction": "Normal"})


if __name__ == "__main__":
    unittest.main()
