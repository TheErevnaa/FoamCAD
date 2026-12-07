# SPDX-License-Identifier: LGPL-2.1-or-later
"""R5 P11: the selection mini-toolbar offers what the selection can do.

The old toolbar showed one fixed row of five for anything the user clicked. On
a vertex, four of the five were dead; on an edge, the two tools an edge
actually wants -- Round and Chamfer -- were not there at all. That is the same
defect §3.10 names elsewhere: a control that is on screen and does nothing.

So the tests here are correspondence tests, not a copy of the table. Every row
is checked to name a command the registry really registers and an icon the map
really has, and -- the assertion that makes the row *mean* something -- every
modal command in a kind's row is checked to be a tool that accepts that kind.
A row offering Pull for a vertex fails here rather than at the user's cursor.

Anti-vacuity throughout: each walk counts what it audited, and the rows are
asserted to actually differ from each other, so a table that collapsed back to
one fixed set could not pass.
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

# The registry scrape is shared with the armed-tool tests deliberately: two
# copies of "what counts as a registered command" is exactly how one of them
# drifts into passing against a stale idea of the registry.
from test_toolmode import _registered_commands  # noqa: E402

from icon_map import ICON_MAP  # noqa: E402
from minibar import (  # noqa: E402
    ACTIONS,
    BASE_KIND,
    CFD_ACTIONS,
    CFD_ONLY,
    DEFAULT_KIND,
    MULTI_EDGE_ACTIONS,
    MULTI_FACE_ACTIONS,
    SURFACE_ACTIONS,
    TOOLBAR_NAME,
    actions_for,
    actions_for_entries,
    selection_kinds,
    workflow_for_tab,
)
from toolmode import TOOL_MODES, modal_tools  # noqa: E402


def _both_tables():
    """Every (kind, row) of the modelling table and the CFD table."""
    return list(ACTIONS.items()) + list(CFD_ACTIONS.items())


class _Entry:
    """What `Selection.getSelectionEx()` hands back, reduced to what is read."""

    def __init__(self, *subelements, type_id='PartDesign::Body'):
        self.SubElementNames = tuple(subelements)
        self.Object = type('Object', (), {'TypeId': type_id})()


class TestEveryRowIsWired(unittest.TestCase):
    """No row may name a button that does not exist."""

    def test_every_command_named_is_registered(self):
        registered = _registered_commands()
        self.assertGreater(len(registered), 100, "the registry scrape found nothing")
        audited = 0
        for kind, rows in _both_tables():
            for label, command, _icon in rows:
                self.assertIn(
                    command, registered,
                    "%s row %r names an unregistered command" % (kind, label),
                )
                self.assertTrue(
                    registered[command],
                    "%s row %r resolves no operation" % (kind, label),
                )
                audited += 1
        self.assertEqual(audited, sum(len(rows) for _kind, rows in _both_tables()))
        self.assertGreaterEqual(audited, 18, "the table shrank to a stub")

    def test_every_icon_named_is_a_stock_icon(self):
        for kind, rows in _both_tables():
            for label, _command, icon in rows:
                self.assertIn(
                    icon, ICON_MAP,
                    "%s row %r names an unmapped icon" % (kind, label),
                )

    def test_every_label_is_short_enough_for_a_floating_row(self):
        # The bar sits over the viewport at the cursor; a long label pushes it
        # off screen, which the clamp then has to undo.
        for _kind, rows in _both_tables():
            for label, _command, _icon in rows:
                self.assertTrue(label.strip())
                self.assertLessEqual(len(label), 14, "%r is too wide" % label)

    def test_no_row_repeats_a_command(self):
        for kind, rows in _both_tables():
            commands = [command for _label, command, _icon in rows]
            self.assertEqual(
                len(commands), len(set(commands)), "%s repeats a command" % kind
            )


class TestModellingAndCfdAreSplit(unittest.TestCase):
    """D8 (R5-C3.1): the face minibar no longer mixes modelling and CFD naming."""

    def test_the_modelling_rows_carry_no_cfd_naming(self):
        for kind, rows in ACTIONS.items():
            commands = {command for _label, command, _icon in rows}
            self.assertFalse(commands & CFD_ONLY, "%s row mixes in CFD naming" % kind)
        self.assertEqual(CFD_ONLY, {"FoamCAD_NameSurface", "FoamCAD_NameVolume", "FoamCAD_SaveSelection"})

    def test_the_cfd_rows_hold_the_naming_tools(self):
        face = {c for _l, c, _i in CFD_ACTIONS["Face"]}
        body = {c for _l, c, _i in CFD_ACTIONS["Body"]}
        vertex = {c for _l, c, _i in CFD_ACTIONS["Vertex"]}
        self.assertIn("FoamCAD_NameSurface", face)
        self.assertIn("FoamCAD_NameVolume", body)
        self.assertIn("FoamCAD_SaveSelection", vertex)
        self.assertNotIn("FoamCAD_Pull", face)

    def test_the_cfd_table_covers_the_same_kinds(self):
        self.assertEqual(sorted(CFD_ACTIONS), sorted(ACTIONS))

    def test_the_workflow_follows_the_ribbon_tab(self):
        for tab in ("Prepare", "Regions", "Publish"):
            self.assertEqual(workflow_for_tab(tab), "cfd")
        for tab in ("Design", "Sketch", "Display", "Assembly", "", None):
            self.assertEqual(workflow_for_tab(tab), "model")
        self.assertEqual(workflow_for_tab("Surface"), "surface")


class TestSurfaceRows(unittest.TestCase):
    """A4-10: the Surface tab's rows name registered Surface tools with stock icons."""

    def test_every_surface_row_is_registered_short_and_unrepeated(self):
        registered = _registered_commands()
        audited = 0
        for kind, rows in SURFACE_ACTIONS.items():
            commands = [command for _label, command, _icon in rows]
            self.assertEqual(len(commands), len(set(commands)), "%s repeats a command" % kind)
            for label, command, icon in rows:
                self.assertIn(command, registered, "%s row %r names an unregistered command" % (kind, label))
                self.assertIn(icon, ICON_MAP, "%s row %r names an unmapped icon" % (kind, label))
                self.assertLessEqual(len(label), 14, "%r is too wide" % label)
                audited += 1
        self.assertGreaterEqual(audited, 18)
        self.assertEqual(sorted(SURFACE_ACTIONS), sorted(ACTIONS))

    def test_the_surface_tab_offers_surface_tools_not_pull(self):
        face = {c for _l, c, _i in actions_for(("Face",), "surface")}
        edge = {c for _l, c, _i in actions_for(("Edge",), "surface")}
        self.assertTrue({"FoamCAD_SurfaceExtend", "FoamCAD_SurfaceThicken", "FoamCAD_SurfaceMatch"} <= face)
        self.assertTrue({"FoamCAD_SurfaceBlend", "FoamCAD_SurfaceContinuity"} <= edge)
        self.assertNotIn("FoamCAD_Pull", face)
        with self.assertRaises(ValueError):
            actions_for(("Face",), "nonsense")

    def test_actions_for_takes_the_workflow(self):
        self.assertIs(actions_for(["Face"]), ACTIONS["Face"])
        self.assertIs(actions_for(["Face"], "model"), ACTIONS["Face"])
        self.assertIs(actions_for(["Face"], "cfd"), CFD_ACTIONS["Face"])
        self.assertIs(actions_for(["Face", "Edge"], "cfd"), CFD_ACTIONS[DEFAULT_KIND])
        with self.assertRaises(ValueError):
            actions_for(["Face"], "mesh")

    def test_entries_follow_the_workflow_too(self):
        self.assertEqual(actions_for_entries([_Entry("Face1")], "cfd"), CFD_ACTIONS["Face"])
        self.assertEqual(actions_for_entries([_Entry("Face1")]), ACTIONS["Face"])
        self.assertEqual(actions_for_entries([_Entry(), _Entry()], "cfd")[0][0], "Combine")


