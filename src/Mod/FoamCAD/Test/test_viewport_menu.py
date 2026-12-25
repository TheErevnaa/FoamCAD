# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 wave V (V2): the viewport right-click target rule and menu table.

Pure CPython. `context_target` is section 3.1 (filter first, then containment,
then replace-or-keep; Q1, Q9), `menu_model` is sections 3.2, 3.4, 3.5, 3.6 and
4.3. Every row of those sections has a case here, written before the module.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

from test_toolmode import _registered_commands  # noqa: E402

import viewport_menu as vm  # noqa: E402
from viewport_menu import Pick, context_target, labels, menu_model  # noqa: E402

D = "Doc"


def face(obj, n, label=None, path=""):
    return Pick(D, obj, "%sFace%d" % (path, n), "Part::Feature", label or obj)


def edge(obj, n, label=None):
    return Pick(D, obj, "Edge%d" % n, "Part::Feature", label or obj)


def vertex(obj, n):
    return Pick(D, obj, "Vertex%d" % n, "Part::Feature", obj)


def body(obj, label=None):
    return Pick(D, obj, "", "Part::Feature", label or obj)


def link(obj, label=None):
    return Pick(D, obj, "", "App::Link", label or obj)


def find(rows, label):
    for row in rows:
        if row.label == label:
            return row
        hit = find(row.children, label) if row.children else None
        if hit is not None:
            return hit
    return None


def model(selection, state=None):
    selection = tuple(selection)
    return menu_model(selection, vm.scope_of(selection), state)


class TestContextTargetRows(unittest.TestCase):
    """Section 3.1, one case per row."""

    def test_no_hit_keeps_the_selection(self):
        sel = (face("Box", 1),)
        new, scope, prompt = context_target(sel, None)
        self.assertEqual((new, scope, prompt), (sel, "Face", ""))

    def test_no_hit_and_no_selection_is_empty_space(self):
        self.assertEqual(context_target((), None), ((), "Empty", ""))

    def test_hit_outside_an_empty_selection_replaces(self):
        new, scope, _ = context_target((), face("Box", 2))
        self.assertEqual((new, scope), ((face("Box", 2),), "Face"))

    def test_hit_on_another_face_replaces_the_selection(self):
        new, scope, _ = context_target((face("Box", 1),), face("Box", 2))
        self.assertEqual((new, scope), ((face("Box", 2),), "Face"))

    def test_hit_on_another_body_replaces_the_selection(self):
        new, _, _ = context_target((face("Box", 1),), face("Cyl", 1))
        self.assertEqual(new, (face("Cyl", 1),))

    def test_same_subelement_keeps_the_whole_selection(self):
        sel = (face("Box", 1), face("Box", 2))
        self.assertEqual(context_target(sel, face("Box", 2))[0], sel)

    def test_face_of_a_selected_body_keeps_the_body(self):
        sel = (body("Box"),)
        new, scope, _ = context_target(sel, face("Box", 3))
        self.assertEqual((new, scope), (sel, "Body"))

    def test_face_of_one_of_two_selected_bodies_keeps_both(self):
        sel = (body("Box"), body("Cyl"))
        self.assertEqual(context_target(sel, face("Cyl", 2))[0], sel)

    def test_face_of_a_third_body_replaces_two_selected_bodies(self):
        sel = (body("Box"), body("Cyl"))
        self.assertEqual(context_target(sel, face("Cone", 1))[0], (face("Cone", 1),))

    def test_face_inside_a_selected_component_keeps_the_component(self):
        sel = (Pick(D, "Asm", "Link.", "App::Link", "Link"),)
        hit = Pick(D, "Asm", "Link.Face3", "Part::Feature", "Link")
        self.assertEqual(context_target(sel, hit)[0], sel)

    def test_face_in_another_occurrence_is_not_contained(self):
        sel = (Pick(D, "Asm", "Link.", "App::Link", "Link"),)
        hit = Pick(D, "Asm", "Link001.Face3", "Part::Feature", "Link001")
        self.assertEqual(context_target(sel, hit)[0], (hit,))

    def test_same_object_name_in_another_document_is_not_contained(self):
        other = Pick("Other", "Box", "", "Part::Feature", "Box")
        self.assertEqual(context_target((other,), face("Box", 1))[0], (face("Box", 1),))

    def test_an_armed_tool_changes_nothing(self):
        sel = (face("Box", 1),)
        new, scope, prompt = context_target(sel, face("Cyl", 1), "Smart", armed=True)
        self.assertEqual((new, scope, prompt), (sel, "Armed", ""))


