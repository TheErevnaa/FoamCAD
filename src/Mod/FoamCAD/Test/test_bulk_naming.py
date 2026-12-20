# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bulk naming, templates, and naming assistance (§12.11, §12.12, §12.3).

Three subsystems, tested together because they are one workflow: a rule
selects faces, a template names them, and the export names derived from those
display names must satisfy §12.3 or the publication gate rejects the model
hours later.

The tests to read first:

  * `TestExportNameRules` -- every generated export name is checked against
    `validate_export_name`, the same gate §12.16 applies at publication. A bulk
    operation that produced a name the gate would reject has simply moved the
    failure to a worse moment.
  * `TestOverwriteProtection` -- §11.1: a name a user chose is never replaced
    silently, by a template, by an import, or by a suggestion.
  * `TestSuggestionAdvice` -- §12.11 requires every suggestion to show its
    reason and confidence. The type makes a reasonless suggestion impossible to
    construct; these tests check the reasons are actually about the entity.

Runs without FoamCAD: naming has never needed a document.
"""

from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Source,
)
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    FOAM_PROFILE,
    RegionTable,
    SurfaceType,
    validate_export_name,
)
from foamcad.semantic.bulk import (  # noqa: E402
    BULK_OPERATIONS,
    BulkNamingError,
    BulkNamingPlan,
    InterfacePair,
    NameField,
    NamingSubject,
    ProposalStatus,
    add_affixes,
    apply_template,
    copy_imported_names,
    find_and_replace,
    generate_export_names,
    generate_from_component_and_role,
    generate_from_volume_and_surface_role,
    generate_interface_names,
    number_sequentially,
    rename_by_disconnected_component,
    to_lower_snake_case,
)
from foamcad.semantic.rules import EntityInfo, RuleContext  # noqa: E402
from foamcad.semantic.suggest import (  # noqa: E402
    GROUND_CONFIDENCE,
    LIKELY,
    PLAUSIBLE,
    STRONG,
    NamingAdvisor,
    NameSuggestion,
    SuggestionContext,
    SuggestionSource,
    applicable,
    categorise,
    role_from_text,
)
from foamcad.semantic.templates import (  # noqa: E402
    BUILTIN_TEMPLATES,
    INTERFACE_PAIR,
    ROLE_COMPONENT,
    ROLE_COMPONENT_INDEXED,
    VOLUME_SURFACE_ROLE,
    NameTemplate,
    TemplateError,
    builtin_templates,
    parse_templates,
    render_template,
)


def subject(key, display, **kw):
    return NamingSubject(key=key, display_name=display, **kw)


# --------------------------------------------------------- template grammar


class TestTemplateParsing(unittest.TestCase):
    """§12.12's four templates, and the grammar that has to accept them."""

    def test_the_master_plan_templates_parse(self):
        for text in (
            ROLE_COMPONENT,
            ROLE_COMPONENT_INDEXED,
            VOLUME_SURFACE_ROLE,
            INTERFACE_PAIR,
        ):
            with self.subTest(template=text):
                self.assertTrue(NameTemplate.parse(text).fields)

    def test_builtin_templates_are_named(self):
        parsed = builtin_templates()
        self.assertEqual(sorted(parsed), sorted(BUILTIN_TEMPLATES))

    def test_field_names_are_reported_in_order_without_duplicates(self):
        template = NameTemplate.parse("{role}_{component}_{role}")
        self.assertEqual(template.field_names, ("role", "component"))

    def test_literals_are_preserved(self):
        template = NameTemplate.parse(INTERFACE_PAIR)
        self.assertEqual(template.field_names, ("side_a", "side_b"))
        self.assertEqual(
            template.render({"side_a": "rotor", "side_b": "stator"}),
            "interface_rotor_to_stator",
        )

    def test_a_constant_template_has_no_fields(self):
        self.assertTrue(NameTemplate.parse("wall").is_constant)

    def test_escaped_braces(self):
        self.assertEqual(NameTemplate.parse("{{literal}}").render({}), "{literal}")

    def test_unmatched_open_brace_reports_its_position(self):
        with self.assertRaises(TemplateError) as caught:
            NameTemplate.parse("{role")
        self.assertIn("position 0", str(caught.exception))

    def test_unmatched_close_brace(self):
        with self.assertRaises(TemplateError):
            NameTemplate.parse("role}")

    def test_positional_fields_are_refused(self):
        with self.assertRaises(TemplateError) as caught:
            NameTemplate.parse("{}_{}")
        self.assertIn("name the field", str(caught.exception))

    def test_attribute_access_is_refused(self):
        """A template is untrusted data (§21.1); it must not reach into the
        objects the renderer was handed."""
        for text in ("{region.owner}", "{values[0]}"):
            with self.subTest(text=text):
                with self.assertRaises(TemplateError):
                    NameTemplate.parse(text)

    def test_an_unsupported_format_spec_is_refused(self):
        with self.assertRaises(TemplateError) as caught:
            NameTemplate.parse("{index:zz}")
        self.assertIn("format spec", str(caught.exception))

    def test_a_non_string_template_is_refused(self):
        with self.assertRaises(TemplateError):
            NameTemplate.parse(None)

    def test_unknown_fields_are_advisory(self):
        template = NameTemplate.parse("{role}_{mysterious}")
        self.assertEqual(template.unknown_fields(), ("mysterious",))

    def test_parse_templates_reports_every_bad_entry(self):
        with self.assertRaises(TemplateError) as caught:
            parse_templates({"a": "{role", "b": "{}"})
        message = str(caught.exception)
        self.assertIn("a:", message)
        self.assertIn("b:", message)