class TestEveryRowFitsItsKind(unittest.TestCase):
    """P11's actual claim: the row is *for* that kind.

    A row may hold non-modal commands -- Measure, Name Surface, Save Selection
    fire on the current selection and arm nothing. But every command that *is*
    a modal tool must accept the kind whose row it sits in, read off
    `TOOL_MODES` rather than restated here, so widening or narrowing a tool's
    `accepts` cannot leave a stale button behind.
    """

    def test_each_modal_command_accepts_the_kind_it_is_offered_for(self):
        modal = 0
        for kind, rows in ACTIONS.items():
            if kind == DEFAULT_KIND:
                continue
            for label, command, _icon in rows:
                mode = dict(TOOL_MODES).get(command)
                if mode is None:
                    continue
                # PLAN-024 2-C (BUG-2806/2807): a refined kind is accepted as its base pick kind
                self.assertIn(
                    BASE_KIND.get(kind, kind), mode.accepts,
                    "%s row %r arms a tool that does not accept a %s"
                    % (kind, label, kind),
                )
                modal += 1
        self.assertGreaterEqual(
            modal, 8, "no modal command was audited -- the check is vacuous"
        )

    def test_the_kinds_are_the_pick_vocabulary(self):
        # Keyed by what `kind_of` reports, not a private spelling: the whole
        # point of sharing the vocabulary is that the two cannot disagree.
        self.assertEqual(
            sorted(kind for kind in ACTIONS if kind != DEFAULT_KIND and kind not in BASE_KIND),
            ["Body", "Component", "Edge", "Face", "Vertex"],
        )
        # PLAN-024 2-C: the refined kinds (datum, sketch, sketch edge) each name a pick kind
        self.assertEqual(sorted(BASE_KIND), ["Datum", "Sketch", "SketchEdge"])
        self.assertTrue(set(BASE_KIND.values()) <= set(ACTIONS))
        self.assertIn(DEFAULT_KIND, ACTIONS)

    def test_an_edge_is_not_offered_the_face_tools(self):
        edge = {command for _label, command, _icon in ACTIONS["Edge"]}
        self.assertIn("FoamCAD_DirectPullEdgeRound", edge)
        self.assertIn("FoamCAD_Chamfer", edge)
        self.assertNotIn("FoamCAD_OffsetFace", edge)
        self.assertNotIn("FoamCAD_MoveFace", edge)

    def test_a_body_is_not_offered_the_face_tools(self):
        body = {command for _label, command, _icon in ACTIONS["Body"]}
        self.assertNotIn("FoamCAD_MoveFace", body)
        self.assertNotIn("FoamCAD_OffsetFace", body)
        self.assertIn("FoamCAD_DirectMoveBody", body)

    def test_a_component_gets_component_placement(self):
        component = {command for _label, command, _icon in ACTIONS['Component']}
        self.assertEqual(component, {'FoamCAD_DirectMoveComponent'})
        self.assertNotIn('FoamCAD_DirectMoveBody', component)


