# SPDX-License-Identifier: LGPL-2.1-or-later
"""Advisory grouping of faces into candidate regions (§12.11, §3.10).

`foamcad/semantic/grouping.py` answers "which of these faces are one thing?"
the way `suggest.py` answers "what should this face be called?": with a reason
and a confidence attached, and with no way to commit the answer.

The tests to read first:

  * `TestNothingIsCommitted` -- the constraint the whole module exists to keep.
    A `CandidateGroup` cannot be constructed committed, cannot be constructed
    already-reviewed, and the engine has no method that writes anything.
  * `TestConfidenceRule` -- the two-step rule (base band by signal; one band of
    demotion for an inferred group whose normals disagree) checked against the
    bands directly, so the corpus's 0.15 goldens have a stated derivation
    rather than an observed one.
  * `TestBoxByHand` -- the 100x60x40 box the corpus uses, built by hand from
    its dimensions. Every expectation here is the arithmetic in
    `corpus/semantic/authoring/author_cases.py`, so a change that broke the
    corpus breaks a fast unit test first.

Runs without FoamCAD: the grouping is a function of a list of `EntityInfo`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic import SurfaceType  # noqa: E402
from foamcad.semantic.grouping import (  # noqa: E402
    BASE_CONFIDENCE,
    GROUP_LIKELY,
    GROUP_PLAUSIBLE,
    GROUP_STRONG,
    GROUP_WEAK,
    INFERRED_SIGNALS,
    MIN_GROUP_SIZE,
    STATED_SIGNALS,
    CandidateGroup,
    GroupingContext,
    GroupingSignal,
    RegionGrouper,
    demote,
    high_confidence,
)
from foamcad.semantic.region import ReviewState  # noqa: E402
from foamcad.semantic.rules import EntityInfo  # noqa: E402

#: The corpus fixture, in millimetres. Its face areas are the products of these
#: three numbers, which is what makes every expectation below derivable by hand.
LENGTH, WIDTH, HEIGHT = 100.0, 60.0, 40.0


def _face(reference, area, centroid, normal, **overrides):
    fields = {
        "surface_type": SurfaceType.PLANE,
        "area": area,
        "centroid": centroid,
        "normal": normal,
    }
    fields.update(overrides)
    return EntityInfo(reference, **fields)


def box_faces(**overrides):
    """The six faces of a LENGTH x WIDTH x HEIGHT box, in FoamCAD's order.

    Written out rather than generated: the point of the fixture is that a
    reader can check the areas against the dimensions without running anything.
    """
    return [
        _face("Face1", WIDTH * HEIGHT, (0.0, 30.0, 20.0), (-1.0, 0.0, 0.0), **overrides),
        _face("Face2", WIDTH * HEIGHT, (LENGTH, 30.0, 20.0), (1.0, 0.0, 0.0), **overrides),
        _face("Face3", LENGTH * HEIGHT, (50.0, 0.0, 20.0), (0.0, -1.0, 0.0), **overrides),
        _face("Face4", LENGTH * HEIGHT, (50.0, WIDTH, 20.0), (0.0, 1.0, 0.0), **overrides),
        _face("Face5", LENGTH * WIDTH, (50.0, 30.0, 0.0), (0.0, 0.0, -1.0), **overrides),
        _face("Face6", LENGTH * WIDTH, (50.0, 30.0, HEIGHT), (0.0, 0.0, 1.0), **overrides),
    ]


class TestNothingIsCommitted(unittest.TestCase):
    """§12.11: automatic naming is advisory. The type enforces it."""

    def test_a_committed_candidate_cannot_be_constructed(self):
        with self.assertRaises(ValueError):
            CandidateGroup(
                key="k", members=("Face1", "Face2"),
                signal=GroupingSignal.COPLANAR, reason="r",
                confidence=GROUP_LIKELY, committed=True,
            )

    def test_a_candidate_cannot_be_born_reviewed(self):
        """§12.15: recording an acceptance nobody performed is a counterfeit.

        The migration code refuses to invent review acceptance; so does this.
        """
        for state in (ReviewState.REVIEWED_OK, ReviewState.ACCEPTED_AUTOMATIC):
            with self.subTest(state=state), self.assertRaises(ValueError):
                CandidateGroup(
                    key="k", members=("Face1", "Face2"),
                    signal=GroupingSignal.COPLANAR, reason="r",
                    confidence=GROUP_LIKELY, proposed_review_state=state,
                )

    def test_the_default_state_is_unreviewed(self):
        group = CandidateGroup(
            key="k", members=("Face1", "Face2"),
            signal=GroupingSignal.COPLANAR, reason="r", confidence=GROUP_LIKELY,
        )
        self.assertIs(group.proposed_review_state, ReviewState.UNREVIEWED)
        self.assertTrue(group.advisory)
        self.assertFalse(group.committed)

    def test_the_advisory_flags_survive_serialization(self):
        """A proposal that crossed a process boundary must still read as one."""
        payload = CandidateGroup(
            key="k", members=("Face1", "Face2"),
            signal=GroupingSignal.COPLANAR, reason="r", confidence=GROUP_LIKELY,
        ).to_dict()
        self.assertTrue(payload["advisory"])
        self.assertFalse(payload["committed"])
        self.assertEqual(payload["proposed_review_state"], "unreviewed")

    def test_the_engine_exposes_no_way_to_apply_a_group(self):
        """There is no `apply`, `commit` or `create`. §12.11 has no such verb."""
        surface = {name for name in dir(RegionGrouper) if not name.startswith("_")}
        self.assertEqual(surface, {"SIGNALS", "considered", "propose"})

    def test_a_group_of_one_is_not_a_group(self):
        with self.assertRaises(ValueError):
            CandidateGroup(
                key="k", members=("Face1",), signal=GroupingSignal.COPLANAR,
                reason="r", confidence=GROUP_LIKELY,
            )


class TestConfidenceRule(unittest.TestCase):
    """The two-step rule, checked against the bands rather than against a run."""

    def test_stated_signals_start_strong_and_inferred_ones_do_not(self):
        for signal in STATED_SIGNALS:
            with self.subTest(signal=signal):
                self.assertEqual(BASE_CONFIDENCE[signal], GROUP_STRONG)
        self.assertEqual(BASE_CONFIDENCE[GroupingSignal.COPLANAR], GROUP_LIKELY)
        self.assertEqual(
            BASE_CONFIDENCE[GroupingSignal.SURFACE_FAMILY], GROUP_PLAUSIBLE
        )

    def test_every_signal_is_either_stated_or_inferred(self):
        """The two sets partition the enum, because the demotion rule keys off
        them: a signal in neither would silently never be demoted."""
        self.assertEqual(STATED_SIGNALS | INFERRED_SIGNALS, set(GroupingSignal))
        self.assertFalse(STATED_SIGNALS & INFERRED_SIGNALS)

    def test_demotion_moves_exactly_one_band(self):
        self.assertEqual(demote(GROUP_STRONG), GROUP_LIKELY)
        self.assertEqual(demote(GROUP_LIKELY), GROUP_PLAUSIBLE)
        self.assertEqual(demote(GROUP_PLAUSIBLE), GROUP_WEAK)

    def test_weak_is_the_floor(self):
        self.assertEqual(demote(GROUP_WEAK), GROUP_WEAK)

    def test_the_bands_render_readably(self):
        """§12.11 shows the confidence to a user. 0.7999999999999999 does not
        get read; it gets ignored."""
        for band in (GROUP_STRONG, GROUP_LIKELY, GROUP_PLAUSIBLE, GROUP_WEAK):
            with self.subTest(band=band):
                self.assertLessEqual(len(repr(band)), 4)

    def test_bands_map_onto_the_shared_display_categories(self):
        grouper = RegionGrouper()
        groups = grouper.propose(box_faces(imported_label="HOUSING"))
        stated = next(g for g in groups if g.signal is GroupingSignal.IMPORTED_LABEL)
        self.assertEqual(stated.confidence_category.value, "high")
        inferred = next(g for g in groups if g.signal is GroupingSignal.SURFACE_FAMILY)
        self.assertEqual(inferred.confidence_category.value, "low")


class TestDemotionInPractice(unittest.TestCase):
    """Which candidates the demotion rule actually fires on, and which it must not."""

    def setUp(self):
        self.grouper = RegionGrouper()

    def test_an_opposite_pair_is_demoted(self):
        """The inlet/outlet trap: same type, same area, opposite normals."""
        pair = [
            _face("Face1", 2400.0, (0.0, 30.0, 20.0), (-1.0, 0.0, 0.0)),
            _face("Face2", 2400.0, (100.0, 30.0, 20.0), (1.0, 0.0, 0.0)),
        ]
        group = next(
            g for g in self.grouper.propose(pair)
            if g.signal is GroupingSignal.SURFACE_FAMILY
        )
        self.assertFalse(group.normals_agree)
        self.assertTrue(group.demoted)
        self.assertEqual(group.confidence, GROUP_WEAK)
        self.assertIn("normals disagree", group.reason)

    def test_a_parallel_pair_keeps_its_base_band(self):
        """Two co-directed faces of equal area are the same coincidence without
        the extra reason to doubt it, so the rule leaves them alone."""
        pair = [
            _face("Face1", 2400.0, (0.0, 30.0, 20.0), (0.0, 0.0, 1.0)),
            _face("Face2", 2400.0, (0.0, 90.0, 20.0), (0.0, 0.0, 1.0)),
        ]
        group = next(
            g for g in self.grouper.propose(pair)
            if g.signal is GroupingSignal.SURFACE_FAMILY
        )
        self.assertTrue(group.normals_agree)
        self.assertFalse(group.demoted)
        self.assertEqual(group.confidence, GROUP_PLAUSIBLE)

    def test_a_stated_group_is_never_demoted(self):
        """A wall region legitimately wraps a body. Marking the model's own
        assertion down for that would express doubt about a fact, not about an
        inference."""
        group = next(
            g for g in self.grouper.propose(box_faces(imported_label="HOUSING"))
            if g.signal is GroupingSignal.IMPORTED_LABEL
        )
        self.assertFalse(group.normals_agree)
        self.assertFalse(group.demoted)
        self.assertEqual(group.confidence, GROUP_STRONG)

    def test_a_missing_normal_is_not_agreement(self):
        """"We could not tell" and "they agree" are different answers, and only
        one of them should hold a group's confidence up."""
        pair = [
            _face("Face1", 2400.0, (0.0, 30.0, 20.0), (0.0, 0.0, 1.0)),
            _face("Face2", 2400.0, (0.0, 90.0, 20.0), None),
        ]
        group = next(
            g for g in self.grouper.propose(pair)
            if g.signal is GroupingSignal.SURFACE_FAMILY
        )
        self.assertFalse(group.normals_agree)
        self.assertEqual(group.confidence, GROUP_WEAK)


