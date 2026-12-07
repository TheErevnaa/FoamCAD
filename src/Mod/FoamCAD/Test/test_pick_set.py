# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 B (systemic item 1): one pick set shared by every tool (`Gui.pick_set`).

With picks on two or more bodies a tool acts on every pick or refuses in plain words that name the picks it
will not use. The commands run the same check pre-selected and armed first (the Ctrl+click re-runs the command),
so each case below holds on both routes. GUI replay for the lead: w2-grid-multi and w2-grid-multi-b cells.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, commands_direct, commands_gp7, commands_surface  # noqa: E402
    from Gui import options_host, pick_set, toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Obj:
    def __init__(self, name, label=None):
        self.Name = name
        self.Label = label or name


class _Entry:
    def __init__(self, obj, *subs):
        self.Object = obj
        self.ObjectName = obj.Name
        self.SubElementNames = list(subs)


def _gui(*entries):
    return types.SimpleNamespace(Selection=types.SimpleNamespace(
        getSelectionEx=lambda *a: list(entries), getSelection=lambda *a: [e.Object for e in entries]))


K01, K02, K03 = _Obj("K01", "K01_box"), _Obj("K02", "K02_cyl"), _Obj("K03", "K03_extrude")


class PickSetTest(unittest.TestCase):
    def picks(self, *entries):
        return pick_set.PickSet.from_selection(entries)

    def test_groups_by_object_in_pick_order(self):
        picks = self.picks(_Entry(K01, "Face6"), _Entry(K02), _Entry(K01, "Face2"))
        self.assertEqual(picks.objects, ["K01", "K02"])
        self.assertEqual(picks.refs(), ["K01.Face6", "K01.Face2", "K02"])
        self.assertEqual(picks.with_kind("Body"), ["K02"])
        self.assertEqual(picks.with_kind("Face"), ["K01"])

    def test_others_and_labels(self):
        picks = self.picks(_Entry(K01, "Face6"), _Entry(K03, "Face6", "Edge2"))
        self.assertEqual(picks.others("K01"), ["K03.Face6", "K03.Edge2"])
        self.assertEqual(picks.shown(picks.others("K01")), ["K03_extrude.Face6", "K03_extrude.Edge2"])

    def test_not_used_text_names_the_picks_and_says_why(self):
        text = pick_set.not_used_text("Pull", ["K02_cyl.Face1"], "Pull acts on one body at a time",
                                      "Pull each body in turn")
        self.assertEqual(text, "Pull: K02_cyl.Face1 is not used; Pull acts on one body at a time. "
                               "Pull each body in turn.")
        self.assertIn("are not used", pick_set.not_used_text("X", ["a", "b"], "why"))

    def test_a_refusal_is_taken_once(self):
        pick_set.note_refusal("Pull: K02 is not used; why.")
        self.assertEqual(options_host.refused_pick_text(), "Pull: K02 is not used; why.")
        self.assertEqual(options_host.refused_pick_text(), "")


class OneBodyFaceTools(unittest.TestCase):
    """BUG-3869/3963 (Draft, Replace, Pull Radius ... on faces of two bodies): refused by name, not dropped."""

    def require(self, command, *entries):
        with mock.patch.object(commands, "FoamGui", _gui(*entries)), \
                mock.patch.object(commands, "user_error") as error:
            return command._require_faces(), error

    def test_faces_on_a_second_body_are_refused_by_name(self):
        command = types.SimpleNamespace(menu_text="Draft", other_picks=0)
        (obj, faces), error = self.require(_bound(command), _Entry(K01, "Face1"), _Entry(K02, "Face3"))
        self.assertEqual((obj, faces), (None, []))
        self.assertIn("K02_cyl.Face3 is not used", error.call_args[0][0])
        self.assertIn("Draft acts on one body at a time", error.call_args[0][0])

    def test_a_role_on_another_body_is_taken_and_a_further_pick_refused(self):
        command = types.SimpleNamespace(menu_text="Replace Face", other_picks=1)
        (obj, faces), error = self.require(_bound(command), _Entry(K01, "Face6"), _Entry(K02, "Face3"))
        self.assertEqual((obj.Name, faces), ("K01", [6]))
        error.assert_not_called()
        (obj, faces), error = self.require(_bound(command), _Entry(K01, "Face6"), _Entry(K02, "Face3"),
                                           _Entry(K03, "Face6"))
        self.assertIsNone(obj)
        self.assertIn("K03_extrude.Face6 is not used", error.call_args[0][0])

    def test_faces_of_one_body_still_open(self):
        command = types.SimpleNamespace(menu_text="Draft", other_picks=0)
        (obj, faces), error = self.require(_bound(command), _Entry(K01, "Face1", "Face2"))
        self.assertEqual((obj.Name, faces), ("K01", [1, 2]))
        error.assert_not_called()


