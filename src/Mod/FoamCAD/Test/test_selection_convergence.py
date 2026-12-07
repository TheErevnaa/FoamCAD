# SPDX-License-Identifier: LGPL-2.1-or-later
"""One selection model, and one identity per saved selection (6.1, 12.7, 12.8).

6.1 states the rule these tests exist to hold:

    There must not be separate incompatible selection models.

For a while there were. `direct/selection.py` and `semantic/rules.py` each
carried their own answer to two of the same geometric questions, and on real
geometry the two answers differed:

  * **Tangency.** `direct.tangent` tested for a shared edge, handled the
    plane/plane and curved/curved cases, and then fell through to
    ``return True`` -- so *any* mixed plane/curved pair sharing an edge counted
    as tangent. On a block with its four vertical edges filleted, the chain
    grown from one fillet returned all ten faces: the top and bottom caps meet
    every fillet at ninety degrees and were swept in with the four flanks that
    genuinely blend into it. Construction arithmetic says eight.
    `semantic.rules.tangent_entities` had the correct test the whole time -- a
    plane is tangent to a curved face when its normal is perpendicular to that
    face's axis -- and its `tangent_to` predicate returned the correct two.

  * **Same radius.** `direct.same_radius` required
    ``seed.surface_type == candidate.surface_type``, so on a cylinder fused to
    a cone of equal base radius it returned the cylinder alone. 6.1 asks for
    "cylindrical **or** conical faces of the same radius", and 12.8's
    `radius_equals` predicate returned both.

In each case the semantic implementation was the correct one and it is now the
only one: the interactive intent asks the 12.8 engine rather than answering the
question a second time. These tests are written the way they are -- comparing
the intent against the predicate over the *same* records rather than against a
transcribed expectation -- because a second implementation that agrees today is
a second implementation that can drift tomorrow.

The third group is 12.7 identity. `SEM.SELECTION.SAVE` built its
`NamedSelection` with the plain constructor rather than the classmethod that
mints an ID, and nothing downstream assigned one, so every saved group reported
``selection_id: ""``. A named selection is identified by its ID precisely so
that renaming it cannot break what points at it, and there was nothing to point
at.

Runs without FoamCAD: the selection predicates are pure functions of extracted
face records, and naming has never needed a document. The same statements are
certified on real OCCT geometry by `Test/select_corpus_check.py` against
`corpus/select/intent` and `corpus/select/group`.
"""

from __future__ import annotations

import itertools
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct.selection import (  # noqa: E402
    FaceInfo,
    SelectionIntent,
    blend_chain,
    connected,
    expand,
    same_radius,
    tangent,
)
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import IdKind  # noqa: E402
from foamcad.semantic.rules import (  # noqa: E402
    RadiusEquals,
    RuleContext,
    RuleLibrary,
    SelectionRuleDefinition,
    TangentTo,
    entity_from_face_info,
    tangent_entities,
)


# ------------------------------------------------------------------ records
#
# Face records, not FoamCAD faces. Every field below is what the adapter
# (`direct.handlers.face_info`) reads off a real face, and the values are the
# ones it reads off the corpus fixtures -- verified against the geometry by
# select_corpus_check.


def plane(index, normal, edges, area=1.0, offset=0.0, centroid=(0.0, 0.0, 0.0)):
    """A planar face. Its `axis` is its normal, as OCCT reports for a plane."""
    return FaceInfo(
        reference=f"Face{index}",
        surface_type="Plane",
        area=area,
        centroid=centroid,
        normal=normal,
        radius=None,
        axis=normal,
        is_internal=False,
        edge_hashes=frozenset(edges),
        plane_offset=offset,
    )


def cylinder(index, radius, edges, axis=(0.0, 0.0, 1.0), area=1.0,
             normal=None, internal=False, centroid=(0.0, 0.0, 0.0)):
    return FaceInfo(
        reference=f"Face{index}",
        surface_type="Cylinder",
        area=area,
        centroid=centroid,
        normal=normal,
        radius=radius,
        axis=axis,
        is_internal=internal,
        edge_hashes=frozenset(edges),
    )


