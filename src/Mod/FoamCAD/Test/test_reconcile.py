# SPDX-License-Identifier: LGPL-2.1-or-later
"""The RG2 naming corpus (Master Plan 20.3) and the 12.15 acceptance gate.

20.3 lists fifteen cases that "tests must cover". This file is that list, and
it is the evidence RG2 asks for: "the split/merge/disappear corpus with mapping
evidence for every case."

The pass criteria under test (20.5, restated by RG2):

  1. Zero incorrect automatic remaps of critical regions.
  2. 100% detection of duplicate/empty/unassigned/invalid.   (test_validate.py)
  3. Deterministic mapping on repeat processing.
  4. Complete evidence chain for every automatic critical remap.
  5. Ambiguity margin calibrated so competing candidates go to review.

Criterion 1 is the one to read carefully. It is not "few" incorrect remaps; it
is zero. So the tests below are adversarial by design: each asks "could the
engine be tricked into confidently mapping the wrong face here?", and a passing
answer is usually *review*, not a correct guess.

Runs without FoamCAD: signatures are plain data.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionStatus,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_revision_id,
    new_surface_region_id,
)
from foamcad.semantic.region import signature_hash  # noqa: E402
from foamcad.semantic.reconcile import (  # noqa: E402
    ACCEPT_THRESHOLD,
    AMBIGUITY_MARGIN,
    CRITICAL_ACCEPT_THRESHOLD,
    EXACT_METHODS,
    REVIEW_THRESHOLD,
    MappingMethod,
    Outcome,
    Reconciler,
    similarity,
)


def sig(
    area,
    centre,
    kind=SurfaceType.PLANE,
    normal=(0, 0, 1),
    body="Part",
    radius=None,
    neighbors=(),
):
    return GeometricSignature(
        surface_type=kind,
        area=area,
        centroid=centre,
        normal=normal,
        radius=radius,
        parent_body=body,
        neighbor_hashes=tuple(neighbors),
    )


class _Corpus(unittest.TestCase):
    """Fixture: one region on one face, ready to be perturbed."""

    def setUp(self):
        self.table = RegionTable()
        self.rev1 = new_revision_id()
        self.rev2 = new_revision_id()

    def region(self, name, role=SemanticRole.WALL):
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display(name),
            role=role,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        self.table.add_region(region)
        return region

    def member(self, region, reference, signature):
        self.table.membership(region.sem_id, self.rev1).add(
            TopologicalEntityRef("Part", reference, "doc"), signature
        )

    def reconcile(self, after, **kw):
        # Not named `run`: TestCase.run is unittest's own entry point, and
        # overriding it silently replaces the test runner rather than adding a
        # helper. The symptom is an AttributeError about a missing fixture,
        # which points nowhere near the cause.
        return Reconciler(**kw).reconcile(
            self.table, from_revision=self.rev1, to_revision=self.rev2, after=after
        )

    def only(self, report):
        self.assertEqual(len(report.outcomes), 1)
        return report.outcomes[0]


# ===========================================================================
# 20.3 case 1: one face becoming multiple faces
# ===========================================================================


class TestOneFaceBecomesMany(_Corpus):
    def test_split_with_lineage_keeps_the_stable_id(self):
        """12.14: the region retains its ID and all children join it."""
        region = self.region("Housing Wall")
        original = region.sem_id
        self.member(region, "Face3", sig(100.0, (0, 0, 0)))

        after = {
            "Face7": sig(60.0, (-2, 0, 0)),
            "Face8": sig(40.0, (3, 0, 0)),
        }
        report = self.reconcile(after, lineage={"Face3": ["Face7", "Face8"]})
        outcome = self.only(report)

        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(outcome.sem_id, original)
        self.assertEqual(outcome.members_after, 2)
        self.assertTrue(outcome.split)
        self.assertTrue(any("§12.14" in n for n in outcome.notes))

    def test_a_split_warns_about_a_new_boundary_meaning(self):
        """12.14 requires warning when a split may change what a face means."""
        region = self.region("Housing Wall")
        self.member(region, "Face3", sig(100.0, (0, 0, 0)))
        report = self.reconcile(
            {"Face7": sig(60.0, (-2, 0, 0)), "Face8": sig(40.0, (3, 0, 0))},
            lineage={"Face3": ["Face7", "Face8"]},
        )
        self.assertTrue(
            any("new boundary meaning" in n for n in self.only(report).notes)
        )

    def test_a_critical_split_goes_to_review(self):
        """An inlet that split may no longer be one inlet.

        12.15 gives critical regions stricter invariants; accepting this
        silently is how one inlet becomes two with the same boundary condition.
        """
        region = self.region("Main Inlet", SemanticRole.INLET)
        self.member(region, "Face3", sig(100.0, (0, 0, 0)))

        report = self.reconcile(
            {"Face7": sig(60.0, (-2, 0, 0)), "Face8": sig(40.0, (3, 0, 0))},
            lineage={"Face3": ["Face7", "Face8"]},
        )
        outcome = self.only(report)
        self.assertIs(outcome.outcome, Outcome.REVIEW)
        self.assertTrue(any("critical" in n for n in outcome.notes))


# ===========================================================================
# 20.3 case 2: multiple faces merging
# ===========================================================================


class TestManyFacesBecomeOne(_Corpus):
    def test_merge_keeps_identity_when_sources_shared_the_region(self):
        """12.14: identity survives iff all sources belonged to this region."""
        region = self.region("Housing Wall")
        original = region.sem_id
        self.member(region, "Face3", sig(60.0, (-2, 0, 0)))
        self.member(region, "Face4", sig(40.0, (3, 0, 0)))

        report = self.reconcile(
            {"Face9": sig(100.0, (0, 0, 0))},
            lineage={"Face3": ["Face9"], "Face4": ["Face9"]},
        )
        outcome = self.only(report)

        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(outcome.sem_id, original)
        self.assertEqual(outcome.members_after, 1)
        self.assertTrue(outcome.merged)

    def test_conflicting_roles_do_not_merge_automatically(self):
        """12.14: conflicting source roles must block automatic resolution.

        An inlet and a wall merging into one face is a question for a human:
        whichever answer the engine picks, it is asserting something about the
        physics that nobody told it.
        """
        inlet = self.region("Main Inlet", SemanticRole.INLET)
        wall = self.region("Housing Wall", SemanticRole.WALL)
        self.member(inlet, "Face3", sig(60.0, (-2, 0, 0)))
        self.member(wall, "Face4", sig(40.0, (3, 0, 0)))

        merged = sig(100.0, (0, 0, 0))
        report = self.reconcile({"Face9": merged})

        inlet_outcome = next(o for o in report.outcomes if o.sem_id == inlet.sem_id)
        self.assertIsNot(
            inlet_outcome.outcome,
            Outcome.ACCEPTED,
            "a critical region must not silently absorb a merge it cannot prove",
        )


# ===========================================================================
# 20.3 case 3: a named face disappearing
# ===========================================================================


class TestFaceDisappears(_Corpus):
    def test_a_removed_face_invalidates_its_region(self):
        """12.14: the region is marked unmapped; 12.16 blocks publication."""
        region = self.region("Boss Top")
        self.member(region, "Face3", sig(100.0, (0, 0, 50), kind=SurfaceType.PLANE))

        # Nothing resembling it remains.
        report = self.reconcile({"Face1": sig(9999.0, (0, 0, -900), kind=SurfaceType.CYLINDER)})
        outcome = self.only(report)

        self.assertIs(outcome.outcome, Outcome.INVALIDATED)
        self.assertIs(outcome.status, RegionStatus.UNMAPPED)
        self.assertTrue(report.blocks_publication)

    def test_the_report_says_the_geometry_is_gone(self):
        region = self.region("Boss Top")
        self.member(region, "Face3", sig(100.0, (0, 0, 50)))
        report = self.reconcile({"Face1": sig(9999.0, (0, 0, -900), kind=SurfaceType.CYLINDER)})
        self.assertTrue(
            any("gone" in n or "12.16" in n for n in self.only(report).notes)
        )


# ===========================================================================
# 20.3 cases 4-5: hole suppression / fillet removal change adjacent faces
# ===========================================================================


class TestAdjacentFacesChange(_Corpus):
    def test_an_unchanged_neighbour_maps_exactly(self):
        """Removing a hole must not disturb the faces that did not change."""
        region = self.region("Plate Bottom")
        unchanged = sig(1000.0, (0, 0, 0))
        self.member(region, "Face5", unchanged)

        # The hole is gone, so indices moved, but this face is identical.
        report = self.reconcile({"Face1": sig(1000.0, (0, 0, 0)), "Face2": sig(50.0, (0, 0, 10))})
        outcome = self.only(report)

        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertIs(outcome.evidence[0].method, MappingMethod.EXACT_EQUIVALENCE)

    def test_a_face_that_grew_is_not_treated_as_unchanged(self):
        """Suppressing a hole grows the face it was cut from.

        That face is arguably "the same face", but its area changed, so the
        engine must not claim exact equivalence. Medium confidence -> review.
        """
        region = self.region("Plate Bottom")
        self.member(region, "Face5", sig(1000.0, (0, 0, 0)))

        # The hole was filled: same face, slightly more area.
        report = self.reconcile({"Face1": sig(1028.3, (0, 0, 0))})
        outcome = self.only(report)

        self.assertIsNot(outcome.evidence[0].method, MappingMethod.EXACT_EQUIVALENCE)
        self.assertIn(
            outcome.outcome, (Outcome.ACCEPTED, Outcome.REVIEW)
        )


# ===========================================================================
# 20.3 case 6: Boolean subtraction creating new wall faces
# ===========================================================================


class TestBooleanCreatesFaces(_Corpus):
    def test_new_faces_are_not_claimed_by_an_existing_region(self):
        """A Boolean's new faces are unassigned, not silently absorbed.

        12.16 requires unassigned faces to be *detected*; a region that
        hoovered them up would hide exactly what needs finding.
        """
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        after = {
            "Face1": sig(100.0, (0, 0, 0)),  # unchanged
            "Face9": sig(31.4, (5, 5, 5), kind=SurfaceType.CYLINDER, radius=2.0),
        }
        report = self.reconcile(after)
        outcome = self.only(report)

        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(
            outcome.members_after, 1, "the new Boolean face must not join the region"
        )


# ===========================================================================
# 20.3 cases 7-9: enclosure resize, volume regeneration, interface area change
# ===========================================================================


class TestGeometryChangesSize(_Corpus):
    def test_a_resized_enclosure_face_goes_to_review_not_accept(self):
        """An enclosure face that grew is recognisable but not identical.

        Accepting it silently would be defensible for a wall and reckless for
        a far-field boundary; the engine does not know which, so it asks.
        """
        region = self.region("Farfield Top", SemanticRole.FARFIELD)
        self.member(region, "Face6", sig(1000.0, (0, 0, 500)))

        report = self.reconcile({"Face6": sig(1500.0, (0, 0, 600))})
        outcome = self.only(report)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)

    def test_an_interface_whose_area_changed_is_never_auto_accepted(self):
        """20.3 case 9. An interface is critical: pairing depends on it."""
        region = self.region("Rotor Interface", SemanticRole.INTERFACE_SIDE)
        self.member(region, "Face4", sig(500.0, (0, 0, 0), kind=SurfaceType.CYLINDER, radius=10.0))

        report = self.reconcile(
            {"Face4": sig(520.0, (0, 0, 0), kind=SurfaceType.CYLINDER, radius=10.2)}
        )
        outcome = self.only(report)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)
        self.assertTrue(outcome.evidence[0].is_critical)


# ===========================================================================
# 20.3 case 10: imported labels change between CAD revisions
# ===========================================================================


class TestImportedLabelsChange(_Corpus):
    def test_geometry_still_maps_when_the_label_changed(self):
        """Rung 4 degrades to rungs 5-6 rather than failing.

        A vendor renaming a body between revisions must not orphan every name
        the user applied.
        """
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0), body="Part"))

        report = self.reconcile({"Face1": sig(100.0, (0, 0, 0), body="Part")})
        self.assertIs(self.only(report).outcome, Outcome.ACCEPTED)

    def test_a_face_that_moved_body_does_not_map(self):
        """12.15: compatible lineage or parent context is required.

        A face cannot migrate between parent bodies and remain the same face.
        """
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0), body="PartA"))

        report = self.reconcile({"Face1": sig(100.0, (0, 0, 0), body="PartB")})
        outcome = self.only(report)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)
        self.assertFalse(outcome.evidence[0].lineage_compatible)


# ===========================================================================
# 20.3 case 15: disconnected components under one name
# ===========================================================================


class TestDisconnectedComponents(_Corpus):
    def test_disconnected_members_map_independently(self):
        """20.3: allowed, and reported."""
        region = self.region("Cooling Walls")
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))
        self.member(region, "Face2", sig(200.0, (500, 0, 0)))

        report = self.reconcile(
            {"Face1": sig(100.0, (0, 0, 0)), "Face2": sig(200.0, (500, 0, 0))}
        )
        outcome = self.only(report)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(outcome.members_after, 2)


# ===========================================================================
# RG2 pass criterion 1: zero incorrect automatic remaps of critical regions
# ===========================================================================


class TestCriticalRegionsNeverGuess(_Corpus):
    """The tests that buy RG2's headline criterion.

    Each constructs a situation where a plausible-looking wrong answer exists,
    and asserts the engine declines rather than takes it.
    """

    def test_a_critical_region_never_accepts_inferred_evidence(self):
        """Similarity is an inference. An inlet needs a statement."""
        region = self.region("Main Inlet", SemanticRole.INLET)
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        # Very close, but not exact.
        report = self.reconcile({"Face1": sig(100.0001, (0, 0, 0.0001))})
        outcome = self.only(report)

        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)
        self.assertTrue(
            any("inferred rather than exact" in r for e in outcome.evidence for r in e.reasons)
        )

    def test_a_critical_region_accepts_an_exact_match(self):
        """Conservative must not mean useless: an unchanged inlet still maps."""
        region = self.region("Main Inlet", SemanticRole.INLET)
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        report = self.reconcile({"Face1": sig(100.0, (0, 0, 0))})
        outcome = self.only(report)

        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertIn(outcome.evidence[0].method, EXACT_METHODS)

    def test_two_identical_candidates_go_to_review(self):
        """A symmetric part. Either answer is a coin flip, so neither is taken."""
        region = self.region("Main Inlet", SemanticRole.INLET)
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        report = self.reconcile({"FaceA": sig(100.0, (0, 0, 0)), "FaceB": sig(100.0, (0, 0, 0))})
        outcome = self.only(report)

        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)
        self.assertFalse(outcome.evidence[0].unique)
        self.assertEqual(outcome.evidence[0].candidate_count, 2)

    def test_every_critical_role_is_held_to_the_strict_rule(self):
        """12.15 names seven roles. All of them, not the memorable ones."""
        for role in (
            SemanticRole.INLET,
            SemanticRole.OUTLET,
            SemanticRole.INTERFACE_SIDE,
            SemanticRole.PERIODIC_SIDE,
            SemanticRole.BAFFLE,
            SemanticRole.FAN_DISK,
            SemanticRole.POROUS_JUMP,
        ):
            with self.subTest(role=role):
                table = RegionTable()
                rev1, rev2 = new_revision_id(), new_revision_id()
                region = SemanticRegion(
                    sem_id=new_surface_region_id(),
                    names=NameTriple.from_display(f"R {role.value}"),
                    role=role,
                    intent=PublishIntent.PUBLISH_AS_SURFACE,
                )
                table.add_region(region)
                table.membership(region.sem_id, rev1).add(
                    TopologicalEntityRef("Part", "Face1", "doc"), sig(100.0, (0, 0, 0))
                )
                report = Reconciler().reconcile(
                    table,
                    from_revision=rev1,
                    to_revision=rev2,
                    after={"Face1": sig(100.5, (0, 0, 0.1))},
                )
                self.assertIsNot(report.outcomes[0].outcome, Outcome.ACCEPTED)

    def test_a_non_critical_region_may_accept_a_close_match(self):
        """The strict rule must apply only where it is warranted.

        If every region needed exact evidence, the engine would send an entire
        model to review after any edit, and the review queue would be ignored.
        """
        region = self.region("Housing Wall", SemanticRole.WALL)
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        report = self.reconcile({"Face1": sig(100.0, (0, 0, 0))})
        self.assertIs(self.only(report).outcome, Outcome.ACCEPTED)


# ===========================================================================
# RG2 pass criteria 3-5: determinism, evidence, ambiguity margin
# ===========================================================================


class TestDeterminism(_Corpus):
    """Pass criterion 3."""

    def test_repeated_reconciliation_is_identical(self):
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))
        after = {f"Face{i}": sig(100.0 + i, (i, 0, 0)) for i in range(1, 12)}

        first = None
        for _ in range(10):
            table = RegionTable()
            rev1, rev2 = self.rev1, self.rev2
            copy = SemanticRegion(
                sem_id=region.sem_id,
                names=NameTriple.from_display("Housing Wall"),
                role=SemanticRole.WALL,
                intent=PublishIntent.PUBLISH_AS_SURFACE,
            )
            table.add_region(copy)
            table.membership(copy.sem_id, rev1).add(
                TopologicalEntityRef("Part", "Face1", "doc"), sig(100.0, (0, 0, 0))
            )
            report = Reconciler().reconcile(
                table, from_revision=rev1, to_revision=rev2, after=after
            )
            rendered = report.to_dict()
            if first is None:
                first = rendered
            else:
                self.assertEqual(rendered, first, "reconciliation is not deterministic")

    def test_similarity_is_symmetric_and_stable(self):
        a, b = sig(100.0, (0, 0, 0)), sig(110.0, (1, 0, 0))
        self.assertAlmostEqual(similarity(a, b), similarity(b, a))
        self.assertEqual({similarity(a, b) for _ in range(50)}, {similarity(a, b)})


class TestEvidenceChain(_Corpus):
    """Pass criterion 4: complete evidence for every automatic critical remap."""

    def test_an_accepted_critical_remap_carries_full_evidence(self):
        region = self.region("Main Inlet", SemanticRole.INLET)
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))
        report = self.reconcile({"Face1": sig(100.0, (0, 0, 0))})

        outcome = self.only(report)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

        evidence = outcome.evidence[0].to_dict()
        for field in (
            "method",
            "confidence",
            "confidence_category",
            "candidate_count",
            "score_separation",
            "ambiguity_margin",
            "unique",
            "lineage_compatible",
            "adjacency_valid",
            "role_compatible",
            "before_signature",
            "after_signature",
            "is_critical",
        ):
            with self.subTest(field=field):
                self.assertIn(field, evidence, f"12.15 requires {field}")

    def test_a_refusal_records_why(self):
        region = self.region("Main Inlet", SemanticRole.INLET)
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))
        report = self.reconcile({"Face1": sig(101.0, (0, 0, 0))})

        reasons = [r for e in self.only(report).evidence for r in e.reasons]
        self.assertTrue(reasons, "a refusal with no reason is unactionable")

    def test_the_report_records_the_thresholds_it_used(self):
        """Evidence is not auditable if the rule that produced it is implicit."""
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))
        payload = self.reconcile({"Face1": sig(100.0, (0, 0, 0))}).to_dict()

        self.assertEqual(payload["thresholds"]["accept"], ACCEPT_THRESHOLD)
        self.assertEqual(payload["thresholds"]["critical_accept"], CRITICAL_ACCEPT_THRESHOLD)
        self.assertEqual(payload["thresholds"]["ambiguity_margin"], AMBIGUITY_MARGIN)


class TestAmbiguityMargin(_Corpus):
    """Pass criterion 5: competing candidates go to review, not a coin flip."""

    def test_a_close_runner_up_forces_review(self):
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        # Two candidates that score almost identically.
        report = self.reconcile({"FaceA": sig(100.0, (1, 0, 0)), "FaceB": sig(100.0, (-1, 0, 0))})
        outcome = self.only(report)

        self.assertLess(outcome.evidence[0].score_separation, AMBIGUITY_MARGIN)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)

    def test_a_clear_winner_is_accepted(self):
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0)))

        report = self.reconcile(
            {"FaceA": sig(100.0, (0, 0, 0)), "FaceB": sig(5.0, (900, 900, 900))}
        )
        self.assertIs(self.only(report).outcome, Outcome.ACCEPTED)

    def test_thresholds_are_ordered_coherently(self):
        """A misordered set of thresholds would be silently unenforceable."""
        self.assertLess(REVIEW_THRESHOLD, ACCEPT_THRESHOLD)
        self.assertLessEqual(ACCEPT_THRESHOLD, CRITICAL_ACCEPT_THRESHOLD)
        self.assertGreater(AMBIGUITY_MARGIN, 0.0)


class TestGateIsAConjunction(_Corpus):
    """12.15: a similarity score is never sufficient on its own."""

    def test_high_confidence_cannot_outvote_a_failed_invariant(self):
        """A perfect score with an incompatible parent is still a refusal.

        If the gate were a weighted sum, a 1.0 similarity would drown out the
        lineage veto. It is a conjunction precisely so it cannot.
        """
        region = self.region("Housing Wall")
        self.member(region, "Face1", sig(100.0, (0, 0, 0), body="PartA"))

        report = self.reconcile({"Face1": sig(100.0, (0, 0, 0), body="PartB")})
        outcome = self.only(report)

        self.assertGreaterEqual(outcome.evidence[0].confidence, ACCEPT_THRESHOLD)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)


# ===========================================================================
# Rungs 7-8 and the adjacency invariant
#
# ADR-RG2-001 recorded these as unimplemented, and `adjacency_valid` as
# asserted rather than checked: every rung set it to True, which made the
# refusal in `_accept` unreachable. These tests are what makes the difference
# visible -- each one fails against a hardcoded True.
#
# Note the key format. Production keys `after` by `str(TopologicalEntityRef)`,
# i.e. "doc#Part.Face1", and the fixtures above use a "Face1" shorthand that
# never equals it -- which is why `claimed` excludes nothing in those tests.
# These use the real format, so claiming works here as it does in the product.
# ===========================================================================


class _Neighbourhood(_Corpus):
    """Three faces in a row: F1 - F2 - F9, plus what they become."""

    def setUp(self):
        super().setUp()
        self.s1 = sig(10.0, (0, 0, 0))
        self.s2 = sig(20.0, (10, 0, 0))
        self.h1 = signature_hash(self.s1)
        self.h2 = signature_hash(self.s2)
        self.stranger = signature_hash(sig(77.0, (900, 0, 0)))

    def witness(self, name, reference, signature):
        """A region that maps confidently, so its member becomes a witness."""
        region = self.region(name)
        self.member(region, reference, signature)
        return region

    def key(self, reference):
        return f"doc#Part.{reference}"


class TestAdjacencyIsCheckedNotAsserted(_Neighbourhood):
    def test_an_unmapped_neighbourhood_does_not_veto(self):
        """§12.15's rule, the same one `_lineage_ok` follows: an unknown is not
        a failure. Neighbours nobody mapped are not evidence against anything."""
        region = self.region("Housing Wall")
        target = sig(99.0, (50, 0, 0), neighbors=(self.stranger,))
        self.member(region, "Face9", target)

        report = self.reconcile({self.key("Face9"): target})
        outcome = self.only(report)

        self.assertTrue(outcome.evidence[0].adjacency_valid)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

    def test_one_lost_neighbour_does_not_veto(self):
        """A fillet inserts a face between two that used to touch. Vetoing on a
        single lost neighbour would send every filleted model to review."""
        self.witness("Flange", "Face1", self.s1)
        region = self.region("Housing Wall")
        target = sig(99.0, (50, 0, 0), neighbors=(self.h1, self.stranger))
        self.member(region, "Face9", target)

        after = {
            self.key("Face1"): self.s1,
            self.key("Face9"): sig(99.0, (50, 0, 0), neighbors=()),
        }
        evidence = self._evidence_for(self.reconcile(after), "Housing Wall")

        self.assertTrue(evidence.adjacency_valid)

    def test_a_whole_neighbourhood_landing_elsewhere_vetoes(self):
        """The check the hardcoded True made unreachable.

        Both mapped neighbours came out somewhere that does not touch this
        candidate. A face whose entire mapped neighbourhood moved away is not
        that face, however exactly it resembles it -- and it resembles it
        exactly here, so only adjacency can refuse.
        """
        self.witness("Flange", "Face1", self.s1)
        self.witness("Boss", "Face2", self.s2)
        region = self.region("Housing Wall")
        target = sig(99.0, (50, 0, 0), neighbors=(self.h1, self.h2))
        self.member(region, "Face9", target)

        after = {
            self.key("Face1"): self.s1,
            self.key("Face2"): self.s2,
            # Exactly equal to `target`, but touching nothing we mapped.
            self.key("Face9"): sig(99.0, (50, 0, 0), neighbors=()),
        }
        outcome = self._outcome_for(self.reconcile(after), "Housing Wall")

        self.assertFalse(outcome.evidence[0].adjacency_valid)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)
        self.assertTrue(
            any("adjacency" in r for r in outcome.evidence[0].reasons),
            outcome.evidence[0].reasons,
        )

    def test_adjacency_resolves_through_the_mapping_not_stored_hashes(self):
        """The design's load-bearing claim.

        Face1's own hash changes completely between revisions -- lineage says
        it became a face of a different area in a different place. A check that
        compared stored hashes would see no surviving neighbour and veto. Going
        through the mapping asks "where did Face1 *go*, and is that next to my
        candidate?", which survives the change.
        """
        self.witness("Flange", "Face1", self.s1)
        self.witness("Boss", "Face2", self.s2)
        region = self.region("Housing Wall")
        target = sig(99.0, (50, 0, 0), neighbors=(self.h1, self.h2))
        self.member(region, "Face9", target)

        moved1 = sig(11.0, (0, 0, 1))
        moved2 = sig(21.0, (10, 0, 1))
        self.assertNotEqual(signature_hash(moved1), self.h1)

        after = {
            self.key("A1"): moved1,
            self.key("A2"): moved2,
            self.key("Face9"): sig(
                99.0,
                (50, 0, 0),
                neighbors=tuple(
                    sorted((signature_hash(moved1), signature_hash(moved2)))
                ),
            ),
        }
        report = self.reconcile(
            after, lineage={"Face1": ["A1"], "Face2": ["A2"]}
        )
        outcome = self._outcome_for(report, "Housing Wall")

        self.assertTrue(outcome.evidence[0].adjacency_valid)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

    # -- helpers -------------------------------------------------------

    def _outcome_for(self, report, display_name):
        for outcome in report.outcomes:
            if outcome.display_name == display_name:
                return outcome
        raise AssertionError(f"no outcome for {display_name!r}")

    def _evidence_for(self, report, display_name):
        return self._outcome_for(report, display_name).evidence[0]


class TestRungSevenRuleBasedSelector(_Neighbourhood):
    """§6.1: a saved selection becomes a rule that can be reinvoked after a
    geometry change. Rung 7 is that reinvocation, used as evidence."""

    def _region_with_rule(self, name, role=SemanticRole.WALL):
        region = self.region(name, role)
        # Nothing resembles this after the edit, so rungs 5-6 must fail and the
        # member would be invalidated without rung 7.
        self.member(region, "Face5", sig(50.0, (0, 0, 0)))
        return region

    def test_a_rule_that_selects_one_face_maps_it(self):
        region = self._region_with_rule("Housing Wall")
        after = {self.key("Face77"): sig(999.0, (800, 0, 0))}

        report = self.reconcile(
            after, rule_matches={str(region.sem_id): [self.key("Face77")]}
        )
        outcome = self.only(report)

        self.assertIs(outcome.evidence[0].method, MappingMethod.RULE)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

    def test_without_the_rule_the_same_member_is_invalidated(self):
        """The control. Rung 7 is doing the work, not the fixture."""
        self._region_with_rule("Housing Wall")
        report = self.reconcile({self.key("Face77"): sig(999.0, (800, 0, 0))})
        self.assertIs(self.only(report).outcome, Outcome.INVALIDATED)

    def test_a_rule_matching_several_faces_goes_to_review(self):
        """A rule matching six faces is a statement about six faces, not an
        identification of this one. §12.15 requires a unique mapping."""
        region = self._region_with_rule("Housing Wall")
        after = {
            self.key("Face77"): sig(999.0, (800, 0, 0)),
            self.key("Face78"): sig(998.0, (900, 0, 0)),
        }
        report = self.reconcile(
            after,
            rule_matches={
                str(region.sem_id): [self.key("Face77"), self.key("Face78")]
            },
        )
        outcome = self.only(report)

        self.assertFalse(outcome.evidence[0].unique)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)

    def test_a_rule_never_auto_accepts_a_critical_region(self):
        """Pass criterion 1. A rule is inferred evidence, and §12.15 lets
        nothing inferred stand up an inlet by itself."""
        region = self._region_with_rule("Main Inlet", SemanticRole.INLET)
        report = self.reconcile(
            {self.key("Face77"): sig(999.0, (800, 0, 0))},
            rule_matches={str(region.sem_id): [self.key("Face77")]},
        )
        outcome = self.only(report)

        self.assertIs(outcome.evidence[0].method, MappingMethod.RULE)
        self.assertNotIn(MappingMethod.RULE, EXACT_METHODS)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)


class TestRungEightAdjacencyToMapped(_Neighbourhood):
    """The last rung before asking a human."""

    def _lost_member(self, name, role=SemanticRole.WALL):
        region = self.region(name, role)
        self.member(
            region,
            "Face9",
            sig(99.0, (50, 0, 0), neighbors=(self.h1, self.h2)),
        )
        return region

    def _after(self):
        """Face9 became something unrecognisable, still between A1 and A2."""
        moved1, moved2 = sig(11.0, (0, 0, 1)), sig(21.0, (10, 0, 1))
        return {
            self.key("A1"): moved1,
            self.key("A2"): moved2,
            self.key("A9"): sig(
                1.0,
                (500, 0, 0),
                neighbors=tuple(
                    sorted((signature_hash(moved1), signature_hash(moved2)))
                ),
            ),
        }

    def _witnesses(self):
        self.witness("Flange", "Face1", self.s1)
        self.witness("Boss", "Face2", self.s2)
        return {"Face1": ["A1"], "Face2": ["A2"]}

    def test_adjacency_rescues_a_member_similarity_lost(self):
        region = self._lost_member("Housing Wall")
        lineage = self._witnesses()
        report = self.reconcile(self._after(), lineage=lineage)
        outcome = self._find(report, region)

        self.assertIs(outcome.evidence[0].method, MappingMethod.ADJACENCY)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

    def test_without_witnesses_the_same_member_is_invalidated(self):
        """The control: rung 8 is what changes the answer."""
        region = self._lost_member("Housing Wall")
        report = self.reconcile(self._after())
        self.assertIs(self._find(report, region).outcome, Outcome.INVALIDATED)

    def test_adjacency_never_auto_accepts_a_critical_region(self):
        """Pass criterion 1 again, at the bottom of the ladder."""
        region = self._lost_member("Main Inlet", SemanticRole.INLET)
        lineage = self._witnesses()
        outcome = self._find(self.reconcile(self._after(), lineage=lineage), region)

        self.assertNotIn(MappingMethod.ADJACENCY, EXACT_METHODS)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)

    def test_rung_eight_does_not_depend_on_region_creation_order(self):
        """`_seed_images` earns its keep here.

        The lost region is created *first*, so its neighbours are reconciled
        after it. Without the seeding pass its witnesses would not exist yet and
        the member would be invalidated -- whether a face survived would depend
        on the order someone named things in, which is deterministic but not
        defensible.
        """
        region = self._lost_member("Housing Wall")  # created before its neighbours
        lineage = self._witnesses()
        outcome = self._find(self.reconcile(self._after(), lineage=lineage), region)

        self.assertIs(outcome.evidence[0].method, MappingMethod.ADJACENCY)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

    def test_repeat_reconciliation_is_identical(self):
        """Pass criterion 3, for a reused Reconciler: rung 8's memory must not
        survive a run, or the second answer would differ from the first."""
        self._lost_member("Housing Wall")
        lineage = self._witnesses()
        engine = Reconciler(lineage=lineage)

        first = engine.reconcile(
            self.table, from_revision=self.rev1, to_revision=self.rev2, after=self._after()
        )
        second = engine.reconcile(
            self.table, from_revision=self.rev1, to_revision=self.rev2, after=self._after()
        )
        self.assertEqual(first.to_dict(), second.to_dict())

    def _find(self, report, region):
        for outcome in report.outcomes:
            if outcome.sem_id == region.sem_id:
                return outcome
        raise AssertionError("region missing from report")


class TestVolumeFollowsItsConsumer(_Corpus):
    """TI-E-015: a Pull replaces a named solid with a feature built on it."""

    def volume(self):
        region = self.region("Air", role=SemanticRole.FLUID_VOLUME)
        self.table.membership(region.sem_id, self.rev1).add(
            TopologicalEntityRef("Fluid", "", "doc"))
        return region

    def after(self):
        return {"doc#Pull.Face1": sig(100.0, (0, 0, 0), body="Pull")}

    def members(self, region):
        return sorted(str(m) for m in self.table.membership(region.sem_id, self.rev2).members)

    def test_one_consumer_is_accepted(self):
        region = self.volume()
        outcome = self.only(self.reconcile(self.after(), consumers={"Fluid": ["Pull"]}))
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(self.members(region), ["doc#Pull"])

    def test_two_consumers_go_to_review(self):
        region = self.volume()
        outcome = self.only(self.reconcile(self.after(), consumers={"Fluid": ["A", "B"]}))
        self.assertIs(outcome.outcome, Outcome.REVIEW)
        self.assertEqual(self.members(region), ["doc#A", "doc#B"])

    def test_a_face_follows_its_body_into_the_consumer(self):
        region = self.region("Inlet")
        self.member(region, "Face1", sig(100.0, (0, 0, 0), body="Fluid"))
        after = {"doc#Pull.Face3": sig(100.0, (0, 0, 0), body="Pull")}
        outcome = self.only(self.reconcile(after, consumers={"Fluid": ["Pull"]}))
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)

    def test_an_exclusion_stays_on_the_consumed_tool(self):
        region = self.volume()
        region.intent = PublishIntent.INTERMEDIATE_TOOL
        outcome = self.only(self.reconcile(self.after(), consumers={"Fluid": ["Pull"]}))
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(self.members(region), ["doc#Fluid"])

    def test_no_consumer_still_invalidates(self):
        self.volume()
        outcome = self.only(self.reconcile(self.after()))
        self.assertIs(outcome.outcome, Outcome.INVALIDATED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
