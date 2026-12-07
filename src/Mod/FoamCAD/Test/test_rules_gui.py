# SPDX-License-Identifier: LGPL-2.1-or-later
"""The §12.8 rule builder's GUI surface (Gui/panel_rules.py).

§12.8 lists eighteen predicate families and requires that "rules must be
previewable and must report how many entities they match". The engine has met
that for a while; the GUI exposed one predicate through a `QInputDialog`. What
these tests protect is the *join* -- that the builder offers what this build
registers, composes rules the engine will actually parse, and reports the count
without dressing zero up as success.

Four properties, and each of them is a way the surface could rot quietly:

1. **The vocabulary is the engine's, not a copy.** Every registered predicate
   is offered, every offered predicate's parameters are read off its own
   dataclass, and the boolean combinators are discovered by field type rather
   than by name. A hardcoded list is how a predicate became unreachable in the
   first place, and the drift would be silent.

2. **A composed rule round-trips through the engine's own parser.** Every rule
   the builder can emit is fed to `predicate_from_dict` / `from_dict` here. A
   control that builds rules the engine rejects is worse than one that builds
   fewer rules.

3. **The GUI does not evaluate.** Asserted over the syntax tree: nothing in
   `panel_rules.py` calls `matches`, `evaluate` or `preview` on an engine
   object, and the panel reaches the Facade through `invoke`/`preview` from
   `Gui.commands` (§3.5). A second rule engine in a dock widget would be free
   to disagree with the certified one.

4. **Zero is reported as zero.** The headline states the count in words for
   every outcome, and a command that produced no match renders no rows and
   says why -- an empty table with no number reads as "it worked".

Runs without FoamCAD or Qt. `Gui/commands.py` imports FoamCAD and FoamGui at
module scope, so both are stubbed; Qt is never imported, which is itself the
assertion that the rule-composing half of the panel is pure.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


# Additive, not wholesale: `sys.modules` is process-wide and a sibling test
# module under `unittest discover` may already have bound its own stub.
if not hasattr(_stub("FoamCAD"), "ActiveDocument"):
    _stub("FoamCAD").ActiveDocument = None
_stub("FoamGui")
if not hasattr(_stub("FoamApp"), "ActiveDocument"):  # the renamed App module (PLAN-018)
    _stub("FoamApp").ActiveDocument = None

with _STUBS:
    from foamcad.semantic.rules import (  # noqa: E402
        EntityKind,
        Predicate,
        RuleError,
        SelectionRuleDefinition,
        predicate_from_dict,
        registered_predicates,
    )

    from Gui import commands_direct  # noqa: E402
    from Gui import panel_rules  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


# -- 1. the vocabulary is the engine's ------------------------------------


class TestVocabularyComesFromTheRegistry(unittest.TestCase):
    def test_every_registered_predicate_is_offered(self):
        self.assertEqual(
            sorted(panel_rules.predicate_kinds()), sorted(registered_predicates())
        )

    def test_the_offered_list_is_not_a_literal_in_the_module(self):
        """A hardcoded copy drifts; this is the test that would catch one.

        Asserted over the syntax tree rather than by grep, because the module
        docstring discusses the registry at length and a text search would be
        satisfied by the prose.
        """
        tree = ast.parse(
            (_MODULE / "Gui" / "panel_rules.py").read_text(encoding="utf-8")
        )
        known = set(registered_predicates())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                continue
            literals = {
                e.value
                for e in node.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            }
            # Two predicate names sitting in one literal collection is a list
            # of predicates. One is a legitimate mention; three is a copy.
            self.assertLess(
                len(literals & known),
                3,
                "panel_rules.py appears to hold a hardcoded predicate list: %s"
                % sorted(literals & known),
            )

    def test_every_offered_predicate_resolves_to_its_class(self):
        """Field introspection must work for all of them, not most of them."""
        self.assertEqual(
            sorted(panel_rules._predicate_classes()), sorted(registered_predicates())
        )

    def test_field_specs_match_the_predicate_dataclass(self):
        import dataclasses  # noqa: PLC0415

        classes = panel_rules._predicate_classes()
        for kind in panel_rules.predicate_kinds():
            with self.subTest(predicate=kind):
                declared = [f.name for f in dataclasses.fields(classes[kind])]
                offered = [name for name, _t, _d in panel_rules.field_specs(kind)]
                self.assertEqual(offered, declared)

    def test_every_declared_type_has_an_editor(self):
        """`unknown` is a real outcome, but it must not be the common one.

        A parameter the form cannot type is edited as free text and labelled as
        such -- honest, and much worse than a real widget. If a future
        predicate introduces a type this file cannot classify, this fails and
        somebody adds the widget rather than shipping a text box.
        """
        for kind in panel_rules.predicate_kinds():
            for name, declared, _default in panel_rules.field_specs(kind):
                with self.subTest(predicate=kind, field=name):
                    self.assertNotEqual(
                        panel_rules.widget_kind(declared),
                        "unknown",
                        "%s.%s is declared %s" % (kind, name, declared),
                    )

    def test_the_combinators_are_discovered_by_field_type(self):
        """§12.8's boolean combinations, found in the engine rather than named."""
        self.assertEqual(panel_rules.container_field("and"), ("terms", True))
        self.assertEqual(panel_rules.container_field("or"), ("terms", True))
        self.assertEqual(panel_rules.container_field("not"), ("term", False))

    def test_a_leaf_predicate_is_not_a_container(self):
        self.assertIsNone(panel_rules.container_field("surface_type"))
        self.assertIsNone(panel_rules.container_field("area_range"))

    def test_enum_parameters_offer_only_engine_values(self):
        """A combo box must not be able to offer a value `parse_*` refuses."""
        self.assertEqual(
            set(panel_rules.enum_values("SurfaceType")),
            {t.value for t in __import__(
                "foamcad.semantic.region", fromlist=["SurfaceType"]
            ).SurfaceType},
        )
        self.assertEqual(
            set(panel_rules.enum_values("EntityKind")), {k.value for k in EntityKind}
        )
        self.assertEqual(panel_rules.enum_values("str"), ())