def cone(index, radius, edges, axis=(0.0, 0.0, 1.0), area=1.0,
         centroid=(0.0, 0.0, 0.0)):
    return FaceInfo(
        reference=f"Face{index}",
        surface_type="Cone",
        area=area,
        centroid=centroid,
        normal=None,
        radius=radius,
        axis=axis,
        is_internal=False,
        edge_hashes=frozenset(edges),
    )


# --------------------------------------------------------------- fixtures
#
# The filleted block of corpus/select's `fillet_52x34x26_r6`, as face records.
# The dimensions and the edge incidences are the fixture's, so the counts these
# tests assert are the same closed forms the corpus states, reachable on a bare
# interpreter.

L, W, H, R = 52.0, 34.0, 26.0, 6.0

ROUND_A = (math.pi * R / 2.0) * H     # one quarter-cylinder fillet
END_A = (W - 2 * R) * H               # the x = 0 and x = L flanks
SIDE_A = (L - 2 * R) * H              # the y = 0 and y = W flanks
CAP_A = L * W - (4 - math.pi) * R * R  # the z = 0 and z = H caps


def filleted_block():
    """Ten faces: four vertical fillets, four flanks, two caps.

    Edge keys spell out the real incidence. Each fillet carries two vertical
    edges (one to a flank at each end of the arc) and two arcs (one to each
    cap). Each flank carries two vertical edges and two straight cap edges.
    Each cap carries the four arcs and the four straight edges.

    That topology is what makes this fixture worth using: *every* face pair in
    it that shares an edge is either a genuine tangent blend or a
    ninety-degree meeting, so a tangency test that reduced to adjacency scores
    ten out of ten and a correct one scores eight.
    """
    #        vertical edges   arcs to caps          straight cap edges
    # fillets
    f00 = cylinder(1, R, edges=("v1", "v2", "t1", "b1"), area=ROUND_A,
                   centroid=(R, R, H / 2))
    fL0 = cylinder(2, R, edges=("v3", "v4", "t2", "b2"), area=ROUND_A,
                   centroid=(L - R, R, H / 2))
    fLW = cylinder(3, R, edges=("v5", "v6", "t3", "b3"), area=ROUND_A,
                   centroid=(L - R, W - R, H / 2))
    f0W = cylinder(4, R, edges=("v7", "v8", "t4", "b4"), area=ROUND_A,
                   centroid=(R, W - R, H / 2))
    # flanks
    end0 = plane(5, (-1.0, 0.0, 0.0), edges=("v1", "v8", "T1", "B1"),
                 area=END_A, offset=0.0, centroid=(0.0, W / 2, H / 2))
    side0 = plane(6, (0.0, -1.0, 0.0), edges=("v2", "v3", "T2", "B2"),
                  area=SIDE_A, offset=0.0, centroid=(L / 2, 0.0, H / 2))
    endL = plane(7, (1.0, 0.0, 0.0), edges=("v4", "v5", "T3", "B3"),
                 area=END_A, offset=L, centroid=(L, W / 2, H / 2))
    sideW = plane(8, (0.0, 1.0, 0.0), edges=("v6", "v7", "T4", "B4"),
                  area=SIDE_A, offset=W, centroid=(L / 2, W, H / 2))
    # caps
    top = plane(9, (0.0, 0.0, 1.0),
                edges=("t1", "t2", "t3", "t4", "T1", "T2", "T3", "T4"),
                area=CAP_A, offset=H, centroid=(L / 2, W / 2, H))
    bottom = plane(10, (0.0, 0.0, -1.0),
                   edges=("b1", "b2", "b3", "b4", "B1", "B2", "B3", "B4"),
                   area=CAP_A, offset=0.0, centroid=(L / 2, W / 2, 0.0))
    return [f00, fL0, fLW, f0W, end0, side0, endL, sideW, top, bottom]


SPIKE_R, SPIKE_H1, SPIKE_H2 = 9.0, 23.0, 15.0
LATERAL_A = 2 * math.pi * SPIKE_R * SPIKE_H1
CONE_A = math.pi * SPIKE_R * math.sqrt(SPIKE_R ** 2 + SPIKE_H2 ** 2)
DISC_A = math.pi * SPIKE_R ** 2


