# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 lane 3A: the direct-edit, solid-feature and Repair tool forms (plain CPython).

Each test holds the pure join between a form's values and the facade request it builds: Up to and
direction boxes on Pull and Pull Up To (BUG-2339, A1-16), Linear Pattern's selection (BUG-2340), the
Split / Imprint pick boxes (A2-06), Hole placement and size lists (A2-04), Draft picks (A2-05), the
Sphere / Cone / Torus forms (A2-22), the re-edit registry (A2-07), Repair Check stepping (A2-08) and the
arming attributes of the tools that waited for a pick (A2-12), and the remaining secondary references
(A2-02 / A2-03: Revolve, Mirror, Datum, Rib, Wrap, Split Line, Boundary Boss, Combine 3+, Shell, Fillet, Replace).
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_gui = _stub("FoamGui")
if not hasattr(_gui, "Selection"):
    _gui.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])

with _STUBS:
    from Gui import commands as curated  # noqa: E402
    from Gui import commands_direct as direct  # noqa: E402
    from Gui import commands_gp7 as gp7  # noqa: E402
    from Gui import feature_edit  # noqa: E402
    from Gui.options_host import OptionField  # noqa: E402
    from foamcad.cad import pattern_ext  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _mm(q):
    return float(getattr(q, "value", q))


class PullUpTo(unittest.TestCase):
    """BUG-2339 / A1-16: the Up to box on Pull, and the Pull Up To form."""

    def test_planar_pull_with_up_to_is_pull_up_to(self):
        op, payload = curated.pull_up_to_params({"up_to": "Wall.Face4", "up_to_offset": 2.0}, "Box", [6])
        self.assertEqual(op, "DIRECT.PULL.UP_TO")
        self.assertEqual((payload["target"], payload["target_face"], payload["faces"]), ("Wall", 4, [6]))
        self.assertEqual(payload["offset"], 2.0)

    def test_pre_selected_up_to_face_is_not_pulled(self):
        """BUG-3916: K07 Face3 and Face8 pre-selected, Up to = Face8: only Face3 is pulled."""
        op, payload = curated.pull_up_to_params({"up_to": "K07.Face8"}, "K07", [3, 8])
        self.assertEqual(op, "DIRECT.PULL.UP_TO")
        self.assertEqual((payload["faces"], payload["target"], payload["target_face"]), ([3], "K07", 8))

    def test_sketch_region_ends_at_the_face(self):
        op, payload = curated.pull_up_to_params({"up_to": "Wall.Face4"}, "Sketch", [], "Sketch region")
        self.assertEqual(op, "DIRECT.PULL.SKETCH_REGION")
        self.assertEqual((payload["end_condition"], payload["up_to_face"]), ("up_to_face", "Wall.Face4"))

    def test_clashing_options_are_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            curated.pull_up_to_params({"up_to": "Wall.Face4", "symmetric": True}, "Box", [6])
        self.assertIn("Both sides", str(caught.exception))
        with self.assertRaises(ValueError):
            curated.pull_up_to_params({"up_to": "Wall.Edge2"}, "Box", [6])

    def test_pull_fields_pick_the_up_to_face_and_direction_reference(self):
        source = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('OptionField("up_to", "Up to", "pick"', source)
        self.assertIn('OptionField("direction_ref", "Direction reference", "pick"', source)

    def test_pull_up_to_form(self):
        fields = {f.name: f for f in gp7.up_to_fields({"base": "Box", "faces": [6]}, ("Box", "Wall"))}
        self.assertEqual((fields["faces"].kind, fields["up_to"].kind), ("pick", "pick"))
        self.assertEqual(fields["up_to"].limit, 1)


class PatternFacesDefault(unittest.TestCase):
    """BUG-2340, build 2 live: a click on a box's top face ticked "Pattern picked faces" and Done refused."""

    def test_one_planar_face_means_the_body(self):
        Plane, Cylinder = type("Plane", (), {}), type("Cylinder", (), {})
        faces = [types.SimpleNamespace(Surface=Plane()), types.SimpleNamespace(Surface=Cylinder())]
        shape = types.SimpleNamespace(Faces=faces, Volume=100.0)
        doc = types.SimpleNamespace(getObject=lambda name: types.SimpleNamespace(Shape=shape))
        saved = curated.FoamApp
        enclosed = [5.0]

        def feature_volume(_shape, _faces):
            if enclosed[0] is None:
                raise pattern_ext.PatternExtError("the picked faces do not close onto a cap")
            return types.SimpleNamespace(Volume=enclosed[0])

        curated.FoamApp = types.SimpleNamespace(ActiveDocument=doc)
        try:
            self.assertFalse(curated.faces_make_feature("Block", []))
            self.assertFalse(curated.faces_make_feature("Block", [1]))  # the clicked top face
            with patch.object(pattern_ext, "feature_volume", feature_volume):
                self.assertTrue(curated.faces_make_feature("Block", [2]))   # a hole's wall (BUG-1800)
                enclosed[0] = None  # BUG-3820: a loft's side closes onto nothing
                self.assertFalse(curated.faces_make_feature("Block", [2]))
                enclosed[0] = 100.0  # a cylinder's own wall is the whole body
                self.assertFalse(curated.faces_make_feature("Block", [2]))
            self.assertTrue(curated.faces_make_feature("Block", [1, 2]))
        finally:
            curated.FoamApp = saved


class PatternFacesOneWall(unittest.TestCase):
    """BUG-3958: a click on a K06 sweep's leg (a cylinder) ticked "Pattern picked faces"; the copy was one leg."""

    @staticmethod
    def _face(surface, edges, outer):
        face = types.SimpleNamespace(Surface=type(surface, (), {})(), Edges=edges,
                                     OuterWire=types.SimpleNamespace(Edges=outer),
                                     BoundBox=types.SimpleNamespace(XMin=0, YMin=0, ZMin=0, XMax=1, YMax=1, ZMax=1))
        face.isSame = lambda other, me=face: other is me
        # BUG-4474: the wire and edge counts, and the sub-shape lookup (index 0: not an edge of this face)
        face.countElement = lambda kind: len(edges) if kind == "Edge" else 1 + (len(outer) < len(edges))
        face.findSubShape = lambda some: [("Edge", next((i for i, e in enumerate(edges, 1) if e is x), 0))
                                          for x in some]
        return face

    @staticmethod
    def _edge():
        edge = types.SimpleNamespace(Vertexes=[])  # BUG-4474: no end points, so every face is a candidate
        edge.isSame = lambda other, me=edge: other is me
        edge.hashCode = lambda me=edge: id(me)
        return edge

    def _ticked(self, faces, index):
        shape = types.SimpleNamespace(Faces=faces, Volume=100.0)
        doc = types.SimpleNamespace(getObject=lambda name: types.SimpleNamespace(Shape=shape))
        saved = curated.FoamApp
        curated.FoamApp = types.SimpleNamespace(ActiveDocument=doc)
        try:  # merge-all: BUG-3820's enclosed-volume test runs after this one; a part of the body passes it
            with patch.object(pattern_ext, "feature_volume", lambda _s, _f: types.SimpleNamespace(Volume=5.0)):
                return curated.faces_make_feature("Body", [index])
        finally:
            curated.FoamApp = saved

    def test_a_sweep_leg_means_the_body(self):
        rim1, joint, rim2, seam1, seam2 = (self._edge() for _ in range(5))
        leg1 = self._face("Cylinder", [rim1, joint, seam1], [rim1, joint, seam1])
        leg2 = self._face("Cylinder", [joint, rim2, seam2], [joint, rim2, seam2])
        cap1, cap2 = self._face("Plane", [rim1], [rim1]), self._face("Plane", [rim2], [rim2])
        self.assertFalse(self._ticked([leg1, leg2, cap1, cap2], 1))
        self.assertFalse(self._ticked([leg1, leg2, cap1, cap2], 2))

    def test_a_hole_wall_is_still_a_feature(self):
        top_rim, bottom_rim, seam = self._edge(), self._edge(), self._edge()
        square = [self._edge() for _ in range(4)]
        wall = self._face("Cylinder", [top_rim, bottom_rim, seam], [top_rim, bottom_rim, seam])
        top = self._face("Plane", square + [top_rim], square)
        bottom = self._face("Plane", [bottom_rim], [bottom_rim])  # a blind hole's floor
        self.assertTrue(self._ticked([top, wall, bottom], 2))