# -- 2. what the builder composes, the engine parses ----------------------


class TestComposedRulesParse(unittest.TestCase):
    """Every rule this builder can emit must be one the engine accepts."""

    #: The nine predicates the engine refuses until the user fills something
    #: in, with the field that has to be filled. Named here rather than
    #: worked around, because the alternative -- seeding a bound so the term
    #: opens "valid" -- would send a constraint the user did not state. A
    #: `minimum` of 0 is neutral on an unsigned distance and is a real filter
    #: on a signed one, so the neutral-looking seed is the one that narrows a
    #: rule behind the user's back. The engine's own refusal message names the
    #: missing field, and the panel shows it verbatim on Preview; no rule can
    #: be applied without a preview, so an incomplete term cannot reach a
    #: selection.
    INCOMPLETE_BY_DESIGN = {
        "area_range": "minimum/maximum",
        "centroid_range": "axis",
        "distance_from_axis": "minimum/maximum",
        "distance_from_body": "minimum/maximum",
        "distance_from_plane": "minimum/maximum",
        "distance_from_point": "minimum/maximum",
        "length_range": "minimum/maximum",
        "loop_count": "minimum/maximum",
        "radius_range": "minimum/maximum",
    }

    def test_a_default_term_of_every_kind_round_trips(self):
        for kind in panel_rules.predicate_kinds():
            if kind in self.INCOMPLETE_BY_DESIGN:
                continue
            with self.subTest(predicate=kind):
                node = panel_rules.new_node(kind)
                if panel_rules.container_field(kind) == ("term", False):
                    node["children"].append(panel_rules.new_node("always"))
                payload = panel_rules.node_to_dict(node)
                predicate = predicate_from_dict(payload)
                self.assertIsInstance(predicate, Predicate)
                self.assertEqual(predicate.kind, kind)

    def test_the_incomplete_terms_are_exactly_the_nine_listed(self):
        """The list above must be the truth, not a stale note.

        If a predicate stops needing a bound, or a new one starts, this fails
        and the report of what the builder can and cannot open valid gets
        corrected rather than quietly going out of date.
        """
        refused = set()
        for kind in panel_rules.predicate_kinds():
            node = panel_rules.new_node(kind)
            if panel_rules.container_field(kind) == ("term", False):
                node["children"].append(panel_rules.new_node("always"))
            try:
                predicate_from_dict(panel_rules.node_to_dict(node))
            except RuleError:
                refused.add(kind)
        self.assertEqual(refused, set(self.INCOMPLETE_BY_DESIGN))

    def test_filling_the_missing_field_makes_the_term_parse(self):
        """The refusal must be a step away from a rule, not a dead end."""
        for kind, missing in self.INCOMPLETE_BY_DESIGN.items():
            with self.subTest(predicate=kind):
                node = panel_rules.new_node(kind)
                if missing == "axis":
                    node["params"]["axis"] = "z"
                    node["params"]["minimum"] = 0.0
                else:
                    node["params"]["minimum"] = 0.0
                predicate = predicate_from_dict(panel_rules.node_to_dict(node))
                self.assertEqual(predicate.kind, kind)

    def test_a_seeded_vector_is_never_zero_length(self):
        """Half the Vector-typed predicates refuse a zero-length one.

        The declared type cannot tell a direction from a point, so the seed has
        to be valid read either way; a builder that opened every direction term
        in a state the engine rejects would be a builder nobody used twice.
        """
        for kind in panel_rules.predicate_kinds():
            for name, declared, default in panel_rules.field_specs(kind):
                if panel_rules.widget_kind(declared) != "vector":
                    continue
                with self.subTest(predicate=kind, field=name):
                    seed = panel_rules.seed_value(declared, default)
                    self.assertTrue(
                        any(abs(float(c)) > 0.0 for c in seed), (kind, name, seed)
                    )

    def test_an_optional_bound_is_omitted_not_sent_as_null(self):
        node = panel_rules.new_node("area_range")
        self.assertEqual(node["params"], {"minimum": None, "maximum": None})
        self.assertEqual(
            panel_rules.node_to_dict(node), {"predicate": "area_range"}
        )
        # And the engine reads a bound that *is* sent as the only constraint,
        # rather than pairing it with a zero the user never typed.
        node["params"]["maximum"] = 250.0
        predicate = predicate_from_dict(panel_rules.node_to_dict(node))
        self.assertIsNone(predicate.minimum)
        self.assertEqual(predicate.maximum, 250.0)

    def test_a_constrained_bound_is_sent(self):
        node = panel_rules.new_node("area_range")
        node["params"]["minimum"] = 100.0
        self.assertEqual(
            panel_rules.node_to_dict(node),
            {"predicate": "area_range", "minimum": 100.0},
        )

    def test_boolean_composition_nests(self):
        """§12.8's boolean combinations, as the tree the user builds them in."""
        root = panel_rules.new_node("and")
        planar = panel_rules.new_node("surface_type")
        planar["params"]["surface_type"] = "plane"
        alternation = panel_rules.new_node("or")
        for value in ("cylinder", "cone"):
            term = panel_rules.new_node("surface_type")
            term["params"]["surface_type"] = value
            alternation["children"].append(term)
        negation = panel_rules.new_node("not")
        negation["children"].append(panel_rules.new_node("is_internal"))
        root["children"] = [planar, alternation, negation]

        payload = panel_rules.node_to_dict(root)
        self.assertEqual(payload["predicate"], "and")
        self.assertEqual(len(payload["terms"]), 3)
        self.assertEqual(payload["terms"][1]["predicate"], "or")
        self.assertEqual(len(payload["terms"][1]["terms"]), 2)
        self.assertEqual(payload["terms"][2]["term"]["predicate"], "is_internal")

        predicate = predicate_from_dict(payload)
        # The engine's own description proves it parsed the structure, not just
        # the names -- an `or` flattened into the `and` would read differently.
        self.assertIn(" or ", predicate.describe())
        self.assertIn("not ", predicate.describe())

    def test_an_empty_not_is_refused_before_it_reaches_the_engine(self):
        """The one structural gap the engine answers with a KeyError.

        Refused here as a form-completeness problem, with a message that says
        what to do, rather than sent so the handler can roll back on it.
        """
        node = panel_rules.new_node("not")
        with self.assertRaises(panel_rules.RuleBuildError):
            panel_rules.node_to_dict(node)

    def test_an_empty_and_is_a_rule_not_a_mistake(self):
        """The engine documents an empty `and` as `always`; it is sent as written."""
        payload = panel_rules.node_to_dict(panel_rules.new_node("and"))
        self.assertEqual(payload, {"predicate": "and", "terms": []})
        self.assertEqual(predicate_from_dict(payload).describe(), "always")

    def test_the_rule_payload_is_a_full_definition(self):
        rule = panel_rules.rule_dict(
            panel_rules.new_node("and"), entity_kind="face", name="planar"
        )
        definition = SelectionRuleDefinition.from_dict(rule)
        self.assertIs(definition.entity_kind, EntityKind.FACE)
        self.assertEqual(definition.name, "planar")

    def test_a_blank_required_text_field_is_sent_not_second_guessed(self):
        """A rule that matches nothing is the engine's answer to give, not ours.

        `parent_body` with a blank name is a valid rule that selects nothing.
        The builder sends it and the count says zero; refusing it here would be
        the GUI deciding what a rule means.
        """
        node = panel_rules.new_node("parent_body")
        payload = panel_rules.node_to_dict(node)
        self.assertEqual(payload, {"predicate": "parent_body", "name": ""})
        self.assertIsInstance(predicate_from_dict(payload), Predicate)

    def test_a_term_cannot_be_dropped_into_a_full_not(self):
        """`not` takes exactly one term, and the builder must respect arity.

        Otherwise a rule becomes unparseable one click at a time: the tree
        would show two operands under a `not` and the engine would refuse the
        whole rule with a message about a structure the user did not build.
        """
        root = panel_rules.new_node("and")
        negation = panel_rules.new_node("not")
        negation["children"].append(panel_rules.new_node("surface_type"))
        root["children"].append(negation)

        self.assertTrue(panel_rules.can_accept(root))
        self.assertFalse(panel_rules.can_accept(negation))
        # Adding while the negated term is selected steps up past the full
        # `not` to the enclosing `and`.
        self.assertEqual(panel_rules.insertion_path(root, (0, 0)), ())
        self.assertEqual(panel_rules.insertion_path(root, (0,)), ())

    def test_a_term_added_beside_an_alternative_joins_the_alternation(self):
        """"Add another alternative" must mean the `or`, not the top level."""
        root = panel_rules.new_node("and")
        alternation = panel_rules.new_node("or")
        alternation["children"].append(panel_rules.new_node("surface_type"))
        root["children"].append(alternation)
        self.assertEqual(panel_rules.insertion_path(root, (0, 0)), (0,))

    def test_node_at_addresses_a_term_by_position(self):
        """Terms are addressed by path because Qt copies dicts in item data.

        A `QTreeWidgetItem` round-trips a Python dict through a QVariant and
        hands back a copy, so a builder that stored the term there edited a
        copy and sent the unedited original -- a divergence a preview cannot
        catch, because the preview would evaluate the same wrong rule.
        """
        root = panel_rules.new_node("and")
        alternation = panel_rules.new_node("or")
        leaf = panel_rules.new_node("surface_type")
        alternation["children"].append(leaf)
        root["children"].append(alternation)
        self.assertIs(panel_rules.node_at(root, ()), root)
        self.assertIs(panel_rules.node_at(root, (0,)), alternation)
        self.assertIs(panel_rules.node_at(root, (0, 0)), leaf)
        self.assertIsNone(panel_rules.node_at(root, (0, 9)))

    def test_an_unknown_predicate_kind_is_the_engines_refusal(self):
        node = {"kind": "no_such_predicate", "params": {}, "children": []}
        with self.assertRaises(RuleError):
            predicate_from_dict(panel_rules.node_to_dict(node))