def spike():
    """corpus/select's `spike_r9_h23_c15`: a shaft, a tip, and a base disc.

    One cylindrical and one conical face of the *same* base radius, which is
    what makes 6.1's "cylindrical or conical faces of the same radius" a
    testable statement rather than a slogan. The third face is planar and
    carries no radius at all.
    """
    shaft = cylinder(1, SPIKE_R, edges=("e_base", "e_join"), area=LATERAL_A,
                     centroid=(0.0, 0.0, SPIKE_H1 / 2))
    disc = plane(2, (0.0, 0.0, -1.0), edges=("e_base",), area=DISC_A,
                 offset=0.0, centroid=(0.0, 0.0, 0.0))
    tip = cone(3, SPIKE_R, edges=("e_join",), area=CONE_A,
               centroid=(0.0, 0.0, SPIKE_H1 + SPIKE_H2 / 3))
    return [shaft, disc, tip]


def _refs(faces):
    return sorted((f.reference for f in faces), key=lambda r: int(r[4:]))


# ------------------------------------------------------------------ tangency


class TestTangencyIsOneImplementation(unittest.TestCase):
    """6.1: the interactive chain and the 12.8 predicate answer as one."""

    def setUp(self):
        self.faces = filleted_block()
        self.by_ref = {f.reference: f for f in self.faces}

    def _via_the_rule_engine(self, seed, candidate):
        """Tangency as `DIRECT.SELECT.RULE` reaches it: through 12.8."""
        entities = [entity_from_face_info(f) for f in self.faces]
        context = RuleContext.from_entities(entities)
        target = next(e for e in entities if e.reference == candidate.reference)
        return TangentTo(seed.reference).matches(target, context)

    # -- the defect itself

    def test_a_cap_meeting_a_fillet_at_ninety_degrees_is_not_tangent(self):
        """The regression. Sharing an edge is not tangency.

        The top cap's normal is parallel to the fillet's axis, so the two meet
        at a hard ninety-degree edge. The old fall-through returned True for
        exactly this pair, which is how the chain reached all ten faces.
        """
        fillet, top, bottom = self.by_ref["Face1"], self.by_ref["Face9"], self.by_ref["Face10"]
        self.assertTrue(connected(fillet, top), "the pair does share an edge")
        self.assertFalse(tangent(fillet, top))
        self.assertFalse(tangent(fillet, bottom))

    def test_a_flank_meeting_a_fillet_is_tangent(self):
        """The pair the fillet was created to blend: normal perpendicular to axis."""
        fillet = self.by_ref["Face1"]
        self.assertTrue(tangent(fillet, self.by_ref["Face5"]))   # end   x = 0
        self.assertTrue(tangent(fillet, self.by_ref["Face6"]))   # side  y = 0

    def test_the_chain_on_a_filleted_block_is_eight_faces(self):
        """4 fillets + 2 ends + 2 sides. The two caps are excluded.

        The same golden `corpus/select/intent/intent_tangent_chain_fillet`
        states, derived the same way, reachable without a kernel.
        """
        seed = self.by_ref["Face1"]
        chain = expand(seed, self.faces, SelectionIntent.TANGENT_CHAIN)
        self.assertEqual(len(chain), 8)
        self.assertEqual(
            chain,
            ["Face1", "Face2", "Face3", "Face4", "Face5", "Face6", "Face7", "Face8"],
        )
        matched = [self.by_ref[r] for r in chain]
        self.assertAlmostEqual(
            sum(f.area for f in matched), 4 * ROUND_A + 2 * END_A + 2 * SIDE_A, places=9
        )

    def test_a_drafted_corner_round_is_tangent_where_measured(self):
        """BUG-3630: Schenkel.stp Face318 is a cone (1 degree draft) between two drafted planes and a torus. The
        surface rule says no plane is tangent (its normal is 1 degree off square to the axis), so the chain was the
        seed alone while Offset Face refused the face alone as part of a tangent chain. The adapter's measurement
        at the shared edge decides when both records carry it."""
        import dataclasses
        draft = math.sin(math.radians(1.0))
        round_ = dataclasses.replace(cone(318, 8.0, {1, 2, 3, 4}), smooth_edges=frozenset({1, 2, 3}))
        wall = dataclasses.replace(plane(317, (1.0, 0.0, draft), {1, 5}), smooth_edges=frozenset({1}))
        cap = dataclasses.replace(plane(288, (0.0, 0.0, 1.0), {4, 6}), smooth_edges=frozenset())
        self.assertTrue(tangent(round_, wall))
        self.assertFalse(tangent(round_, cap))
        self.assertFalse(tangent(dataclasses.replace(round_, smooth_edges=None), wall), "unmeasured: surface rule")
        self.assertEqual(expand(round_, [round_, wall, cap], SelectionIntent.TANGENT_CHAIN), ["Face317", "Face318"])

    def test_the_chain_reaches_the_far_fillets_transitively(self):
        """A chain, not a star: Face3 is tangent to no face Face1 touches."""
        seed, far = self.by_ref["Face1"], self.by_ref["Face3"]
        self.assertFalse(connected(seed, far))
        self.assertIn(far.reference, expand(seed, self.faces, SelectionIntent.TANGENT_CHAIN))

    def test_connected_still_reaches_all_ten(self):
        """The two intents must stay distinct.

        A fix that merely narrowed tangency would be suspect if adjacency had
        narrowed with it; `connected` is the intent that means "shares an
        edge", and on a closed solid it reaches everything.
        """
        chain = expand(self.by_ref["Face1"], self.faces, SelectionIntent.CONNECTED)
        self.assertEqual(chain, _refs(self.faces))

    # -- convergence, stated as an equivalence rather than as two expectations

    def test_the_intent_and_the_predicate_agree_on_every_pair(self):
        """Every ordered pair of the ten faces, both ways of asking.

        Self-pairs are excluded: 12.8's `tangent_to` refuses to match its own
        reference (a rule naming a face must not return that face), while the
        pairwise intent has no opinion because `expand` seeds the result with
        the seed. The two never disagree about a pair of *different* faces,
        which is the only case either one is asked about.
        """
        for a, b in itertools.permutations(self.faces, 2):
            self.assertEqual(
                tangent(a, b),
                self._via_the_rule_engine(a, b),
                f"{a.reference} -> {b.reference}",
            )

    def test_the_intent_and_the_free_function_agree_on_every_pair(self):
        for a, b in itertools.permutations(self.faces, 2):
            self.assertEqual(
                tangent(a, b),
                tangent_entities(entity_from_face_info(a), entity_from_face_info(b)),
                f"{a.reference} -> {b.reference}",
            )

    def test_tangency_is_symmetric(self):
        for a, b in itertools.permutations(self.faces, 2):
            self.assertEqual(tangent(a, b), tangent(b, a), f"{a.reference}/{b.reference}")

    # -- the branches that were already right, kept right

    def test_no_shared_edge_is_never_tangent(self):
        self.assertFalse(tangent(self.by_ref["Face1"], self.by_ref["Face3"]))

    def test_two_flanks_that_meet_are_not_tangent(self):
        """Both planar and sharing an edge, but at ninety degrees."""
        end0, top = self.by_ref["Face5"], self.by_ref["Face9"]
        self.assertTrue(connected(end0, top))
        self.assertFalse(tangent(end0, top))

    def test_two_coplanar_faces_sharing_an_edge_are_tangent(self):
        left = plane(1, (0.0, 0.0, 1.0), edges=("seam",), offset=4.0)
        right = plane(2, (0.0, 0.0, 1.0), edges=("seam",), offset=4.0)
        self.assertTrue(tangent(left, right))

    def test_a_step_in_radius_breaks_the_chain(self):
        small = cylinder(1, 3.0, edges=("seam",))
        large = cylinder(2, 8.0, edges=("seam",))
        self.assertFalse(tangent(small, large))
        self.assertEqual(
            expand(small, [small, large], SelectionIntent.TANGENT_CHAIN), ["Face1"]
        )

    def test_a_change_of_axis_breaks_the_chain(self):
        upright = cylinder(1, 5.0, edges=("seam",), axis=(0.0, 0.0, 1.0))
        crossways = cylinder(2, 5.0, edges=("seam",), axis=(1.0, 0.0, 0.0))
        self.assertFalse(tangent(upright, crossways))

    def test_a_cylinder_blending_into_a_cone_of_the_same_radius_is_tangent(self):
        """Surface family is not what makes a blend smooth; the geometry is."""
        shaft, _disc, tip = spike()
        self.assertTrue(tangent(shaft, tip))
        self.assertEqual(
            expand(shaft, spike(), SelectionIntent.TANGENT_CHAIN), ["Face1", "Face3"]
        )