class TestFilterFirst(unittest.TestCase):
    """The filter is applied before containment (Q1 order, Q9)."""

    def test_face_filter_rejects_an_edge_and_keeps_the_selection(self):
        sel = (face("Box", 1),)
        new, scope, prompt = context_target(sel, edge("Cyl", 2), "Face")
        self.assertEqual((new, scope), (sel, "Face"))
        self.assertEqual(prompt, "Selection filter Face rejected Cyl.Edge2")

    def test_rejection_with_no_selection_leaves_empty_space(self):
        new, scope, prompt = context_target((), vertex("Box", 1), "Face+Edge")
        self.assertEqual((new, scope), ((), "Empty"))
        self.assertIn("rejected Box.Vertex1", prompt)

    def test_multi_filter_accepts_each_listed_kind(self):
        new, _, prompt = context_target((), edge("Box", 1), "Face+Edge")
        self.assertEqual((new, prompt), ((edge("Box", 1),), ""))

    def test_body_filter_promotes_a_face_to_its_body(self):
        new, scope, prompt = context_target((), face("Box", 3), "Body")
        self.assertEqual((new, scope), ((body("Box"),), "Body"))
        self.assertEqual(prompt, "Body filter: selected Box")

    def test_body_filter_promotion_is_then_tested_for_containment(self):
        sel = (body("Box"), body("Cyl"))
        new, _, _ = context_target(sel, face("Cyl", 4), "Body")
        self.assertEqual(new, sel)

    def test_body_filter_promoted_hit_outside_replaces(self):
        new, _, _ = context_target((body("Box"),), face("Cyl", 4), "Body")
        self.assertEqual(new, (body("Cyl"),))

    def test_component_filter_promotes_to_the_owning_component(self):
        hit = Pick(D, "Asm", "Link.Face3", "Part::Feature", "Asm")
        new, scope, prompt = context_target((), hit, "Component")
        self.assertEqual(new[0].subname, "Link.")
        self.assertEqual(scope, "Component")
        self.assertTrue(prompt.startswith("Component filter"))

    def test_component_filter_rejects_a_face_of_a_plain_body(self):
        sel = (body("Box"),)
        new, _, prompt = context_target(sel, face("Cyl", 1), "Component")
        self.assertEqual(new, sel)
        self.assertIn("rejected Cyl.Face1", prompt)

    def test_body_filter_keeps_a_whole_object_hit(self):
        new, _, _ = context_target((), body("Box"), "Body")
        self.assertEqual(new, (body("Box"),))

    def test_face_filter_rejects_a_whole_object_hit(self):
        sel = (face("Box", 1),)
        new, _, prompt = context_target(sel, body("Cyl"), "Face")
        self.assertEqual(new, sel)
        self.assertIn("rejected Cyl", prompt)


