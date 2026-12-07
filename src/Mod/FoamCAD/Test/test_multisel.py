# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 4.2.1 (wave V, V5): the pure parts of the multi-object commands.

Offset Face, Fill, Fillet and Chamfer commit one operation per selected body as one CAD.BATCH;
Combine takes three or more bodies for Merge and Subtract. What the facade does with those
requests is in multisel_native_check.py; what the viewport does with them is in
viewport_multisel_gui_check.py.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, commands_direct  # noqa: E402
    from foamcad.agent.codec import OutputRef  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Obj:
    def __init__(self, name, solids=True):
        self.Name = name
        self.Label = name
        self.Shape = types.SimpleNamespace(Solids=[object()] if solids else [])


class _Entry:
    def __init__(self, obj, *subs):
        self.Object = obj
        self.SubElementNames = list(subs)


def _selection(*entries):
    return types.SimpleNamespace(
        Selection=types.SimpleNamespace(getSelectionEx=lambda *args: list(entries)))


class GroupByObject(unittest.TestCase):
    def test_faces_are_grouped_per_object_in_selection_order(self):
        a, b = _Obj("A"), _Obj("B")
        groups = commands._by_object([_Entry(a, "Face3", "Face1"), _Entry(b, "Face2")], "Face")
        self.assertEqual([(o.Name, f) for o, f in groups], [("A", [3, 1]), ("B", [2])])

    def test_an_object_without_that_kind_is_left_out(self):
        a, b = _Obj("A"), _Obj("B")
        groups = commands._by_object([_Entry(a, "Edge1"), _Entry(b, "Face2", "Edge4")], "Face")
        self.assertEqual([(o.Name, f) for o, f in groups], [("B", [2])])

    def test_the_same_object_twice_is_one_group_without_repeats(self):
        a = _Obj("A")
        groups = commands._by_object([_Entry(a, "Face1"), _Entry(a, "Face1", "Face2")], "Face")
        self.assertEqual([(o.Name, f) for o, f in groups], [("A", [1, 2])])

    def test_the_legacy_reader_still_sees_the_first_object_only(self):
        a, b = _Obj("A"), _Obj("B")
        with mock.patch.object(commands, "FoamGui", _selection(_Entry(a, "Face1"), _Entry(b, "Face2"))):
            self.assertEqual(commands._selected_faces(), (a, [1]))
            self.assertEqual([(o.Name, f) for o, f in commands._selected_faces_by_object()],
                             [("A", [1]), ("B", [2])])
            self.assertEqual([(o.Name, f) for o, f in commands._selected_edges_by_object()], [])


class SeveralSolidEdges(unittest.TestCase):
    command = types.SimpleNamespace(menu_text="Fillet")

    def targets(self, *entries):
        with mock.patch.object(commands, "FoamGui", _selection(*entries)), \
                mock.patch.object(commands, "user_error") as error:
            found = commands._solid_edges_by_object(self.command)
        return found, error

    def test_edges_on_two_solids_are_targets(self):
        (found, refused), error = self.targets(_Entry(_Obj("A"), "Edge1"), _Entry(_Obj("B"), "Edge2", "Edge3"))
        self.assertEqual(([(o.Name, e) for o, e in found], refused), ([("A", [1]), ("B", [2, 3])], False))
        error.assert_not_called()

    def test_one_object_is_not_a_several_body_pick(self):
        (found, refused), _ = self.targets(_Entry(_Obj("A"), "Edge1"))
        self.assertEqual((found, refused), ([], False))

    def test_a_curve_beside_the_solid_is_the_hold_line_not_a_second_target(self):
        (found, refused), _ = self.targets(_Entry(_Obj("A"), "Edge1"), _Entry(_Obj("Curve", solids=False), "Edge1"))
        self.assertEqual((found, refused), ([], False))

    def test_a_body_selected_whole_beside_the_edges_is_refused_with_a_message(self):
        (found, refused), error = self.targets(
            _Entry(_Obj("A"), "Edge1"), _Entry(_Obj("B"), "Edge2"), _Entry(_Obj("C")))
        self.assertEqual((found, refused), ([], True))
        self.assertIn("every selected body needs picked edges", error.call_args[0][0])


class OneStepPerTarget(unittest.TestCase):
    def test_steps_are_numbered_from_one_and_keep_their_parameters(self):
        steps = commands.batch_steps([("DIRECT.OFFSET.FACE", {"base": "A"}), ("DIRECT.OFFSET.FACE", {"base": "B"})])
        self.assertEqual([s["id"] for s in steps], ["s1", "s2"])
        self.assertEqual([s["params"]["base"] for s in steps], ["A", "B"])

    def test_one_target_runs_its_own_operation(self):
        seen = []
        commands.invoke_each([("DIRECT.OFFSET.FACE", {"base": "A", "faces": [1]})],
                             lambda op, **params: seen.append((op, params)))
        self.assertEqual(seen, [("DIRECT.OFFSET.FACE", {"base": "A", "faces": [1]})])

    def test_several_targets_are_one_batch(self):
        seen = []
        commands.invoke_each([("DIRECT.OFFSET.FACE", {"base": "A"}), ("DIRECT.OFFSET.FACE", {"base": "B"})],
                             lambda op, **params: seen.append((op, params)))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "CAD.BATCH")
        self.assertEqual([s["operation"] for s in seen[0][1]["steps"]], ["DIRECT.OFFSET.FACE"] * 2)