class TestChoosingTheRow(unittest.TestCase):
    """`actions_for` is the whole of the switch, and it is pure."""

    def test_one_kind_gets_its_own_row(self):
        for kind in ("Face", "Edge", "Vertex", "Body"):
            self.assertIs(actions_for([kind]), ACTIONS[kind])
            self.assertIs(actions_for([kind, kind, kind]), ACTIONS[kind])

    def test_a_mixed_selection_gets_the_default_row(self):
        self.assertIs(actions_for(["Face", "Edge"]), ACTIONS[DEFAULT_KIND])
        self.assertIs(actions_for(["Body", "Face", "Vertex"]), ACTIONS[DEFAULT_KIND])

    def test_an_empty_selection_gets_the_default_row(self):
        self.assertIs(actions_for([]), ACTIONS[DEFAULT_KIND])
        self.assertIs(actions_for(["", None]), ACTIONS[DEFAULT_KIND])

    def test_an_unknown_kind_gets_the_default_row(self):
        # `kind_of` reports an unrecognised prefix as itself rather than
        # coercing it, so a future sub-element type lands here and gets the
        # safe row instead of a row written for something else.
        self.assertIs(actions_for(["Wire1"]), ACTIONS[DEFAULT_KIND])

    def test_the_rows_actually_differ(self):
        rows = [ACTIONS[kind] for kind in ("Face", "Edge", "Vertex", "Body")]
        for index, row in enumerate(rows):
            for other in rows[index + 1:]:
                self.assertNotEqual(row, other, "two kinds share a row")
            self.assertNotEqual(
                row, ACTIONS[DEFAULT_KIND],
                "a kind's row is the fixed set P11 was meant to replace",
            )


