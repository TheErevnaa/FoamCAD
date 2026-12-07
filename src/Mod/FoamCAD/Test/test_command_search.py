# SPDX-License-Identifier: LGPL-2.1-or-later
"""Command search, default keys, RMB rows and never-blank open (D-03..D-07).

Pure Python: no FoamCAD or Qt needed.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui.command_search import Entry, catalog, rank, remember  # noqa: E402
from Gui.gestures import VIEW_ACTIONS, display_actions  # noqa: E402
from Gui.onboarding import SAMPLES, TOUR, objects_to_show  # noqa: E402
from Gui.ribbon_spec import SEARCH_KEYWORDS, iter_buttons  # noqa: E402
from Gui.toolmode import TOOL_KEYS, last_tool, note_tool  # noqa: E402


def _registered():
    names = set()
    for path in _MODULE.joinpath("Gui").glob("commands*.py"):
        names.update(re.findall(r'["\'](FoamCAD_[A-Za-z0-9_]+)["\']\s*:', path.read_text(encoding="utf-8")))
    return names


def _first(query, **kw):
    return rank(query, catalog(), **kw)[0].action


class SearchRankingTests(unittest.TestCase):
    def test_synonyms_find_the_product_names(self):
        self.assertEqual(_first("extrude"), "FoamCAD_Pull")
        self.assertEqual(_first("boolean"), "FoamCAD_DirectCombineMerge")
        self.assertEqual(_first("hole"), "FoamCAD_Hole")
        self.assertEqual(_first("export stl"), "FoamCAD_Export")
        self.assertEqual(_first("shortcuts"), "FoamCAD_KeyboardShortcuts")

    def test_fillet_and_round_reach_both_edge_tools_first(self):
        for query in ("fillet", "round"):
            top = [e.action for e in rank(query, catalog())[:3]]
            self.assertIn("FoamCAD_DirectPullEdgeRound", top, query)
        self.assertEqual(_first("fillet"), "FoamCAD_Fillet")
        # Word-start ranking: "round" is a word of Round Edge, only a
        # substring of "ground", which must rank below.
        actions = [e.action for e in rank("round", catalog())]
        grounds = [a for a in actions if "Ground" in a]
        if grounds:
            self.assertLess(actions.index("FoamCAD_DirectPullEdgeRound"), actions.index(grounds[0]))

    def test_the_plain_word_runs_the_part_tool(self):
        """PLAN-027 B (CS): BUG-3627, 3635, 3675, 3735, 3900. A full name still reaches the other tool."""
        for query, action in (("interference", "FoamCAD_Interference"), ("export", "FoamCAD_Export"),
                              ("export step", "FoamCAD_Export"), ("sketch", "FoamCAD_CreateSketch"),
                              ("project", "FoamCAD_CurveProject"), ("boundary", "FoamCAD_SurfaceBoundary"),
                              ("extend", "FoamCAD_SurfaceExtend")):
            self.assertEqual(_first(query), action, query)
        for query, action in (("new project", "FoamCAD_DocCreate"), ("boundary boss", "FoamCAD_BoundaryBoss"),
                              ("sketch extend", "Sketcher_Extend"), ("assembly interference",
                                                                     "FoamCAD_AssemblyInterference")):
            self.assertEqual(_first(query), action, query)

    def test_single_typo_still_matches(self):
        self.assertEqual(_first("filet"), "FoamCAD_Fillet")

    def test_every_word_must_match(self):
        self.assertEqual(rank("extrude zzzz", catalog()), [])

    def test_recent_commands_lead_an_empty_query_and_ties(self):
        entries = (Entry("Alpha", "A", "x"), Entry("Beta", "B", "x"), Entry("Gamma", "C", "x"))
        self.assertEqual([e.action for e in rank("", entries, recent=("C",))], ["C", "A", "B"])
        self.assertEqual(remember(["A", "B", "C"], "C"), ["C", "A", "B"])
        self.assertEqual(len(remember([str(i) for i in range(20)], "x", limit=8)), 8)

    def test_keywords_name_real_routes(self):
        routes = {button.action for _t, _g, button in iter_buttons()}
        self.assertEqual(sorted(set(SEARCH_KEYWORDS) - routes), [])


class DefaultKeyTests(unittest.TestCase):
    def test_single_keys_avoid_stock_single_key_accelerators(self):
        # Stock FoamCAD binds only 0-6 and Space as single keys.
        for key in TOOL_KEYS:
            self.assertEqual(len(key), 1)
            self.assertTrue(key.isalpha(), key)

    def test_key_commands_are_registered(self):
        registered = _registered()
        for command in TOOL_KEYS.values():
            if command.startswith("FoamCAD_"):
                self.assertIn(command, registered)

    def test_repeat_skips_help_commands(self):
        note_tool("FoamCAD_Pull")
        note_tool("FoamCAD_CommandSearch")
        self.assertEqual(last_tool(), "FoamCAD_Pull")


class ContextMenuTests(unittest.TestCase):
    def test_exit_isolation_only_while_isolated(self):
        labels = [label for label, _ in display_actions(True)]
        self.assertIn("Isolate", labels)
        self.assertNotIn("Exit isolation", labels)
        self.assertIn("Exit isolation", [l for l, _ in display_actions(False, isolated=True)])
        self.assertNotIn("Hide", [l for l, _ in display_actions(False)])

    def test_show_all_is_the_facade_command(self):
        # BUG-350: Std_ShowObjects shows consumed boolean operands (BUG-061).
        for selected in (False, True):
            commands = [command for _label, command in display_actions(selected)]
            self.assertIn("FoamCAD_ShowAll", commands)
            self.assertNotIn("Std_ShowObjects", commands)

    def test_rows_are_stock_or_registered(self):
        registered = _registered()
        for _label, command in display_actions(True, True, True) + list(VIEW_ACTIONS):
            self.assertTrue(command.startswith("Std_") or command in registered, command)


class OnboardingTests(unittest.TestCase):
    def test_fully_hidden_document_shows_result_shapes_and_containers(self):
        records = (
            ("Group", False, False, False, ()),
            ("Sketch", True, False, True, ()),
            ("Pad", True, False, False, ("Group",)),
            ("Wing", True, False, False, ()),
        )
        self.assertEqual(objects_to_show(records), ["Group", "Pad", "Wing"])

    def test_documents_with_something_visible_are_left_alone(self):
        self.assertEqual(objects_to_show((("A", True, True, False, ()), ("B", True, False, False, ()))), [])
        self.assertEqual(objects_to_show((("Origin", False, False, False, ()),)), [])

    def test_tour_uses_registered_commands_and_stock_samples(self):
        registered = _registered()
        for step in TOUR:
            self.assertTrue(step.command.startswith("Std_") or step.command in registered, step.command)
        self.assertIn("Schenkel.stp", SAMPLES)


if __name__ == "__main__":
    unittest.main()