def _bound(namespace):
    """A `_FaceCommand` whose class attributes come from *namespace* (no FoamCAD command registry needed)."""
    cls = type("Probe", (commands._FaceCommand,), {"menu_text": namespace.menu_text,
                                                   "other_picks": namespace.other_picks})
    return cls()


class SeveralBodiesActTogether(unittest.TestCase):
    def test_move_face_on_two_bodies_is_one_request_per_body(self):
        """BUG-3781: Move Face with faces on two bodies moved only the first."""
        targets = [(K01, [2]), (K02, [3])]
        out = commands.many_requests(targets, {"distance": 4}, lambda o, faces, v: (
            "DIRECT.MOVE.FACE", {"base": o.Name, "faces": faces, "distance": v["distance"]}))
        self.assertEqual(out, [("DIRECT.MOVE.FACE", {"base": "K01", "faces": [2], "distance": 4}),
                               ("DIRECT.MOVE.FACE", {"base": "K02", "faces": [3], "distance": 4})])

    def test_many_bodies_is_none_for_one_body(self):
        probe = _bound(types.SimpleNamespace(menu_text="Move Face", other_picks=0))
        with mock.patch.object(commands, "FoamGui", _gui(_Entry(K01, "Face1", "Face2"))):
            self.assertIsNone(probe._many_bodies())
        with mock.patch.object(commands, "FoamGui", _gui(_Entry(K01, "Face1"), _Entry(K02, "Face3"))):
            self.assertEqual([(o.Name, f) for o, f in probe._many_bodies()], [("K01", [1]), ("K02", [3])])

    def test_pattern_repeats_every_body_picked_whole(self):
        """BUG-3949/3940: the second (and third) pre-selected body was dropped in silence."""
        picks = pick_set.PickSet.from_selection([_Entry(K01), _Entry(K02), _Entry(K03, "Face6")])
        bases = commands.pattern_bases(picks, "K01")
        self.assertEqual(bases, ["K01", "K02", "K03"])  # Q-A1 (b): K03.Face6 adds K03 (Up to is the panel's pick)
        out = commands.pattern_requests("CAD.PATTERN.LINEAR", bases[:2], {"count": 3, "faces": [1]})
        self.assertEqual(out, [("CAD.PATTERN.LINEAR", {"count": 3, "faces": [1], "base": "K01"}),
                               ("CAD.PATTERN.LINEAR", {"count": 3, "base": "K02"})])

    def test_faces_on_several_bodies_pattern_each_body(self):
        """BUG-3940 / BUG-4243 (lead ruling Q-A1 (b)): K01's top face, then Ctrl K13's top face, was one body
        with K13's face as the Up to reference (Circular: refused, 'the up-to reference lies on the pattern
        axis'). Both bodies are patterned; a cylinder picked to turn about stays the axis; a vertex adds nothing."""
        picks = pick_set.PickSet.from_selection([_Entry(K01, "Face6"), _Entry(K03, "Face6"), _Entry(K02, "Face1")])
        self.assertEqual(commands.pattern_bases(picks, "K01"), ["K01", "K03", "K02"])
        self.assertEqual(commands.pattern_bases(picks, "K01", axes=("K02.Face1",)), ["K01", "K03"])
        picks = pick_set.PickSet.from_selection([_Entry(K01, "Face6"), _Entry(K02, "Vertex3")])
        self.assertEqual(commands.pattern_bases(picks, "K01"), ["K01"])
        source = (Path(commands.__file__)).read_text(encoding="utf-8")
        for owner in ("class PatternLinear", "class PatternCircular"):
            body = source[source.index(owner):]
            body = body[:body.index("\nclass ", 10)]
            self.assertIn('OptionField("up_to", "Up to", "pick", "",', body, owner)  # nothing pre-filled

    def test_pull_up_to_keeps_faces_on_every_body(self):
        """BUG-3950: 'Faces to pull' listed only K01.Face6; K03 was left untouched."""
        found = commands_gp7.up_to_picks([_Entry(K01, "Face6"), _Entry(K03, "Face6"), _Entry(K02, "Face3")])
        self.assertEqual(found["more"], [("K03", 6)])
        fields = {f.name: f for f in commands_gp7.up_to_fields(found)}
        self.assertEqual(fields["faces"].default, ("K01.Face6", "K03.Face6"))
        values = {"faces": fields["faces"].default, "up_to": "K02.Face3", "result_policy": "Modify"}
        self.assertEqual([r["base"] for r in commands_gp7.up_to_requests(values)], ["K01", "K03"])
        self.assertEqual([r["faces"] for r in commands_gp7.up_to_requests(values)], [[6], [6]])


