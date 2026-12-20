# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the Named Regions GUI command family (5.4, 12.11-12.17, 3.5).

`Gui/commands_regions.py` closes nine matrix rows that declared `gui=required`
and had no command at all. What is testable without Qt is exactly what matters
most about them: that each one names a real, committed operation; that the
GUI's promises match the matrix rather than a literal somebody typed; and that
the text shown before a destructive operation actually enumerates the damage.

The Qt interaction itself is verified in a live session -- see
`Test/gui_regions_evidence.py`, driven by `Distribution/gui_evidence.py`. A
command that only exists in a dict is not evidence.

Runs without FoamCAD: the two GUI modules are imported against minimal
`FoamCAD`/`FoamGui` stubs, which is enough because 3.5 keeps every decision
they make behind the Facade -- there is no geometry in either file to need a
real kernel.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))


_MISSING = object()
_saved_modules: dict = {}
_modules_before: set = set()


def _install_foamcad_stubs():
    """Minimal FoamApp/FoamGui so the Gui modules import under CPython."""
    if "FoamApp" in sys.modules and hasattr(sys.modules["FoamApp"], "Console"):
        return

    class _Console:
        messages: list = []

        @classmethod
        def PrintMessage(cls, text):
            cls.messages.append(text)

        PrintWarning = PrintError = PrintLog = PrintMessage

    foamcad = types.ModuleType("FoamApp")
    foamcad.Console = _Console
    foamcad.ActiveDocument = None
    foamcad.Version = lambda: ("1", "1", "0")
    foamcad.getUserAppDataDir = lambda: "."
    sys.modules["FoamApp"] = foamcad
    sys.modules.setdefault("FoamGui", types.ModuleType("FoamGui"))


from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.naming.handlers import HANDLERS  # noqa: E402
from foamcad.semantic.bulk import BULK_OPERATIONS  # noqa: E402
from foamcad.semantic.region import InterfacePair  # noqa: E402

curated = family = panels = None


def setUpModule():
    # The stubs are installed for this module's run only (BUG-207): installing
    # them at import time and never restoring left a foreign FoamCAD in
    # sys.modules for every test module imported or run after this one.
    global curated, family, panels
    _modules_before.update(sys.modules)
    for name in ("FoamApp", "FoamGui"):
        _saved_modules[name] = sys.modules.get(name, _MISSING)
    _install_foamcad_stubs()
    from Gui import commands as curated
    from Gui import commands_regions as family
    from Gui import panel_regions as panels


def tearDownModule():
    # Drop the Gui modules first imported here: they bound the stub, and a
    # later importer must get a fresh copy bound to its own FoamCAD.
    for name in [n for n in sys.modules if n not in _modules_before]:
        if name == "Gui" or name.startswith("Gui."):
            parent, _, child = name.rpartition(".")
            if parent in sys.modules and parent in _modules_before:
                sys.modules[parent].__dict__.pop(child, None)
            del sys.modules[name]
    for name, module in _saved_modules.items():
        if module is _MISSING:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module


#: The original nine rows plus GP7's now-exposed advisory Auto Group handler.
EXPECTED_OPERATIONS = {
    "SEM.SURFACE.SPLIT",
    "SEM.SURFACE.MERGE",
    "SEM.INTERFACE.CREATE",
    "SEM.RENAME.EXPORT",
    "SEM.BULK_RENAME",
    "SEM.REMAP",
    "SEM.SUGGEST_NAMES",
    "SEM.RULE.EVALUATE",
    "SEM.SELECTION.SAVE",
    "SEM.AUTO_GROUP",
}


def _row(**overrides):
    row = {
        "sem_id": "surfreg-1",
        "kind": "surfreg",
        "display_name": "inlet",
        "export_name": "inlet",
        "role": "wall",
        "critical": False,
        "published": True,
        "intent": "publish_as_patch",
        "review_state": "unreviewed",
        "locked": False,
        "member_count": 4,
        "membership_status": "current",
    }
    row.update(overrides)
    return row