class PatternSelection(unittest.TestCase):
    """BUG-2340 / A2-13: Linear Pattern takes the solid together with a reference on another object."""

    def test_linear_pattern_takes_more_than_one_object(self):
        self.assertIsNone(curated.PatternLinear.required_selection)

    def test_pattern_up_to_is_a_pick(self):
        source = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        for owner in ("PatternLinear", "PatternCircular"):
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner)
            calls = [n for n in ast.walk(cls) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "OptionField"
                     and n.args and getattr(n.args[0], "value", None) == "up_to"]
            self.assertTrue(calls, owner)
            self.assertEqual(calls[0].args[2].value, "pick", owner)


class SplitAndImprint(unittest.TestCase):
    """A2-06: body and cutter are pick boxes; Split Body's cutter is optional."""

    def test_fields_follow_the_pick_order(self):
        fields = direct.two_body_fields(direct.SplitFace(), ["Box", "Plane"], declared=())
        self.assertEqual([(f.name, f.kind, f.default) for f in fields],
                         [("base", "pick", "Box"), ("tool", "pick", "Plane")])

    def test_cutter_options_follow_the_facade_declaration(self):
        # 2A's tool_face / extend / keep appear only once param_spec declares them (no dead control).
        every = ("tool_face", "extend", "keep")
        names = [f.name for f in direct.two_body_fields(direct.SplitBody(), ["Box"], declared=every)]
        self.assertEqual(names, ["base", "tool", "extend", "tool_face", "keep"])  # 3-A: Cutter face box
        tool = direct.two_body_fields(direct.SplitBody(), ["Box"], declared=every)[1]
        self.assertEqual(tool.kinds, ("Body", "Face"))
        request = direct.two_body_request(direct.SplitBody(), {"base": "Box", "tool": "Wall.Face2", "extend": True,
                                                               "keep": "Side of the cutter normal"}, declared=every)
        self.assertEqual(request, {"base": "Box", "tool": "Wall", "tool_face": "Face2", "extend": True,
                                   "keep": "second"})
        undeclared = direct.two_body_request(direct.SplitBody(), {"base": "Box", "tool": "Wall.Face2",
                                                                  "extend": True}, declared=())
        self.assertEqual(undeclared, {"base": "Box", "tool": "Wall"})
        self.assertLessEqual(direct.declared_split_keys("DIRECT.SPLIT.FACE"), {"tool_face", "extend", "name"})

    def test_split_body_without_cutter_separates_solids(self):
        self.assertEqual(direct.two_body_request(direct.SplitBody(), {"base": "Box", "tool": ""}), {"base": "Box"})

    def test_missing_cutter_is_named_for_split_face_and_imprint(self):
        for command in (direct.SplitFace(), direct.Imprint()):
            with self.assertRaises(ValueError) as caught:
                direct.two_body_request(command, {"base": "Box", "tool": ""})
            self.assertIn("cutter", str(caught.exception))

    def test_same_object_is_refused(self):
        with self.assertRaises(ValueError):
            direct.two_body_request(direct.Imprint(), {"base": "Box", "tool": "Box"})


class DirectKeysP24(unittest.TestCase):
    """PLAN-024 lane 3-A: BUG-2762 relations, the Fill / Imprint keys of BUG-2759 and the lane's key ledger."""

    def test_grow_selection_sends_seed_and_intent(self):
        self.assertEqual(direct.grow_params({"intent": "Picked faces", "seed": "Face3"}, [3, 4]), {"faces": [3, 4]})
        self.assertEqual(direct.grow_params({}, [3]), {"faces": [3]})
        self.assertEqual(direct.grow_params({"intent": "Tangent chain", "seed": "Face4"}, [3, 4]),
                         {"seed": 4, "intent": "tangent_chain"})
        with self.assertRaises(ValueError):
            direct.grow_params({"intent": "Coplanar", "seed": ""}, [])
        intent, seed = direct.grow_fields([3, 4])
        self.assertEqual((intent.name, seed.name, seed.choices, intent.group), ("intent", "seed", ("Face3", "Face4"),
                                                                              "Advanced"))
        self.assertEqual(set(direct.GROW_SELECTION.values()) - {None},
                         {"tangent_chain", "coplanar", "same_radius", "connected", "parallel_normal",
                          "opposite_normal", "same_area", "all_holes", "internal", "external", "chamfer_chain"})

    def test_relations_and_name_defaults_are_not_sent(self):
        self.assertEqual(direct.direct_extras({"name": " ", "maintain_relations": True, "relations": ""}), {})
        self.assertEqual(direct.direct_extras({"name": "Lift", "maintain_relations": False}),
                         {"name": "Lift", "maintain_relations": False})
        self.assertEqual(direct.direct_extras({"maintain_relations": True, "relations": "coaxial:3,5; concentric:1,2"}),
                         {"relations": ["coaxial:3,5", "concentric:1,2"]})
        self.assertEqual(direct.relation_ids("a:1,2  b:3;c:4"), ["a:1,2", "b:3", "c:4"])
        with self.assertRaises(ValueError):  # ids typed with Keep relations off are refused, never dropped
            direct.direct_extras({"maintain_relations": False, "relations": "coaxial:3,5"})
        self.assertFalse(direct.relation_fields()[0].remember)  # Keep relations off never carries over
        names = [f.name for f in direct.relation_fields()]
        self.assertEqual(names, ["maintain_relations", "relations"])

    def test_shared_options_on_a_path_that_does_not_take_them_are_refused(self):
        direct.refuse_extras({"intent": "Picked faces", "maintain_relations": True}, "x")
        for values in ({"intent": "Coplanar"}, {"name": "N"}, {"maintain_relations": False}):
            with self.assertRaises(ValueError) as caught:
                direct.refuse_extras(values, "a pull up to a face")
            self.assertIn("a pull up to a face", str(caught.exception))

    def test_cutter_face_box_and_name(self):
        every = ("tool_face", "extend", "name")
        names = [f.name for f in direct.two_body_fields(direct.Imprint(), ["Box", "Tool"], declared=every)]
        self.assertEqual(names, ["base", "tool", "extend", "tool_face", "name"])
        request = direct.two_body_request(direct.Imprint(), {"base": "Box", "tool": "Tool", "tool_face": "Tool.Face6",
                                                            "name": "Mark"}, declared=every)
        self.assertEqual(request, {"base": "Box", "tool": "Tool", "tool_face": "Face6", "name": "Mark"})
        with self.assertRaises(ValueError):  # a face of another object than the cutter
            direct.two_body_request(direct.Imprint(), {"base": "Box", "tool": "Tool", "tool_face": "Other.Face1"},
                                    declared=every)
        with self.assertRaises(ValueError):
            direct.two_body_request(direct.Imprint(), {"base": "Box", "tool": "Tool", "tool_face": "Tool.Edge1"},
                                    declared=every)

    def test_facade_declares_the_keys_the_panels_send(self):
        from foamcad.facade.param_spec import SPEC

        for op, keys in {
            "DIRECT.PULL.PLANAR": ("intent", "seed", "name", "maintain_relations", "relations"),
            "DIRECT.MOVE.FACE": ("intent", "seed", "name", "maintain_relations", "relations"),
            "DIRECT.REPLACE_FACE.ANALYTIC": ("intent", "seed", "name", "maintain_relations", "relations"),
            "DIRECT.REPLACE_FACE.NURBS": ("samples", "name"),
            "DIRECT.FILL.FACE_SET": ("intent", "seed", "name"),
            "DIRECT.IMPRINT": ("tool_face", "name"),
        }.items():
            self.assertIn(op, SPEC)
            self.assertLessEqual(set(keys), set(SPEC[op]), op)

    def test_loop_patch_sends_only_changed_settings(self):
        defaults = {f.name: f.default for f in direct.loop_patch_fields()}
        self.assertEqual(direct.loop_patch_params("Open", defaults), {"base": "Open"})
        values = dict(defaults, method="Filling", boundaries=("Open.Edge1", "Open.Edge2"), degree=4, iterations=2,
                      anisotropy=True, name="Lid")
        self.assertEqual(direct.loop_patch_params("Open", values),
                         {"base": "Open", "method": "filling", "boundaries": ["Open.Edge1", "Open.Edge2"],
                          "degree": 4, "iterations": 2, "anisotropy": True, "name": "Lid"})

    def test_nurbs_samples_and_name(self):
        values = {"replacement_ref": "Skin.Face1", "boundary_tolerance": 0.01, "max_deviation": 0.0}
        self.assertNotIn("samples", direct.nurbs_replace_params("Box", 6, values))
        params = direct.nurbs_replace_params("Box", 6, dict(values, samples=20, name="Skinned"))
        self.assertEqual((params["samples"], params["name"]), (20, "Skinned"))

    def test_panels_carry_the_new_fields(self):
        source = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        direct_src = (ROOT / "Gui" / "commands_direct.py").read_text(encoding="utf-8")
        self.assertIn("OptionField('relative_rotation'", direct_src)
        self.assertIn('"Fill", self.menu_text, loop_patch_fields()', direct_src)
        for cls in ("class FillHole", "class FillRound"):
            body = source[source.index(cls):source.index("\nclass ", source.index(cls) + 5)]
            self.assertIn("show_options(", body, cls)
            self.assertIn("auto_apply=True", body, cls)