class CombineSeveralBodies(unittest.TestCase):
    BASE = {"operation": "Merge", "refine": True, "merge_gap": 0.0, "body_merge": False}

    def request(self, tools, **values):
        return commands_direct.combine_requests(dict(self.BASE, **values), "A", tools)

    def test_one_tool_is_the_unchanged_two_body_request(self):
        values = dict(self.BASE, swap=False)
        self.assertEqual(commands_direct.combine_requests(values, "A", ["B"]),
                         [commands_direct.combine_request(values, "A", "B")])

    def test_merge_of_three_bodies_is_one_multi_tool_operation(self):
        (operation, params), = self.request(["B", "C"])
        self.assertEqual(operation, "DIRECT.COMBINE.MERGE")
        self.assertEqual((params["base"], params["tools"]), ("A", ["B", "C"]))

    def test_merge_as_partdesign_body_takes_the_whole_list(self):
        (operation, params), = self.request(["B", "C", "D"], body_merge=True)
        self.assertEqual((operation, params["tools"], params["type"]), ("CAD.BODY.MERGE", ["B", "C", "D"], "fuse"))

    def test_subtract_is_a_chain_of_two_body_cuts_each_cutting_the_previous_result(self):
        chain = self.request(["B", "C", "D"], operation="Subtract")
        self.assertEqual([op for op, _ in chain], ["DIRECT.COMBINE.SUBTRACT"] * 3)
        self.assertEqual([(p["base"], p["tool"]) for _, p in chain],
                         [("A", "B"), (OutputRef("s1"), "C"), (OutputRef("s2"), "D")])

    def test_subtract_as_partdesign_body_is_one_cut_of_the_whole_list(self):
        (operation, params), = self.request(["B", "C"], operation="Subtract", body_merge=True)
        self.assertEqual((operation, params["type"], params["tools"]), ("CAD.BODY.MERGE", "cut", ["B", "C"]))

    def test_intersect_of_three_or_more_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Intersect of three or more"):
            self.request(["B", "C"], operation="Intersect")

    def test_the_panel_for_three_bodies_offers_merge_and_subtract_and_lists_the_tools(self):
        fields = {f.name: f for f in commands_direct.combine_fields("Merge", True, False, ["B", "C"])}
        self.assertEqual(fields["operation"].choices, ("Merge", "Subtract"))
        self.assertEqual((fields["tools"].kind, fields["tools"].default), ("pick", ("B", "C")))
        self.assertFalse({"swap", "keep_overlap", "keep_first", "keep_second"} & set(fields))

    def test_the_panel_for_two_bodies_is_unchanged(self):
        names = [f.name for f in commands_direct.combine_fields("Merge", True, False, ["B"])]
        self.assertEqual(names, [f.name for f in commands_direct.combine_fields("Merge", True, False)])
        self.assertIn("swap", names)

    def test_opening_the_panel_on_three_bodies_shows_only_fields_it_built(self):
        # BUG-2569: Combine on three bodies raised KeyError 'keep_overlap': the Intersect region switches were
        # shown and hidden on a panel that never built them.
        from Gui import options_host

        built = {}

        def show_options(_title, _tool_id, fields, *_args, **_kwargs):
            names = {f.name for f in fields}
            built["names"] = names
            operation = mock.Mock()
            operation.currentText.return_value = "Merge"

            def show_field(name, visible):
                if name not in names:
                    raise KeyError(name)  # what options_host's show_field does for a row it did not build

            return types.SimpleNamespace(_foamcad_fields={"operation": (operation,)}, _foamcad_show_field=show_field)

        def body(name):
            return types.SimpleNamespace(Name=name, TypeId="Part::Box", getParentGeoFeatureGroup=lambda: None)

        params = mock.Mock()
        params.GetBool.return_value = True
        for tools in (["B", "C"], ["B"]):
            command = types.SimpleNamespace(preset="Merge", _selected=lambda t=tools: [body("A")] + [body(n) for n in t])
            with mock.patch.object(options_host, "show_options", show_options),                     mock.patch.object(commands_direct.FoamApp, "ParamGet", create=True, return_value=params):
                commands_direct._activate_combine(command)
            self.assertEqual("keep_overlap" in built["names"], len(tools) == 1)

    def test_tool_names_accept_names_and_labels_and_drop_repeats(self):
        known = {"B": "B", "Box": "B", "C": "C", "A": "A"}
        self.assertEqual(commands_direct.parse_tool_names("Box; C, B", "A", known), ["B", "C"])

    def test_tool_names_refuse_the_base_an_unknown_name_and_an_empty_list(self):
        known = {"A": "A", "B": "B"}
        for text, message in (("A", "base body"), ("Nope", "not an object"), (" , ", "at least one")):
            with self.assertRaisesRegex(ValueError, message):
                commands_direct.parse_tool_names(text, "A", known)


class CombineSelectionRule(unittest.TestCase):
    def selected(self, command, count):
        objects = [_Obj(n) for n in "ABCD"[:count]]
        fake = types.SimpleNamespace(Selection=types.SimpleNamespace(getSelection=lambda: objects))
        with mock.patch.object(commands, "FoamGui", fake), \
                mock.patch.object(commands, "user_error") as error:
            return command._selected(), error

    def test_merge_and_subtract_take_two_or_more_bodies(self):
        for command in (commands_direct.CombineMerge(), commands_direct.CombineSubtract()):
            self.assertEqual(len(self.selected(command, 3)[0]), 3)
            self.assertEqual(len(self.selected(command, 2)[0]), 2)

    def test_intersect_takes_exactly_two_and_says_so_for_three(self):
        command = commands_direct.CombineIntersect()
        self.assertEqual(len(self.selected(command, 2)[0]), 2)
        found, error = self.selected(command, 3)
        self.assertIsNone(found)
        self.assertIn("the tool body (3 selected)", error.call_args[0][0])

    def test_one_body_is_refused(self):
        found, error = self.selected(commands_direct.CombineMerge(), 1)
        self.assertIsNone(found)
        error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
