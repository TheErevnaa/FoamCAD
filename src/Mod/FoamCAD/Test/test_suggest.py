# SPDX-License-Identifier: LGPL-2.1-or-later
"""R5 P10: the expansions a pick offers, checked against the engine.

The dock, its buttons and the selection observer need a GUI session. What is
testable here is what the dock would *say*: which intents it offers, how a
count becomes a phrase, and -- the assertion that matters most -- that the list
of intents is the engine's list rather than a copy of it.

That last one is the whole point of P10. Seven of `SelectionIntent`'s eleven
values reached no GUI control at all before this; they were reachable only by
passing `intent=` to the Facade by hand. A hardcoded list here would let the
same thing happen again silently, so the correspondence is asserted in both
directions and an intent added to the engine fails a test.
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

from panel_suggest import (  # noqa: E402
    DOCK_NAME,
    LABELS,
    MINIMUM_MATCH,
    SEED_INTENT,
    intents,
    label,
    offered,
    phrase,
    summary,
)

from foamcad.direct.selection import SelectionIntent  # noqa: E402


class TestTheOfferedIntentsAreTheEnginesIntents(unittest.TestCase):
    """Correspondence in both directions, against `SelectionIntent` itself."""

    def test_every_intent_but_the_seed_is_offered(self):
        engine = {member.value for member in SelectionIntent}
        self.assertIn(SEED_INTENT, engine, "the seed intent left the engine")
        self.assertEqual(set(intents()), engine - {SEED_INTENT})

    def test_nothing_is_offered_that_the_engine_does_not_have(self):
        engine = {member.value for member in SelectionIntent}
        for intent in intents():
            self.assertIn(intent, engine, "%s is not an engine intent" % intent)

    def test_the_seed_intent_is_not_a_suggestion(self):
        # `single` is the pick itself; offering it would be a button that
        # reselects what the user just clicked.
        self.assertNotIn(SEED_INTENT, intents())

    def test_the_list_is_not_the_four_that_already_had_menu_entries(self):
        # P10's premise: four intents were reachable, seven were not.
        already = {"tangent_chain", "coplanar", "same_radius", "all_holes"}
        self.assertTrue(already < set(intents()))
        self.assertGreaterEqual(
            len(set(intents()) - already), 6, "the unreachable intents stayed unreachable"
        )

    def test_every_intent_has_a_label_and_a_noun(self):
        for intent in intents():
            name, noun = LABELS[intent]
            self.assertTrue(name.strip())
            self.assertTrue(noun.strip())
            self.assertLessEqual(len(name), 16, "%r is too wide for a row" % name)
            self.assertEqual(label(intent), name)

    def test_the_labels_are_distinct(self):
        names = [LABELS[intent][0] for intent in intents()]
        self.assertEqual(len(names), len(set(names)), "two rows read the same")


class TestTheRowReadsAsASentence(unittest.TestCase):
    def test_a_count_and_a_noun_make_the_phrase(self):
        self.assertEqual(phrase("same_radius", 22), "22 faces with the same radius")
        self.assertEqual(phrase("all_holes", 3), "3 openings through the solid")

    def test_an_unlabelled_intent_says_nothing(self):
        self.assertEqual(phrase("no_such_intent", 5), "")
        self.assertEqual(phrase("", 5), "")
        self.assertEqual(label("no_such_intent"), "")

    def test_every_phrase_starts_with_its_number(self):
        for intent in intents():
            self.assertTrue(phrase(intent, 7).startswith("7 "))


class TestWhichRowsSurvive(unittest.TestCase):
    """§3.10: a row that selects what is already selected is a dead control."""

    def test_an_intent_matching_only_the_seed_is_not_offered(self):
        self.assertEqual(offered({"coplanar": 1}), ())
        self.assertEqual(offered({"coplanar": 0}), ())

    def test_an_intent_matching_more_than_the_seed_is_offered(self):
        rows = offered({"coplanar": 2})
        self.assertEqual(rows, (("coplanar", 2, "2 faces in the same plane"),))

    def test_the_threshold_is_what_it_claims_to_be(self):
        self.assertEqual(MINIMUM_MATCH, 2)
        self.assertEqual(offered({"coplanar": MINIMUM_MATCH - 1}), ())
        self.assertEqual(len(offered({"coplanar": MINIMUM_MATCH})), 1)

    def test_an_intent_that_could_not_be_asked_is_not_shown_as_zero(self):
        # "0 faces" and "we could not evaluate this" are different statements.
        # An intent whose evaluation raised is absent from the mapping, and the
        # tab must not turn that absence into a confident zero.
        self.assertEqual(offered({}), ())
        self.assertEqual(offered(None), ())
        self.assertEqual(offered({"coplanar": None}), ())

    def test_rows_come_back_in_the_declared_order(self):
        counts = {intent: 5 for intent in intents()}
        self.assertEqual([row[0] for row in offered(counts)], list(intents()))

    def test_a_mixed_result_keeps_only_the_useful_rows(self):
        counts = dict.fromkeys(intents(), 1)
        counts["same_radius"] = 22
        counts["all_holes"] = 4
        rows = offered(counts)
        self.assertEqual([row[0] for row in rows], ["same_radius", "all_holes"])
        self.assertEqual(rows[0][2], "22 faces with the same radius")


class TestTheSummaryLine(unittest.TestCase):
    def test_no_rows_says_so_plainly(self):
        self.assertEqual(summary(()), "No related faces for this pick.")

    def test_the_summary_names_the_seed(self):
        rows = offered({"coplanar": 4, "all_holes": 2})
        self.assertEqual(summary(rows, "Face7"), "2 ways to expand this pick of Face7:")

    def test_the_count_reads_as_english(self):
        self.assertIn(" 1 way ", " " + summary(offered({"coplanar": 4})) + " ")
        self.assertIn("2 ways", summary(offered({"coplanar": 4, "all_holes": 2})))

    def test_the_summary_survives_an_unnamed_seed(self):
        rows = offered({"coplanar": 4})
        self.assertEqual(summary(rows), "1 way to expand this pick:")


class TestThePanelDefersToTheEngine(unittest.TestCase):
    """Structural: no second selection engine, and nothing written."""

    def setUp(self):
        self.source = (_MODULE / "Gui" / "panel_suggest.py").read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def _function(self, name):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
        raise AssertionError("%s not found in Gui/panel_suggest.py" % name)

    def test_every_count_comes_from_the_shipped_operation(self):
        counts = ast.unparse(self._function("counts_for"))
        self.assertIn("'DIRECT.SELECT'", counts)
        self.assertIn("intent=intent", counts)

    def test_the_row_applies_the_operation_it_counted(self):
        # The button must run what the row promised, not a near neighbour.
        applied = ast.unparse(self._function("apply_intent"))
        self.assertIn("'DIRECT.SELECT'", applied)
        self.assertIn("intent=intent", applied)
        self.assertIn("_reflect_selection", applied)

    def test_the_panel_computes_no_geometry(self):
        for forbidden in ("import Part", ".Shape =", "recompute(", "stack_expand"):
            self.assertNotIn(
                forbidden, self.source, "the panel must not %s" % forbidden
            )

    def test_the_panel_writes_nothing_to_the_document(self):
        # Every operation it runs is `DIRECT.SELECT`, which the handler
        # documents as read-only; there is no second operation id in the file.
        operations = {
            node.value
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.isupper()
            and "." in node.value
        }
        self.assertEqual(operations, {"DIRECT.SELECT"})

    def test_a_hidden_dock_is_not_evaluated(self):
        # Ten intents per selection change is real work; spending it on a
        # panel nobody is looking at would slow every click on a large part.
        refresh = ast.unparse(self._function("refresh_suggestions"))
        self.assertIn("isVisible()", refresh)

    def test_suggestions_are_for_one_seed(self):
        seed = ast.unparse(self._function("_seed"))
        self.assertIn("len(entries) != 1", seed)
        self.assertIn("startswith('Face')", seed)

    def test_the_module_needs_no_application_to_import(self):
        module_level = {
            alias.name
            for node in self.tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertFalse(module_level & {"FoamApp", "FoamGui"})
        self.assertIn("import FoamGui", self.source, "the runtime half vanished")

    def test_the_dock_is_registered_with_the_shell(self):
        init = (_MODULE / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn(
            '("suggestions", "Gui.panel_suggest", "install_suggestions")', init
        )
        self.assertEqual(DOCK_NAME, "FoamCADSuggest")


if __name__ == "__main__":
    unittest.main()
