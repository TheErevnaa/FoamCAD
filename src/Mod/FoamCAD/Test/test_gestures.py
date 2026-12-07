# SPDX-License-Identifier: LGPL-2.1-or-later
"""R5 P8/P9: what a click and a rubber band mean, checked without a mouse.

The interaction itself -- a Qt event reaching the filter, a Coin pick becoming
a sub-element name, a projected vertex landing in the right viewport pixel --
needs a window, and belongs to the GUI probe. What is testable here is the part
that decides what the gesture *means*: how presses accumulate into a click
count, which command a count resolves to, which direction a drag was started
in, and which entities a box of that direction keeps.

Two assertions in this file are about honesty rather than behaviour. The first
is that every gesture resolves to a command the registry actually registers, so
a double-click cannot be wired to a name that runs nothing. The second is that
`UNWIRED` stays unwired: P8's parity text asks for an edge loop on double
click, `DIRECT.SELECT` is seeded by a face, and the gap is recorded as a table
entry with its reason so the plan and the code can be compared rather than
assumed to agree.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import types
import sys
import unittest
from pathlib import Path


_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

from test_toolmode import _registered_commands  # noqa: E402

from gestures import (  # noqa: E402
    BOX_CROSSING,
    BOX_WINDOW,
    CLICK_INTERVAL_MS,
    CLICK_RADIUS_PX,
    EDGE_LOOP,
    GESTURES,
    UNWIRED,
    WHOLE_BODY,
    advance_click,
    box_mode,
    box_rect,
    depth_rows,
    gesture_for,
    keeps,
    next_depth,
    point_inside,
    prune,
    prune_box_selection,
)


class TestPressesBecomeAClickCount(unittest.TestCase):
    """Qt stops at a double click; the third press is counted here."""

    def test_three_quick_presses_in_one_place_count_up(self):
        state = (0, 0, 0, 0)
        counts = []
        for when in (100, 200, 300):
            state = advance_click(state, 50, 50, when)
            counts.append(state[0])
        self.assertEqual(counts, [1, 2, 3])

    def test_a_slow_second_press_starts_over(self):
        state = advance_click((0, 0, 0, 0), 50, 50, 100)
        state = advance_click(state, 50, 50, 100 + CLICK_INTERVAL_MS + 1)
        self.assertEqual(state[0], 1)

    def test_a_press_at_the_interval_still_counts(self):
        state = advance_click((0, 0, 0, 0), 50, 50, 100)
        state = advance_click(state, 50, 50, 100 + CLICK_INTERVAL_MS)
        self.assertEqual(state[0], 2)

    def test_a_press_that_wandered_starts_over(self):
        state = advance_click((0, 0, 0, 0), 50, 50, 100)
        moved = advance_click(state, 50 + CLICK_RADIUS_PX + 1, 50, 150)
        self.assertEqual(moved[0], 1)
        stayed = advance_click(state, 50 + CLICK_RADIUS_PX, 50, 150)
        self.assertEqual(stayed[0], 2, "the tolerance is inclusive")

    def test_a_clock_that_went_backwards_starts_over(self):
        state = advance_click((0, 0, 0, 0), 50, 50, 500)
        self.assertEqual(advance_click(state, 50, 50, 100)[0], 1)

    def test_the_state_carries_the_position_forward(self):
        state = advance_click((0, 0, 0, 0), 17, 42, 100)
        self.assertEqual(state[1:3], (17, 42))

    def test_a_custom_interval_is_honoured(self):
        # Qt's `doubleClickInterval()` is a user setting; a hardcoded 400ms
        # would ignore it for exactly the users who changed it.
        state = advance_click((0, 0, 0, 0), 50, 50, 100)
        self.assertEqual(advance_click(state, 50, 50, 900, interval_ms=1000)[0], 2)
        self.assertEqual(advance_click(state, 50, 50, 900, interval_ms=100)[0], 1)


class TestWhatAGestureMeans(unittest.TestCase):
    """Every gesture is either a registered command or an explicit sentinel."""

    def test_every_command_gesture_is_registered_and_runs_a_selection(self):
        registered = _registered_commands()
        self.assertGreater(len(registered), 100, "the registry scrape found nothing")
        commands = 0
        for key, gesture in GESTURES.items():
            if gesture in (WHOLE_BODY, EDGE_LOOP):
                continue
            self.assertIn(gesture, registered, "%s names an unregistered command" % (key,))
            self.assertEqual(
                registered[gesture], "DIRECT.SELECT",
                "%s runs something other than a selection" % (key,),
            )
            commands += 1
        self.assertGreaterEqual(commands, 1, "no command gesture was audited")

    def test_the_whole_body_sentinel_is_not_a_command(self):
        # It drives no operation at all -- taking the body is a `Gui.Selection`
        # call -- so it must not look like a command name that could be run.
        self.assertTrue(WHOLE_BODY.startswith("@"))
        self.assertNotIn(WHOLE_BODY, _registered_commands())

    def test_a_double_click_on_a_face_grows_the_tangent_chain(self):
        self.assertEqual(gesture_for("Face", 2), "FoamCAD_SelectTangent")

    def test_a_triple_click_takes_the_body_whatever_was_clicked(self):
        kinds = sorted(kind for kind, clicks in GESTURES if clicks == 3)
        self.assertEqual(kinds, ["Body", "Edge", "Face", "Vertex"])
        for kind in kinds:
            self.assertEqual(gesture_for(kind, 3), WHOLE_BODY)

    def test_a_single_click_is_left_alone(self):
        for kind in ("Face", "Edge", "Vertex", "Body"):
            self.assertIsNone(gesture_for(kind, 1))

    def test_a_fourth_click_is_left_alone(self):
        # Past a triple there is nothing further to mean, and a wrapping count
        # would make a resting finger cycle selections.
        self.assertIsNone(gesture_for("Face", 4))
        self.assertIsNone(gesture_for("Face", 0))

    def test_an_unknown_kind_has_no_gesture(self):
        self.assertIsNone(gesture_for("Wire", 2))
        self.assertIsNone(gesture_for("", 2))


class TestTheFormerGap(unittest.TestCase):
    """P8 asks for an edge loop on double click (D8, UX-2: now wired).

    The gap was that `DIRECT.SELECT` is seeded by a face. D8 closes it without
    widening that Facade contract: like the triple click, the edge loop is a
    pure selection change (`Gui.Selection` calls, no operation), so it is a
    sentinel like `WHOLE_BODY` rather than a command name.
    """

    def test_the_edge_double_click_selects_the_loop(self):
        self.assertEqual(gesture_for("Edge", 2), EDGE_LOOP)

    def test_the_loop_sentinel_is_not_a_command(self):
        self.assertTrue(EDGE_LOOP.startswith("@"))
        self.assertNotIn(EDGE_LOOP, _registered_commands())

    def test_nothing_is_both_wired_and_unwired(self):
        self.assertFalse(set(GESTURES) & set(UNWIRED))

    def test_every_remaining_gap_states_its_reason(self):
        for key, reason in UNWIRED.items():
            self.assertGreater(len(reason), 40, "%s states no reason" % (key,))

    def test_the_facade_contract_was_not_widened(self):
        # The loop is a selection change, so the handler still takes a face seed.
        source = (
            _MODULE / "foamcad" / "direct" / "handlers.py"
        ).read_text(encoding="utf-8")
        self.assertIn("seed face {seed_index} does not exist", source)


class TestAlternatePickDepth(unittest.TestCase):
    """Alt+click walks down through what is under the pointer, and wraps."""

    def test_it_steps_to_the_next_candidate(self):
        candidates = ["a", "b", "c"]
        self.assertEqual(next_depth(candidates, "a"), "b")
        self.assertEqual(next_depth(candidates, "b"), "c")

    def test_it_wraps_at_the_back(self):
        self.assertEqual(next_depth(["a", "b", "c"], "c"), "a")

    def test_an_unrecognised_current_pick_starts_at_the_front(self):
        self.assertEqual(next_depth(["a", "b"], "z"), "a")
        self.assertEqual(next_depth(["a", "b"], ""), "a")

    def test_nothing_to_cycle_leaves_the_click_alone(self):
        self.assertIsNone(next_depth([], "a"))
        self.assertIsNone(next_depth(["a"], "a"))
        self.assertIsNone(next_depth(None, "a"))
        self.assertIsNone(next_depth(["", ""], ""))

    def test_a_full_cycle_returns_to_where_it_started(self):
        candidates = ["a", "b", "c", "d"]
        current = "a"
        for _ in range(len(candidates)):
            current = next_depth(candidates, current)
        self.assertEqual(current, "a")


class TestDepthPickList(unittest.TestCase):
    """D8 (R5-B3): Alt+click shows the candidates as an on-screen list."""

    def test_rows_number_the_candidates_nearest_first_and_mark_the_current(self):
        rows = depth_rows(["Box.Face1", "Box.Edge3", "Cyl."], "Box.Edge3",
                          {"Box": "Base block", "Cyl": "Pin"})
        self.assertEqual([r["text"] for r in rows],
                         ["1  Base block - Face1", "2  Base block - Edge3", "3  Pin"])
        self.assertEqual([r["current"] for r in rows], [False, True, False])
        self.assertEqual([r["key"] for r in rows], ["Box.Face1", "Box.Edge3", "Cyl."])

    def test_labels_are_optional_and_blank_keys_are_skipped(self):
        rows = depth_rows(["A.Face2", "", "B.Vertex1"], "")
        self.assertEqual([r["text"] for r in rows], ["1  A - Face2", "2  B - Vertex1"])

    def test_a_single_candidate_has_no_list(self):
        self.assertEqual(depth_rows(["A.Face1"], "A.Face1"), [])
        self.assertEqual(depth_rows([], ""), [])


class TestTheBoxKnowsItsDirection(unittest.TestCase):
    """P9: dragging right encloses, dragging left crosses."""

    def test_left_to_right_is_a_window(self):
        self.assertEqual(box_mode(10, 200), BOX_WINDOW)

    def test_right_to_left_is_a_crossing(self):
        self.assertEqual(box_mode(200, 10), BOX_CROSSING)

    def test_no_horizontal_travel_takes_the_narrower_meaning(self):
        # A window selects a subset of what a crossing would, so an ambiguous
        # drag must not silently select more than the user dragged over.
        self.assertEqual(box_mode(50, 50), BOX_WINDOW)

    def test_the_rectangle_is_the_same_either_way(self):
        self.assertEqual(box_rect((10, 20), (200, 90)), (10.0, 20.0, 200.0, 90.0))
        self.assertEqual(box_rect((200, 90), (10, 20)), (10.0, 20.0, 200.0, 90.0))

    def test_a_point_on_the_edge_is_inside(self):
        rect = (0.0, 0.0, 10.0, 10.0)
        self.assertTrue(point_inside(rect, (0, 0)))
        self.assertTrue(point_inside(rect, (10, 10)))
        self.assertTrue(point_inside(rect, (5, 5)))
        self.assertFalse(point_inside(rect, (10.5, 5)))
        self.assertFalse(point_inside(rect, (5, -0.5)))


class TestWhatTheBoxKeeps(unittest.TestCase):
    RECT = (0.0, 0.0, 100.0, 100.0)

    def test_a_window_needs_the_whole_entity(self):
        self.assertTrue(keeps(BOX_WINDOW, self.RECT, [(10, 10), (90, 90)]))
        self.assertFalse(keeps(BOX_WINDOW, self.RECT, [(10, 10), (150, 90)]))

    def test_a_crossing_needs_only_a_touch(self):
        self.assertTrue(keeps(BOX_CROSSING, self.RECT, [(10, 10), (150, 90)]))
        self.assertFalse(keeps(BOX_CROSSING, self.RECT, [(150, 10), (150, 90)]))

    def test_an_entity_that_projects_to_nothing_is_dropped_by_both(self):
        # No projected points is no evidence the entity is in the box; a
        # default of "keep" would select geometry the user never dragged over.
        self.assertFalse(keeps(BOX_WINDOW, self.RECT, []))
        self.assertFalse(keeps(BOX_CROSSING, self.RECT, None))

    def test_a_window_keeps_a_subset_of_what_a_crossing_keeps(self):
        entities = (
            ("inside", [(10, 10), (20, 20)]),
            ("straddling", [(90, 90), (140, 140)]),
            ("outside", [(200, 200), (210, 210)]),
            ("empty", []),
        )
        window = prune(BOX_WINDOW, self.RECT, entities)
        crossing = prune(BOX_CROSSING, self.RECT, entities)
        self.assertEqual(window, ("inside",))
        self.assertEqual(crossing, ("inside", "straddling"))
        self.assertTrue(set(window) < set(crossing), "the two modes do not differ")

    def test_prune_keeps_the_order_it_was_given(self):
        entities = (
            ("b", [(1, 1)]),
            ("a", [(2, 2)]),
            ("c", [(3, 3)]),
        )
        self.assertEqual(prune(BOX_CROSSING, self.RECT, entities), ("b", "a", "c"))

    def test_prune_of_nothing_is_nothing(self):
        self.assertEqual(prune(BOX_WINDOW, self.RECT, ()), ())
        self.assertEqual(prune(BOX_WINDOW, self.RECT, None), ())


class TestTheLayerAddsAndNeverReplaces(unittest.TestCase):
    """Structural claims about the runtime half, read from its source."""

    def setUp(self):
        self.source = (_MODULE / "Gui" / "gestures.py").read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def _function(self, name):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
        raise AssertionError("%s not found in Gui/gestures.py" % name)

    def test_ordinary_lmb_stays_native_and_alt_cycle_owns_its_click(self):
        # Ordinary selection is native. Alt cycling must consume press and
        # release so the native click cannot replace the chosen rear target.
        body = self._function("_filter")  # BUG-2264: eventFilter wraps it
        source = ast.unparse(body)
        self.assertIn('return self._press(event)', source)
        self.assertIn('if self.alt_cycle:', source)
        self.assertIn('return True', source)
        self.assertIn('return False', source)

    def test_the_layer_computes_no_geometry(self):
        # Architecture Contract 7: the Gui side holds no geometry. A gesture
        # runs a registered command or moves the selection; it never builds a
        # shape and never reaches the Facade directly.
        for forbidden in ("invoke(", ".Shape =", "recompute(", "import Part"):
            self.assertNotIn(forbidden, self.source, "gestures must not %s" % forbidden)
        self.assertIn("runCommand(", self.source, "no gesture runs anything")

    def test_the_module_needs_no_application_to_import(self):
        module_level = {
            alias.name
            for node in self.tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertFalse(module_level & {"FoamApp", "FoamGui"})
        self.assertIn("import FoamGui", self.source, "the runtime half vanished")

    def test_an_armed_tool_keeps_its_clicks(self):
        # P1 says an armed tool consumes each qualifying pick. A gesture that
        # expanded the selection underneath it would fire the tool on faces
        # the user did not pick.
        release = ast.unparse(self._function("_release"))
        self.assertIn("_armed()", release)
        self.assertIn("return", release)

    def test_a_crossing_drag_is_left_exactly_as_foamcad_made_it(self):
        prune_box = ast.unparse(self._function("prune_box_selection"))
        self.assertIn("BOX_WINDOW", prune_box)
        self.assertIn("return None", prune_box)

    def test_the_installer_is_registered_with_the_shell(self):
        init = (_MODULE / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn('("gestures", "Gui.gestures", "install_gestures")', init)
        # After the tool modes: the layer asks whether a tool owns the click.
        self.assertLess(
            init.index('"Gui.toolmode"'), init.index('"Gui.gestures"'),
        )


class TestCurvedWindowContainment(unittest.TestCase):
    def test_curve_extents_outside_window_are_removed(self):
        # Its two endpoints would fit; the curved edge's bounds do not.
        bounds = types.SimpleNamespace(XMin=0, XMax=100, YMin=20, YMax=80,
                                       ZMin=0, ZMax=0, isValid=lambda: True)
        shape = types.SimpleNamespace(BoundBox=bounds,
                                      Vertexes=[types.SimpleNamespace(Point=(30, 30)),
                                                types.SimpleNamespace(Point=(70, 70))])
        obj = types.SimpleNamespace(Document=types.SimpleNamespace(Name='Doc'), Name='Arc')
        entry = types.SimpleNamespace(Object=obj, SubElementNames=('Edge1',), SubObjects=(shape,))
        removed = []
        selection = types.SimpleNamespace(
            getSelectionEx=lambda: [entry],
            removeSelection=lambda *ref: removed.append(ref),
        )
        gui = types.ModuleType('FoamGui')
        gui.Selection = selection
        cad = types.ModuleType('FoamApp')
        cad.Vector = lambda x, y, z: (x, y, z)
        view = types.SimpleNamespace(getPointOnScreen=lambda vector: vector[:2])
        with patch_modules({'FoamApp': cad, 'FoamGui': gui}):
            self.assertEqual(prune_box_selection(view, BOX_WINDOW, (10, 10, 90, 90)), 1)
            self.assertEqual(removed, [('Doc', 'Arc', 'Edge1')])
            removed.clear()
            self.assertEqual(prune_box_selection(
                view, BOX_WINDOW, (10, 10, 90, 90), {('Doc', 'Arc', 'Edge1')}), 0)
            self.assertEqual(removed, [])


if __name__ == "__main__":
    unittest.main()