class TestKindsAndTitles(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(vm.kind_of_item(face("A", 1)), "Face")
        self.assertEqual(vm.kind_of_item(edge("A", 1)), "Edge")
        self.assertEqual(vm.kind_of_item(vertex("A", 1)), "Vertex")
        self.assertEqual(vm.kind_of_item(body("A")), "Body")
        self.assertEqual(vm.kind_of_item(link("L")), "Component")
        self.assertEqual(vm.kind_of_item(Pick(D, "A", "Link.", "App::Link")), "Component")
        self.assertEqual(vm.kind_of_item(Pick(D, "A", "Link.Face2")), "Face")

    def test_scope(self):
        self.assertEqual(vm.scope_of(()), "Empty")
        self.assertEqual(vm.scope_of((face("A", 1), face("A", 2))), "Face")
        self.assertEqual(vm.scope_of((face("A", 1), edge("A", 1))), "Mixed")

    def test_picks_from_entries(self):
        class O:
            Name, Label, TypeId = "Box", "Box", "Part::Feature"
            Document = type("D", (), {"Name": D})()

        class E:
            Object = O()
            SubElementNames = ("Face1", "Face2")

        class W:
            Object = O()
            SubElementNames = ()

        self.assertEqual(vm.picks_from_entries([E()]),
                         (Pick(D, "Box", "Face1", "Part::Feature", "Box", False),
                          Pick(D, "Box", "Face2", "Part::Feature", "Box", False)))
        self.assertEqual(vm.picks_from_entries([W()])[0].subname, "")

    def test_titles(self):
        t = vm.title_of
        self.assertEqual(t((face("Box", 1),), "Face"), "Face: Box")
        self.assertEqual(t((face("Box", 1), face("Box", 2), face("Box", 3)), "Face"), "3 faces — Box")
        self.assertEqual(t((face("Box", 1), face("Cyl", 1)), "Face"), "Faces on 2 bodies")
        self.assertEqual(t((edge("Box", 1), edge("Cyl", 1)), "Edge"), "Edges on 2 bodies")
        self.assertEqual(t((body("A"), body("B")), "Body"), "2 bodies")
        self.assertEqual(t((face("Box", 1), edge("Box", 1)), "Mixed"), "2 selected — Mixed selection")


class TestRegionRows(unittest.TestCase):
    """A6-30: naming and prepare tools are on the right-click of a face or a body."""

    def submenu(self, selection, state=None):
        rows = [r for r in model(selection, state) if r.label == "Regions and Prepare"]
        return [c.label for c in rows[0].children] if rows else None

    def test_a_face_offers_name_surface_and_protect(self):
        self.assertEqual(self.submenu([face("Box", 1)]), ["Name Surface", "Protect Faces", "Regions list"])

    def test_a_body_offers_name_volume_and_prepare(self):
        self.assertEqual(self.submenu([body("Box")]),
                         ["Name Volume", "Auto-Prep", "Cap Openings", "Regions list"])

    def test_inactive_commands_are_left_out_and_an_empty_submenu_is_dropped(self):
        self.assertEqual(self.submenu([face("Box", 1)], {"active": {"FoamCAD_NameSurface"}}), ["Name Surface"])
        self.assertIsNone(self.submenu([face("Box", 1)], {"active": set()}))

    def test_edges_get_no_region_rows(self):
        self.assertIsNone(self.submenu([edge("Box", 1)]))


class TestOperationRows(unittest.TestCase):
    """Section 3.2 (Q6a): a row only where the command acts on every item."""

    def ops(self, selection, state=None):
        rows = model(selection, state)
        return [r.label for r in rows[1:] if r.key.startswith(("FoamCAD_Pull", "FoamCAD_Offset", "FoamCAD_Fill",
                                                               "FoamCAD_Direct", "FoamCAD_Fillet", "FoamCAD_Chamfer",
                                                               "FoamCAD_Measure", "FoamCAD_MoveFace",
                                                               "FoamCAD_SelectTangent"))]

    def test_one_face_keeps_today_s_row(self):
        self.assertEqual(self.ops([face("Box", 1)]),
                         ["Pull", "Move", "Offset", "Fill", "Tangent", "Measure"])

    def test_n_faces_of_one_body(self):
        self.assertEqual(self.ops([face("Box", 1), face("Box", 2)]),
                         ["Pull", "Offset", "Fill", "Measure"])

    def test_faces_on_two_bodies_only_measure_by_default(self):
        self.assertEqual(self.ops([face("Box", 1), face("Cyl", 1)]), ["Measure"])

    def test_faces_on_two_bodies_gain_only_the_rows_v5_built(self):
        rows = self.ops([face("Box", 1), face("Cyl", 1)], {"multisel": {"faces_offset"}})
        self.assertEqual(rows, ["Offset", "Measure"])
        rows = self.ops([face("Box", 1), face("Cyl", 1)], {"multisel": {"faces_offset", "faces_fill"}})
        self.assertEqual(rows, ["Offset", "Fill", "Measure"])

    def test_one_edge(self):
        self.assertEqual(self.ops([edge("Box", 1)]), ["Round", "Chamfer", "Tangent", "Measure"])

    def test_n_edges_of_one_body(self):
        self.assertEqual(self.ops([edge("Box", 1), edge("Box", 2)]), ["Round", "Chamfer", "Measure"])

    def test_edges_on_two_bodies(self):
        self.assertEqual(self.ops([edge("Box", 1), edge("Cyl", 1)]), ["Measure"])
        self.assertEqual(self.ops([edge("Box", 1), edge("Cyl", 1)], {"multisel": {"edges_round"}}),
                         ["Round", "Measure"])

    def test_vertices_measure_only(self):
        self.assertEqual(self.ops([vertex("Box", 1), vertex("Box", 2)]), ["Measure"])

    def test_one_body(self):
        self.assertEqual(self.ops([body("Box")]), ["Move", "Subtract", "Split", "Measure"])

    def test_two_bodies_combine(self):
        self.assertEqual(self.ops([body("A"), body("B")]), ["Combine"])

    def test_three_bodies_combine_only_when_merge_is_built(self):
        three = [body("A"), body("B"), body("C")]
        self.assertEqual(self.ops(three), [])
        self.assertEqual(self.ops(three, {"multisel": {"merge_n"}}), ["Combine"])
        self.assertEqual(self.ops(three, {"multisel": {"merge_n", "subtract_n"}}), ["Combine", "Subtract"])

    def test_intersect_is_never_offered_for_three_bodies(self):
        # V5 measured the chained result differing from one boolean: the row is absent by design.
        rows = labels(model([body("A"), body("B"), body("C")], {"multisel": set(vm.MULTISEL_KEYS)}))
        self.assertNotIn("Intersect", rows)

    def test_multi_body_rows_name_the_commands_v5_changed(self):
        rows = model([edge("Box", 1), edge("Cyl", 1)], {"multisel": set(vm.MULTISEL_KEYS)})
        self.assertEqual(find(rows, "Round").key, "FoamCAD_Fillet")
        self.assertEqual(find(rows, "Chamfer").key, "FoamCAD_Chamfer")
        rows = model([face("Box", 1), face("Cyl", 1)], {"multisel": set(vm.MULTISEL_KEYS)})
        self.assertEqual(find(rows, "Offset").key, "FoamCAD_OffsetFace")
        self.assertEqual(find(rows, "Fill").key, "FoamCAD_Fill")
        self.assertIsNone(find(rows, "Pull"))

    def test_mixed_kinds_measure_only(self):
        self.assertEqual(self.ops([face("Box", 1), edge("Box", 1)]), ["Measure"])
        self.assertEqual(self.ops([body("Box"), face("Cyl", 1)]), ["Measure"])

    def test_no_operation_row_is_shown_for_an_item_set_the_command_ignores(self):
        # Pull never appears for faces on two bodies: _selected_faces reads selection[0] only.
        rows = model([face("Box", 1), face("Cyl", 1)])
        self.assertIsNone(find(rows, "Pull"))
        self.assertIsNone(find(model([face("Box", 1), edge("Box", 1)]), "Round"))

    def test_every_command_key_is_registered(self):
        registered = _registered_commands()
        samples = [(), (face("A", 1),), (face("A", 1), face("A", 2)), (face("A", 1), face("B", 1)),
                   (edge("A", 1),), (edge("A", 1), edge("A", 2)), (vertex("A", 1),), (body("A"),),
                   (body("A"), body("B")), (link("L"),), (face("A", 1), edge("A", 1))]
        state = {"candidates": 2, "any_hidden": True, "isolated": True, "assembly_isolated": True,
                 "repeat": ("FoamCAD_Pull", "Pull"), "focus_active": True, "features": {"hide_faces"},
                 "multisel": set(vm.MULTISEL_KEYS)}
        # Commands registered in other modules or by FoamCAD itself.
        stock = lambda key: key.startswith("Std_")  # noqa: E731
        seen = 0

        def walk(rows):
            nonlocal seen
            for row in rows:
                if row.key in ("-", "title", "submenu") or row.key.startswith("@") or stock(row.key):
                    walk(row.children)
                    continue
                seen += 1
                self.assertIn(row.key, set(registered) | {"FoamCAD_ShowHidden", "FoamCAD_InvertVisibility"}, row)
                walk(row.children)

        for sel in samples:
            walk(model(sel, state))
        self.assertGreater(seen, 40)


class TestSelectSubmenu(unittest.TestCase):
    """Section 3.4."""

    def select(self, selection):
        return [r.label for r in find(model(selection), "Select").children]

    def test_face(self):
        self.assertEqual(self.select([face("Box", 1)]),
                         ["Body", "Tangent", "Adjacent", "Coplanar", "Same Radius", "Holes", "By Size",
                          "By Colour", "Select All", "Clear"])

    def test_edge(self):
        self.assertEqual(self.select([edge("Box", 1)]),
                         ["Body", "Edge Loop", "Edge Ring", "Tangent", "Select All", "Clear"])

    def test_body_has_only_the_generic_entries(self):
        self.assertEqual(self.select([body("Box")]), ["Select All", "Clear"])

    def test_multi_face_selection_still_offers_selection_tools(self):
        self.assertIn("Coplanar", self.select([face("A", 1), face("B", 1)]))

    def test_every_entry_is_selection_only(self):
        # No Select entry may name a modelling command.
        for sel in ([face("A", 1)], [edge("A", 1)], [body("A")]):
            for row in find(model(sel), "Select").children:
                self.assertTrue(row.key.startswith(("FoamCAD_Select", "@")), row)


class TestHonestHideAndDelete(unittest.TestCase):
    """Sections 3.5 and 3.6."""

    def test_subelement_selection_says_body(self):
        for sel in ([face("Box", 1), face("Box", 2)], [edge("Box", 1)], [vertex("Box", 1)]):
            text = labels(model(sel))
            self.assertIn("Hide body", text)
            self.assertIn("Isolate body", text)
            self.assertIn("Show body", text)
            self.assertNotIn("Hide", [t for t in text])

    def test_whole_object_selection_keeps_plain_labels(self):
        text = labels(model([body("Box")]))
        self.assertIn("Hide", text)
        self.assertIn("Isolate", text)
        self.assertNotIn("Hide body", text)

    def test_the_hide_row_runs_the_body_command(self):
        self.assertEqual(find(model([face("Box", 1)]), "Hide body").key, "FoamCAD_HideSelection")

    def test_delete_on_faces_of_one_body_is_labelled_heal(self):
        self.assertEqual(find(model([face("Box", 1), face("Box", 2)]), "Delete face (heal)").key,
                         "FoamCAD_Delete")
        self.assertIsNone(find(model([face("Box", 1)]), "Delete"))

    def test_delete_is_absent_for_edges_and_vertices(self):
        for sel in ([edge("Box", 1)], [vertex("Box", 1)], [edge("Box", 1), edge("Box", 2)]):
            text = labels(model(sel))
            self.assertNotIn("Delete", text)
            self.assertNotIn("Delete face (heal)", text)

    def test_delete_is_absent_on_mixed_and_cross_body_faces(self):
        for sel in ([face("Box", 1), edge("Box", 1)], [body("Box"), face("Cyl", 1)],
                    [face("Box", 1), face("Cyl", 1)]):
            self.assertIsNone(find(model(sel), "Delete"))
            self.assertIsNone(find(model(sel), "Delete face (heal)"))

    def test_delete_on_whole_objects(self):
        self.assertEqual(find(model([body("Box")]), "Delete").key, "FoamCAD_Delete")
        self.assertEqual(find(model([body("A"), body("B")]), "Delete").key, "FoamCAD_Delete")


class TestFaceBodyAndEmptyRows(unittest.TestCase):
    """Section 4.3."""

    def test_face_rows(self):
        rows = model([face("Box", 1)])
        for label in ("Look at", "Sketch on face", "Plane from face", "Section view"):
            self.assertIsNotNone(find(rows, label), label)

    def test_plane_from_face_is_face_seeded(self):
        # BUG-1252: not the bare generic Datum command.
        self.assertEqual(find(model([face("Box", 1)]), "Plane from face").key, "@plane_from_face")

    def test_focus_rows_follow_the_selection(self):
        rows = model([face("Box", 1), face("Cyl", 1)])
        self.assertEqual(find(rows, "Focus on faces").key, "FoamCAD_FocusFaces")
        # Faces on two parts: "hide the rest of this part" is ambiguous, so it is absent.
        self.assertIsNone(find(rows, "Hide other faces of this part"))
        one = model([face("Box", 1), face("Box", 2)])
        self.assertEqual(find(one, "Hide other faces of this part").key, "FoamCAD_FocusOtherFaces")
        self.assertIsNone(find(one, "Focus on faces (hide others)"))
        # "Focus on faces" already hides the others; there is no separate hide-others row.
        self.assertIsNone(find(model([face("Box", 1)], {"features": {"hide_faces"}}),
                               "Focus on faces (hide others)"))
        self.assertIsNone(find(model([body("Box")]), "Focus on faces"))

    def test_exit_focus_only_while_focused(self):
        self.assertIsNone(find(model([body("A")]), "Exit focus"))
        self.assertEqual(find(model([body("A")], {"focus_active": True}), "Exit focus").key, "FoamCAD_ExitFocus")
        self.assertIsNotNone(find(model([], {"focus_active": True}), "Exit focus"))

    def test_sketch_row_needs_a_planar_face(self):
        self.assertIsNone(find(model([face("Box", 1)], {"planar_face": False}), "Sketch on face"))

    def test_several_faces_keep_look_at_only(self):
        rows = model([face("Box", 1), face("Box", 2)])
        self.assertIsNotNone(find(rows, "Look at"))
        self.assertIsNone(find(rows, "Sketch on face"))

    def test_rows_hide_when_the_command_is_not_active(self):
        rows = model([face("Box", 1)], {"active": {"FoamCAD_Pull"}})
        self.assertIsNotNone(find(rows, "Pull"))
        self.assertIsNone(find(rows, "Look at"))
        self.assertIsNone(find(rows, "Offset"))

    def test_body_rows(self):
        rows = model([body("Box")])
        for label in ("Copy", "Rename…", "Make Component", "Edit feature", "Suppress", "Go to tree"):
            self.assertIsNotNone(find(rows, label), label)
        self.assertIsNone(find(model([body("Box")], {"can_edit_feature": False}), "Edit feature"))

    def test_at_actions_survive_a_runtime_active_set(self):
        # runtime_state only probes registered commands; "@" viewport actions have none.
        active = {"FoamCAD_SelectAll", "Std_SelectVisibleObjects", "FoamCAD_ShowAll"}
        rows = model([], {"active": active})
        self.assertIsNotNone(find(rows, "Invert selection"))
        self.assertIsNotNone(find(rows, "Display style"))
        self.assertIsNotNone(find(model([face("A", 1)], {"active": active}), "Clear selection"))

    def test_several_bodies_offer_only_commands_that_act_on_all_of_them(self):
        rows = labels(model([body("A"), body("B")]))
        self.assertIn("Copy", rows)
        for single_only in ("Rename…", "Make Component", "Edit feature", "Suppress"):
            self.assertNotIn(single_only, rows)
        self.assertNotIn("Rename…", labels(model([link("L"), link("M")])))

    def test_empty_space_rows(self):
        rows = model([], {"any_hidden": False})
        text = labels(rows)
        for label in ("Select All", "Select visible", "Invert selection", "Display style", "Section view",
                      "Named views…", "View", "Find command…"):
            self.assertIn(label, text)
        self.assertNotIn("Show all", text)
        self.assertNotIn("Title", text)
        style = find(rows, "Display style")
        self.assertEqual(len(style.children), 7)

    def test_show_all_when_something_is_hidden(self):
        rows = model([], {"any_hidden": True})
        self.assertIsNotNone(find(rows, "Show all"))
        self.assertIsNotNone(find(rows, "Show hidden…"))
        rows = model([], {"any_hidden": True, "active": {"FoamCAD_ShowAll"}})
        self.assertIsNone(find(rows, "Show hidden…"))

    def test_invert_visibility_is_an_empty_space_row(self):
        self.assertIsNotNone(find(model([]), "Invert visibility"))
        self.assertIsNone(find(model([body("A")]), "Invert visibility"))
        self.assertIsNone(find(model([], {"active": {"FoamCAD_ShowAll"}}), "Invert visibility"))

    def test_isolation_exits_only_while_isolated(self):
        self.assertIsNone(find(model([body("A")]), "Exit isolation"))
        self.assertIsNotNone(find(model([body("A")], {"isolated": True}), "Exit isolation"))
        self.assertIsNotNone(find(model([], {"assembly_isolated": True}), "Exit assembly isolation"))

    def test_select_through_marker(self):
        self.assertIsNone(find(model([face("Box", 1)]), "Select through"))
        self.assertIsNotNone(find(model([face("Box", 1)], {"candidates": 3}), "Select through"))
        self.assertIsNotNone(find(model([], {"candidates": 2}), "Select through"))

    def test_component_rows(self):
        rows = model([link("L")])
        self.assertIsNotNone(find(rows, "Isolate occurrence"))
        self.assertIsNotNone(find(rows, "Select component"))

    def test_armed_scope_has_no_rows(self):
        self.assertEqual(menu_model((face("Box", 1),), "Armed", {}), [])

    def test_title_is_a_disabled_first_row(self):
        first = model([face("Box", 1), face("Box", 2)])[0]
        self.assertEqual((first.label, first.key, first.enabled), ("2 faces — Box", "title", False))


class TestHideFaces(unittest.TestCase):
    """F3 rows (gate G-FH passed); per-face transparency failed G-FT and has no row."""

    FEATURE = {"features": {"hide_faces"}, "hidden_face_owners": {"Box"}}

    def test_rows_need_the_feature_flag(self):
        self.assertIsNone(find(model([face("Box", 1)]), "Hide faces"))
        self.assertIsNone(find(model([face("Box", 1)], {"hidden_face_owners": {"Box"}}), "Show hidden faces"))
        rows = model([face("Box", 1)], self.FEATURE)
        self.assertEqual(find(rows, "Hide faces").key, "@hide_faces")
        self.assertEqual(find(rows, "Show hidden faces").key, "@show_faces")

    def test_show_row_only_for_bodies_with_hidden_faces(self):
        rows = model([face("Cyl", 1)], self.FEATURE)
        self.assertIsNotNone(find(rows, "Hide faces"))
        self.assertIsNone(find(rows, "Show hidden faces"))

    def test_body_scope_offers_show_but_not_hide(self):
        rows = model([body("Box")], self.FEATURE)
        self.assertIsNone(find(rows, "Hide faces"))
        self.assertIsNotNone(find(rows, "Show hidden faces"))

    def test_edges_offer_neither(self):
        rows = model([edge("Box", 1)], self.FEATURE)
        self.assertIsNone(find(rows, "Hide faces"))

    def test_no_transparency_rows(self):
        self.assertIsNone(find(model([face("Box", 1)], {"features": {"transparency", "hide_faces"}}), "Make transparent"))

    def test_hide_targets_group_per_body(self):
        picks = [face("Box", 3), face("Box", 1), face("Box", 3), face("Cyl", 2), edge("Box", 1)]
        self.assertEqual(vm.hide_targets(picks), [{"object": "Box", "faces": [1, 3]}, {"object": "Cyl", "faces": [2]}])

    def test_link_path_faces_are_skipped(self):
        self.assertEqual(vm.hide_targets([face("Asm", 1, path="Lnk.")]), [])

    def test_show_targets_name_whole_bodies(self):
        picks = [face("Box", 1), face("Box", 2), face("Cyl", 1), body("Plate")]
        self.assertEqual(vm.show_targets(picks, {"Box", "Plate"}), [{"object": "Box"}, {"object": "Plate"}])


class TestRotationCentre(unittest.TestCase):
    """BUG-1250: a vertex pins the orbit pivot; a pinned pivot offers a reset row."""

    def test_single_vertex_offers_set_rotation_centre(self):
        row = find(model([vertex("Box", 1)]), "Set rotation centre")
        self.assertIsNotNone(row)
        self.assertEqual(row.key, "@set_rotation_centre")

    def test_other_scopes_do_not(self):
        self.assertIsNone(find(model([face("Box", 1)]), "Set rotation centre"))
        self.assertIsNone(find(model([vertex("Box", 1), vertex("Box", 2)]), "Set rotation centre"))

    def test_reset_row_only_when_pinned(self):
        self.assertIsNone(find(model([], {}), "Reset rotation centre"))
        row = find(model([], {"rotation_pinned": True}), "Reset rotation centre")
        self.assertEqual(row.key, "@reset_rotation_centre")


class TestWantedCommands(unittest.TestCase):
    """BUG-4749: a row shows only if the session's collector asked whether its command is usable, so these tests take
    the collector's own set, not one written here."""

    def test_every_command_of_every_tab_is_asked_for(self):
        import minibar
        wanted = vm.wanted_commands()
        for workflow, table in minibar._TABLES.items():
            for kind in table:
                for command in {row[1] for row in minibar.actions_for([kind], workflow)}:
                    if command.startswith("FoamCAD_"):
                        self.assertIn(command, wanted, (workflow, kind))

    def test_the_surface_tab_s_menu_offers_the_surface_tools(self):
        state = {"workflow": "surface", "active": vm.wanted_commands()}
        shown = labels(model([face("Sheet", 1)], state))
        for label in ("Extend", "Trim", "Offset"):
            self.assertIn(label, shown)


class TestLayering(unittest.TestCase):
    def test_pure_half_imports_no_application(self):
        text = (_MODULE / "Gui" / "viewport_menu.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        names = {a.name for n in top for a in n.names} | {n.module or "" for n in top if isinstance(n, ast.ImportFrom)}
        self.assertFalse({"FoamApp", "FoamGui", "PySide"} & names)


class TestBug3776ConsumedSketchReach(unittest.TestCase):
    """BUG-3776: the sketch a Pad, Revolve or Pull of a sketch region used (and hid) is reached from the part in
    the view: right-click a face or the body, Show sketch / Edit sketch (SolidWorks / SpaceClaim parity). The
    sketch itself stays hidden after the feature (lead ruling 2026-11-30, the look as it is)."""

    @staticmethod
    def _obj(name, typeid="Part::Feature", visible=True, out=(), label=None, **extra):
        from types import SimpleNamespace as NS
        return NS(Name=name, Label=label or name, TypeId=typeid, Visibility=visible, OutList=list(out), **extra)

    def _pad_chain(self):
        plane = self._obj("XY_Plane", "App::Plane", visible=False)
        sk1 = self._obj("Sketch", "Sketcher::SketchObject", visible=False, out=[plane], label="Base sketch")
        pad = self._obj("Pad", "PartDesign::Pad", visible=False, out=[sk1])
        sk2 = self._obj("Sketch001", "Sketcher::SketchObject", visible=False, out=[pad])
        pocket = self._obj("Pocket", "PartDesign::Pocket", visible=True, out=[sk2, pad])
        body = self._obj("Body", "PartDesign::Body", visible=True, out=[pad, pocket, sk1, sk2], Tip=pocket)
        return body, pocket

    def test_a_pad_from_a_sketch(self):
        sketch = self._obj("Sketch", "Sketcher::SketchObject", visible=False, label="Profile")
        pad = self._obj("Pad", "PartDesign::Pad", out=[sketch])
        self.assertEqual(vm.consumed_sketches([pad]), [("Sketch", "Profile", False)])

    def test_a_body_starts_at_its_tip_and_follows_hidden_steps(self):
        body, pocket = self._pad_chain()
        expected = [("Sketch001", "Sketch001", False), ("Sketch", "Base sketch", False)]
        self.assertEqual(vm.consumed_sketches([body]), expected)
        self.assertEqual(vm.consumed_sketches([pocket]), expected)

    def test_a_shown_body_is_not_followed_and_a_sketch_support_is_not_either(self):
        other_sketch = self._obj("Other", "Sketcher::SketchObject", visible=False)
        shown = self._obj("Box", out=[other_sketch])  # a joined source solid that stays shown
        support = self._obj("Support", visible=False, out=[other_sketch])
        sketch = self._obj("Sketch", "Sketcher::SketchObject", visible=False, out=[support])
        pull = self._obj("Pull", "Part::FeaturePython", out=[sketch, shown])
        self.assertEqual(vm.consumed_sketches([pull]), [("Sketch", "Sketch", False)])
        self.assertEqual(vm.consumed_sketches([self._obj("Plain")]), [])

    def test_face_and_body_menus_offer_show_and_edit(self):
        state = {"active": None, "consumed_sketches": [("Sketch", "Profile", False)]}
        for selection in ((face("Pad", 3),), (body("Pad"),)):
            text = labels(model(selection, state))
            self.assertIn("Show sketch", text)
            self.assertIn("Edit sketch", text)
            self.assertEqual(find(model(selection, state), "Show sketch").key, "@show_used_sketches")
            self.assertEqual(find(model(selection, state), "Edit sketch").key, "@edit_used_sketch")

    def test_several_sketches_show_them_all_and_a_shown_sketch_needs_no_show(self):
        several = {"active": None, "consumed_sketches": [("A", "A", False), ("B", "B", False)]}
        text = labels(model((face("Pocket", 1),), several))
        self.assertIn("Show sketches", text)
        self.assertNotIn("Edit sketch", text)
        shown = {"active": None, "consumed_sketches": [("A", "A", True)]}
        text = labels(model((face("Pad", 1),), shown))
        self.assertNotIn("Show sketch", text)
        self.assertIn("Edit sketch", text)

    def test_no_rows_without_a_used_sketch_or_for_two_bodies_or_a_shared_pick(self):
        state = {"active": None, "consumed_sketches": [("Sketch", "Sketch", False)]}
        self.assertNotIn("Show sketch", labels(model((face("Box", 1),), {"active": None})))
        self.assertNotIn("Show sketch", labels(model((face("Box", 1), face("Cyl", 1)), state)))
        self.assertNotIn("Show sketch", labels(model((face("Comp", 1, path="Lnk."),), state)))

    def test_the_commit_note_names_the_view_route(self):
        from types import SimpleNamespace as NS
        sys.path.insert(0, str(_MODULE))
        from foamcad.cad.handlers import hidden_sketch_note
        note = hidden_sketch_note(NS(TypeId="Sketcher::SketchObject", Name="Sketch", Label="Profile",
                                     Visibility=True))
        self.assertIn("Show sketch", note)
        self.assertIn("Structure tree", note)

    @classmethod
    def _picked(cls, root, subname, *objects):
        """A getSelectionEx("", 0) entry: *root* picked through *subname*; *objects* are the document's others."""
        from types import SimpleNamespace as NS
        names = {o.Name: o for o in (root,) + objects}
        root.Document = NS(Name=D, getObject=names.get)
        return NS(Object=root, SubElementNames=[subname])

    def test_a_face_of_a_partdesign_body_is_not_a_shared_definition(self):
        # ERE-3 r53: a Body face is picked as Body + "Pad.Face6"; the "Pad." path is the Body's own feature, not a
        # link occurrence, so the menu said "Shared definition" and dropped Show sketch / Edit sketch
        import minibar
        pad = self._obj("Pad", "PartDesign::Pad")
        entry = self._picked(self._obj("Body", "PartDesign::Body"), "Pad.Face6", pad)
        picks = vm.picks_from_entries([entry])
        self.assertIs(picks[0].linked, False)
        self.assertFalse(vm.shared_pick(picks))
        self.assertFalse(minibar.shared_definition([entry]))
        state = {"active": None, "consumed_sketches": [("Sketch", "Profile", False)]}
        text = labels(menu_model(picks, "Face", state))
        self.assertNotIn(vm.SHARED_DEFINITION, text)
        self.assertIn("Show sketch", text)
        self.assertIn("Edit sketch", text)

    def test_a_link_on_the_path_or_as_the_root_is_still_shared(self):
        import minibar
        box = self._obj("Box")
        lnk = self._obj("Lnk", "App::Link", LinkedObject=box)
        inside = self._picked(self._obj("Part", "App::Part"), "Lnk.Box.Face1", lnk, box)
        rooted = self._picked(self._obj("Lnk2", "App::Link", LinkedObject=box), "Face1", box)
        lost = self._picked(self._obj("Part2", "App::Part"), "Gone.Face1")
        for entry in (inside, rooted, lost):
            picks = vm.picks_from_entries([entry])
            self.assertIs(picks[0].linked, True, entry.SubElementNames)
            self.assertTrue(vm.shared_pick(picks))
            self.assertTrue(minibar.shared_definition([entry]))
        plain = self._picked(self._obj("Part3", "App::Part"), "Box.Face1", box)
        self.assertFalse(vm.shared_pick(vm.picks_from_entries([plain])))

    def test_pull_sketch_region_hands_the_sketch_over_as_the_profile_only(self):
        # ERE-3 r53: the delegation to CAD.PAD kept base=<sketch>, which CAD.PAD adopts as the new Body's
        # BaseFeature, hiding the sketch before the commit's note could name the view route
        from types import SimpleNamespace as NS
        from unittest import mock
        sys.path.insert(0, str(_MODULE))
        from foamcad.direct import handlers as direct
        seen = {}
        ctx = NS(command=NS(command_id="DIRECT.PULL.SKETCH_REGION",
                            params={"base": "SkPull", "distance": 20.0}))
        with mock.patch("foamcad.cad.handlers.pad", lambda c: seen.update(c.command.params)):
            direct.pull_sketch_region(ctx)
        self.assertEqual(seen, {"profile": "SkPull", "length": 20.0})


if __name__ == "__main__":
    unittest.main()