# -- 3. the GUI does not evaluate -----------------------------------------


class TestTheGuiIsNotASecondRuleEngine(unittest.TestCase):
    """§3.5: every evaluation goes through a committed Facade command."""

    def setUp(self):
        self.tree = ast.parse(
            (_MODULE / "Gui" / "panel_rules.py").read_text(encoding="utf-8"),
            filename="panel_rules.py",
        )

    def test_no_predicate_is_evaluated_in_the_panel(self):
        forbidden = {"matches", "evaluate", "explain", "reinvoke"}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(
                    node.func.attr,
                    forbidden,
                    "panel_rules.py evaluates a rule at line %d" % node.lineno,
                )

    def test_the_panel_reaches_the_facade_through_commands(self):
        """`preview` and `invoke` come from `Gui.commands`, not a local copy."""
        imported = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom) and node.module in (
                "commands",
                ".commands",
                "Gui.commands",
            ):
                imported.update(alias.name for alias in node.names)
        self.assertIn("preview", imported)
        self.assertIn("invoke", imported)

    def test_the_panel_defines_no_preview_of_its_own(self):
        """§15.2's dry run exists so a panel does not write a second one."""
        defined = {
            node.name
            for node in ast.walk(self.tree)
            if isinstance(node, ast.FunctionDef)
        }
        self.assertNotIn("preview", defined)
        self.assertNotIn("invoke", defined)

    def test_the_panel_names_one_operation(self):
        self.assertEqual(panel_rules.OPERATION, "DIRECT.SELECT.RULE")

    def test_qt_is_not_imported_at_module_scope(self):
        """The rule-composing half must load in a session with no GUI."""
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(alias.name.startswith("PySide"))