class TestFamilyRegistration(unittest.TestCase):
    """The module contract `discover_family_commands` relies on."""

    def test_every_declared_operation_has_exactly_one_command(self):
        offered = [cls.operation_id for cls in family.COMMANDS.values()]
        self.assertEqual(set(offered), EXPECTED_OPERATIONS)
        # The strict ribbon exposes Interface Pair and Periodic Pair as two
        # entry points to the same certified SEM.INTERFACE.CREATE handler.
        self.assertEqual(offered.count("SEM.INTERFACE.CREATE"), 2)
        for operation in EXPECTED_OPERATIONS - {"SEM.INTERFACE.CREATE"}:
            self.assertEqual(offered.count(operation), 1, operation)

    def test_command_names_do_not_collide_with_the_curated_set(self):
        # `discover_family_commands` reports a collision and keeps the first,
        # which would silently drop one of ours.
        self.assertFalse(set(family.COMMANDS) & set(curated.COMMANDS))

    def test_command_names_are_foamcad_prefixed(self):
        for name in family.COMMANDS:
            self.assertTrue(name.startswith("FoamCAD_"), name)

    def test_toolbar_lists_exactly_the_family_commands(self):
        self.assertEqual(
            sorted(family.REGIONS_SEMANTIC_TOOLBAR), sorted(family.COMMANDS)
        )

    def test_commands_inherit_the_capability_gated_base(self):
        # 3.10: availability and the uncertified disclosure come from the
        # registry via `_FoamCADCommand`, not from a hardcoded rule here.
        for name, cls in family.COMMANDS.items():
            self.assertTrue(
                issubclass(cls, curated._FoamCADCommand), name
            )

    def test_every_command_has_menu_text_and_a_tooltip(self):
        for name, cls in family.COMMANDS.items():
            self.assertTrue(cls.menu_text, name)
            self.assertTrue(cls.tool_tip, name)


class TestMatrixAgreement(unittest.TestCase):
    """The GUI must not invent capability (3.5, 3.10)."""

    @classmethod
    def setUpClass(cls):
        cls.registry = CapabilityRegistry.from_csv()

    def test_each_operation_is_a_matrix_row_declaring_gui_required(self):
        for operation in EXPECTED_OPERATIONS:
            self.assertIn(operation, self.registry, operation)
            self.assertTrue(
                self.registry.get(operation).is_available_in_gui, operation
            )

    def test_each_operation_has_a_registered_facade_handler(self):
        # A button whose command_id nothing handles fails at click time with
        # "no handler registered" -- the failure `session()` was fixed for.
        for operation in EXPECTED_OPERATIONS:
            self.assertIn(operation, HANDLERS, operation)