class TestTemplateRendering(unittest.TestCase):
    """The `:02` style format specs §12.12 requires."""

    def test_zero_padded_index(self):
        template = NameTemplate.parse(ROLE_COMPONENT_INDEXED)
        self.assertEqual(
            template.render({"role": "inlet", "component": "cooling", "index": 1}),
            "inlet_cooling_01",
        )

    def test_a_string_index_is_still_padded(self):
        """A value that arrived from JSON is a string; `str.format` would
        ignore the padding and produce inlet_cooling_7."""
        template = NameTemplate.parse(ROLE_COMPONENT_INDEXED)
        self.assertEqual(
            template.render({"role": "inlet", "component": "cooling", "index": "7"}),
            "inlet_cooling_07",
        )

    def test_wider_numeric_specs(self):
        for spec, expected in [("03", "007"), ("03d", "007"), ("d", "7")]:
            with self.subTest(spec=spec):
                self.assertEqual(
                    NameTemplate.parse("{index:%s}" % spec).render({"index": 7}), expected
                )

    def test_text_converters(self):
        for spec, expected in [
            ("upper", "FAN BLADE"),
            ("lower", "fan blade"),
            ("title", "Fan Blade"),
            ("snake", "fan_blade"),
        ]:
            with self.subTest(spec=spec):
                self.assertEqual(
                    NameTemplate.parse("{component:%s}" % spec).render(
                        {"component": "Fan Blade"}
                    ),
                    expected,
                )

    def test_a_numeric_spec_on_text_is_a_readable_error(self):
        with self.assertRaises(TemplateError) as caught:
            NameTemplate.parse("{role:02}").render({"role": "inlet"})
        self.assertIn("needs a number", str(caught.exception))

    def test_a_width_spec_still_works_on_text(self):
        self.assertEqual(
            NameTemplate.parse("{role:<7}").render({"role": "inlet"}), "inlet  "
        )

    def test_a_missing_field_names_itself_and_the_template(self):
        with self.assertRaises(TemplateError) as caught:
            NameTemplate.parse(ROLE_COMPONENT).render({"role": "inlet"})
        message = str(caught.exception)
        self.assertIn("component", message)
        self.assertIn(ROLE_COMPONENT, message)

    def test_missing_empty_collapses_the_separator(self):
        """`{role}_{component}` with no component is `inlet`, not `inlet_`:
        a trailing separator is not a name a user typed."""
        self.assertEqual(
            NameTemplate.parse(ROLE_COMPONENT).render(
                {"role": "inlet"}, on_missing="empty"
            ),
            "inlet",
        )

    def test_missing_keep_is_for_a_live_preview(self):
        self.assertEqual(
            NameTemplate.parse(ROLE_COMPONENT).render(
                {"role": "inlet"}, on_missing="keep"
            ),
            "inlet_{component}",
        )

    def test_an_unknown_missing_policy_is_refused(self):
        with self.assertRaises(TemplateError):
            NameTemplate.parse(ROLE_COMPONENT).render({}, on_missing="whatever")

    def test_missing_fields_are_reportable_before_rendering(self):
        template = NameTemplate.parse(ROLE_COMPONENT)
        self.assertEqual(template.missing_fields({"role": "inlet"}), ("component",))
        self.assertEqual(template.missing_fields({"role": "inlet", "component": ""}), ("component",))

    def test_render_export_applies_the_12_3_rules(self):
        name = NameTemplate.parse(VOLUME_SURFACE_ROLE).render_export(
            {"volume": "Fluid Main", "surface_role": "Wall"}
        )
        self.assertEqual(name, "fluid_main_wall")
        self.assertEqual(validate_export_name(name), [])

    def test_render_template_convenience(self):
        self.assertEqual(
            render_template(ROLE_COMPONENT, {"role": "wall", "component": "housing"}),
            "wall_housing",
        )


# ---------------------------------------------------- §12.12 bulk operations


class TestPrefixSuffix(unittest.TestCase):
    """§12.12: prefix or suffix."""

    def setUp(self):
        self.subjects = [subject("a", "Inlet"), subject("b", "Outlet")]

    def test_prefix_and_suffix(self):
        plan = add_affixes(self.subjects, prefix="A1 ", suffix=" v2")
        self.assertEqual([p.after for p in plan.proposals], ["A1 Inlet v2", "A1 Outlet v2"])
        self.assertEqual(plan.count, 2)

    def test_neither_is_a_caller_error(self):
        with self.assertRaises(BulkNamingError):
            add_affixes(self.subjects)

    def test_export_names_are_untouched(self):
        """§17.4: a display rename must not disturb a downstream mapping."""
        subjects = [subject("a", "Inlet", export_name="inlet_main")]
        applied = add_affixes(subjects, prefix="A1 ").apply(subjects)
        self.assertEqual(applied[0].display_name, "A1 Inlet")
        self.assertEqual(applied[0].export_name, "inlet_main")


class TestFindReplace(unittest.TestCase):
    """§12.12: find and replace."""

    def setUp(self):
        self.subjects = [subject("a", "Case Inlet"), subject("b", "Case Outlet")]

    def test_literal_replacement(self):
        plan = find_and_replace(self.subjects, "Case ", "Run ")
        self.assertEqual([p.after for p in plan.proposals], ["Run Inlet", "Run Outlet"])

    def test_a_miss_reports_unchanged_rather_than_doing_nothing_quietly(self):
        plan = find_and_replace(self.subjects, "Nowhere", "X")
        self.assertEqual(plan.count, 0)
        self.assertEqual(len(plan.unchanged), 2)

    def test_regex_replacement(self):
        plan = find_and_replace(
            [subject("a", "inlet_07")], r"_(\d+)$", r"_x\1", regex=True
        )
        self.assertEqual(plan.proposals[0].after, "inlet_x07")

    def test_ignore_case(self):
        plan = find_and_replace([subject("a", "CASE Inlet")], "case ", "Run ", ignore_case=True)
        self.assertEqual(plan.proposals[0].after, "Run Inlet")

    def test_a_literal_backslash_is_not_a_group_reference(self):
        """An error about regular expressions raised at a user who was not
        using one is the failure this escaping prevents."""
        plan = find_and_replace([subject("a", "wall")], "wall", r"c:\1")
        self.assertEqual(plan.proposals[0].after, r"c:\1")

    def test_an_invalid_expression_fails_once_not_per_subject(self):
        with self.assertRaises(BulkNamingError):
            find_and_replace(self.subjects, "inlet_[", "x", regex=True)

    def test_an_empty_search_is_refused(self):
        with self.assertRaises(BulkNamingError):
            find_and_replace(self.subjects, "")

    def test_a_replacement_that_empties_a_name_is_blocked(self):
        plan = find_and_replace([subject("a", "Inlet")], "Inlet", "")
        self.assertEqual(plan.proposals[0].status, ProposalStatus.BLOCKED)
        self.assertFalse(plan.is_applicable)