class TestFillRoundBlendChain(unittest.TestCase):
    """TI-A-04: Fill Round removes the picked round, not every fillet."""

    def test_one_fillet_of_a_filleted_block_is_only_itself(self):
        faces = filleted_block()
        # The tangent chain runs through the flanks into all four fillets...
        self.assertEqual(len(expand(faces[0], faces, SelectionIntent.TANGENT_CHAIN)), 8)
        # ...the round is just the one picked.
        self.assertEqual(blend_chain(faces[0], faces), ["Face1"])

    def test_tangent_curved_neighbours_are_part_of_the_round(self):
        self.assertEqual(blend_chain(spike()[0], spike()), ["Face1", "Face3"])

    def test_a_planar_seed_is_not_a_round(self):
        faces = filleted_block()
        self.assertEqual(blend_chain(faces[4], faces), [])


# -------------------------------------------------------------- same radius


class TestSameRadiusCrossesSurfaceFamilies(unittest.TestCase):
    """6.1: select cylindrical **or** conical faces of the same radius."""

    def setUp(self):
        self.faces = spike()
        self.shaft, self.disc, self.tip = self.faces

    def test_a_cylinder_and_a_cone_of_one_radius_match(self):
        self.assertTrue(same_radius(self.shaft, self.tip))
        self.assertTrue(same_radius(self.tip, self.shaft))

    def test_the_intent_returns_both_from_either_seed(self):
        """The defect returned the seed alone, from either end."""
        self.assertEqual(
            expand(self.shaft, self.faces, SelectionIntent.SAME_RADIUS),
            ["Face1", "Face3"],
        )
        self.assertEqual(
            expand(self.tip, self.faces, SelectionIntent.SAME_RADIUS),
            ["Face1", "Face3"],
        )

    def test_the_matched_area_is_the_lateral_plus_the_slant(self):
        matched = [f for f in self.faces if f.reference in {"Face1", "Face3"}]
        self.assertAlmostEqual(sum(f.area for f in matched), LATERAL_A + CONE_A, places=9)

    def test_a_plane_carries_no_radius_and_never_matches(self):
        self.assertFalse(same_radius(self.shaft, self.disc))
        self.assertFalse(same_radius(self.disc, self.shaft))
        self.assertNotIn(
            "Face2", expand(self.shaft, self.faces, SelectionIntent.SAME_RADIUS)
        )

    def test_a_different_radius_does_not_match(self):
        stepped = cylinder(4, SPIKE_R + 1.0, edges=())
        self.assertFalse(same_radius(self.shaft, stepped))

    def test_the_tolerance_is_honoured_at_the_boundary(self):
        near = cylinder(4, SPIKE_R + 1e-9, edges=())
        far = cylinder(5, SPIKE_R + 1e-3, edges=())
        self.assertTrue(same_radius(self.shaft, near))
        self.assertFalse(same_radius(self.shaft, far))
        self.assertTrue(same_radius(self.shaft, far, tol=1e-2))

    def test_the_intent_agrees_with_the_12_8_predicate(self):
        """The convergence, as an equivalence over the whole face set.

        `radius_equals` seeded at the seed's radius is the persisted spelling
        of this intent. If the two ever return different faces for one radius,
        6.1's single selection model has split again.
        """
        for seed in self.faces:
            rule = SelectionRuleDefinition.create(
                predicate=RadiusEquals(value=seed.radius if seed.radius else -1.0)
            )
            entities = [entity_from_face_info(f) for f in self.faces]
            by_rule = list(rule.evaluate(entities).references)
            by_intent = expand(seed, self.faces, SelectionIntent.SAME_RADIUS)
            if seed.radius is None:
                # A planar seed has no radius to ask about, so the intent
                # returns the seed alone rather than everything the "radius
                # -1" rule would (which is nothing).
                self.assertEqual(by_intent, [seed.reference])
                self.assertEqual(by_rule, [])
            else:
                self.assertEqual(by_intent, by_rule, seed.reference)

    def test_the_fillet_case_is_unchanged(self):
        """Widening the intent must not widen it past the radius.

        The four fillets of the block share a radius; the six planes have
        none. A cross-family same-radius that started matching planes would
        show up here as ten.
        """
        faces = filleted_block()
        self.assertEqual(
            expand(faces[0], faces, SelectionIntent.SAME_RADIUS),
            ["Face1", "Face2", "Face3", "Face4"],
        )