class TestOfferedVocabularyIsTheCommittedOne(unittest.TestCase):
    """Dialogs must offer what the engine honours, not a parallel taxonomy."""

    def test_interface_kinds_match_the_region_model(self):
        # `InterfacePair.kind` is a free-form string, so nothing would stop the
        # dialog offering "conformal" -- and nothing downstream would know what
        # to do with it. 12.16's plausibility gate reads this value back, so
        # the offered set is pinned to the three the model documents, and to
        # the default the dataclass actually carries.
        self.assertEqual(
            family.CreateInterface.KINDS, ("interface", "periodic", "coupled")
        )
        default = InterfacePair.__dataclass_fields__["kind"].default
        self.assertIn(default, family.CreateInterface.KINDS)

    def test_bulk_rename_extra_params_name_real_operations(self):
        for operation in family.BulkRename._PARAMS:
            self.assertIn(operation, BULK_OPERATIONS, operation)

    def test_export_touching_operations_are_the_ones_that_touch_exports(self):
        for operation in family.BulkRename._EXPORT_TOUCHING:
            self.assertIn(operation, BULK_OPERATIONS, operation)

    def test_undriveable_operations_are_named_with_a_reason(self):
        # 3.10: the dialog must not offer an operation it cannot supply the
        # parameters for. Naming the gap with a reason is the honest form;
        # silently omitting it would read as the operation not existing. The
        # map is empty today -- every operation is driveable -- and the rule
        # still has to hold for whatever lands in it next.
        for operation, reason in family.BulkRename._NOT_DRIVEN.items():
            self.assertIn(operation, BULK_OPERATIONS, operation)
            self.assertTrue(reason.strip(), operation)

    def test_every_bulk_operation_is_offered(self):
        # The disclosure that used to name `interface_pairs` as undriveable was
        # honest when there was no picker. There is one now, so leaving the
        # entry would be 3.10's failure pointing the other way: a claim that
        # the GUI cannot do something it does.
        self.assertEqual(family.BulkRename._NOT_DRIVEN, {})
        self.assertIn("interface_pairs", BULK_OPERATIONS)

    def test_every_operation_is_listed_by_a_readable_name(self):
        """M7 D-B034-8: the Operation list showed apply_template, by_disconnected_component, ..."""
        labels = family.bulk_operation_labels()
        self.assertEqual(set(labels), set(BULK_OPERATIONS))
        for name, label in labels.items():
            self.assertNotEqual(label, name)
            self.assertTrue(label[0].isupper(), label)

    def test_every_offered_operation_can_have_its_parameters_collected(self):
        # An operation is offerable only if it needs no extra parameters, the
        # dialog knows how to prompt for them, or it has a picker of its own.
        offered = set(BULK_OPERATIONS) - set(family.BulkRename._NOT_DRIVEN)
        needs_a_required_param = {"find_replace", "apply_template"}
        for operation in sorted(needs_a_required_param):
            self.assertIn(operation, offered)
            self.assertIn(operation, family.BulkRename._PARAMS, operation)
        # `interface_pairs` takes a list of records, which no text prompt can
        # collect: it has a dedicated branch and a dedicated picker instead.
        self.assertIn("interface_pairs", offered)
        self.assertNotIn("interface_pairs", family.BulkRename._PARAMS)
        self.assertTrue(hasattr(family.BulkRename, "_interface_pairs"))
        self.assertTrue(hasattr(panels, "pick_interface_pairs"))