class TestLowerSnakeCase(unittest.TestCase):
    """§12.12: convert to lower snake case."""

    def test_conversion_matches_the_export_normalizer(self):
        plan = to_lower_snake_case(
            [subject("a", "Main Supply Air Inlet"), subject("b", "Rotor/Stator IF")]
        )
        self.assertEqual(
            [p.after for p in plan.proposals],
            ["main_supply_air_inlet", "rotor_stator_if"],
        )

    def test_an_unusable_name_is_blocked_not_invented(self):
        plan = to_lower_snake_case([subject("a", "***")])
        self.assertEqual(plan.proposals[0].status, ProposalStatus.BLOCKED)

    def test_an_already_snake_case_name_is_unchanged(self):
        plan = to_lower_snake_case([subject("a", "inlet_main")])
        self.assertEqual(plan.proposals[0].status, ProposalStatus.UNCHANGED)


class TestSequentialNumbering(unittest.TestCase):
    """§12.12: number sequentially."""

    def setUp(self):
        self.subjects = [
            subject("a", "Inlet", role="inlet"),
            subject("b", "Inlet", role="inlet"),
            subject("c", "Outlet", role="outlet"),
        ]

    def test_one_sequence_by_default(self):
        plan = number_sequentially(self.subjects)
        self.assertEqual(
            [p.after for p in plan.proposals], ["Inlet_01", "Inlet_02", "Outlet_03"]
        )

    def test_group_by_restarts_the_count(self):
        plan = number_sequentially(self.subjects, group_by="role")
        self.assertEqual(
            [p.after for p in plan.proposals], ["Inlet_01", "Inlet_02", "Outlet_01"]
        )

    def test_start_and_step(self):
        plan = number_sequentially(self.subjects, start=10, step=5)
        self.assertEqual(
            [p.after for p in plan.proposals], ["Inlet_10", "Inlet_15", "Outlet_20"]
        )

    def test_a_custom_template(self):
        plan = number_sequentially(
            self.subjects, template="{role}_{index:03}", group_by="role"
        )
        self.assertEqual(plan.proposals[0].after, "inlet_001")

    def test_a_zero_step_is_refused(self):
        with self.assertRaises(BulkNamingError):
            number_sequentially(self.subjects, step=0)

    def test_an_unknown_group_field_lists_the_options(self):
        with self.assertRaises(BulkNamingError) as caught:
            number_sequentially(self.subjects, group_by="colour")
        self.assertIn("component", str(caught.exception))


class TestComponentAndRole(unittest.TestCase):
    """§12.12: generate from component and role."""

    def test_role_and_component(self):
        plan = generate_from_component_and_role(
            [subject("a", "x", role="inlet", component="cooling")]
        )
        self.assertEqual(plan.proposals[0].after, "inlet_cooling")

    def test_a_missing_component_does_not_leave_a_trailing_separator(self):
        plan = generate_from_component_and_role([subject("a", "x", role="inlet")])
        self.assertEqual(plan.proposals[0].after, "inlet")
        self.assertIn("component", plan.proposals[0].reason)

    def test_volume_and_surface_role(self):
        plan = generate_from_volume_and_surface_role(
            [subject("a", "x", volume="fluid_main", surface_role="wall")]
        )
        self.assertEqual(plan.proposals[0].after, "fluid_main_wall")
        self.assertEqual(plan.operation, "from_volume_and_surface_role")

    def test_an_arbitrary_template(self):
        plan = apply_template(
            [subject("a", "x", role="wall", body="Housing")], "{role}_{body:snake}"
        )
        self.assertEqual(plan.proposals[0].after, "wall_housing")

    def test_a_bad_template_is_a_caller_error(self):
        with self.assertRaises(BulkNamingError):
            apply_template([subject("a", "x")], "{role")


class TestInterfacePairs(unittest.TestCase):
    """§12.12: generate paired interface names (§12.6)."""

    def test_both_sides_are_named_from_one_statement(self):
        plan = generate_interface_names(
            [InterfacePair("r", "s", "rotor", "stator")]
        )
        display = {
            p.key: p.after for p in plan.proposals if p.name_field is NameField.DISPLAY
        }
        self.assertEqual(display["r"], "interface_rotor_to_stator")
        self.assertEqual(display["s"], "interface_stator_to_rotor")

    def test_export_names_follow_12_3(self):
        plan = generate_interface_names([InterfacePair("r", "s", "Rotor A", "Stator B")])
        exports = [
            p.after for p in plan.proposals if p.name_field is NameField.EXPORT
        ]
        self.assertEqual(exports, ["interface_rotor_a_to_stator_b", "interface_stator_b_to_rotor_a"])
        for name in exports:
            self.assertEqual(validate_export_name(name), [])

    def test_a_collision_with_an_existing_export_name_is_disambiguated(self):
        plan = generate_interface_names(
            [InterfacePair("r", "s", "rotor", "stator")],
            existing_exports={"interface_rotor_to_stator"},
        )
        exports = [p.after for p in plan.proposals if p.name_field is NameField.EXPORT]
        self.assertEqual(exports[0], "interface_rotor_to_stator_01")

    def test_an_interface_with_itself_is_refused(self):
        plan = generate_interface_names([InterfacePair("r", "s", "rotor", "rotor")])
        self.assertEqual(plan.proposals, ())
        self.assertTrue(any("two different volumes" in w for w in plan.warnings))

    def test_a_missing_side_is_reported(self):
        plan = generate_interface_names([InterfacePair("r", "s", "rotor", "")])
        self.assertEqual(plan.proposals, ())
        self.assertTrue(plan.warnings)

    def test_a_region_cannot_be_both_sides_of_its_own_interface(self):
        """§12.6: Side A and Side B are two regions with two parent volumes.

        This one used not to be caught, and the result was worse than an
        error. Both halves of the loop below named the *same* key, so the
        region ended up carrying the second proposal -- named as the far side
        of an interface with itself, with the first name silently discarded.
        """
        plan = generate_interface_names([InterfacePair("r", "r", "rotor", "stator")])
        self.assertEqual(plan.proposals, ())
        self.assertTrue(any("cannot be both sides" in w for w in plan.warnings))

    def test_one_bad_statement_does_not_take_the_good_ones_with_it(self):
        plan = generate_interface_names(
            [
                InterfacePair("r", "s", "rotor", "stator"),
                InterfacePair("x", "x", "duct", "plenum"),
            ]
        )
        # The engine skips and carries on; deciding whether a partly-namable
        # batch may be applied belongs to the caller. The GUI's answer is no.
        self.assertEqual({p.key for p in plan.proposals}, {"r", "s"})
        self.assertEqual(len(plan.warnings), 1)