# ------------------------------------------------------- 12.7 group identity


class TestSavedSelectionIdentity(unittest.TestCase):
    """12.7: a named selection is identified by its ID, not by its name."""

    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )
        register_naming(self.facade)
        self._keys = 0

    def save(self, **params):
        self._keys += 1
        result = self.facade.execute(
            Command(
                command_id="SEM.SELECTION.SAVE",
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"sel-{self._keys}",
                params=params,
            )
        )
        self.assertTrue(result.succeeded, result.message)
        return result.artifacts[0].payload

    @staticmethod
    def _rule(predicate):
        return {"rule_id": None, "name": "", "description": "",
                "entity_kind": "face", "predicate": predicate}

    def test_a_static_group_is_given_an_id(self):
        """The defect: this reported an empty string for every group saved."""
        payload = self.save(name="inlet", members=["Face1", "Face2"])
        self.assertTrue(payload["selection_id"])

    def test_a_rule_group_is_given_an_id(self):
        payload = self.save(
            name="bores", rule=self._rule({"predicate": "is_internal", "internal": True})
        )
        self.assertEqual(payload["mode"], "rule")
        self.assertTrue(payload["selection_id"])

    def test_the_id_is_a_selection_rule_id(self):
        """12.7 reuses the selection-rule kind: converting one into the other
        must not change the identity, so it cannot change the prefix either."""
        payload = self.save(name="inlet", members=["Face1"])
        self.assertTrue(
            payload["selection_id"].startswith(f"{IdKind.SELECTION_RULE.value}_"),
            payload["selection_id"],
        )

    def test_two_groups_get_different_ids(self):
        first = self.save(name="inlet", members=["Face1"])
        second = self.save(name="outlet", members=["Face2"])
        self.assertNotEqual(first["selection_id"], second["selection_id"])

    def test_the_library_holds_the_id_the_artifact_reported(self):
        """An ID only in the artifact would be a receipt for nothing."""
        payload = self.save(name="inlet", members=["Face1"])
        library = self.regions.selections
        self.assertIsInstance(library, RuleLibrary)
        stored = library.get("inlet")
        self.assertIsNotNone(stored.selection_id)
        self.assertEqual(str(stored.selection_id), payload["selection_id"])

    def test_converting_a_static_group_to_a_rule_keeps_its_id(self):
        """6.1: convert a saved selection into a dynamic rule.

        The user experiences this as widening a filter, not as making a new
        group. Minting a fresh ID here would break every pointer at the group
        at the moment they widened it -- which is the failure the ID exists to
        prevent.
        """
        before = self.save(name="inlet", members=["Face1", "Face2"])
        self.assertEqual(before["mode"], "static")
        after = self.save(
            name="inlet",
            rule=self._rule({"predicate": "is_internal", "internal": True}),
        )
        self.assertEqual(after["mode"], "rule")
        self.assertTrue(after["replaced"])
        self.assertEqual(after["selection_id"], before["selection_id"])

    def test_re_saving_the_same_group_keeps_its_id(self):
        before = self.save(name="inlet", members=["Face1"])
        after = self.save(name="inlet", members=["Face1", "Face2"])
        self.assertEqual(after["member_count"], 2)
        self.assertEqual(after["selection_id"], before["selection_id"])

    def test_the_id_survives_a_persistence_round_trip(self):
        """3.6: names are engineering data. So is the identity under them."""
        payload = self.save(name="inlet", members=["Face1"])
        library = self.regions.selections
        reloaded = RuleLibrary.from_dict(library.to_dict())
        self.assertEqual(
            str(reloaded.get("inlet").selection_id), payload["selection_id"]
        )


if __name__ == "__main__":
    unittest.main()
