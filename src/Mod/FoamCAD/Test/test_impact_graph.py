# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the change-impact graph (Master Plan 14.5, 3.11).

14.5 states five worked examples normatively. They are not illustrations --
they are the specification of what this subsystem must conclude, so each gets
its own test, named after the sentence it enforces.

The rest of the file guards the property that makes selective recomputation
safe rather than merely fast: reuse must never be claimed for a stage that
depends on something that changed. A recomputation graph that is too
conservative wastes time; one that is too permissive publishes a stale mesh
under a fresh geometry's name, which is the failure the whole 3.11 status
vocabulary exists to prevent.

Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.impact import (  # noqa: E402
    CHAIN,
    Artifact,
    ArtifactStatus,
    ChangeImpactGraph,
    ChangeKind,
    Facet,
    ImpactError,
    catalogue_dict,
    coerce_facet,
    coerce_kind,
    declaration_of,
    declared,
    describe,
    downstream_of,
    earliest_stage,
    facets_of,
    impact_of,
    stages_of,
    union,
    upstream_of,
    worked_examples,
)


class TestTheChainItself(unittest.TestCase):
    """3.11's propagation order, which everything else is expressed against."""

    def test_the_chain_is_the_one_3_11_lists(self):
        self.assertEqual(
            [stage.value for stage in CHAIN],
            [
                "authoring_document",
                "evaluated_geometry",
                "semantic_memberships",
                "validation_evidence",
                "geometry_publication",
                "mesh_revision",
                "solver_case_revision",
                "result_revision",
                "report_revision",
            ],
        )

    def test_downstream_and_upstream_partition_the_chain(self):
        """`downstream_of` is inclusive: a change AT a stage invalidates it."""
        for stage in CHAIN:
            with self.subTest(stage=stage.value):
                down = set(downstream_of(stage))
                up = set(upstream_of(stage))
                self.assertIn(stage, down)
                self.assertNotIn(stage, up)
                self.assertEqual(down & up, set())
                self.assertEqual(down | up, set(CHAIN))

    def test_the_first_stage_has_no_upstream_and_the_last_only_itself(self):
        self.assertEqual(upstream_of(CHAIN[0]), ())
        self.assertEqual(downstream_of(CHAIN[-1]), (CHAIN[-1],))

    def test_every_14_5_facet_maps_to_a_stage(self):
        """14.5 lists eleven facets; each must land somewhere in the chain."""
        self.assertEqual(len(list(Facet)), 11)
        for facet in Facet:
            with self.subTest(facet=facet.value):
                stage = earliest_stage(declaration_of(facet))
                self.assertIn(stage, CHAIN)


class TestTheFiveWorkedExamples(unittest.TestCase):
    """14.5's normative examples, one test each.

    Each docstring quotes the sentence being enforced. If one of these fails,
    the implementation disagrees with the master plan, not with a test.
    """

    def setUp(self):
        self.graph = ChangeImpactGraph()
        self.graph.mark_all_current()

    def _apply(self, kind):
        return self.graph.plan(impact_of(kind), label=str(kind))

    def test_a_display_name_change_does_not_change_geometry(self):
        """"A display-name change updates UI and reports without changing
        geometry.\""""
        plan = self._apply(ChangeKind.DISPLAY_NAME)
        self.assertNotIn(Artifact.EVALUATED_GEOMETRY, plan.invalidated)
        self.assertNotIn(Artifact.MESH_REVISION, plan.invalidated)
        self.assertIn(Artifact.REPORT_REVISION, plan.invalidated)

    def test_an_export_name_change_needs_no_geometric_recomputation(self):
        """"An export-name change updates publication and downstream naming
        without requiring geometric recomputation.\""""
        plan = self._apply(ChangeKind.EXPORT_NAME)
        self.assertNotIn(Artifact.EVALUATED_GEOMETRY, plan.invalidated)
        self.assertIn(Artifact.GEOMETRY_PUBLICATION, plan.invalidated)

    def test_a_face_offset_invalidates_everything_downstream(self):
        """"A face offset invalidates geometry, semantics, mesh, solver case,
        results, and reports.\""""
        plan = self._apply(ChangeKind.FACE_OFFSET)
        for stage in (
            Artifact.EVALUATED_GEOMETRY,
            Artifact.SEMANTIC_MEMBERSHIPS,
            Artifact.MESH_REVISION,
            Artifact.SOLVER_CASE_REVISION,
            Artifact.RESULT_REVISION,
            Artifact.REPORT_REVISION,
        ):
            with self.subTest(stage=stage.value):
                self.assertIn(stage, plan.invalidated)

    def test_a_mesh_refinement_leaves_geometry_current(self):
        """"A mesh refinement change leaves FoamCAD geometry current but
        invalidates mesh and downstream results.\""""
        plan = self._apply(ChangeKind.MESH_REFINEMENT)
        self.assertIn(Artifact.EVALUATED_GEOMETRY, plan.reusable)
        self.assertNotIn(Artifact.EVALUATED_GEOMETRY, plan.invalidated)
        self.assertIn(Artifact.MESH_REVISION, plan.invalidated)
        self.assertIn(Artifact.RESULT_REVISION, plan.invalidated)

    def test_a_boundary_value_leaves_geometry_and_mesh_current(self):
        """"A solver boundary-value change leaves geometry and mesh current
        while invalidating solver results and dependent reports.\""""
        plan = self._apply(ChangeKind.BOUNDARY_VALUE)
        self.assertIn(Artifact.EVALUATED_GEOMETRY, plan.reusable)
        self.assertIn(Artifact.MESH_REVISION, plan.reusable)
        self.assertNotIn(Artifact.MESH_REVISION, plan.invalidated)
        self.assertIn(Artifact.RESULT_REVISION, plan.invalidated)
        self.assertIn(Artifact.REPORT_REVISION, plan.invalidated)

    def test_all_five_are_marked_as_worked_examples(self):
        """The catalogue must know which of its rows the plan states normatively."""
        self.assertEqual(
            sorted(kind.value for kind in worked_examples()),
            sorted(
                [
                    "display_name",
                    "export_name",
                    "face_offset",
                    "mesh_refinement",
                    "boundary_value",
                ]
            ),
        )