# -- 4. the count is reported honestly ------------------------------------


class TestTheCountIsReported(unittest.TestCase):
    """§12.8: "must report how many entities they match" -- including zero."""

    def test_a_match_states_the_count(self):
        text = panel_rules.match_headline(
            {"count": 6, "evaluated": 6, "target": "Box"}
        )
        self.assertIn("6 of 6", text)
        self.assertIn("Box", text)

    def test_zero_is_stated_in_words(self):
        text = panel_rules.match_headline(
            {"count": 0, "evaluated": 6, "target": "Box"}
        )
        self.assertIn("0 of 6", text)
        self.assertIn("selects nothing", text)

    def test_nothing_evaluated_is_distinguished_from_nothing_matched(self):
        """Two different facts. Reporting them the same way hides a broken target."""
        text = panel_rules.match_headline(
            {"count": 0, "evaluated": 0, "target": "Box"}
        )
        self.assertIn("evaluated against nothing", text)

    def test_the_term_breakdown_is_rendered(self):
        lines = panel_rules.explain_lines(
            {
                "explain": {
                    "candidates": 6,
                    "of_declared_kind": 6,
                    "terms": [
                        {
                            "predicate": "surface_type",
                            "description": "surface is cylinder",
                            "admits": 0,
                        }
                    ],
                }
            }
        )
        self.assertTrue(any("surface_type admits 0" in line for line in lines))

    def test_no_explain_means_no_invented_breakdown(self):
        self.assertEqual(panel_rules.explain_lines({"count": 1}), [])

    def test_a_dry_run_is_not_reported_as_a_failure(self):
        """A preview comes back PLANNED, so `succeeded` is False for all of them."""
        result = _Result("planned", "dry run: plan produced, no mutation committed")
        lines = panel_rules.result_lines(result)
        self.assertIn("planned", lines[0])
        self.assertFalse(any("fail" in line.lower() for line in lines))

    def test_a_refusal_is_reported_in_the_engines_own_words(self):
        result = _Result("rolled_back", "DIRECT.SELECT.RULE: unknown predicate 'x'")
        self.assertIn(
            "unknown predicate 'x'", "\n".join(panel_rules.result_lines(result))
        )

    def test_no_document_is_not_an_empty_answer(self):
        self.assertIn("no active document", panel_rules.result_lines(None)[0])

    def test_the_match_payload_is_found_by_artifact_kind(self):
        payload = {"count": 2}
        result = _Result("planned", "", [_Artifact("selection_rule", payload)])
        self.assertIs(panel_rules.match_payload(result), payload)

    def test_a_result_without_a_match_yields_no_payload(self):
        """Which is what makes the panel render no rows rather than an empty table."""
        self.assertIsNone(panel_rules.match_payload(_Result("rolled_back", "boom")))