class TestReadingTheSelection(unittest.TestCase):
    """The map from FoamCAD's selection to the pick vocabulary."""

    def test_sub_elements_report_their_kinds(self):
        self.assertEqual(
            selection_kinds([_Entry("Face1", "Face7")]), ("Face", "Face")
        )
        self.assertEqual(
            selection_kinds([_Entry("Edge3"), _Entry("Vertex2")]),
            ("Edge", "Vertex"),
        )

    def test_a_whole_object_reads_as_a_body(self):
        self.assertEqual(selection_kinds([_Entry()]), ("Body",))
        self.assertIs(actions_for(selection_kinds([_Entry()])), ACTIONS["Body"])

    def test_an_occurrence_reads_as_a_component(self):
        link = _Entry(type_id='App::Link')
        self.assertEqual(selection_kinds([link]), ('Component',))
        self.assertEqual(actions_for_entries([link]), ACTIONS['Component'])

    def test_mixed_or_multi_object_selection_has_no_invalid_actions(self):
        self.assertEqual(actions_for_entries([_Entry('Face1'), _Entry('Edge1')]), ())
        # BUG-2899: faces of two bodies get the multi-body rows the viewport menu offers (Offset, Fill, Measure)
        self.assertEqual([r[0] for r in actions_for_entries([_Entry('Face1'), _Entry('Face1')])],
                         ['Offset', 'Fill', 'Measure'])
        self.assertEqual(actions_for_entries([_Entry(type_id='App::Link'), _Entry()]), ())
        self.assertEqual(actions_for_entries([_Entry(), _Entry()])[0][0], 'Combine')

    def test_several_faces_or_edges_of_one_object_keep_their_operations(self):
        # PLAN-016 3.2 / BUG-1232: one entry, N sub-elements of one kind.
        faces = actions_for_entries([_Entry("Face1", "Face2")])
        self.assertEqual([r[0] for r in faces], ["Pull", "Offset", "Fill", "Measure"])
        self.assertEqual(faces, MULTI_FACE_ACTIONS)
        edges = actions_for_entries([_Entry("Edge1", "Edge3", "Edge4")])
        self.assertEqual([r[0] for r in edges], ["Round", "Chamfer", "Measure"])
        self.assertEqual(edges, MULTI_EDGE_ACTIONS)
        # Mixed kinds and the CFD workflow still offer nothing.
        self.assertEqual(actions_for_entries([_Entry("Face1", "Edge1")]), ())
        self.assertEqual(actions_for_entries([_Entry("Face1", "Face2")], "cfd"), ())
        self.assertEqual(actions_for_entries([_Entry("Vertex1", "Vertex2")]), ())

    def test_multi_rows_are_commands_that_accept_the_kind(self):
        registered = _registered_commands()
        for kind, rows in (("Face", MULTI_FACE_ACTIONS), ("Edge", MULTI_EDGE_ACTIONS)):
            for label, command, icon in rows:
                self.assertIn(command, registered, label)
                self.assertIn(icon, ICON_MAP, label)
            modal = [c for _l, c, _i in rows if c in TOOL_MODES]
            for command in modal:
                self.assertIn(kind, TOOL_MODES[command].accepts, command)

    def test_nothing_selected_reads_as_nothing(self):
        self.assertEqual(selection_kinds([]), ())
        self.assertEqual(selection_kinds(None), ())

    def test_the_two_functions_compose_into_the_shown_row(self):
        self.assertIs(
            actions_for(selection_kinds([_Entry("Edge1")])), ACTIONS["Edge"]
        )
        self.assertIs(
            actions_for(selection_kinds([_Entry("Face1"), _Entry("Edge1")])),
            ACTIONS[DEFAULT_KIND],
        )