class TestTheInterfacePairPicker(unittest.TestCase):
    """12.6: two sides, distinct, and not interchangeable.

    The picker's Qt is exercised live in `Test/regions_gui_family_evidence.py`.
    What is checkable here is the part that decides what a user sees: the
    wording of an assembled pair, the rendering of the engine's plan, and --
    the load-bearing one -- that the GUI holds no opinion of its own about
    whether a pairing is legitimate (3.5).
    """

    def test_a_pair_is_described_by_role_and_by_region(self):
        pair = {
            "region_a": "surfreg_A",
            "region_b": "surfreg_B",
            "side_a": "rotor",
            "side_b": "stator",
        }
        by_id = {
            "surfreg_A": {"display_name": "Rotor contact"},
            "surfreg_B": {"display_name": "Stator contact"},
        }
        text = panels.describe_interface_pair(pair, by_id)
        # The role words alone would hide the failure that actually happens:
        # the right words attached to the wrong two regions.
        for fragment in ("Rotor contact", "Stator contact", "rotor", "stator"):
            self.assertIn(fragment, text)
        self.assertIn("side A", text)
        self.assertIn("side B", text)

    def test_a_pair_survives_regions_the_caller_could_not_label(self):
        pair = {
            "region_a": "surfreg_A",
            "region_b": "surfreg_B",
            "side_a": "rotor",
            "side_b": "stator",
        }
        text = panels.describe_interface_pair(pair)
        self.assertIn("surfreg_A", text)
        self.assertIn("surfreg_B", text)

    def test_the_plan_summary_reports_the_engines_refusals_verbatim(self):
        payload = {
            "plans": [
                {
                    "operation": "interface_pairs",
                    "proposals": [
                        {
                            "key": "surfreg_A",
                            "field": "export",
                            "to": "interface_rotor_to_stator",
                            "status": "changed",
                            "reason": "derived from the paired display name",
                        }
                    ],
                    "warnings": [
                        "interface surfreg_C/surfreg_C: a region cannot be both "
                        "sides of its own interface"
                    ],
                }
            ]
        }
        text = panels.interface_plan_summary(payload)
        self.assertIn("interface_rotor_to_stator", text)
        self.assertIn("REFUSED", text)
        self.assertIn("cannot be both", text)
        self.assertIn("1 pair statement(s) refused", text)

    def test_the_gui_decides_nothing_about_what_a_valid_pairing_is(self):
        # 3.5. The rules live in `semantic/bulk.generate_interface_names`,
        # where the CLI and FoamAgent meet them too. A copy here would be free
        # to disagree with the certified one -- so the picker must not contain
        # a comparison of the two side words, nor of the two region IDs.
        source = (_MODULE / "Gui" / "panel_regions.py").read_text(encoding="utf-8")
        start = source.index("def pick_interface_pair(")
        body = source[start : source.index("def interface_plan_summary(")]
        code = "\n".join(
            line for line in body.splitlines() if not line.strip().startswith("#")
        )
        for forbidden in (
            'side_a"] == ',
            "side_a == ",
            'pair["side_a"] == pair["side_b"]',
        ):
            self.assertNotIn(forbidden, code)

    def test_predicate_template_is_read_off_the_registered_predicate(self):
        from foamcad.semantic.rules import registered_predicates

        kinds = registered_predicates()
        self.assertTrue(kinds)
        template = panels.predicate_template(kinds[0])
        self.assertEqual(template["predicate"], kinds[0])
        # A template with only the discriminator means the introspection found
        # nothing, which would make the dialog useless rather than merely terse.
        self.assertGreater(len(template), 1, kinds[0])

    def test_predicate_template_survives_an_unknown_kind(self):
        self.assertEqual(
            panels.predicate_template("not_a_predicate"),
            {"predicate": "not_a_predicate"},
        )


class TestMergeConfirmationText(unittest.TestCase):
    """SEM.SURFACE.MERGE deletes. The user has to be able to see what."""

    def test_summary_names_every_source_and_its_export_name(self):
        into = _row(sem_id="surfreg-into", display_name="wall_body")
        sources = [
            _row(sem_id="surfreg-a", display_name="wall_top", export_name="wall_top"),
            _row(
                sem_id="surfreg-b",
                display_name="wall_side",
                export_name="wall_side",
                member_count=11,
            ),
        ]
        text = panels.merge_summary(into, sources)
        self.assertIn("DELETED", text)
        for source in sources:
            self.assertIn(source["display_name"], text)
            self.assertIn(source["export_name"], text)
        self.assertIn("11 face(s)", text)
        self.assertIn("wall_body", text)

    def test_summary_calls_out_published_sources(self):
        # 12.3: something downstream refers to a published export name, and
        # after a merge that name does not exist at all.
        text = panels.merge_summary(
            _row(sem_id="into"),
            [_row(sem_id="src", display_name="outlet", published=True)],
        )
        self.assertIn("PUBLISHED", text)
        self.assertIn("12.3", text)

    def test_summary_does_not_claim_a_merge_is_reversible(self):
        text = panels.merge_summary(_row(sem_id="into"), [_row(sem_id="src")])
        self.assertIn("cannot be undone", text)
        self.assertIn("12.2", text)