class DirectPullFollowUp(unittest.TestCase):
    """PLAN-024 lane 3-A FU: BUG-3195 (Second side length / Name on Pull Sketch Region), the Name of Conical,
    Revolve and Move with Relations (T071/T072/T075) and BUG-3191 (Patch Loop shows only its method's fields)."""

    BASE = {"distance": 10.0, "result_policy": "modify", "target_body": "", "component_name": "", "draft": 0.0}

    def test_one_sided_sketch_region_is_unchanged_and_named(self):
        self.assertEqual(direct.sketch_region_params(dict(self.BASE), "Sk"),
                         {"base": "Sk", "distance": 10.0, "result_policy": "modify", "target_body": "",
                          "component_name": ""})
        self.assertEqual(direct.sketch_region_params(dict(self.BASE, name="Lug", length2=0.0), "Sk")["name"], "Lug")

    def test_second_side_length_is_a_two_sided_pad(self):
        payload = direct.sketch_region_params(dict(self.BASE, length2=4.0, name="Lug"), "Sk")
        self.assertEqual(payload, {"base": "Sk", "end_condition": "two_sides", "distance": 10.0, "length2": 4.0,
                                   "name": "Lug"})
        payload = direct.sketch_region_params(dict(self.BASE, distance=-10.0, length2=4.0, draft=3.0), "Sk")
        self.assertEqual(payload, {"base": "Sk", "end_condition": "two_sides", "distance": 10.0, "length2": 4.0,
                                   "reversed": True, "taper": 3.0})

    def test_second_side_clashes_are_refused_by_name(self):
        for values, word in ((dict(self.BASE, result_policy="join"), "Modify"),
                             (dict(self.BASE, distance=0.0), "Distance")):
            with self.assertRaises(ValueError) as caught:
                direct.sketch_region_params(dict(values, length2=4.0), "Sk")
            self.assertIn(word, str(caught.exception))

    def test_conical_revolve_and_relations_send_the_name(self):
        self.assertEqual(direct.conical_params({"distance": 5.0, "taper": 2.0, "name": "Cone"})["name"], "Cone")
        self.assertNotIn("name", direct.conical_params({"distance": 5.0, "taper": 2.0, "name": " "}))
        self.assertEqual(direct.revolve_params({"angle": 90.0, "axis": "Edge1", "name": "Turn"})["name"], "Turn")
        values = {"move_x": 1.0, "move_y": 0.0, "move_z": 0.0, "name": "Shifted"}
        op, params = direct.relation_request("Box", 7, direct._RELATION_MODES[0], values, ["coaxial:7,8"])
        self.assertEqual((op, params["name"], params["relations"]), ("DIRECT.MOVE.FACE", "Shifted", ["coaxial:7,8"]))
        self.assertNotIn("name", direct.relation_request("Box", 7, direct._RELATION_MODES[0],
                                                         dict(values, name=""), [])[1])

    def test_patch_loop_fields_follow_the_method(self):
        self.assertEqual(direct.loop_method_fields("Free-edge loop"), ("wire",))
        self.assertNotIn("degree", direct.loop_method_fields("Constrained (3-4 edges)"))
        self.assertIn("degree", direct.loop_method_fields("Filling"))
        names = {f.name for f in direct.loop_patch_fields()} - {"method", "name"}
        self.assertEqual(names, set(direct.LOOP_METHOD_KEYS))
        defaults = {f.name: f.default for f in direct.loop_patch_fields()}
        hidden = dict(defaults, degree=5, boundaries=("Open.Edge1",))  # values a hidden field kept are not sent
        self.assertEqual(direct.loop_patch_params("Open", hidden), {"base": "Open"})
        constrained = dict(hidden, method="Constrained (3-4 edges)", iterations=2)
        self.assertEqual(direct.loop_patch_params("Open", constrained),
                         {"base": "Open", "method": "constrained", "boundaries": ["Open.Edge1"]})

    def test_panels_carry_the_fields(self):
        source = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        direct_src = (ROOT / "Gui" / "commands_direct.py").read_text(encoding="utf-8")
        self.assertIn("fields += (second_side_field(), name_field())", source)
        self.assertEqual(direct.second_side_field().name, "length2")
        for cls in ("class PullConical", "class PullRevolve", "class EditWithRelations"):
            body = direct_src[direct_src.index(cls):direct_src.index("\nCOMMANDS", direct_src.index(cls))]
            body = body[:body.find("\nclass ", 5) % len(body)]
            self.assertIn("name_field()", body, cls)
        body = direct_src[direct_src.index("class FillLoopPatch"):]
        self.assertIn("loop_method_fields", body[:body.index("\nclass ", 5)])


class HolePlacement(unittest.TestCase):
    """A2-04: face and centre picks, vertices as more centres, sizes from the kernel tables."""

    def test_face_box(self):
        self.assertEqual(curated.hole_face("Block.Face3"), ("Block", "Face3"))
        for bad in ("", "Block.Edge2"):
            with self.assertRaises(ValueError):
                curated.hole_face(bad)

    def test_centres(self):
        self.assertEqual(curated.hole_centres("Face centre", (1, 2, 3)), {})
        one = curated.hole_centres("Picked point", (1, 2, 3))
        self.assertEqual([_mm(c) for c in one["position"]], [1.0, 2.0, 3.0])
        many = curated.hole_centres("Picked point", (1, 2, 3), [(4, 5, 6)], "7,8,9")
        self.assertEqual(len(many["positions"]), 3)
        with self.assertRaises(ValueError):
            curated.hole_centres("Face centre", (0, 0, 0), [(4, 5, 6)])

    def test_size_lists_follow_the_standard(self):
        metric = curated.hole_sizes("ISO metric")
        self.assertIn("M8", metric)
        self.assertEqual((metric[0], metric[-1]), (curated.HOLE_BY_DIAMETER, curated.HOLE_OTHER_SIZE))
        self.assertIn("1/4", curated.hole_sizes("NPT"))
        self.assertEqual(curated.hole_sizes("UNF"), (curated.HOLE_BY_DIAMETER, curated.HOLE_OTHER_SIZE))
        self.assertEqual(curated.hole_size("M8"), "M8")
        self.assertEqual(curated.hole_size(curated.HOLE_BY_DIAMETER), "")
        self.assertEqual(curated.hole_size(curated.HOLE_OTHER_SIZE, " M8x1 "), "M8x1")

    def test_hole_arms_for_a_face(self):
        self.assertEqual(curated.Hole.pick_kinds, ("Face",))


class DraftPicks(unittest.TestCase):
    """A2-05: drafted faces, neutral face and pull direction come from their boxes."""

    def test_picks_become_face_numbers_and_pull_a_vector(self):
        params = direct._draft_params({"faces": ("Box.Face1", "Box.Face3"), "neutral_face": "Box.Face5",
                                       "pull": (0.0, 0.0, -1.0), "angle": 2.0, "draft_mode": "neutral",
                                       "propagation": "none", "parting_height": 3.0}, "Box")
        self.assertEqual((params["faces"], params["neutral_face"]), ([1, 3], 5))
        self.assertEqual(params["pull_direction"], [0.0, 0.0, -1.0])
        self.assertNotIn("parting_height", params)

    def test_wrong_body_or_overlap_is_refused(self):
        with self.assertRaises(ValueError):
            direct._draft_params({"faces": ("Other.Face1",), "neutral_face": "Box.Face5"}, "Box")
        with self.assertRaises(ValueError):
            direct._draft_params({"faces": ("Box.Face5",), "neutral_face": "Box.Face5"}, "Box")

    def test_parting_line_without_a_pull_keeps_z(self):
        self.assertEqual(direct._draft_params({"draft_mode": "parting_line"})["pull_direction"], "Z")


class Primitives(unittest.TestCase):
    """A2-22: Sphere, Cone and Torus are registered commands on the Create group's Box menu."""

    def test_commands_and_ribbon(self):
        from Gui import ribbon_spec  # noqa: PLC0415

        source = (ROOT / "Gui" / "ribbon_spec.py").read_text(encoding="utf-8")
        for kind, name in (("sphere", "FoamCAD_CreateSphere"), ("cone", "FoamCAD_CreateCone"),
                           ("torus", "FoamCAD_CreateTorus")):
            self.assertEqual(curated.COMMANDS[name].kind, kind)
            self.assertIn('"%s"' % name, source)
        self.assertTrue(ribbon_spec)

    def test_fields_carry_sizes_angle_and_placement(self):
        _gui.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])
        names = [f.name for f in curated.primitive_fields("cone")]
        for want in ("radius1", "radius2", "height", "angle", "x", "y", "z", "reference", "axis", "rotation"):
            self.assertIn(want, names)