class TestTheToolbarFollowsTheSelection(unittest.TestCase):
    """Structural: the row is rebuilt per selection, not once at construction.

    The old bar built its five actions inside `if toolbar is None:`, so even
    with a table in place the row on screen would have been whatever the first
    selection happened to produce. These read the source because the rest needs
    a window; `Test/test_toolmode.py` draws the same line for the same reason.
    """

    def setUp(self):
        self.source = (_MODULE / "Gui" / "minibar.py").read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def _function(self, name):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
        raise AssertionError("%s not found in Gui/minibar.py" % name)

    def test_showing_the_bar_recomputes_the_row(self):
        calls = {
            ast.unparse(node.func)
            for node in ast.walk(self._function("show_at_cursor"))
            if isinstance(node, ast.Call)
        }
        self.assertIn("populate", calls)
        self.assertIn("actions_for_entries", calls)
        self.assertIn("selection_kinds", calls)

    def test_the_actions_are_not_built_only_at_construction(self):
        # `populate` is a sibling of the `if toolbar is None:` block, not a
        # statement inside it.
        install = self._function("install_minibar")
        top_level = {
            node.name for node in install.body if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("populate", top_level)
        self.assertIn("show_at_cursor", top_level)

    def test_the_rebuild_is_guarded_so_it_does_not_churn(self):
        populate = self._function("populate")
        self.assertIn("_foamcad_actions", ast.unparse(populate))
        self.assertIn("toolbar.clear()", ast.unparse(populate))

    def test_the_module_needs_no_application_to_import(self):
        # The table and the switch are the checkable part of P11; they are
        # only checkable if this module imports without FoamCAD, which is why
        # `import FoamGui` moved inside the runtime functions.
        module_level = {
            alias.name
            for node in self.tree.body
            if isinstance(node, (ast.Import,))
            for alias in node.names
        }
        self.assertNotIn("FoamGui", module_level)
        self.assertNotIn("FoamApp", module_level)
        self.assertIn("import FoamGui", self.source, "the runtime half vanished")

    def test_the_toolbar_keeps_its_object_name(self):
        # The GUI probe finds the bar by this name; renaming it silently would
        # turn every behaviour probe into a pass-by-absence.
        self.assertEqual(TOOLBAR_NAME, "FoamCADMiniBar")
        self.assertIn('setObjectName(TOOLBAR_NAME)', self.source)


class TestTheRowsCoverTheToolFamilies(unittest.TestCase):
    """Anti-vacuity against the tool registry, not against the table."""

    def test_the_offered_tools_span_more_than_one_family(self):
        families = set()
        for kind, rows in ACTIONS.items():
            for _label, command, _icon in rows:
                mode = dict(TOOL_MODES).get(command)
                if mode is not None:
                    families.add(mode.tool_id)
        self.assertGreaterEqual(
            len(families), 4, "the bar still offers one family's tools"
        )
        self.assertTrue(families <= set(modal_tools()))


if __name__ == "__main__":
    unittest.main()