class TestReuseIsConservative(unittest.TestCase):
    """The property that makes selective recomputation safe (14.5)."""

    def setUp(self):
        self.graph = ChangeImpactGraph()
        self.graph.mark_all_current()

    def test_invalidation_and_reuse_never_overlap(self):
        for kind in ChangeKind:
            with self.subTest(kind=kind.value):
                graph = ChangeImpactGraph()
                graph.mark_all_current()
                plan = graph.plan(impact_of(kind), label=kind.value)
                self.assertEqual(
                    set(plan.invalidated) & set(plan.reusable),
                    set(),
                    "a stage cannot be both rebuilt and reused",
                )

    def test_nothing_downstream_of_an_invalidated_stage_is_reusable(self):
        """The whole safety property, stated once.

        If a stage is rebuilt, everything that reads it is suspect. Reporting
        such a stage reusable is how a stale mesh gets published under a fresh
        geometry's name.
        """
        for kind in ChangeKind:
            with self.subTest(kind=kind.value):
                graph = ChangeImpactGraph()
                graph.mark_all_current()
                plan = graph.plan(impact_of(kind), label=kind.value)
                for stage in plan.invalidated:
                    for later in downstream_of(stage)[1:]:
                        self.assertNotIn(
                            later,
                            plan.reusable,
                            f"{later.value} reads {stage.value}, which is being rebuilt",
                        )

    def test_a_stale_stage_is_never_reported_reusable(self):
        graph = ChangeImpactGraph()
        graph.mark_all_current()
        graph.set_status(Artifact.MESH_REVISION, ArtifactStatus.STALE)
        plan = graph.plan(impact_of(ChangeKind.BOUNDARY_VALUE), label="bc")
        self.assertNotIn(Artifact.MESH_REVISION, plan.reusable)

    def test_an_unknown_stage_is_not_reusable(self):
        """A graph that has never been told a stage is current must not guess."""
        graph = ChangeImpactGraph()  # everything STALE by default
        plan = graph.plan(impact_of(ChangeKind.BOUNDARY_VALUE), label="bc")
        self.assertEqual(plan.reusable, ())