class ReEditRegistry(unittest.TestCase):
    """A2-07: one registry; tools register operation, stored params, picks and the panel."""

    def setUp(self):
        self.saved = list(feature_edit._EDITORS)

    def tearDown(self):
        feature_edit._EDITORS[:] = self.saved

    def test_picks_must_be_stored_params(self):
        with self.assertRaises(ValueError):
            feature_edit.register_editor("CAD.X", ("a",), picks=("b",), panel=lambda o, s: None)
        with self.assertRaises(ValueError):
            feature_edit.register_editor("CAD.X", ("a",))

    def test_record_match_and_stored_values(self):
        seen = []
        entry = feature_edit.register_editor("CAD.SURFACE.TRIM", ("target", "mutual"), picks=("target",),
                                             panel=lambda obj, stored: seen.append(stored) or "dock")
        obj = types.SimpleNamespace(Operation="CAD.SURFACE.TRIM", Params='{"params": {"target": "S.Face1", '
                                    '"mutual": true, "name": "T"}}', TypeId="Part::FeaturePython")
        self.assertIs(feature_edit.registered_editor(obj), entry)
        self.assertEqual(feature_edit.stored_values(obj, entry), {"target": "S.Face1", "mutual": True})

    def test_a_re_edit_recalls_and_remembers_nothing(self):
        """BUG-3223: every re-edit shares the tool id "FeatureEdit"; its fields never recall another feature's value."""
        from Gui.options_host import OptionField, rememberable  # noqa: PLC0415

        fields = feature_edit.edit_fields((OptionField("length", "Length", default=10.0),
                                           OptionField("reversed", "Reverse", "bool", False)))
        self.assertEqual([f.remember for f in fields], [False, False])
        self.assertFalse(any(rememberable(f, 15.0) for f in fields))

    def test_every_feature_edit_panel_passes_its_fields_through_edit_fields(self):
        """BUG-3223: each show_options("FeatureEdit", ...) call in a re-edit module hands it edit_fields(...)."""
        for name in ("feature_edit.py", "bim_panel.py", "drawing_panels.py"):
            tree = ast.parse((ROOT / "Gui" / name).read_text(encoding="utf-8"))
            calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "show_options"
                     and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "FeatureEdit"]
            self.assertTrue(calls, name)
            for call in calls:
                arg = call.args[2]
                self.assertTrue(isinstance(arg, ast.Call) and getattr(arg.func, "id", "") == "edit_fields",
                                "%s line %d" % (name, call.lineno))

    def test_primitives_are_registered(self):
        box = types.SimpleNamespace(TypeId="Part::Box")
        self.assertEqual(feature_edit.registered_editor(box).operation, "CAD.PRIMITIVE.CREATE")
        self.assertIsNone(feature_edit.registered_editor(types.SimpleNamespace(TypeId="Part::Feature")))

    def test_primitive_changes(self):
        prim = types.SimpleNamespace(PropertiesList=["Length", "Width", "Height", "Placement"],
                                     Length=types.SimpleNamespace(Value=10.0), Width=types.SimpleNamespace(Value=5.0),
                                     Height=types.SimpleNamespace(Value=2.0))
        stored = feature_edit.primitive_stored(prim)
        self.assertEqual(stored, {"length": 10.0, "width": 5.0, "height": 2.0})
        changed = feature_edit.primitive_changes(stored, {"length": 10.0, "width": 7.5, "height": 2.0})
        self.assertEqual([(p, _mm(v)) for p, v in changed], [("Width", 7.5)])

    def test_the_re_edit_preview_parameters_are_accepted_by_the_operation(self):
        # P24-W4FQ-001: the preview sent position=[0.0, 0.0, 0.0]; the facade refused bare floats, and the failed
        # preview then blocked Enter and Done on every primitive re-edit.
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

        params = feature_edit.primitive_preview_params({"length": 15.0, "width": 10.0, "angle": 90.0})
        spec = SPEC["CAD.PRIMITIVE.CREATE"]
        for key, value in params.items():
            self.assertTrue(spec[key].type.accepts(value), (key, value))
        self.assertEqual(_mm(params["length"]), 15.0)