class TestRemapDisclosure(unittest.TestCase):
    """SEM.REMAP is what 20.5's safety target is largely about."""

    def test_preamble_states_the_policy_and_the_publication_consequence(self):
        text = panels.REMAP_PREAMBLE
        self.assertIn("conservative", text)
        self.assertIn("no override", text)
        self.assertIn("BLOCKS publication", text)
        self.assertIn("12.16", text)

    def test_summary_separates_the_three_outcomes(self):
        payload = {
            "from_revision": "rev-1",
            "to_revision": "rev-2",
            # A dict of counts, which is what `ReconciliationReport.summary()`
            # actually returns -- rendering it as a sentence is the panel's job.
            "summary": {"accepted": 1, "requires_review": 1, "invalidated": 1},
            "blocks_publication": True,
            "outcomes": [
                {
                    "display_name": "inlet",
                    "outcome": "accepted_automatic",
                    "members_before": 1,
                    "members_after": 1,
                },
                {
                    "display_name": "outlet",
                    "outcome": "requires_review",
                    "members_before": 1,
                    "members_after": 2,
                    "split": True,
                },
                {
                    "display_name": "wall",
                    "outcome": "invalidated",
                    "members_before": 4,
                    "members_after": 0,
                },
            ],
        }
        text = panels.remap_summary(payload)
        self.assertIn("Accepted automatically: 1", text)
        self.assertIn("Sent to review", text)
        self.assertIn("Invalidated", text)
        self.assertIn("inlet", text)
        self.assertIn("outlet", text)
        self.assertIn("wall", text)
        self.assertIn("Publication is blocked", text)
        self.assertIn("SEM.REVIEW.RESOLVE", text)

    def test_summary_stays_quiet_about_blocking_when_nothing_blocks(self):
        text = panels.remap_summary(
            {"summary": {}, "blocks_publication": False, "outcomes": []}
        )
        self.assertNotIn("Publication is blocked", text)

    def test_the_headline_renders_counts_rather_than_the_raw_dict(self):
        # `ReconciliationReport.summary()` returns {"accepted": n, ...}. It was
        # displayed verbatim as the modal's text, which raised on join and
        # would have put a dict in front of the user. The live GUI run caught
        # it; this keeps it caught.
        headline = panels.remap_headline(
            {"summary": {"accepted": 2, "requires_review": 3, "invalidated": 1}}
        )
        self.assertIsInstance(headline, str)
        self.assertIn("2 accepted automatically", headline)
        self.assertIn("3 sent to review", headline)
        self.assertIn("1 invalidated", headline)

    def test_the_headline_survives_a_report_with_no_summary(self):
        self.assertIn("0 accepted automatically", panels.remap_headline({}))

    def test_the_gui_never_offers_force(self):
        # The handler refuses `force=`, and a GUI that sent it would turn a
        # refusal into a runtime error the user reads as a bug. It must not be
        # anywhere in the module.
        source = Path(family.__file__).read_text(encoding="utf-8")
        self.assertNotIn("force=", source)