class TestBoxByHand(unittest.TestCase):
    """The corpus fixture, with the corpus's own arithmetic."""

    def setUp(self):
        self.grouper = RegionGrouper()
        self.groups = self.grouper.propose(box_faces())

    def test_three_pairs_at_the_weak_band(self):
        """60x40, 100x40, 100x60 -- three areas, two faces each, all opposite
        pairs, so all demoted to 0.15."""
        self.assertEqual(len(self.groups), 3)
        self.assertEqual([g.size for g in self.groups], [2, 2, 2])
        self.assertEqual([g.confidence for g in self.groups], [GROUP_WEAK] * 3)
        self.assertTrue(all(g.demoted for g in self.groups))

    def test_the_keys_name_the_three_areas(self):
        self.assertEqual(
            sorted(g.key for g in self.groups),
            [
                "surface_family:plane:2400",
                "surface_family:plane:4000",
                "surface_family:plane:6000",
            ],
        )

    def test_coplanarity_proposes_nothing_on_a_box(self):
        """Six faces, six distinct planes, six groups of one. Not a missing
        feature: a group of one is the state the face is already in."""
        self.assertEqual(
            [g for g in self.groups if g.signal is GroupingSignal.COPLANAR], []
        )

    def test_a_native_box_fires_no_stated_signal(self):
        """No imported label, layer, component or creating feature. This is why
        the corpus cannot certify the 0.85 band on this fixture."""
        self.assertEqual(
            [g for g in self.groups if g.signal in STATED_SIGNALS], []
        )

    def test_naming_two_faces_removes_their_whole_class(self):
        """§11.1 plus MIN_GROUP_SIZE: the 2400 class drops to one face, and one
        face is not a group -- so two candidates remain, not three."""
        context = GroupingContext(assigned=frozenset({"Face1", "Face2"}))
        groups = self.grouper.propose(box_faces(), context)
        self.assertEqual(len(self.grouper.considered(box_faces(), context)), 4)
        self.assertEqual([g.key for g in groups],
                         ["surface_family:plane:4000", "surface_family:plane:6000"])

    def test_an_assigned_face_never_appears_in_a_proposal(self):
        context = GroupingContext(assigned=frozenset({"Face5"}))
        proposed = {
            member
            for group in self.grouper.propose(box_faces(), context)
            for member in group.members
        }
        self.assertNotIn("Face5", proposed)

    def test_coplanar_faces_do_group(self):
        """The signal is not dead: split one face of the box into two halves in
        the same plane and coplanarity finds them, above the family band."""
        faces = box_faces() + [
            _face("Face7", 3000.0, (25.0, 30.0, HEIGHT), (0.0, 0.0, 1.0)),
        ]
        coplanar = [
            g for g in self.grouper.propose(faces)
            if g.signal is GroupingSignal.COPLANAR
        ]
        self.assertEqual(len(coplanar), 1)
        self.assertEqual(sorted(coplanar[0].members), ["Face6", "Face7"])
        self.assertEqual(coplanar[0].confidence, GROUP_LIKELY)