class RecordedEditors(unittest.TestCase):
    """A2-07 with 1CD's creating record: Hole, Pocket, Pad, the patterns and Shell re-open from Operation + Params."""

    def _result(self, operation, params, users=()):
        import json  # noqa: PLC0415

        return types.SimpleNamespace(Name="Result", Label="Result", TypeId="Part::Feature", Operation=operation,
                                     Params=json.dumps({"params": params}), InList=list(users))

    def test_every_recorded_operation_has_an_editor(self):
        for operation in ("CAD.HOLE", "CAD.POCKET", "CAD.PAD", "CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR",
                          "CAD.SHELL"):
            obj = self._result(operation, {"base": "Block"})
            entry = feature_edit.registered_editor(obj)
            self.assertIsNotNone(entry, operation)
            self.assertIs(entry.panel, feature_edit.open_recorded_edit)
            self.assertEqual(feature_edit.editor_of(obj), "registered")

    def test_cleared_record_is_no_record_and_falls_back_to_matches(self):
        # 1CD: a successful CAD.CURVE.EDIT / CAD.SURFACE.EDIT leaves Operation "" on the target
        edited = self._result("", {"base": "Block", "face": "Face6"})
        edited.Kind = "edited-curve"
        self.assertIsNone(feature_edit.creating_record(edited))
        self.assertIsNone(feature_edit.registered_editor(edited))
        self.assertEqual(feature_edit.stored_values(edited, feature_edit.registered_editor(
            self._result("CAD.HOLE", {}))), {})
        saved = list(feature_edit._EDITORS)
        try:
            entry = feature_edit.register_editor("CAD.CURVE.EDIT", ("Kind",), panel=lambda obj, stored=None: None,
                                                 matches=lambda obj: getattr(obj, "Kind", "") == "edited-curve")
            self.assertIs(feature_edit.registered_editor(edited), entry)
        finally:
            feature_edit._EDITORS[:] = saved

    def test_double_click_opens_recorded_results_only(self):
        self.assertTrue(feature_edit.opens_on_double_click(self._result("CAD.HOLE", {"base": "Block"})))
        self.assertFalse(feature_edit.opens_on_double_click(self._result("", {"base": "Block"})))
        self.assertFalse(feature_edit.opens_on_double_click(self._result("CAD.NO_EDITOR", {})))
        plain = types.SimpleNamespace(Name="Shape", Label="Shape", TypeId="Part::Feature", InList=[])
        self.assertFalse(feature_edit.opens_on_double_click(plain))  # no record, no matcher: stock double-click

    def test_double_click_routes_a_matching_editor_without_a_record(self):
        # BUG-2418: joints, drawing and BIM items register with matches= and carry no creating record
        saved = list(feature_edit._EDITORS)
        opened = []
        try:
            stub = feature_edit.register_editor("STUB.JOINT", ("Kind",), panel=lambda obj, stored=None: opened.append(obj),
                                                matches=lambda obj: getattr(obj, "Kind", "") == "stub-joint")
            joint = types.SimpleNamespace(Name="Joint", Label="Joint", TypeId="App::FeaturePython", Kind="stub-joint",
                                          InList=[])
            self.assertIsNone(feature_edit.creating_record(joint))
            self.assertTrue(feature_edit.opens_on_double_click(joint))
            self.assertIs(feature_edit.registered_editor(joint), stub)
            self.assertEqual(feature_edit.editor_of(joint), "registered")
            # the creating record wins when both a record editor and a matcher take the object
            hole = self._result("CAD.HOLE", {"base": "Block"})
            hole.Kind = "stub-joint"
            self.assertIs(feature_edit.registered_editor(hole).panel, feature_edit.open_recorded_edit)
            self.assertTrue(feature_edit.opens_on_double_click(hole))
        finally:
            feature_edit._EDITORS[:] = saved
        sphere = types.SimpleNamespace(Name="Sphere", Label="Sphere", TypeId="Part::Sphere", InList=[])
        self.assertTrue(feature_edit.opens_on_double_click(sphere))  # primitive editor matches stock primitives

    def test_the_stock_double_click_watch_routes_recorded_results(self):
        tree = ast.parse((ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8"))
        funcs = {n.name: ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn("opens_on_double_click", funcs.get("_double_click_result", ""))
        for name in ("_tree_result", "_view_result"):
            self.assertIn("_double_click_result(obj)", funcs[name], name)
        self.assertIn("open_feature_edit(obj)", funcs["_open_result_later"])

    def test_a_second_double_click_soon_after_reopens(self):  # BUG-3182
        source = (ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        window = next(n.value.value for n in tree.body if isinstance(n, ast.Assign)
                      and getattr(n.targets[0], "id", "") == "_SAME_DOUBLE_CLICK_SECONDS")
        self.assertLess(window, 0.5)  # close + click + double-click again takes well under a second
        funcs = {n.name: ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn("_SAME_DOUBLE_CLICK_SECONDS", funcs["_open_result_later"])

    def test_thicken_re_edit_recalls_no_remembered_value(self):  # BUG-3182 r2
        source = (ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        namespace = {"dataclasses": __import__("dataclasses")}
        exec(compile(ast.Module([funcs["edit_fields"]], []), "edit_fields", "exec"), namespace)
        from Gui.options_host import OptionField, rememberable

        fields = (OptionField("offset1", "First Offset", default=2.0),
                  OptionField("result", "Result", "choice", "New solid", ("New solid", "Add to body")))
        edited = namespace["edit_fields"](fields)
        self.assertEqual([f.name for f in edited], ["offset1", "result"])
        self.assertTrue(rememberable(fields[0], (0.0, "mm")))
        self.assertFalse(any(rememberable(f, raw) for f, raw in zip(edited, ((0.0, "mm"), "Add to body"))))
        thicken = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SurfaceThicken")
        activated = next(n for n in thicken.body if isinstance(n, ast.FunctionDef) and n.name == "Activated")
        self.assertIn("edit_fields(self.fields(picks))", ast.unparse(activated))

    def test_rerun_form_seam_is_public(self):
        self.assertTrue(callable(feature_edit.open_rerun_form))
        self.assertTrue(callable(feature_edit.set_shown))
        self.assertIs(feature_edit._show, feature_edit.set_shown)

    def test_stored_values_read_the_record_as_given(self):
        hole = self._result("CAD.HOLE", {"base": "Block", "face": "Face6", "position": [10.0, 10.0, 10.0],
                                         "diameter": {"__quantity__": [6.0, "mm"]}, "hole_type": "simple"})
        entry = feature_edit.registered_editor(hole)
        stored = feature_edit.stored_values(hole, entry)
        self.assertEqual(stored["face"], "Face6")
        self.assertEqual(stored["position"], [10.0, 10.0, 10.0])
        self.assertEqual(feature_edit.decode_stored(stored["diameter"]).unit, "mm")
        self.assertNotIn("base", stored)

    def test_pad_and_pocket_re_edit_offer_the_create_form(self):
        """BUG-4818: the stored values fill the tool's own form; an untouched one asks for the same thing again."""
        from Gui import solid_options
        from foamcad.facade import Quantity

        def form(kind, record):
            stored = feature_edit.prism_values(kind, record)
            fields = feature_edit.with_stored(solid_options.fields(kind), stored)
            self.assertEqual([f.name for f in fields], [f.name for f in solid_options.fields(kind) if f.name != "name"])
            return {f.name: f.default for f in fields}

        pocket = {"base": "Base", "profile": "S", "depth": Quantity(0.5, "cm")}
        values = form("pocket", pocket)
        self.assertEqual((values["depth"], values["end_condition"], values["reversed"]), (5.0, "Dimension", False))
        self.assertEqual(feature_edit.prism_request("pocket", pocket, values),
                         {"base": "Base", "profile": "S", "depth": 5.0, "end_condition": "dimension", "body": False,
                          "reversed": True})
        through = feature_edit.prism_request("pocket", pocket, dict(values, end_condition="Through All"))
        self.assertEqual(through, {"base": "Base", "profile": "S", "end_condition": "through_all", "body": True})
        outward = form("pocket", dict(pocket, reversed=False))
        self.assertTrue(outward["reversed"])
        self.assertFalse(feature_edit.prism_request("pocket", pocket, outward)["reversed"])

        pad = {"profile": "S", "length": Quantity(20.0, "mm"), "direction": [0.0, 0.6, 0.8], "symmetric": True}
        values = form("pad", pad)
        self.assertEqual((values["direction"], values["symmetric"]), (feature_edit.AS_MADE, True))
        self.assertEqual(feature_edit.prism_request("pad", pad, values),
                         {"profile": "S", "length": 20.0, "direction": [0.0, 0.6, 0.8], "symmetric": True,
                          "end_condition": "dimension", "body": False})
        self.assertEqual(form("pad", dict(pad, direction="Box.Edge3"))["direction_ref"], "Box.Edge3")

    def test_bare_face_shows_on_its_body_and_goes_back_bare(self):
        self.assertEqual(feature_edit.shown_ref("Face6", "Block"), "Block.Face6")
        self.assertEqual(feature_edit.shown_ref("Wall.Face2", "Block"), "Wall.Face2")
        self.assertEqual(feature_edit.stored_ref("Block.Face3", "Face6", "Block"), "Face3")
        self.assertEqual(feature_edit.stored_ref("Wall.Face1", "Face6", "Block"), "Wall.Face1")
        self.assertEqual(feature_edit.stored_ref("Block.Face3", "Block.Face6", "Block"), "Block.Face3")

    def test_field_kinds_follow_the_stored_values(self):
        quantity = feature_edit.decode_stored({"__quantity__": [5.0, "deg"]})
        self.assertEqual(feature_edit.record_field_kind(quantity), "angle")
        self.assertEqual(feature_edit.record_field_kind(feature_edit.decode_stored({"__quantity__": [5.0, "mm"]})),
                         "length")
        self.assertEqual([feature_edit.record_field_kind(v) for v in (True, 3, 2.5, "x", [1, 2])],
                         ["bool", "int", "number", "text", None])

    def test_rerun_replaces_the_result_in_one_batch_and_refuses_a_used_result(self):
        obj = self._result("CAD.SHELL", {"base": "Block", "thickness": 2.0, "faces": [6]})
        op, params = feature_edit.rerun_request(obj, "CAD.SHELL", {"base": "Block", "thickness": 2.0,
                                                                  "faces": [6]}, {"thickness": 3.0})
        self.assertEqual((op, params), ("CAD.SHELL", {"base": "Block", "thickness": 3.0, "faces": [6],
                                                      "name": "Result"}))
        steps = feature_edit.rerun_steps(obj, op, params)
        self.assertEqual([s["operation"] for s in steps], ["CAD.DELETE", "CAD.SHELL"])
        # build 2 live: CAD.BATCH refused CAD.DELETE, so every re-edit failed at step s1
        from foamcad.facade import batch
        capability = types.SimpleNamespace(requires_human_review=False)
        facade = types.SimpleNamespace(_handlers={"CAD.DELETE": None, "CAD.SHELL": None},
                                       _capabilities=types.SimpleNamespace(get=lambda o: capability,
                                                                           is_permitted=lambda o, actor: (True, "")))
        command = types.SimpleNamespace(params={"steps": steps}, actor=types.SimpleNamespace(value="user"))
        self.assertEqual(batch.check_steps(facade, command), steps)
        self.assertNotIn("CAD.DELETE", batch.admitted())  # "Insert Feature Here" does not offer it
        used =self._result("CAD.SHELL", {}, users=[types.SimpleNamespace(Name="Fillet")])
        # BUG-4215: a used result is re-run too; its users are handed over to the new result
        op, params = feature_edit.rerun_request(used, "CAD.SHELL", {}, {})
        self.assertEqual([s["operation"] for s in feature_edit.rerun_steps(used, op, params)],
                         ["CAD.SHELL", "CAD.DELETE", "CAD.OBJECT.RENAME"])


class RepairStepping(unittest.TestCase):
    """A2-08: each sub-element of a finding is its own problem; Next/Previous wrap; Exclude drops one."""

    def setUp(self):
        from Gui import repair_check  # noqa: PLC0415

        self.rc = repair_check
        self.rows = [{"id": "FREE_EDGES", "targets": ["Edge1", "Edge2"], "point": None, "fixable": True},
                     {"id": "SMALL_FACES", "targets": [], "point": (0, 0, 0), "fixable": True}]

    def test_instances_and_exclusion(self):
        items = self.rc.finding_instances(self.rows)
        self.assertEqual([(i["id"], i["element"]) for i in items],
                         [("FREE_EDGES", "Edge1"), ("FREE_EDGES", "Edge2"), ("SMALL_FACES", None)])
        self.assertEqual(len(self.rc.finding_instances(self.rows, {("FREE_EDGES", "Edge2")})), 2)
        self.assertEqual(self.rc.instance_text(1, items), "Problem 2 of 3: FREE_EDGES Edge2")

    def test_step_and_counts(self):
        self.assertEqual([self.rc.step(-1, 3, 1), self.rc.step(2, 3, 1), self.rc.step(0, 3, -1)], [0, 0, 2])
        self.assertEqual(self.rc.step(0, 0, 1), -1)
        self.assertEqual(self.rc.fixed_text(12, 7), "5 of 12 problem(s) fixed (7 left)")

    def test_fix_request_names_instances(self):
        rc = self.rc
        self.assertEqual(rc.fix_request({"id": "GEOM.SLIVER_FACES", "element": "Face3"}),
                         {"instances": [{"finding": "GEOM.SLIVER_FACES", "element": "Face3"}]})
        self.assertEqual(rc.fix_request({"id": "SMALL_FACES", "element": None}),
                         {"instances": [{"finding": "SMALL_FACES"}]})
        self.assertEqual(rc.fix_request(None, {("FREE_EDGES", "Edge2"), ("SMALL_FACES", None)}),
                         {"exclude": [{"finding": "FREE_EDGES", "element": "Edge2"}, {"finding": "SMALL_FACES"}]})
        self.assertEqual(rc.fix_request(), {})

    def test_refusal_and_limited_texts(self):
        rc = self.rc
        unsupported = types.SimpleNamespace(error_code="UNSUPPORTED_OPERATION", message="PREP.FIX: heal ...")
        invalid = types.SimpleNamespace(error_code="INVALID_INPUT", message="PREP.FIX: Face9 is not a sliver")
        self.assertEqual(rc.refusal_text(unsupported), "this fix works on the whole body")
        self.assertEqual(rc.refusal_text(invalid), "PREP.FIX: Face9 is not a sliver")
        report = {"limited": {"GEOM.SLIVER_FACES": {"fix": ["Face3"], "leave": ["Face5", "Face7"]}}}
        self.assertEqual(rc.limited_text(report), "GEOM.SLIVER_FACES: 1 fixed, 2 left alone")
        self.assertEqual(rc.limited_text({}), "")


class ArmThenPick(unittest.TestCase):
    """A2-12: tools that refused an empty selection now arm for the right kind of pick."""

    def test_pick_kinds(self):
        from Gui import commands_solid_features as features  # noqa: PLC0415

        self.assertEqual(features.Thread.pick_kinds, ("Face",))
        self.assertEqual(features.Dome.pick_kinds, ("Face",))
        for cls in (gp7.RemoveDuplicates, gp7.RemoveExtraEdges, gp7.Simplify, gp7.MergeFaces, gp7.FixInexactEdges):
            self.assertEqual(cls.pick_kinds, ("Body",), cls.__name__)

    def test_repair_tools_arm_before_refusing(self):
        tree = ast.parse((ROOT / "Gui" / "commands_gp7.py").read_text(encoding="utf-8"))
        helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_repair_objects")
        lines = {n.func.id: n.lineno for n in ast.walk(helper) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertLess(lines["_arm_tool"], lines["_selected_objects"])


class SecondaryReferencePicks(unittest.TestCase):
    """A2-02 / A2-03: the references the remaining forms took as launch picks or typed names are pick boxes."""

    def test_revolve_axis_comes_from_the_axis_edge_box(self):
        values = curated.revolve_axis_choice({"axis": curated.PICKED_AXIS, "axis_ref": "Rod.Edge3"})
        self.assertEqual(values, {"axis": "Rod.Edge3"})
        self.assertEqual(curated.revolve_axis_choice({"axis": "Z", "axis_ref": "Rod.Edge3"}), {"axis": "Z"})
        with self.assertRaisesRegex(ValueError, "Axis edge"):
            curated.revolve_axis_choice({"axis": curated.PICKED_AXIS, "axis_ref": ""})

    def test_revolve_up_to_face_comes_from_the_up_to_box(self):
        self.assertEqual(curated.revolve_up_to({"end_condition": "Up To Face", "up_to": "Wall.Face2"}), "Wall.Face2")
        self.assertIsNone(curated.revolve_up_to({"end_condition": "Dimension", "up_to": "Wall.Face2"}))
        for bad, message in (("", "pick the face"), ("Wall.Edge1", "pick a face")):
            with self.assertRaisesRegex(ValueError, message):
                curated.revolve_up_to({"end_condition": "Up To Face", "up_to": bad})

    def test_mirror_plane_comes_from_the_plane_face_box(self):
        self.assertEqual(curated.mirror_plane({"plane": curated.PICKED_PLANE, "plane_ref": "Box.Face1"}),
                         {"plane": "Box.Face1"})
        self.assertEqual(curated.mirror_plane({"plane": "XY", "plane_ref": "Box.Face1"}), {"plane": "XY"})
        with self.assertRaisesRegex(ValueError, "Plane face"):
            curated.mirror_plane({"plane": curated.PICKED_PLANE, "plane_ref": ""})

    def test_shell_opens_the_picked_faces_of_its_solid_only(self):
        self.assertEqual(curated.shell_open_faces(("Box.Face6", "Box.Face2", "Box.Face6"), "Box"), [6, 2])
        with self.assertRaisesRegex(ValueError, "not a face of Box"):
            curated.shell_open_faces(("Other.Face1",), "Box")

    def test_fillet_keep_features_takes_face_picks(self):
        from Gui.fillet_stations import parse_keep  # noqa: PLC0415

        self.assertEqual(parse_keep(("Block.Face4", "Block.Face3")), [3, 4])
        self.assertEqual(parse_keep("3, 4"), [3, 4])

    def test_combine_tools_take_the_pick_tuple(self):
        known = {"A": "A", "B": "B", "C": "C"}
        self.assertEqual(direct.parse_tool_names(("C", "B", "C"), "A", known), ["C", "B"])
        fields = {f.name: f for f in direct.combine_fields("Merge", True, False, ["B", "C"])}
        self.assertEqual((fields["tools"].kind, fields["tools"].kinds), ("pick", ("Body",)))

    def test_text_reference_fields_are_pick_boxes(self):
        tree = ast.parse((ROOT / "Gui" / "commands.py").read_text(encoding="utf-8"))
        tree_direct = ast.parse((ROOT / "Gui" / "commands_direct.py").read_text(encoding="utf-8"))
        tree_features = ast.parse((ROOT / "Gui" / "commands_solid_features.py").read_text(encoding="utf-8"))
        names = ("hold_line", "keep_features", "target_ref", "replacement_ref", "plane_ref", "axis_ref", "up_to",
                 "references", "open_faces", "target", "guides", "sections", "base", "profile", "face", "sketch",
                 "tool", "faces")
        found = {}
        for module in (tree, tree_direct, tree_features):
            for node in ast.walk(module):
                if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "OptionField" and len(node.args) > 2
                        and isinstance(node.args[0], ast.Constant) and node.args[0].value in names
                        and isinstance(node.args[2], ast.Constant)):
                    found.setdefault(node.args[0].value, set()).add(node.args[2].value)
        for name in ("hold_line", "keep_features", "target_ref", "replacement_ref", "plane_ref", "axis_ref",
                     "references", "open_faces", "guides", "sections", "profile", "sketch"):
            self.assertEqual(found.get(name), {"pick"}, name)

    def test_pocket_scope_is_a_choice_and_a_body_pick(self):
        from Gui import solid_options as so  # noqa: PLC0415

        values = {f.name: f.default for f in so.fields("pocket")}
        self.assertNotIn("scope", so.build_params("pocket", values))
        self.assertEqual(so.build_params("pocket", dict(values, scope=so.SCOPES[1]))["scope"], "all")
        picked = dict(values, scope=so.SCOPES[2], scope_bodies=("Body001", "Body002"))
        self.assertEqual(so.build_params("pocket", picked)["scope"], ["Body001", "Body002"])
        with self.assertRaisesRegex(ValueError, "Scope bodies"):
            so.build_params("pocket", dict(values, scope=so.SCOPES[2]))
        self.assertIn("scope_bodies", so.visible_fields("pocket", {"scope": so.SCOPES[2]}))

    def test_datum_references_are_picked(self):
        values, refs = curated.datum_picked({"reference": curated.DATUM_PICKED, "references": ("XY_Plane",)})
        self.assertEqual(refs, {curated.DATUM_PICKED: ["XY_Plane"]})

    def test_rib_and_wrap_wait_for_two_picks_and_name_the_empty_box(self):
        from Gui import commands_solid_features as features  # noqa: PLC0415
        from Gui import solid_feature_params as sp  # noqa: PLC0415

        self.assertEqual((features.Rib.min_picks, features.Wrap.min_picks), (2, 2))
        self.assertEqual(features.Rib.pick_kinds, ("Body",))
        self.assertEqual(features.Wrap.pick_kinds, ("Face", "Body"))
        self.assertEqual(sp.picked(" Plate ", "Solid"), "Plate")
        with self.assertRaisesRegex(ValueError, "Profile: pick it"):
            sp.picked("", "Profile")
        self.assertEqual(sp._names(("G1", "", "G2")), ["G1", "G2"])


class FieldAnchoredRefusals(unittest.TestCase):
    """A1-13 / A2-30: single-field refusals are 2B's FieldError naming the field, so the text shows beside it."""

    def assertField(self, name, call, *args):
        from Gui.options_host import FieldError  # noqa: PLC0415

        with self.assertRaises(FieldError) as caught:
            call(*args)
        self.assertEqual(caught.exception.field, name)

    def test_each_refusal_names_its_field(self):
        from Gui import solid_feature_params as sp  # noqa: PLC0415
        from Gui import solid_options as so  # noqa: PLC0415

        self.assertField("axis_ref", curated.revolve_axis_choice, {"axis": curated.PICKED_AXIS, "axis_ref": ""})
        self.assertField("up_to", curated.revolve_up_to, {"end_condition": "Up To Face", "up_to": ""})
        self.assertField("up_to", curated.revolve_up_to, {"end_condition": "Up To Face", "up_to": "B.Edge1"})
        self.assertField("plane_ref", curated.mirror_plane, {"plane": curated.PICKED_PLANE, "plane_ref": ""})
        self.assertField("open_faces", curated.shell_open_faces, ("B.Edge1",), "B")
        self.assertField("references", curated.datum_picked, {"reference": curated.DATUM_PICKED, "references": ()})
        self.assertField("tools", direct.parse_tool_names, (), "A", {})
        self.assertField("tools", direct.parse_tool_names, ("X",), "A", {})
        self.assertField("up_to", so.up_to_target, "Up To Face")
        self.assertField("up_to", so.up_to_target, "Up To Face", "B.Edge1")
        self.assertField("base", sp.picked, "", "Solid", "base")
        with self.assertRaises(ValueError):
            sp.picked("", "Solid")


class FilletPanelValues(unittest.TestCase):
    """BUG-2409: the Fillet form sends every field, and Vertex setback is a length field (a Quantity)."""

    def _values(self, mode, setback):
        from foamcad.facade import Quantity  # noqa: PLC0415

        mm = lambda v: Quantity(v, "mm")  # noqa: E731
        return {"radius_mode": mode, "radius": mm(2.0), "radius_start": mm(3.0), "radius_end": mm(3.0),
                "width": mm(4.0), "distance1": mm(1.0), "distance2": mm(2.0), "rho": 0.0, "setback": setback,
                "hold_line": "", "stations": "0.25:8", "radius_rows": "", "propagate": True, "keep_features": (),
                "method": "Edge"}

    def test_every_mode_takes_the_panel_setback_quantity(self):
        from foamcad.facade import Quantity  # noqa: PLC0415
        from Gui import fillet_stations as fs  # noqa: PLC0415

        for mode in ("Constant", "Variable", "Chordal width"):
            op, params = fs.request(self._values(mode, Quantity(0.0, "mm")), "Block", [1])
            self.assertNotIn("setback", params, mode)
        self.assertEqual(fs.request(self._values("Variable", Quantity(0.0, "mm")), "Block", [1])[0],
                         "CAD.FILLET.VARIABLE")
        op, params = fs.request(self._values("Full round", Quantity(0.0, "mm")), "Block", [], faces=[3])
        self.assertEqual(params["full_round"], {"face": 3})
        _, params = fs.request(self._values("Constant", Quantity(0.5, "cm")), "Block", [1])
        self.assertEqual(params["setback"], Quantity(0.5, "cm"))  # kept in the unit the user chose
        _, params = fs.request(self._values("Constant", 2.0), "Block", [1])  # a plain number is mm
        self.assertEqual(params["setback"], Quantity(2.0, "mm"))


class QuantityFieldValues(unittest.TestCase):
    """BUG-2427: a length or angle option field hands its value over as a facade Quantity in the unit the user
    chose; float() of it is the value in FoamCAD's internal unit (mm, degrees), so a reader that writes
    float(values[...]) neither raises nor reads the wrong unit."""

    def _field_value(self, kind, number, unit=None):
        """options_host._value for a spin-box field of *kind*, with a stub spin box and units combo."""
        from Gui import options_host  # noqa: PLC0415

        widget = types.SimpleNamespace(value=lambda: number)
        units = None if unit is None else types.SimpleNamespace(currentText=lambda: unit)
        return options_host._value(OptionField("f", "F", kind, number), (widget, units))

    def test_length_field(self):
        from foamcad.facade import Quantity  # noqa: PLC0415

        for unit, mm in (("mm", 2.5), ("cm", 25.0), ("m", 2500.0), ("in", 63.5), ("ft", 762.0)):
            value = self._field_value("length", 2.5, unit)
            self.assertEqual(value, Quantity(2.5, unit))  # the Quantity itself is unchanged
            self.assertAlmostEqual(float(value), mm, places=9, msg=unit)

    def test_angle_field(self):
        import math  # noqa: PLC0415

        self.assertAlmostEqual(float(self._field_value("angle", 45.0, "deg")), 45.0)
        self.assertAlmostEqual(float(self._field_value("angle", math.pi / 4, "rad")), 45.0)

    def test_number_and_int_fields_stay_plain(self):
        self.assertEqual(type(self._field_value("number", 0.5)), float)
        self.assertEqual(type(self._field_value("int", 3)), int)

    def test_other_units(self):
        import math  # noqa: PLC0415

        from foamcad.cad.units import UnitError  # noqa: PLC0415
        from foamcad.facade import Quantity  # noqa: PLC0415

        self.assertEqual(float(Quantity(3, "ratio")), 3.0)
        self.assertEqual(float(Quantity(2, "count")), 2.0)
        self.assertAlmostEqual(float(Quantity(1, "cm3")), 1000.0)
        self.assertAlmostEqual(float(Quantity(1, "cm2")), 100.0)
        self.assertAlmostEqual(math.sqrt(Quantity(4, "cm")), math.sqrt(40.0))  # math.* read it the same way
        with self.assertRaises(UnitError):
            float(Quantity(1, "parsec"))
        with self.assertRaises(UnitError):
            float(Quantity(float("inf"), "mm"))

    def test_the_readers_that_raised_on_build_2(self):
        from foamcad.facade import Quantity  # noqa: PLC0415
        from Gui import fillet_stations as fs  # noqa: PLC0415
        from Gui import style_session as ss  # noqa: PLC0415
        from Gui import surface_b3_params as p3  # noqa: PLC0415

        cm = lambda v: Quantity(v, "cm")  # noqa: E731
        style = {"action": "End tangent", "mode": "View plane", "poles": "1", "dx": 0, "dy": 0, "dz": 0,
                 "preserve_start": "none", "preserve_end": "none", "end": "start", "tangent_length": cm(0.5),
                 "tangent_dir": "", "curvature": 0.0, "normal": "", "degree": 4, "tolerance": cm(0.001),
                 "edge": "Line.Edge1", "edge_end": "Nearest", "continuity": "G1", "tension_length": cm(0.2),
                 "comb_scale": 0.0, "comb_samples": 40}
        cases = (  # (tool, reader call, (payload key, mm))
            ("Fillet: Vertex setback", lambda: fs.request(dict(FilletPanelValues._values(None, "Constant", cm(0.1))),
                                                          "Block", [1])[1], ("setback", 1.0)),
            ("Style: End tangent length", lambda: ss.style_payload("C", style), ("length", 5.0)),
            ("Style: Degree tolerance", lambda: ss.style_payload("C", dict(style, action="Degree")),
             ("tolerance", 0.01)),
            ("Style: Match to edge handle length", lambda: ss.style_payload("C", dict(style, action="Match to edge")),
             ("length", 2.0)),
            ("Untrim: Reach beyond face", lambda: p3.untrim([("Obj", "Face1", None)],
                                                            {"mode": p3.UNTRIM_MODES[0], "margin": cm(0.5)}),
             ("margin", 5.0)),
        )
        for tool, read, (key, mm) in cases:
            with self.subTest(tool):
                payload = read()
                self.assertAlmostEqual(float(payload[key]), mm, places=9)


class QuantityPassThrough(unittest.TestCase):
    """BUG-2437: the readers that test ``getattr(v, "value", v)`` only for sign or zero, then send the field's
    Quantity on unchanged, so a cm / rad entry reaches the facade in its own unit (mm / deg magnitude)."""

    def test_sign_tests_keep_the_quantity_in_its_unit(self):
        import math  # noqa: PLC0415

        from foamcad.facade import Quantity  # noqa: PLC0415
        from Gui import commands_repair as repair  # noqa: PLC0415
        from Gui import solid_feature_params as sfp  # noqa: PLC0415

        cm, rad = Quantity(0.5, "cm"), Quantity(math.pi / 36, "rad")
        cases = (  # (reader, call, payload key, sent quantity, mm / deg magnitude)
            ("Pull: Wall thickness", lambda: curated._pull_option_params({"thickness": cm}), "thickness", cm, 5.0),
            ("Volume Extract: contact tolerance",
             lambda: curated.extract_leak_params({"contact_tolerance": cm}), "contact_tolerance", cm, 5.0),
            ("Check Geometry: gap", lambda: curated.analyze_params({"gap": cm}), "gap", cm, 5.0),
            ("Remove Small: min edge", lambda: curated.remove_small_params(
                {"max_deviation": cm, "min_feature": 0.0, "min_edge": cm, "min_area": 0.0}), "min_edge", cm, 5.0),
            ("Merge Faces: angular tolerance",
             lambda: gp7.merge_params({"angular_tolerance": rad}), "angular_tolerance", rad, 5.0),
            ("Fill Holes: max hole size", lambda: repair.fill_holes_params({"max_hole_size": cm}), "max_hole_size",
             cm, 5.0),
            ("Combine: merge gap", lambda: direct.combine_request({"operation": "Merge", "merge_gap": cm}, "A", "B")[1],
             "merge_gap", cm, 5.0),
            ("Pull Conical: cut distance", lambda: direct.conical_params(
                {"distance": cm, "operation": "Cut", "taper": rad}), "distance", Quantity(-0.5, "cm"), -5.0),
            ("Revolve: reverse angle", lambda: direct.revolve_params(
                {"angle": rad, "direction": "Reverse", "axis": "Z"}), "angle", Quantity(-math.pi / 36, "rad"), -5.0),
            ("Rib: draft", lambda: sfp.rib_params({"thickness": cm, "direction": "Normal", "side": "Both",
                                                    "draft": rad}, "Block", "Sketch"), "draft", rad, 5.0),
        )
        for reader, call, key, sent, magnitude in cases:
            with self.subTest(reader):
                payload = call()
                self.assertEqual(payload[key], sent)
                self.assertAlmostEqual(float(payload[key]), magnitude, places=9)

    def test_re_edit_form_keeps_the_typed_unit(self):
        # A2-07 re-edit: the old code re-wrapped value.value in the stored unit, so 0.5 cm became 0.5 mm
        import math  # noqa: PLC0415

        from foamcad.facade import Quantity  # noqa: PLC0415

        rows = (  # (stored, form value, sent, mm / deg magnitude)
            (Quantity(6.0, "mm"), Quantity(0.5, "cm"), Quantity(0.5, "cm"), 5.0),
            (Quantity(0.25, "in"), Quantity(10.0, "mm"), Quantity(10.0, "mm"), 10.0),
            (Quantity(30.0, "deg"), Quantity(math.pi / 4, "rad"), Quantity(math.pi / 4, "rad"), 45.0),
            (Quantity(6, "count"), 8.0, Quantity(8.0, "count"), 8.0),
        )
        for stored, typed, sent, magnitude in rows:
            with self.subTest(stored=str(stored)):
                edited = feature_edit.edited_quantity(typed, stored)
                self.assertEqual(edited, sent)
                self.assertAlmostEqual(float(edited), magnitude, places=9)
        self.assertEqual(feature_edit.record_field_kind(Quantity(6, "count")), "number")
        self.assertEqual(feature_edit.record_field_kind(Quantity(1, "in")), "length")
        self.assertEqual(feature_edit.record_field_kind(Quantity(1, "rad")), "angle")


class FilletChipsClose(unittest.TestCase):
    """BUG-2417: the chips' timer dies with the viewport; the Fillet form's cleanup must survive that once."""

    def test_close_chips_survives_a_deleted_timer_and_runs_once(self):
        from Gui import fillet_panel  # noqa: PLC0415

        calls = []

        class DeadChips:
            def close(self):
                calls.append("close")
                raise RuntimeError("Internal C++ object (PySide6.QtCore.QTimer) already deleted.")

        tables = types.SimpleNamespace(chips=DeadChips())
        fillet_panel.close_chips(tables)
        self.assertIsNone(tables.chips)
        fillet_panel.close_chips(tables)
        self.assertEqual(calls, ["close"])


class PullCurvedFace(unittest.TestCase):
    """BUG-2442: Pull on a face no other Pull action takes opens the Pull card as DIRECT.OFFSET.FACE, not a refusal."""

    def test_routing_by_face_type(self):
        table = (
            ((False, False, ["Plane"], False), "Planar"),
            ((False, False, ["Plane", "Plane"], False), "Planar"),
            ((False, False, ["Cylinder"], False), "Cylindrical radius"),
            ((False, False, ["Cylinder"], True), "Round radius"),
            ((False, False, ["Toroid"], True), "Round radius"),
            ((False, False, ["BSplineSurface"], False), "Offset face"),
            ((False, False, ["Sphere"], False), "Offset face"),
            ((False, False, ["Toroid"], False), "Offset face"),
            ((False, False, ["Cone"], False), "Offset face"),
            ((False, False, ["OffsetSurface"], False), "Offset face"),
            ((False, False, ["Plane", "BSplineSurface"], False), "Offset face"),
            ((False, True, [], False), "Edge round"),
            ((True, False, [], False), "Sketch region"),
            ((False, False, [], False), "Planar"),
        )
        for arguments, mode in table:
            with self.subTest(arguments=arguments):
                self.assertEqual(curated.pull_default_mode(*arguments), mode)

    def test_a_sketch_region_pull_opens_at_the_starting_length(self):
        """BUG-3214: Pull on a sketch opens at PullSketchRegion.default_length (10 mm), not 0 (no change)."""
        import inspect  # noqa: PLC0415

        self.assertEqual(curated._sketch_start_length(), 10.0)
        self.assertIn("_sketch_start_length() if is_sketch else 0.0", inspect.getsource(curated.Pull.Activated))

    def test_the_click_no_longer_refuses_and_the_card_commits_offset_face(self):
        import inspect  # noqa: PLC0415

        source = inspect.getsource(curated.Pull.Activated)
        self.assertNotIn("_require_planar", source)
        self.assertIn('if mode == "Offset face":', source)
        self.assertIn('return "DIRECT.OFFSET.FACE", {"base": base, "faces": faces, "distance": values["distance"]}',
                      source)

    def test_offset_face_kernel_takes_curved_faces(self):
        from unittest import mock  # noqa: PLC0415

        from foamcad.direct import stack  # noqa: PLC0415

        self.assertIs(stack._COMPUTE[stack.KIND_OFFSET_FACE], stack.compute_offset_face)
        self.assertNotIn(stack.KIND_OFFSET_FACE, stack._FACE_TYPE_RULES)
        shape = types.SimpleNamespace()
        shape.isSame = lambda other: other is shape
        with mock.patch.object(stack, "check_reach"),                 mock.patch.object(stack, "compute_offset_face", return_value="offset") as compute:
            stack.precheck(stack.KIND_OFFSET_FACE, shape, ["Face4"], 5.0, {})
            compute.assert_called_once_with(shape, ["Face4"], 5.0)
            self.assertEqual(stack._take_prechecked(shape, ["Face4"], 5.0, stack.KIND_OFFSET_FACE), "offset")

    def test_offset_route_is_decided_before_the_kernel_runs(self):
        # The time bound: a holed face or a big body never starts offsetFaces (407-538 s on the pavilion).
        from foamcad.direct import stack  # noqa: PLC0415

        def body(faces):
            return types.SimpleNamespace(Faces=[None] * faces)

        plain, holed = types.SimpleNamespace(Wires=[1]), types.SimpleNamespace(Wires=[1, 2, 3])
        self.assertEqual(stack._offset_route(body(14), [plain]), "kernel")
        self.assertEqual(stack._offset_route(body(14), [holed]), "band")
        self.assertEqual(stack._offset_route(body(stack._KERNEL_OFFSET_FACE_LIMIT + 1), [plain]), "band")
        self.assertEqual(stack._offset_route(body(2172), [plain]), "band")


if __name__ == "__main__":
    unittest.main()