class TestDisconnectedComponents(unittest.TestCase):
    """§12.12: rename by disconnected component (§12.5)."""

    def test_shared_names_are_numbered(self):
        plan = rename_by_disconnected_component(
            [subject("a", "Fluid"), subject("b", "Fluid"), subject("c", "Solid")]
        )
        self.assertEqual(
            [p.after for p in plan.proposals], ["Fluid_01", "Fluid_02", "Solid"]
        )

    def test_a_unique_name_keeps_it(self):
        """Appending _01 to the only piece of a body adds a number that means
        nothing."""
        plan = rename_by_disconnected_component([subject("a", "Solid")])
        self.assertEqual(plan.proposals[0].status, ProposalStatus.UNCHANGED)

    def test_a_supplied_component_index_is_honoured(self):
        plan = rename_by_disconnected_component(
            [
                subject("a", "Fluid", component_index=7),
                subject("b", "Fluid", component_index=9),
            ]
        )
        self.assertEqual([p.after for p in plan.proposals], ["Fluid_07", "Fluid_09"])


class TestCopyImportedNames(unittest.TestCase):
    """§12.12: copy imported names to display names (§8.3)."""

    def test_an_unnamed_region_takes_the_imported_name(self):
        plan = copy_imported_names([NamingSubject("a", imported_name="DUCT_01")])
        self.assertEqual(plan.proposals[0].after, "DUCT_01")

    def test_no_imported_name_is_reported_not_blocked(self):
        plan = copy_imported_names([subject("a", "Inlet")])
        self.assertEqual(plan.proposals[0].status, ProposalStatus.UNCHANGED)
        self.assertIn("§8.3", plan.proposals[0].reason)


class TestOverwriteProtection(unittest.TestCase):
    """§11.1: a name the user chose is never replaced silently."""

    def test_copy_imported_skips_an_authored_name(self):
        plan = copy_imported_names(
            [NamingSubject("a", display_name="Main Inlet", imported_name="SOLID_17")]
        )
        proposal = plan.proposals[0]
        self.assertEqual(proposal.status, ProposalStatus.SKIPPED)
        self.assertIn("overwrite", proposal.reason)
        self.assertEqual(proposal.after, "Main Inlet")

    def test_copy_imported_overwrites_when_explicitly_asked(self):
        plan = copy_imported_names(
            [NamingSubject("a", display_name="Main Inlet", imported_name="SOLID_17")],
            overwrite=True,
        )
        self.assertEqual(plan.proposals[0].after, "SOLID_17")

    def test_a_locked_region_is_skipped_with_a_reason(self):
        """§12.4: a reviewed definition is not renamed in bulk."""
        plan = add_affixes([subject("a", "Inlet", locked=True)], prefix="A1 ")
        self.assertEqual(plan.proposals[0].status, ProposalStatus.SKIPPED)
        self.assertIn("locked", plan.proposals[0].reason)

    def test_a_locked_export_name_is_not_regenerated(self):
        plan = generate_export_names(
            [NamingSubject("a", display_name="New Name", export_name="inlet_main", locked=True)]
        )
        self.assertEqual(plan.proposals[0].status, ProposalStatus.SKIPPED)
        self.assertEqual(plan.proposals[0].after, "inlet_main")


# ------------------------------------------------------------- export names


class TestExportNameRules(unittest.TestCase):
    """§12.12: generate export names without changing display names.

    Every name here is checked against `validate_export_name` -- the gate
    §12.16 applies at publication. A bulk operation that produced a name the
    gate rejects has moved the failure to a worse moment, not avoided it.
    """

    NASTY = [
        "Main Supply Air Inlet",
        "2nd Outlet",
        "Rotor/Stator Interface",
        "Düse Links",
        "  padded  ",
        "wall-housing (outer)",
        "inletMain",
        "type",  # reserved by the OpenFOAM profile
    ]

    def test_every_generated_name_satisfies_the_profile(self):
        subjects = [subject(str(i), name) for i, name in enumerate(self.NASTY)]
        plan = generate_export_names(subjects)
        self.assertTrue(plan.is_applicable, [p.reason for p in plan.blocked])
        produced = [p.after for p in plan.proposals]
        for index, name in enumerate(produced):
            with self.subTest(name=name):
                others = produced[:index] + produced[index + 1 :]
                self.assertEqual(validate_export_name(name, existing=others), [])

    def test_the_12_3_character_rules(self):
        plan = generate_export_names(
            [subject("a", "2nd Outlet"), subject("b", "wall-housing (outer)")]
        )
        names = [p.after for p in plan.proposals]
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(name[0].isalpha(), "must begin with a letter")
                self.assertTrue(
                    all(c.isalnum() or c == "_" for c in name),
                    "letters, digits, and underscores only",
                )
                self.assertNotIn(" ", name)
                self.assertEqual(name, name.lower(), "lower_snake_case")

    def test_a_reserved_name_is_avoided(self):
        plan = generate_export_names([subject("a", "type")])
        self.assertEqual(plan.proposals[0].after, "type_region")

    def test_collisions_are_disambiguated_deterministically(self):
        plan = generate_export_names(
            [subject("a", "Inlet"), subject("b", "inlet"), subject("c", "INLET")]
        )
        self.assertEqual(
            [p.after for p in plan.proposals], ["inlet", "inlet_01", "inlet_02"]
        )
        self.assertIn("disambiguated", plan.proposals[1].reason)

    def test_reserved_namespace_is_respected(self):
        plan = generate_export_names(
            [subject("a", "Inlet")], reserved={"inlet"}
        )
        self.assertEqual(plan.proposals[0].after, "inlet_01")

    def test_generation_is_deterministic_for_the_same_input(self):
        """§12.3: a deterministic normalized suggestion from the display name."""
        subjects = [subject("a", "Main Inlet"), subject("b", "Outlet Return")]
        first = [p.after for p in generate_export_names(subjects).proposals]
        second = [p.after for p in generate_export_names(subjects).proposals]
        self.assertEqual(first, second)

    def test_display_names_are_never_touched(self):
        subjects = [subject("a", "Main Inlet")]
        plan = generate_export_names(subjects)
        self.assertTrue(
            all(p.name_field is NameField.EXPORT for p in plan.proposals)
        )
        self.assertEqual(plan.apply(subjects)[0].display_name, "Main Inlet")

    def test_regenerating_the_same_name_is_not_a_collision_with_itself(self):
        subjects = [NamingSubject("a", display_name="Inlet", export_name="inlet")]
        plan = generate_export_names(subjects)
        self.assertEqual(plan.proposals[0].after, "inlet")
        self.assertEqual(plan.proposals[0].status, ProposalStatus.UNCHANGED)

    def test_changing_a_used_export_name_warns(self):
        """§12.3: warn before changing an export name already in use."""
        subjects = [NamingSubject("a", display_name="New Name", export_name="inlet_main")]
        plan = generate_export_names(subjects)
        self.assertEqual(plan.proposals[0].after, "new_name")
        self.assertTrue(any("no longer exist" in w for w in plan.warnings))

    def test_without_overwrite_an_existing_export_name_is_kept(self):
        subjects = [NamingSubject("a", display_name="New Name", export_name="inlet_main")]
        plan = generate_export_names(subjects, overwrite=False)
        self.assertEqual(plan.proposals[0].status, ProposalStatus.UNCHANGED)
        self.assertEqual(plan.proposals[0].after, "inlet_main")

    def test_an_unusable_display_name_is_blocked(self):
        plan = generate_export_names([subject("a", "***")])
        self.assertEqual(plan.proposals[0].status, ProposalStatus.BLOCKED)

    def test_export_names_can_come_from_a_template(self):
        plan = generate_export_names(
            [subject("a", "ignored", role="inlet", component="Cooling Loop")],
            template=ROLE_COMPONENT,
        )
        self.assertEqual(plan.proposals[0].after, "inlet_cooling_loop")

    def test_the_profile_is_the_openfoam_one_by_default(self):
        plan = generate_export_names([subject("a", "Inlet")])
        self.assertEqual(
            validate_export_name(plan.proposals[0].after, FOAM_PROFILE), []
        )