class TestSuggestionsAreAdvisory(unittest.TestCase):
    """12.11: the UI must show the reason and confidence, and apply nothing."""

    def test_the_panel_shows_confidence_and_reason_as_columns(self):
        for column in ("Confidence", "Band", "Why"):
            self.assertIn(column, panels._SUGGESTION_COLUMNS)

    def test_the_notice_says_advisory_and_says_nothing_is_applied(self):
        text = panels._ADVISORY_NOTICE
        self.assertIn("Advisory", text)
        self.assertIn("12.11", text)
        self.assertIn("unless you tick it", text)
        self.assertIn("unreviewed", text)

    def test_accepting_routes_through_the_committed_creation_command(self):
        # 3.5: the panel must not have a private path that creates a region.
        # The only command id it may name is the committed one.
        # A6-32: the ticked rows go as one SEM.SURFACE.CREATE.BATCH (one undo step).
        source = Path(panels.__file__).read_text(encoding="utf-8")
        self.assertIn('"SEM.SURFACE.CREATE.BATCH"', source)

    def test_each_accepted_suggestion_keeps_its_provenance(self):
        suggestion = {"role": "inlet", "entity": "Box.Face1", "source": "heuristic",
                      "confidence": 0.45, "reason": "lowest x face"}
        self.assertEqual(panels.suggestion_entries([("in", suggestion)]), [{
            "name": "in", "role": "inlet", "members": ["Box.Face1"],
            "description": "accepted from an advisory suggestion (heuristic, confidence 0.45, lowest x face)"}])

    def test_a_bare_face_is_qualified_with_the_target(self):
        # The advisors report 'Face3' of their target; a bare 'Face3' would be read as an object
        # named Face3 and refused (BUG-1901), so an accepted row could never be created.
        self.assertEqual(panels.qualified_member("Face3", "Box"), "Box.Face3")
        self.assertEqual(panels.qualified_member("Box.Face3", "Other"), "Box.Face3")
        self.assertEqual(panels.qualified_member("Face3", ""), "Face3")
        suggestion = {"role": "inlet", "entity": "Face1", "source": "heuristic",
                      "confidence": 0.45, "reason": "lowest x face"}
        self.assertEqual(panels.suggestion_entries([("in", suggestion)], "Box")[0]["members"], ["Box.Face1"])

    def test_suggested_groups_are_created_as_one_batch_with_their_provenance(self):
        # A6-32: Suggest Groups uses a review table with Create ticks, not a read-only Inspect dump.
        group = {"key": "coplanar:plane:0,0,1,0", "members": ["Face1", "Face4"], "signal": "coplanar",
                 "confidence": 0.6, "confidence_category": "medium", "reason": "these 2 planar faces lie in one plane"}
        self.assertEqual(panels.group_default_name(group, 1), "coplanar 2")
        self.assertEqual(panels.group_default_name({"signal": "surface_family"}, 0), "surface family 1")
        self.assertEqual(panels.group_entries([("floor", group)], "Box"), [{
            "name": "floor", "members": ["Box.Face1", "Box.Face4"],
            "description": "accepted from a suggested group (coplanar, confidence 0.60, "
                           "these 2 planar faces lie in one plane)"}])
        self.assertEqual(panels._GROUP_COLUMNS[0], "Region name")
        self.assertEqual(panels._GROUP_COLUMNS[-1], "Create")
        source = Path(panels.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        body = next(ast.get_source_segment(source, n) for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == "_accept_groups")
        self.assertIn('"SEM.SURFACE.CREATE.BATCH"', body)
        self.assertIn("setCheckState(QtCore.Qt.Unchecked)  # 12.11: never pre-accepted",
                      ast.get_source_segment(source, next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                                                          and n.name == "show_group_suggestions_panel")))

    def test_suggest_groups_opens_the_table_when_there_are_groups(self):
        source = Path(family.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AutoGroup")
        self.assertIn("show_group_suggestions_panel(payload)", ast.get_source_segment(source, cls))

    def test_nothing_resolves_a_review_on_the_users_behalf(self):
        # 12.15's ACCEPTED_AUTOMATIC and REVIEWED_OK are claims that a human
        # checked a mapping. Neither module may mint one, and the only command
        # that can -- SEM.REVIEW.RESOLVE -- must not be invoked from here: it
        # belongs to the Named Regions panel, where the user is looking at the
        # region they are judging. The migration code refuses to invent review
        # acceptance for the same reason.
        for module in (family, panels):
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotIn('invoke(\n            "SEM.REVIEW.RESOLVE"', source)
            self.assertNotIn('"SEM.REVIEW.RESOLVE"', source)
            self.assertNotIn("ReviewState", source)
            self.assertNotIn("review_state =", source)


class TestReviewStateSurfacing(unittest.TestCase):
    """12.16 blocks publication, and the user must not find out at publish."""

    def test_blocking_states_match_the_validation_gate(self):
        from foamcad.semantic import validate

        source = Path(validate.__file__).read_text(encoding="utf-8")
        # The gate tests exactly these two states; a GUI listing a third (or
        # missing one) would report a different set of regions as blocking.
        self.assertIn('("pending_review", "invalidated")', source)
        self.assertEqual(
            panels.BLOCKING_REVIEW_STATES, ("pending_review", "invalidated")
        )

    def test_unresolved_rows_selects_published_blocked_regions(self):
        rows = [
            _row(sem_id="a", published=True, review_state="pending_review"),
            _row(sem_id="b", published=True, review_state="reviewed_ok"),
            _row(sem_id="c", published=False, review_state="invalidated"),
            _row(sem_id="d", published=True, review_state="invalidated"),
        ]
        original = panels.region_rows
        panels.region_rows = lambda **kw: rows
        try:
            self.assertEqual(
                [row["sem_id"] for row in panels.unresolved_rows()], ["a", "d"]
            )
        finally:
            panels.region_rows = original

    def test_every_mutating_command_reports_review_state_afterwards(self):
        mutating = {
            "SEM.SURFACE.SPLIT",
            "SEM.SURFACE.MERGE",
            "SEM.INTERFACE.CREATE",
            "SEM.RENAME.EXPORT",
            "SEM.BULK_RENAME",
            "SEM.REMAP",
        }
        for cls in family.COMMANDS.values():
            if cls.operation_id in mutating:
                self.assertTrue(
                    issubclass(cls, family._RegionCommand),
                    "%s mutates but does not report review state"
                    % (cls.operation_id,),
                )

    def test_read_only_commands_do_not_pretend_to_mutate(self):
        for cls in family.COMMANDS.values():
            if cls.operation_id in {
                "SEM.SUGGEST_NAMES",
                "SEM.RULE.EVALUATE",
            }:
                self.assertFalse(issubclass(cls, family._RegionCommand))


class TestRegionDescription(unittest.TestCase):
    """A picker is where the wrong region gets chosen."""

    def test_label_carries_review_state_and_member_count(self):
        text = panels.describe_region(
            _row(review_state="pending_review", member_count=0, critical=True)
        )
        self.assertIn("pending_review", text)
        self.assertIn("0 member(s)", text)
        self.assertIn("critical", text)
        self.assertIn("published", text)

    def test_rule_summary_says_nothing_was_named(self):
        text = panels.rule_summary(
            {
                "description": "faces whose normal is +Z",
                "count": 2,
                "evaluated": 6,
                "target": "Box",
                "entities": ["Box.Face1", "Box.Face2"],
                "statistics": {},
            }
        )
        self.assertIn("2 of 6", text)
        self.assertIn("Nothing was named", text)


class TickingTheChecklistLiftsARefusal(unittest.TestCase):
    """BUG-1760: a refusal ("nothing ticked") on a preview-less form is lifted by ticking a region in its header
    checklist, which is not a form field."""

    def test_item_changed_on_a_header_checklist_clears_the_refusal(self):
        from unittest import mock

        class Signal:
            def __init__(self):
                self.slots = []

            def connect(self, slot):
                self.slots.append(slot)

            def emit(self, *args):
                for slot in self.slots:
                    slot(*args)

        class ListWidget:
            def __init__(self):
                self.itemChanged = Signal()

        listing = ListWidget()
        cleared = []
        status = types.SimpleNamespace(text="nothing ticked", setText=lambda t: setattr(status, "text", t))
        dock = types.SimpleNamespace(_foamcad_fields={}, _foamcad_status=status,
                                     _foamcad_clear_invalid=lambda: cleared.append(True),
                                     findChildren=lambda cls: [listing] if cls is ListWidget else [])
        gui = types.SimpleNamespace(QListWidget=ListWidget)
        with mock.patch.object(panels, "_qt", lambda: (None, gui)):
            panels.watch_edits(dock)
        self.assertEqual(cleared, [])
        listing.itemChanged.emit(object())  # the user ticks a region
        self.assertEqual(cleared, [True])
        self.assertEqual(status.text, "")


if __name__ == "__main__":
    unittest.main()