class TestStatusPropagation(unittest.TestCase):
    """3.11's vocabulary and its ordering rules."""

    def setUp(self):
        self.graph = ChangeImpactGraph()
        self.graph.mark_all_current()

    def test_invalidating_a_stage_invalidates_everything_after_it(self):
        self.graph.invalidate_from(Artifact.EVALUATED_GEOMETRY)
        for stage in downstream_of(Artifact.EVALUATED_GEOMETRY):
            with self.subTest(stage=stage.value):
                self.assertFalse(self.graph.is_current(stage))

    def test_invalidating_a_stage_leaves_everything_before_it_alone(self):
        self.graph.invalidate_from(Artifact.MESH_REVISION)
        for stage in upstream_of(Artifact.MESH_REVISION):
            with self.subTest(stage=stage.value):
                self.assertTrue(self.graph.is_current(stage))

    def test_a_stale_publication_is_not_publishable(self):
        self.graph.mark_publishable(Artifact.GEOMETRY_PUBLICATION)
        self.assertTrue(self.graph.is_publishable)
        self.graph.invalidate_from(Artifact.EVALUATED_GEOMETRY)
        self.assertFalse(
            self.graph.is_publishable,
            "3.11: stale artifacts must never be silently treated as current",
        )

    def test_requires_review_is_not_current(self):
        self.graph.mark_requires_review(Artifact.SEMANTIC_MEMBERSHIPS)
        self.assertFalse(self.graph.is_current(Artifact.SEMANTIC_MEMBERSHIPS))

    def test_invalid_is_not_current(self):
        self.graph.mark_invalid(Artifact.SEMANTIC_MEMBERSHIPS)
        self.assertFalse(self.graph.is_current(Artifact.SEMANTIC_MEMBERSHIPS))

    def test_stale_and_fresh_stages_partition_the_chain(self):
        self.graph.invalidate_from(Artifact.MESH_REVISION)
        stale = set(self.graph.stale_stages())
        fresh = set(self.graph.fresh_stages())
        self.assertEqual(stale & fresh, set())
        self.assertEqual(stale | fresh, set(CHAIN))


class TestDeclarationAlgebra(unittest.TestCase):
    def test_union_is_at_least_as_broad_as_each_input(self):
        a = impact_of(ChangeKind.DISPLAY_NAME)
        b = impact_of(ChangeKind.FACE_OFFSET)
        combined = union(a, b)
        self.assertTrue(set(facets_of(a)) <= set(facets_of(combined)))
        self.assertTrue(set(facets_of(b)) <= set(facets_of(combined)))

    def test_union_of_one_is_itself(self):
        one = impact_of(ChangeKind.EXPORT_NAME)
        self.assertEqual(set(facets_of(union(one))), set(facets_of(one)))

    def test_earliest_stage_is_the_earliest_of_the_stages(self):
        declaration = impact_of(ChangeKind.FACE_OFFSET)
        stages = stages_of(declaration)
        earliest = earliest_stage(declaration)
        self.assertEqual(earliest, min(stages, key=CHAIN.index))

    def test_a_declaration_with_no_facets_touches_nothing(self):
        empty = declaration_of()
        self.assertEqual(stages_of(empty), ())
        self.assertIsNone(earliest_stage(empty))

    def test_coercion_accepts_a_member_or_its_value(self):
        self.assertIs(coerce_facet(Facet.EXACT_GEOMETRY), Facet.EXACT_GEOMETRY)
        self.assertIs(coerce_facet("exact_geometry"), Facet.EXACT_GEOMETRY)
        self.assertIs(coerce_kind(ChangeKind.FACE_OFFSET), ChangeKind.FACE_OFFSET)
        self.assertIs(coerce_kind("face_offset"), ChangeKind.FACE_OFFSET)

    def test_an_unknown_facet_or_kind_is_refused_by_name(self):
        with self.assertRaises(ImpactError) as facet_error:
            coerce_facet("not_a_facet")
        self.assertIn("not_a_facet", str(facet_error.exception))
        with self.assertRaises(ImpactError) as kind_error:
            coerce_kind("not_a_kind")
        self.assertIn("not_a_kind", str(kind_error.exception))


class TestTheCatalogueIsComplete(unittest.TestCase):
    """14.5: EVERY registered parameter and editable property shall declare."""

    def test_every_change_kind_declares_an_impact(self):
        for kind in ChangeKind:
            with self.subTest(kind=kind.value):
                impact = declared(kind)
                self.assertIsNotNone(impact.impact)
                self.assertTrue(
                    impact.rationale.strip(),
                    "a declaration without a reason is a number nobody can audit",
                )

    def test_every_change_kind_touches_a_stage_unless_it_is_purely_visual(self):
        """A change that invalidates nothing must say so deliberately.

        `visual_only` is the one legitimate empty declaration -- 14.5's point
        is that a colour change must NOT invalidate geometry -- so it is named
        here rather than allowed by a blanket exemption.
        """
        for kind in ChangeKind:
            with self.subTest(kind=kind.value):
                stages = stages_of(impact_of(kind))
                if kind is ChangeKind.VISUAL_ONLY:
                    self.assertEqual(stages, ())
                else:
                    self.assertTrue(stages)

    def test_the_catalogue_serializes_every_kind(self):
        payload = catalogue_dict()
        self.assertEqual(sorted(payload), sorted(k.value for k in ChangeKind))

    def test_describe_names_facets_and_stages(self):
        payload = describe(impact_of(ChangeKind.FACE_OFFSET))
        self.assertTrue(payload["facets"])
        self.assertTrue(payload["stages"])


if __name__ == "__main__":
    unittest.main()