# ------------------------------------------------------------ plan semantics


class TestPlanSemantics(unittest.TestCase):
    """A plan is previewed, then applied -- never the other way round."""

    def test_a_plan_reports_its_categories(self):
        plan = add_affixes(
            [subject("a", "Inlet"), subject("b", "Outlet", locked=True)], prefix="A1 "
        )
        self.assertEqual(len(plan.changed), 1)
        self.assertEqual(len(plan.skipped), 1)
        self.assertEqual(plan.count, 1)

    def test_applying_returns_updated_subjects(self):
        subjects = [subject("a", "Inlet"), subject("b", "Outlet")]
        applied = add_affixes(subjects, prefix="A1 ").apply(subjects)
        self.assertEqual([s.display_name for s in applied], ["A1 Inlet", "A1 Outlet"])

    def test_a_blocked_plan_is_not_applied_in_part(self):
        """Half a bulk rename leaves a scheme that is neither the old one nor
        the requested one, with no record of where the boundary fell."""
        subjects = [subject("a", "Inlet"), subject("b", "***")]
        plan = to_lower_snake_case(subjects)
        self.assertFalse(plan.is_applicable)
        with self.assertRaises(BulkNamingError):
            plan.apply(subjects)

    def test_duplicate_display_names_warn_but_do_not_block(self):
        """§12.3 requires uniqueness of export names only -- but a collapsed
        distinction is usually a mistake."""
        plan = find_and_replace(
            [subject("a", "Inlet Left"), subject("b", "Inlet Right")], " Left", ""
        )
        plan2 = find_and_replace(plan.apply([subject("a", "Inlet Left"), subject("b", "Inlet Right")]), " Right", "")
        self.assertTrue(plan2.warnings)
        self.assertTrue(plan2.is_applicable)

    def test_proposals_serialize_with_their_reason(self):
        payload = add_affixes([subject("a", "Inlet")], prefix="A1 ").to_dict()
        self.assertEqual(payload["operation"], "prefix_suffix")
        self.assertEqual(payload["changed"], 1)
        self.assertEqual(payload["proposals"][0]["from"], "Inlet")
        self.assertEqual(payload["proposals"][0]["to"], "A1 Inlet")
        self.assertTrue(payload["proposals"][0]["reason"])

    def test_proposals_can_be_found_by_key(self):
        plan = add_affixes([subject("a", "Inlet"), subject("b", "Outlet")], suffix="!")
        self.assertEqual(len(plan.for_key("a")), 1)

    def test_every_declared_operation_is_callable(self):
        """`BULK_OPERATIONS` is what a UI and the Facade dispatch through; an
        entry that is not a planner would fail at the user, not here."""
        self.assertEqual(len(BULK_OPERATIONS), 11)
        for name, planner in sorted(BULK_OPERATIONS.items()):
            with self.subTest(operation=name):
                self.assertTrue(callable(planner))

    def test_an_empty_plan_is_applicable(self):
        plan = BulkNamingPlan(operation="noop")
        self.assertTrue(plan.is_applicable)
        self.assertEqual(plan.count, 0)


# ------------------------------------------------- §12.11 naming assistance