class PullNamesWhatItWillNotUse(unittest.TestCase):
    def picks(self, *entries):
        return pick_set.PickSet.from_selection(entries)

    def test_edges_of_a_second_body_are_unused(self):
        """BUG-3962: Pull edge round on K01 + K01_r90 edges rounded K01 only, silently."""
        picks = self.picks(_Entry(K01, "Edge1"), _Entry(K02, "Edge5"))
        unused = commands.pull_unused(picks, "K01", has_faces=False)
        self.assertEqual(unused, ["K02.Edge5"])
        self.assertIn("Fillet or Chamfer", commands.pull_unused_hint(picks, unused))

    def test_a_second_sketch_is_unused(self):
        """BUG-3966: Extrude of two sketches used one."""
        picks = self.picks(_Entry(_Obj("Sk1")), _Entry(_Obj("Sk2")))
        self.assertEqual(commands.pull_unused(picks, "Sk1", has_faces=False), ["Sk2"])

    def test_the_direction_edge_beside_faces_is_used(self):
        picks = self.picks(_Entry(K01, "Face6"), _Entry(K02, "Edge3"))
        self.assertEqual(commands.pull_unused(picks, "K01", has_faces=True), [])
        picks = self.picks(_Entry(K01, "Face6"), _Entry(K02, "Face1"))
        self.assertEqual(commands.pull_unused(picks, "K01", has_faces=True), ["K02.Face1"])


class ExtendRefusalIsShown(unittest.TestCase):
    def test_the_target_line_quotes_the_refusal(self):
        """BUG-3951: armed first, the Ctrl-pick refusal showed in the status while the form committed K02."""
        self.assertEqual(options_host.retarget_note("Pull: K14_step.Face1 is not used; why.", "Pull"),
                         "Pull: K14_step.Face1 is not used; why. Still on this target.")
        self.assertIn("not a valid target for Pull", options_host.retarget_note("", "Pull"))