class _Status:
    def __init__(self, value):
        self.value = value


class _Artifact:
    def __init__(self, kind, payload):
        self.kind = kind
        self.payload = payload


class _Result:
    """The narrow slice of `CommandResult` the panel's pure half reads."""

    def __init__(self, status, message, artifacts=()):
        self.status = _Status(status)
        self.command_id = "DIRECT.SELECT.RULE"
        self.message = message
        self.warnings = []
        self.artifacts = list(artifacts)


# -- 5. what cannot work here is disclosed --------------------------------


class TestTheBuilderDisclosesWhatCannotMatch(unittest.TestCase):
    """§3.10: a predicate that always reports 0 must not be offered in silence."""

    def test_the_dead_list_is_the_engine_s_answer(self):
        from foamcad.semantic.rules import (
            FACE_EXTRACTION_FIELDS,
            unmatchable_predicates,
        )

        self.assertEqual(
            panel_rules.unmatchable_kinds(),
            unmatchable_predicates(FACE_EXTRACTION_FIELDS),
        )

    def test_exactly_the_predicates_reading_unextractable_fields(self):
        """Named, so a change to either side of the seam shows up here.

        Colour, layer and imported label arrive with §8.3 import metadata; the
        creating feature and operation live in the revision journal; a tag is
        applied after extraction; and a face has no length. None of the five
        sources is a shape, which is why no amount of work on `face_info`
        reaches them.
        """
        self.assertEqual(
            panel_rules.unmatchable_kinds(),
            (
                "color",
                "created_by_feature",
                "created_by_operation",
                "has_tag",
                "label",
                "layer",
                "length_range",
            ),
        )

    def test_a_note_names_the_field_and_the_command(self):
        note = panel_rules.limitation_note("color")
        self.assertIn("color", note)
        self.assertIn(panel_rules.OPERATION, note)
        self.assertIn("0", note)

    def test_matchable_predicates_carry_no_note(self):
        """A warning on a rule that works teaches users to ignore warnings."""
        for kind in ("surface_type", "area_range", "loop_count", "is_opening",
                     "free_edges", "parent_body", "parent_component", "and"):
            self.assertEqual(panel_rules.limitation_note(kind), "", kind)

    def test_nothing_is_removed_from_the_vocabulary(self):
        offered = set(panel_rules.predicate_kinds())
        for kind in panel_rules.unmatchable_kinds():
            self.assertIn(kind, offered)