class TestRoleDetection(unittest.TestCase):
    """Reading a §12.1 role out of a label."""

    def test_recognised_words(self):
        for text, expected in [
            ("INLET_MAIN", "inlet"),
            ("outlet_return", "outlet"),
            ("WALL_HOUSING_02", "wall"),
            ("symmetry_y", "symmetry"),
            ("farfield_top", "farfield"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(role_from_text(text).value, expected)

    def test_an_unrecognised_label_returns_none_rather_than_guessing_wall(self):
        """"Everything unrecognised is a wall" would train users to ignore the
        reason field."""
        self.assertIsNone(role_from_text("SOLID_17"))
        self.assertIsNone(role_from_text(""))

    def test_a_word_must_be_a_word_not_a_substring(self):
        self.assertIsNone(role_from_text("violet_paint"))


class TestSuggestionAdvice(unittest.TestCase):
    """§12.11: automatic naming is advisory; show the reason and confidence."""

    def setUp(self):
        self.advisor = NamingAdvisor()
        self.faces = [
            EntityInfo(
                "Face1",
                surface_type=SurfaceType.PLANE,
                area=400.0,
                centroid=(-10, 0, 0),
                normal=(-1, 0, 0),
            ),
            EntityInfo(
                "Face2",
                surface_type=SurfaceType.PLANE,
                area=400.0,
                centroid=(10, 0, 0),
                normal=(1, 0, 0),
            ),
            EntityInfo(
                "Face3",
                surface_type=SurfaceType.PLANE,
                area=400.0,
                centroid=(0, 0, -10),
                normal=(0, 0, -1),
            ),
        ]
        self.context = SuggestionContext(
            flow_direction=(1, 0, 0), rules=RuleContext.from_entities(self.faces)
        )

    def _sources(self, entity, context=None):
        return {
            s.source: s for s in self.advisor.suggest(entity, context or self.context)
        }

    def test_every_suggestion_carries_a_reason_and_a_confidence(self):
        for entity in self.faces:
            for suggestion in self.advisor.suggest(entity, self.context):
                with self.subTest(reference=entity.reference, name=suggestion.display_name):
                    self.assertTrue(suggestion.reason)
                    self.assertGreater(suggestion.confidence, 0.0)
                    self.assertTrue(suggestion.advisory)

    def test_the_most_upstream_face_is_suggested_as_inlet(self):
        """§12.11's own worked example."""
        best = self.advisor.best(self.faces[0], self.context)
        self.assertEqual(best.display_name, "inlet")
        self.assertIs(best.source, SuggestionSource.FLOW_DIRECTION)
        self.assertGreaterEqual(best.confidence, STRONG)
        self.assertIn("upstream", best.reason)

    def test_the_most_downstream_face_is_suggested_as_outlet(self):
        best = self.advisor.best(self.faces[1], self.context)
        self.assertEqual(best.display_name, "outlet")
        self.assertIn("downstream", best.reason)

    def test_the_suggest_command_uses_its_flow_direction(self):
        """D-B034-1: SEM.SUGGEST_NAMES gives the advisor the model bounds, so its flow direction finds the ends;
        D-B034-2: names it suggests twice are numbered, so a batch accepting them is not refused."""
        import types  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415
        from foamcad.naming import handlers  # noqa: PLC0415

        def run(params):
            ctx = types.SimpleNamespace(command=types.SimpleNamespace(params=params), artifacts=[])
            with mock.patch.object(handlers, "_rule_target", return_value=(object(), "Duct")), \
                    mock.patch.object(handlers, "_rule_entities", return_value=list(self.faces)), \
                    mock.patch.object(handlers, "_assigned_subelements", return_value=frozenset()):  # D-B034-10
                handlers.suggest_names(ctx)
            return {s["entity"]: s for s in ctx.artifacts[0].payload["suggestions"]}

        flowing = run({"target": "Duct", "flow_direction": [1, 0, 0]})
        self.assertEqual(flowing["Face1"]["role"], "inlet")
        self.assertEqual(flowing["Face2"]["role"], "outlet")
        still = run({"target": "Duct"})
        self.assertNotIn("inlet", {s["role"] for s in still.values()})
        names = [s["export_name"] for s in still.values()]
        self.assertEqual(len(names), len(set(names)), names)
        twice = handlers.unique_suggested_names([{"display_name": "wall_Duct", "export_name": "wall_duct"}] * 1
                                                + [{"display_name": "wall_Duct", "export_name": "wall_duct"}])
        self.assertEqual([s["export_name"] for s in twice], ["wall_duct", "wall_duct_2"])
        self.assertEqual(twice[1]["display_name"], "wall_Duct_2")

    def test_without_a_flow_direction_no_inlet_is_guessed(self):
        """Nothing in a CAD file says which way the air goes."""
        context = SuggestionContext(rules=RuleContext.from_entities(self.faces))
        sources = self._sources(self.faces[0], context)
        self.assertNotIn(SuggestionSource.FLOW_DIRECTION, sources)

    def test_enclosure_position_names_the_floor(self):
        sources = self._sources(self.faces[2])
        suggestion = sources[SuggestionSource.ENCLOSURE_POSITION]
        self.assertEqual(suggestion.display_name, "ground")
        self.assertEqual(suggestion.confidence, GROUND_CONFIDENCE)

    def test_an_imported_name_is_strong_evidence(self):
        entity = EntityInfo("Face9", imported_label="INLET_MAIN")
        suggestion = self._sources(entity)[SuggestionSource.IMPORTED_NAME]
        self.assertEqual(suggestion.display_name, "INLET_MAIN")
        self.assertEqual(suggestion.export_name, "inlet_main")
        self.assertEqual(suggestion.role.value, "inlet")
        self.assertGreaterEqual(suggestion.confidence, STRONG)

    def test_feature_origin_follows_the_master_plan_example(self):
        """§12.11: faces created by subtracting `fan_blade` -> `wall_fan_blade`."""
        entity = EntityInfo("Face9", created_by="fan_blade", created_by_operation="CAD.BOOLEAN.CUT")
        suggestion = self._sources(entity)[SuggestionSource.FEATURE_ORIGIN]
        self.assertEqual(suggestion.display_name, "wall_fan_blade")
        self.assertIn("fan_blade", suggestion.reason)
        self.assertIn("CAD.BOOLEAN.CUT", suggestion.reason)

    def test_a_cap_face_inherits_the_opening_name(self):
        entity = EntityInfo("Face9", is_opening=True, created_by="inlet_port")
        suggestion = self._sources(entity)[SuggestionSource.OPENING_DETECTION]
        self.assertEqual(suggestion.display_name, "inlet_port")
        self.assertIn("inherit", suggestion.reason)

    def test_a_free_edged_face_is_detected_as_an_opening(self):
        entity = EntityInfo("Face9", free_edge_count=4)
        suggestion = self._sources(entity)[SuggestionSource.OPENING_DETECTION]
        self.assertEqual(suggestion.display_name, "opening_face9")

    def test_adjacency_to_one_volume_uses_the_volume_template(self):
        entity = EntityInfo("Face9", adjacent_volumes=frozenset({"fluid_main"}))
        suggestion = self._sources(entity)[SuggestionSource.VOLUME_ADJACENCY]
        self.assertEqual(suggestion.display_name, "fluid_main_wall")

    def test_a_face_between_two_volumes_is_not_named_after_one_of_them(self):
        """That would be wrong in a way that publishes (§12.6)."""
        entity = EntityInfo(
            "Face9", adjacent_volumes=frozenset({"fluid_main", "solid_housing"})
        )
        self.assertNotIn(SuggestionSource.VOLUME_ADJACENCY, self._sources(entity))

    def test_the_source_component(self):
        entity = EntityInfo("Face9", component="housing")
        suggestion = self._sources(entity)[SuggestionSource.SOURCE_COMPONENT]
        self.assertEqual(suggestion.display_name, "wall_housing")

    def test_a_user_template_applies(self):
        entity = EntityInfo("Face9", component="cooling", imported_label="inlet_raw")
        context = SuggestionContext(
            templates={"project": NameTemplate.parse(ROLE_COMPONENT)}
        )
        suggestion = self._sources(entity, context)[SuggestionSource.USER_TEMPLATE]
        self.assertEqual(suggestion.display_name, "inlet_cooling")
        self.assertIn("project", suggestion.reason)

    def test_a_template_whose_fields_are_unavailable_does_not_fire(self):
        entity = EntityInfo("Face9")
        context = SuggestionContext(
            templates={"project": NameTemplate.parse(VOLUME_SURFACE_ROLE)}
        )
        self.assertNotIn(SuggestionSource.USER_TEMPLATE, self._sources(entity, context))

    def test_suggestions_are_ranked_by_confidence(self):
        entity = EntityInfo(
            "Face9", imported_label="INLET_MAIN", component="housing"
        )
        suggestions = self.advisor.suggest(entity, self.context)
        confidences = [s.confidence for s in suggestions]
        self.assertEqual(confidences, sorted(confidences, reverse=True))

    def test_duplicate_names_are_collapsed(self):
        """Two sources agreeing is corroboration, not two choices."""
        entity = EntityInfo("Face9", imported_label="wall_housing", created_by="wall_housing")
        names = [s.display_name for s in self.advisor.suggest(entity, self.context)]
        self.assertEqual(len(names), len(set(names)))

    def test_suggest_all_is_keyed_by_reference(self):
        result = self.advisor.suggest_all(self.faces, self.context)
        self.assertEqual(sorted(result), ["Face1", "Face2", "Face3"])

    def test_confidence_bands(self):
        self.assertEqual(categorise(STRONG).value, "high")
        self.assertEqual(categorise(LIKELY).value, "medium")
        self.assertEqual(categorise(PLAUSIBLE).value, "low")
        self.assertEqual(categorise(0.0).value, "none")

    def test_a_suggestion_serializes_its_advice(self):
        payload = self.advisor.best(self.faces[0], self.context).to_dict()
        self.assertTrue(payload["advisory"])
        self.assertTrue(payload["reason"])
        self.assertEqual(payload["confidence_category"], "high")
        self.assertTrue(payload["safe_to_apply"])

    def test_an_impossible_confidence_is_refused(self):
        with self.assertRaises(ValueError):
            NameSuggestion(
                reference="Face1",
                display_name="inlet",
                export_name="inlet",
                source=SuggestionSource.IMPORTED_NAME,
                reason="because",
                confidence=1.5,
            )


class TestSuggestionsDoNotOverwrite(unittest.TestCase):
    """§11.1: a suggestion never silently replaces a name a user chose."""

    def setUp(self):
        self.advisor = NamingAdvisor()
        self.entity = EntityInfo("Face1", imported_label="INLET_MAIN")

    def test_an_existing_name_is_recorded_as_a_conflict(self):
        suggestion = self.advisor.suggest(
            self.entity, current_name="Main Cooling Inlet"
        )[0]
        self.assertEqual(suggestion.conflicts_with, "Main Cooling Inlet")
        self.assertFalse(suggestion.is_safe_to_apply)

    def test_conflicting_suggestions_are_filtered_out_by_default(self):
        suggestions = self.advisor.suggest(self.entity, current_name="Main Inlet")
        self.assertEqual(applicable(suggestions), ())

    def test_an_explicit_instruction_can_override(self):
        suggestions = self.advisor.suggest(self.entity, current_name="Main Inlet")
        self.assertTrue(applicable(suggestions, allow_overwrite=True))

    def test_an_unnamed_entity_is_safe(self):
        suggestions = self.advisor.suggest(self.entity)
        self.assertTrue(all(s.is_safe_to_apply for s in suggestions))
        self.assertTrue(applicable(suggestions))

    def test_a_weak_suggestion_is_below_the_applicable_threshold(self):
        entity = EntityInfo(
            "Face1", surface_type=SurfaceType.PLANE, normal=(0, 1, 0)
        )
        suggestions = self.advisor.suggest(entity)
        self.assertTrue(suggestions, "the surface-normal source should still fire")
        self.assertEqual(applicable(suggestions), ())


# --------------------------------------------------------- the Facade path


class _Bulk(unittest.TestCase):
    """SEM.BULK_RENAME end to end, following test_naming.py's shape."""

    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )
        register_all(self.facade)
        self._keys = 0

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"bulk-{self._keys}",
                params=params,
            )
        )

    def create(self, name, **params):
        result = self.run_command("SEM.SURFACE.CREATE", name=name, **params)
        self.assertTrue(result.succeeded, result.message)
        return self.regions.get_region(result.semantic_impacts[0].sem_id)

    def artifact(self, result, kind="bulk_rename"):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)