class PullOnSeveralBodies(unittest.TestCase):
    """BUG-3951: K02 Face1 + K14 Face1 was refused pre-selected, yet armed first the form committed K02 only. Both
    routes now open one form that pulls every body (the Ctrl+click re-runs Pull on the larger selection)."""

    K14 = _Obj("K14", "K14_step")

    def test_faces_on_two_bodies_are_all_targets(self):
        many = commands.pull_many_faces([_Entry(K02, "Face1"), _Entry(self.K14, "Face1")])
        self.assertEqual([(obj.Name, faces) for obj, faces in many], [("K02", [1]), ("K14", [1])])
        many = commands.pull_many_faces([_Entry(K01, "Face6"), _Entry(K02, "Face1"), _Entry(K01, "Face2")])
        self.assertEqual([(obj.Name, faces) for obj, faces in many], [("K01", [6, 2]), ("K02", [1])])

    def test_one_body_edges_or_sketches_keep_the_one_body_pull(self):
        self.assertEqual(commands.pull_many_faces([_Entry(K01, "Face6", "Face2")]), [])
        self.assertEqual(commands.pull_many_faces([_Entry(K01, "Face6"), _Entry(K02, "Edge3")]), [])  # direction
        self.assertEqual(commands.pull_many_faces([_Entry(K01, "Face6"), _Entry(K02)]), [])
        sketch = _Obj("Sk")
        sketch.TypeId = "Sketcher::SketchObject"
        self.assertEqual(commands.pull_many_faces([_Entry(K01, "Face6"), _Entry(sketch, "Face1")]), [])

    def test_each_body_moves_by_the_distance(self):
        out = commands.pull_many_requests([("K02", [1], ["Cylinder"]), ("K14", [1], ["Cylinder"]),
                                           ("K01", [6], ["Plane"]), ("K05", [7], ["BSplineSurface"])], 3.0)
        self.assertEqual(out, [
            ("DIRECT.PULL.CYLINDRICAL", {"base": "K02", "faces": [1], "distance": 3.0}),
            ("DIRECT.PULL.CYLINDRICAL", {"base": "K14", "faces": [1], "distance": 3.0}),
            ("DIRECT.PULL.PLANAR", {"base": "K01", "faces": [6], "distance": 3.0}),
            ("DIRECT.OFFSET.FACE", {"base": "K05", "faces": [7], "distance": 3.0})])

    def test_pull_takes_several_bodies_before_the_one_body_refusal(self):
        source = Path(commands.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
        body = source[source.index("class Pull(_FaceCommand):"):source.index("\ndef coaxial_walls(")]
        self.assertLess(body.index("many = pull_many_faces(selected)"), body.index("unused = pull_unused("))
        self.assertIn("invoke_each(pull_many_requests(targets", body)


class ShellOnSeveralBodies(unittest.TestCase):
    def test_every_body_is_shelled_with_the_same_wall(self):
        """BUG-3963: Shell on K01 Face6 + r90 Face6 listed only K01 in 'Faces to open'."""
        out = commands.shell_requests([(K01, [6]), (K02, [6])], {"thickness": 2, "direction": "Inward"})
        self.assertEqual(out, [("DIRECT.SHELL", {"base": "K01", "faces": [6], "thickness": 2, "inward": True}),
                               ("DIRECT.SHELL", {"base": "K02", "faces": [6], "thickness": 2, "inward": True})])
        self.assertEqual(commands.shell_requests([(K01, [6])], {"thickness": 2, "direction": "Outward"})[0][0],
                         "CAD.SHELL")

    def test_shell_armed_first_opens_its_form_on_a_pick(self):
        """BUG-3964: armed first, the face picks gave no panel."""
        self.assertTrue(toolmode.opens_form("FoamCAD_Shell"))


class _Edge:
    def __init__(self, key):
        self.key = key

    def isSame(self, other):
        return self.key == other.key


class FilletFacePick(unittest.TestCase):
    """BUG-3614/3854: a face picked for Fillet opened at Full round and refused an ordinary face."""

    EDGES = [_Edge(k) for k in "abcdef"]
    SHAPE = types.SimpleNamespace(Edges=EDGES,
                                  Faces=[types.SimpleNamespace(Edges=[_Edge("a"), _Edge("b"), _Edge("c")]),
                                         types.SimpleNamespace(Edges=[_Edge("c"), _Edge("d")])],
                                  # BUG-4476: the shape's own edge map (index 0: not one of its edges)
                                  findSubShape=lambda some, edges=EDGES: [
                                      ("Edge", next((i for i, e in enumerate(edges, 1) if e.isSame(x)), 0))
                                      for x in some])

    def test_one_face_rounds_its_edges_at_one_radius(self):
        self.assertEqual(commands.fillet_opening(self.SHAPE, [], [1]), ([1, 2, 3], "Constant"))
        self.assertEqual(commands.face_edges(self.SHAPE, [1, 2]), [1, 2, 3, 4])

    def test_edges_and_two_faces_keep_their_modes(self):
        self.assertEqual(commands.fillet_opening(self.SHAPE, [5], []), ([5], "Constant"))
        self.assertEqual(commands.fillet_opening(self.SHAPE, [], [1, 2]), ([], "Face fillet"))
        self.assertEqual(commands.fillet_opening(self.SHAPE, [5], [], "K02.Edge1"), ([5], "Hold line"))


class CombineSaysHowToAddABody(unittest.TestCase):
    def test_the_panel_names_ctrl_click_in_the_tree(self):
        """BUG-3606/3676: a plain tree click replaced the base body and the panel gave no hint."""
        self.assertIn("Ctrl+click adds a body", commands_direct.COMBINE_ORDER_HINT)
        self.assertIn("Structure tree", commands_direct.COMBINE_ORDER_HINT)


class SweepSeed(unittest.TestCase):
    def test_two_profiles_then_a_path(self):
        """BUG-3967: pre-selected SkSP1, SkSP2, SkSPath put SkSP2 into Path and refused."""
        self.assertEqual(commands_surface.sweep_seed(["SkSP1", "SkSP2", "SkSPath"]), (["SkSP1", "SkSP2"], ["SkSPath"]))
        self.assertEqual(commands_surface.sweep_seed(["Sk", "Path.Edge1", "Path.Edge2"]),
                         (["Sk"], ["Path.Edge1", "Path.Edge2"]))
        self.assertEqual(commands_surface.sweep_seed(["Sk", "Path"]), (["Sk"], ["Path"]))
        self.assertEqual(commands_surface.sweep_seed(["Sk"]), (["Sk"], []))


if __name__ == "__main__":
    unittest.main()