# -- the command that opens it --------------------------------------------


class TestSelectByRuleCommand(unittest.TestCase):
    """§3.10: the tooltip must describe the surface that now exists."""

    def setUp(self):
        self.command = commands_direct.SelectByRule

    def test_the_stale_disclosure_is_gone(self):
        """It used to say the other families were Facade-only. They are not.

        A disclosure that was true when written and is false now is exactly as
        misleading as one that was never true, and this is the assertion that
        keeps the old wording from coming back.
        """
        tip = self.command.tool_tip.lower()
        for stale in ("facade", "rule= parameter", "surface is", "does not pretend"):
            self.assertNotIn(stale, tip)

    def test_the_tooltip_promises_preview_and_a_count(self):
        tip = self.command.tool_tip.lower()
        self.assertIn("preview", tip)
        self.assertIn("how many", tip)

    def test_the_tooltip_still_discloses_that_a_match_can_move(self):
        """12.13 puts rule selectors on the remapping ladder; a user must know."""
        self.assertIn("can move", self.command.tool_tip)

    def test_the_one_predicate_prompt_is_gone(self):
        """The `QInputDialog` surface-type list must not survive the change."""
        self.assertFalse(hasattr(commands_direct, "_SURFACE_TYPES"))
        source = (_MODULE / "Gui" / "commands_direct.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="commands_direct.py")
        activated = None
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "SelectByRule":
                activated = node
        self.assertIsNotNone(activated)
        for node in ast.walk(activated):
            if isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, ("getItem", "getMultiLineText"))

    def test_the_command_still_names_its_matrix_row(self):
        self.assertEqual(self.command.operation_id, "DIRECT.SELECT.RULE")

    def test_the_command_inherits_disclosure_and_availability(self):
        """3.10: `_FoamCADCommand` consults the registry; this must not reimplement."""
        self.assertIs(
            self.command.GetResources, commands_direct._FoamCADCommand.GetResources
        )
        self.assertIs(
            self.command.IsActive, commands_direct._FoamCADCommand.IsActive
        )