class TestDeterminism(unittest.TestCase):
    """§20.5: the same input produces the same proposal, in the same order."""

    def test_repeated_runs_are_identical(self):
        grouper = RegionGrouper()
        runs = [
            [g.to_dict() for g in grouper.propose(box_faces())] for _ in range(3)
        ]
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(runs[1], runs[2])

    def test_input_order_does_not_matter(self):
        """Bucketing by single linkage over a sorted key rather than by pairwise
        comparison is what makes this true."""
        grouper = RegionGrouper()
        forward = [g.to_dict() for g in grouper.propose(box_faces())]
        backward = [g.to_dict() for g in grouper.propose(list(reversed(box_faces())))]
        self.assertEqual(forward, backward)

    def test_ranking_is_strongest_first(self):
        grouper = RegionGrouper()
        groups = grouper.propose(box_faces(imported_label="HOUSING"))
        confidences = [g.confidence for g in groups]
        self.assertEqual(confidences, sorted(confidences, reverse=True))


class TestGroupingSignals(unittest.TestCase):
    """Each stated signal on its own, and the ways they must not fire."""

    def setUp(self):
        self.grouper = RegionGrouper()

    def test_each_stated_attribute_groups_its_faces(self):
        for attribute, signal in (
            ("imported_label", GroupingSignal.IMPORTED_LABEL),
            ("component", GroupingSignal.COMPONENT),
            ("layer", GroupingSignal.LAYER),
            ("created_by", GroupingSignal.FEATURE_ORIGIN),
        ):
            with self.subTest(attribute=attribute):
                faces = box_faces(**{attribute: "HOUSING"})
                group = next(
                    g for g in self.grouper.propose(faces) if g.signal is signal
                )
                self.assertEqual(group.size, 6)
                self.assertEqual(group.confidence, GROUP_STRONG)
                self.assertIn("HOUSING", group.reason)

    def test_two_labels_make_two_groups(self):
        faces = box_faces()
        faces = [
            _face(f.reference, f.area, f.centroid, f.normal,
                  imported_label="INLET" if f.reference in ("Face1", "Face2") else "WALL")
            for f in faces
        ]
        groups = [
            g for g in self.grouper.propose(faces)
            if g.signal is GroupingSignal.IMPORTED_LABEL
        ]
        # Equal confidence and one signal, so the key breaks the tie -- and it
        # has to break it the same way every run (§20.5), which is why the
        # order is asserted rather than the set.
        self.assertEqual([g.key for g in groups],
                         ["imported_label:INLET", "imported_label:WALL"])
        self.assertEqual([g.size for g in groups], [2, 4])

    def test_missing_provenance_is_not_shared_provenance(self):
        """Six faces that all know nothing about their layer share no layer.
        Grouping them would turn absent data into evidence."""
        groups = self.grouper.propose(box_faces(layer=""))
        self.assertEqual(
            [g for g in groups if g.signal is GroupingSignal.LAYER], []
        )

    def test_only_planes_are_grouped_as_coplanar(self):
        """OCCT reports a reference direction for a cylinder too, so a
        "coplanar" group could otherwise collect a bore's wall alongside the
        flat it opens onto."""
        faces = [
            _face("Face1", 100.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
            _face("Face2", 100.0, (5.0, 0.0, 0.0), (0.0, 0.0, 1.0),
                  surface_type=SurfaceType.CYLINDER, radius=3.0),
        ]
        self.assertEqual(
            [g for g in self.grouper.propose(faces)
             if g.signal is GroupingSignal.COPLANAR],
            [],
        )

    def test_a_back_to_back_pair_is_one_plane_and_is_marked_down(self):
        """A zero-thickness baffle: the two faces really are coplanar, and the
        sign-normalized plane key says so -- then the demotion rule marks the
        pair down because they face opposite ways."""
        faces = [
            _face("Face1", 100.0, (0.0, 0.0, 10.0), (0.0, 0.0, 1.0)),
            _face("Face2", 100.0, (0.0, 0.0, 10.0), (0.0, 0.0, -1.0)),
        ]
        group = next(
            g for g in self.grouper.propose(faces)
            if g.signal is GroupingSignal.COPLANAR
        )
        self.assertEqual(sorted(group.members), ["Face1", "Face2"])
        self.assertTrue(group.demoted)
        self.assertEqual(group.confidence, GROUP_PLAUSIBLE)

    def test_signals_overlap_rather_than_partition(self):
        """A labelled box is one stated group AND three inferred pairs. §12.11
        exists so the user compares the evidence; collapsing to one answer here
        would make the choice for them and hide that it had been made."""
        groups = self.grouper.propose(box_faces(imported_label="HOUSING"))
        self.assertEqual(len(groups), 4)
        self.assertEqual(sum(g.size for g in groups), 12)


class TestPresentation(unittest.TestCase):
    """§12.11 requires the reason and the confidence to reach the user."""

    def test_every_candidate_carries_a_reason_about_its_members(self):
        for group in RegionGrouper().propose(box_faces()):
            with self.subTest(key=group.key):
                self.assertGreater(len(group.reason), 20)
                self.assertIn(str(group.size), group.reason)

    def test_the_weak_reason_says_what_to_check(self):
        group = RegionGrouper().propose(box_faces())[0]
        self.assertIn("check the members before accepting", group.reason)

    def test_high_confidence_is_a_display_filter_not_an_apply_list(self):
        """MIN_GROUP_SIZE and the default threshold both hold; the helper is
        named for what it is so no caller reads it as permission to apply."""
        self.assertEqual(high_confidence(RegionGrouper().propose(box_faces())), ())
        labelled = RegionGrouper().propose(box_faces(imported_label="HOUSING"))
        self.assertEqual(len(high_confidence(labelled)), 1)

    def test_min_group_size_is_two(self):
        self.assertEqual(MIN_GROUP_SIZE, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