class TestFacadeBulkRename(_Bulk):
    def test_the_legacy_contract_still_holds(self):
        """The original parameters are a published contract."""
        first = self.create("Inlet", role="inlet")
        second = self.create("Outlet", role="outlet")
        exports = (first.export_name, second.export_name)

        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(first.sem_id), str(second.sem_id)],
            prefix="A1 ",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(first.display_name, "A1 Inlet")
        self.assertEqual((first.export_name, second.export_name), exports)

    def test_the_legacy_artifact_shape_is_unchanged(self):
        first = self.create("Case Inlet", role="inlet")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(first.sem_id)],
            find="Case ",
            replace="Run ",
        )
        payload = self.artifact(result)
        self.assertEqual(len(payload["renamed"]), 1)
        self.assertEqual(payload["unchanged"], 0)
        self.assertEqual(payload["renamed"][0]["from"], "Case Inlet")
        self.assertEqual(payload["renamed"][0]["to"], "Run Inlet")

    def test_find_and_prefix_compose_as_they_always_did(self):
        region = self.create("Case Inlet", role="inlet")
        self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            find="Case ",
            replace="Run ",
            prefix="A1 ",
        )
        self.assertEqual(region.display_name, "A1 Run Inlet")

    def test_a_command_with_no_instruction_is_refused(self):
        region = self.create("Inlet", role="inlet")
        result = self.run_command("SEM.BULK_RENAME", regions=[str(region.sem_id)])
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_sequential_numbering_through_the_facade(self):
        a = self.create("Inlet", role="inlet")
        b = self.create("Inlet Two", role="inlet")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(a.sem_id), str(b.sem_id)],
            operation="number_sequentially",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(a.display_name, "Inlet_01")
        self.assertEqual(b.display_name, "Inlet Two_02")

    def test_the_component_comes_from_the_region_membership(self):
        """A region whose faces all belong to one object is a region of that
        component -- the same answer §12.8's `parent_body` predicate gives."""
        region = self.create(
            "Whatever", role="inlet", members=["Cooling.Face1", "Cooling.Face2"]
        )
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            operation="from_component_and_role",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(region.display_name, "inlet_Cooling")

    def test_a_region_spanning_two_bodies_has_no_component(self):
        """Guessing one would put a wrong component name on a boundary."""
        region = self.create(
            "Whatever", role="inlet", members=["Cooling.Face1", "Housing.Face2"]
        )
        self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            operation="from_component_and_role",
        )
        self.assertEqual(region.display_name, "inlet")

    def test_template_values_can_be_supplied_per_region(self):
        """`{volume}` and `{surface_role}` are not derivable from the region
        table, so a caller who knows them passes them."""
        region = self.create("Whatever", role="wall")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            operation="from_volume_and_surface_role",
            values={str(region.sem_id): {"volume": "fluid_main"}},
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(region.display_name, "fluid_main_wall")

    def test_lower_snake_case_through_the_facade(self):
        region = self.create("Main Supply Air Inlet", role="inlet")
        self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            operation="lower_snake_case",
        )
        self.assertEqual(region.display_name, "main_supply_air_inlet")

    def test_generating_export_names_leaves_display_names_alone(self):
        region = self.create("Main Inlet", role="inlet")
        region.names.rename_display("Renamed Later")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            operation="generate_export_names",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(region.display_name, "Renamed Later")
        self.assertEqual(region.export_name, "renamed_later")

    def test_generated_export_names_stay_unique_across_the_document(self):
        a = self.create("Inlet", role="inlet")
        b = self.create("Second", role="inlet")
        b.names.rename_display("Inlet")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(b.sem_id)],
            operation="generate_export_names",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertNotEqual(b.export_name, a.export_name)

    def test_a_locked_region_refuses_the_batch(self):
        region = self.create("Inlet", role="inlet")
        region.lock("reviewer")
        result = self.run_command(
            "SEM.BULK_RENAME", regions=[str(region.sem_id)], prefix="A1 "
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(region.display_name, "Inlet")

    def test_an_unknown_operation_lists_the_available_ones(self):
        region = self.create("Inlet", role="inlet")
        result = self.run_command(
            "SEM.BULK_RENAME", regions=[str(region.sem_id)], operation="teleport"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertIn("lower_snake_case", result.message)

    def test_a_blocked_plan_renames_nothing(self):
        """A find/replace that would empty one name blocks the whole batch:
        half a bulk rename is worse than none."""
        a = self.create("Wall Inlet", role="inlet")
        b = self.create("Wall", role="wall")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(a.sem_id), str(b.sem_id)],
            find="Wall",
            replace="",
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(a.display_name, "Wall Inlet")
        self.assertEqual(b.display_name, "Wall")

    def test_the_plan_is_reported_in_the_artifact(self):
        region = self.create("Inlet", role="inlet")
        result = self.run_command(
            "SEM.BULK_RENAME", regions=[str(region.sem_id)], suffix=" v2"
        )
        payload = self.artifact(result)
        self.assertEqual(payload["operation"], "prefix_suffix_find_replace")
        self.assertEqual(payload["plans"][0]["operation"], "prefix_suffix")
        self.assertTrue(payload["plans"][0]["proposals"][0]["reason"])

    def test_interface_pairs_name_both_sides(self):
        rotor = self.create("Rotor Side", role="interface_side")
        stator = self.create("Stator Side", role="interface_side")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(rotor.sem_id), str(stator.sem_id)],
            operation="interface_pairs",
            pairs=[
                {
                    "region_a": str(rotor.sem_id),
                    "region_b": str(stator.sem_id),
                    "side_a": "rotor",
                    "side_b": "stator",
                }
            ],
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(rotor.display_name, "interface_rotor_to_stator")
        self.assertEqual(stator.display_name, "interface_stator_to_rotor")
        self.assertEqual(rotor.export_name, "interface_rotor_to_stator")

    def test_renaming_a_region_outside_the_batch_is_refused(self):
        rotor = self.create("Rotor Side", role="interface_side")
        stator = self.create("Stator Side", role="interface_side")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(rotor.sem_id)],
            operation="interface_pairs",
            pairs=[
                {
                    "region_a": str(rotor.sem_id),
                    "region_b": str(stator.sem_id),
                    "side_a": "rotor",
                    "side_b": "stator",
                }
            ],
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_export_name_changes_on_a_published_region_warn(self):
        region = self.create(
            "Main Inlet", role="inlet", intent="publish_as_surface", members=["Body.Face1"]
        )
        region.names.rename_display("Renamed")
        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(region.sem_id)],
            operation="generate_export_names",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(any("§12.3" in w for w in result.warnings))


if __name__ == "__main__":
    unittest.main(verbosity=2)