class TestTheMatchBecomesARegion(unittest.TestCase):
    """A6-31: the match previews live and can be named as one surface region."""

    def test_members_come_from_the_match(self):
        payload = {"target": "Box", "faces": ["Face2", "Face5", "Edge1"]}
        self.assertEqual(panel_rules.match_members("Other", payload), ["Box.Face2", "Box.Face5"])
        self.assertEqual(panel_rules.match_members("Box", {"faces": ["Face1"]}), ["Box.Face1"])
        self.assertEqual(panel_rules.match_members("Box", None), [])

    def test_live_preview_and_the_region_button_are_wired(self):
        source = SOURCE if "SOURCE" in globals() else open(panel_rules.__file__, encoding="utf-8").read()
        tree = ast.parse(source)
        bodies = {n.name: ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn("_foamcad_live_preview.start()", bodies["_invalidate_preview"])
        self.assertIn("create_region_from_match(dock)", bodies["_build"])
        self.assertIn("invoke('SEM.SURFACE.CREATE'", bodies["create_region_from_match"])
        self.assertIn("then=done", bodies["create_region_from_match"])
        self.assertGreater(panel_rules.LIVE_PREVIEW_MS, 0)


class TestTheLivePreviewNeverReplacesAnAnswer(unittest.TestCase):
    """BUG-2647: the debounced live preview landed after an explicit Preview and put "calculating" back on the
    headline (and a new request in `_foamcad_asked`) though the rule had not changed."""

    ASKED = ("Box", "{rule}", "[]")

    def test_an_unchanged_request_in_flight_or_current_is_skipped(self):
        self.assertEqual(panel_rules.live_repeat(self.ASKED, tuple(self.ASKED), None, None), "skip")

    def test_the_landed_answer_is_reused_on_the_same_revision_only(self):
        landed = (self.ASKED, ("Doc", 7), object())
        self.assertEqual(panel_rules.live_repeat(self.ASKED, None, landed, ("Doc", 7)), "reuse")
        self.assertEqual(panel_rules.live_repeat(self.ASKED, None, landed, ("Doc", 8)), "run")    # the body changed
        self.assertEqual(panel_rules.live_repeat(self.ASKED, None, landed, None), "run")          # no facade
        self.assertEqual(panel_rules.live_repeat(("Box", "{other}", "[]"), None, landed, ("Doc", 7)), "run")
        self.assertEqual(panel_rules.live_repeat(self.ASKED, ("Box", "{other}", "[]"), None, None), "run")

    def test_preview_stops_the_pending_live_timer_first_and_the_timer_says_it_is_live(self):
        tree = ast.parse((_MODULE / "Gui" / "panel_rules.py").read_text(encoding="utf-8"))
        bodies = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        source = ast.unparse(bodies["preview_rule"])
        self.assertIn("timer.stop()", source)
        self.assertLess(source.index("timer.stop()"), source.index("_compose(dock)"))  # before any early return
        self.assertIn("live_repeat(", source)
        self.assertLess(source.index("live_repeat("), source.index("asynchronous(completed, pending)"))
        self.assertIn("preview_rule(dock, live=True)", ast.unparse(bodies["_build"]))
        self.assertIn("_foamcad_landed", ast.unparse(bodies["_preview_landed"]))



class TestPlainLanguageAndSaving(unittest.TestCase):
    """A6-31: plain predicate names, a pick box for the target, and Save as selection."""

    SOURCE = (_MODULE / "Gui" / "panel_rules.py").read_text(encoding="utf-8")

    def test_every_registered_predicate_has_a_plain_name(self):
        missing = [k for k in panel_rules.predicate_kinds() if k not in panel_rules.PLAIN_KINDS]
        self.assertEqual(missing, [], "add a plain name to PLAIN_KINDS")
        for kind in panel_rules.predicate_kinds():
            self.assertNotIn("_", panel_rules.plain_kind(kind), kind)
        self.assertEqual(panel_rules.plain_kind("area_range"), "Area between")
        self.assertEqual(panel_rules.plain_kind("brand_new_kind"), "Brand new kind")

    def test_unmeasured_kinds_carry_the_mark_and_the_tree_speaks_plainly(self):
        self.assertIn("plain_kind(kind) + (tr(UNMEASURED_MARK) if kind in dead", self.SOURCE)
        self.assertIn('plain_kind(node["kind"])', self.SOURCE)
        self.assertNotIn("no data on this path\" % kind", self.SOURCE)

    def test_save_selection_params(self):
        rule = {"kind": "always"}
        self.assertEqual(panel_rules.save_selection_params(" inlet faces ", ["B.Face1"], rule),
                         {"name": "inlet faces", "members": ["B.Face1"], "rule": rule})
        self.assertEqual(panel_rules.save_selection_params("", ("B.Face2",), rule)["name"], "Rule selection")

    def test_the_target_is_a_pick_box_and_the_match_can_be_saved(self):
        for text in ('setObjectName("FoamCADRulesPickTarget")', "from_selection.setCheckable(True)",
                     "from_selection.toggled.connect(lambda on: _arm_target_pick(dock, on))",
                     'setObjectName("FoamCADRuleSaveSelection")',
                     "save_button.clicked.connect(lambda: save_match_as_selection(dock))",
                     'invoke("SEM.SELECTION.SAVE", then=done, **params)'):
            self.assertIn(text, self.SOURCE)
        self.assertIn("Selection.removeObserver", self.SOURCE, "the pick box releases its observer")


if __name__ == "__main__":
    unittest.main()
