# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Named Regions workspace (FC7, §12).

These operations are thin -- the identity model underneath them was built and
tested in FC2 -- so the tests are about the promises the *commands* make, not
about the data structures.

The one to read first is `test_renaming_the_display_name_leaves_the_export_name`.
§17.4's guarantee is that a cosmetic rename cannot break a downstream mapping,
and that guarantee is only worth anything if something checks it. In a tool
where the name is the identity, that test is impossible to write.

The rest follow §20.4: where an operation could guess -- merging regions whose
roles disagree, remapping under a `force` flag -- it must refuse. A naming
command that quietly changes a boundary condition is the failure this whole
subsystem exists to prevent.

Runs without FoamCAD: naming has never needed a document.
"""

from __future__ import annotations

import sys
import unittest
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
from foamcad.semantic import RegionTable, ReviewState, TopologicalEntityRef  # noqa: E402


def _ref(text):
    obj, sub = text.rsplit('.', 1)
    return TopologicalEntityRef(obj, sub, '')


class _Naming(unittest.TestCase):
    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )
        self.bound = register_all(self.facade)
        self._keys = 0

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"nm-{self._keys}",
                params=params,
            )
        )

    def create(self, name, **params):
        result = self.run_command("SEM.SURFACE.CREATE", name=name, **params)
        self.assertTrue(result.succeeded, result.message)
        return self.regions.get_region(result.semantic_impacts[0].sem_id)

    def artifact(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)


class TestRegistration(_Naming):
    def test_every_v1_semantics_operation_has_a_handler(self):
        """The gap this package closed: the engine existed and nothing could
        reach it, so `semantics` stood at 0/14."""
        registry = CapabilityRegistry.from_csv()
        v1 = {
            c.operation_id
            for c in registry.family("semantics")
            if c.release_class.value == "V1"
        }
        self.assertEqual(sorted(v1 - set(self.bound)), [])


class TestManagerReadModels(_Naming):
    def test_named_regions_carries_the_real_color(self):
        region = self.create("Colored wall", members=["Box.Face1"])
        region.color = (0.1, 0.2, 0.3)
        rows = self.facade.named_regions()
        self.assertEqual(rows[0]["color"], [0.1, 0.2, 0.3])

    def test_saved_selections_are_a_side_effect_free_read(self):
        result = self.run_command(
            "SEM.SELECTION.SAVE", name="Picked faces", members=["Box.Face1"]
        )
        self.assertTrue(result.succeeded, result.message)
        head = self.facade.head
        rows = self.facade.selection_sets()
        self.assertEqual(self.facade.head, head)
        self.assertEqual(rows[0]["display_name"], "Picked faces")
        self.assertEqual(rows[0]["member_count"], 1)
        self.assertTrue(rows[0]["sem_id"])

    def test_unassigned_without_a_document_is_an_empty_read(self):
        head = self.facade.head
        self.assertEqual(self.facade.unassigned_faces(), [])
        self.assertEqual(self.facade.head, head)


class TestTheLoadBearingGuarantee(_Naming):
    """§17.4: identity travels by ID, never by name."""

    def test_renaming_the_display_name_leaves_the_export_name(self):
        """The promise the product is built on.

        A user renames "Inlet" to "Main inlet (revised)" for readability. If
        that touched the export name, every mesh mapping and solver case
        referring to the old one would break -- silently, because the geometry
        is unchanged and nothing looks wrong.
        """
        region = self.create("Inlet")
        export_before = region.export_name
        sem_id_before = region.sem_id

        result = self.run_command(
            "SEM.RENAME.DISPLAY", region=str(region.sem_id), name="Main inlet (revised)"
        )

        self.assertTrue(result.succeeded)
        self.assertEqual(region.display_name, "Main inlet (revised)")
        self.assertEqual(region.export_name, export_before)
        self.assertEqual(region.sem_id, sem_id_before)

    def test_renaming_the_export_name_warns_when_published(self):
        """§12.3: something downstream is already using the old name."""
        region = self.create("Inlet")
        result = self.run_command(
            "SEM.RENAME.EXPORT", region=str(region.sem_id), name="inlet_main"
        )
        self.assertTrue(result.succeeded)
        self.assertEqual(region.export_name, "inlet_main")
        self.assertTrue(
            any("no longer exists" in w for w in result.warnings), result.warnings
        )

    def test_an_invalid_export_name_is_refused(self):
        region = self.create("Inlet")
        result = self.run_command(
            "SEM.RENAME.EXPORT", region=str(region.sem_id), name="not a valid name!"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_creation_accepts_an_explicit_valid_export_name(self):
        region = self.create("Main Supply Inlet", export_name="inlet_main")
        self.assertEqual(region.display_name, "Main Supply Inlet")
        self.assertEqual(region.export_name, "inlet_main")

    def test_creation_refuses_an_invalid_explicit_export_name(self):
        result = self.run_command(
            "SEM.SURFACE.CREATE",
            name="Main Supply Inlet",
            export_name="not a valid name!",
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_a_duplicate_export_name_is_refused_at_creation(self):
        """§12.3: two patches with one name is a mesh that merges them."""
        self.create("Inlet")
        result = self.run_command("SEM.SURFACE.CREATE", name="Inlet")
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_bulk_rename_cannot_touch_export_names(self):
        """A bulk edit is exactly where fifty downstream references would be
        re-pointed without anyone noticing."""
        first = self.create("Inlet")
        second = self.create("Outlet")
        exports = (first.export_name, second.export_name)

        result = self.run_command(
            "SEM.BULK_RENAME",
            regions=[str(first.sem_id), str(second.sem_id)],
            prefix="A1 ",
        )
        self.assertTrue(result.succeeded)
        self.assertEqual(first.display_name, "A1 Inlet")
        self.assertEqual((first.export_name, second.export_name), exports)


class TestRefusals(_Naming):
    """§20.4: where the engine could guess, it asks."""

    def test_merging_conflicting_roles_is_refused(self):
        """An inlet folded into a wall is a boundary condition changed by a
        naming command."""
        wall = self.create("Housing", role="wall")
        inlet = self.create("Inlet", role="inlet")

        result = self.run_command(
            "SEM.SURFACE.MERGE", into=str(wall.sem_id), regions=[str(inlet.sem_id)]
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_merging_matching_roles_is_allowed(self):
        left = self.create("Housing left", role="wall", members=["Body.Face1"])
        right = self.create("Housing right", role="wall", members=["Body.Face2"])

        result = self.run_command(
            "SEM.SURFACE.MERGE", into=str(left.sem_id), regions=[str(right.sem_id)]
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(
            self.regions.membership(left.sem_id, self.graph.head).member_count, 2
        )

    def test_remap_refuses_a_force_flag(self):
        """A flag that skips §12.15's conjunction makes the zero-incorrect-remap
        target unmeasurable."""
        result = self.run_command(
            "SEM.REMAP", from_revision=str(self.graph.head), after={}, force=True
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_a_locked_region_refuses_renaming(self):
        region = self.create("Inlet")
        region.locked = True
        result = self.run_command(
            "SEM.RENAME.DISPLAY", region=str(region.sem_id), name="Other"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_lock_after_review_creates_a_locked_region(self):
        """BUG-265: the MCP can create a region already locked as a reviewed definition."""
        region = self.create("Inlet", lock_after_review=True)
        self.assertTrue(region.locked)
        result = self.run_command("SEM.RENAME.DISPLAY", region=str(region.sem_id), name="Other")
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertFalse(self.create("Outlet").locked)
        self.assertFalse(self.create("Wall", lock_after_review=False).locked)

    def test_an_unknown_region_is_refused(self):
        result = self.run_command(
            "SEM.RENAME.DISPLAY", region="surfreg_01JZZZZZZZZZZZZZZZZZZZZZZZ", name="X"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_a_volume_role_is_refused_on_a_surface(self):
        """`SemanticRole` holds both; classifying a patch as a fluid volume is a
        category error a typo can produce."""
        result = self.run_command(
            "SEM.SURFACE.CREATE", name="Bad", role="fluid_volume"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)


class TestSplitAndMerge(_Naming):
    def test_split_keeps_the_source_identity(self):
        """§12.14: the source is still the thing it was, with fewer faces. A
        downstream reference to it must not start meaning something else."""
        region = self.create(
            "Housing", members=["Body.Face1", "Body.Face2", "Body.Face3"]
        )
        original = region.sem_id

        result = self.run_command(
            "SEM.SURFACE.SPLIT",
            region=str(region.sem_id),
            members=["Body.Face3"],
            name="Housing top",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(region.sem_id, original)
        self.assertEqual(
            self.regions.membership(original, self.graph.head).member_count, 2
        )

    def test_splitting_every_face_is_refused(self):
        """That is a rename wearing a split's name."""
        region = self.create("Housing", members=["Body.Face1"])
        result = self.run_command(
            "SEM.SURFACE.SPLIT",
            region=str(region.sem_id),
            members=["Body.Face1"],
            name="All",
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_splitting_a_face_that_is_not_a_member_is_refused(self):
        region = self.create("Housing", members=["Body.Face1", "Body.Face2"])
        result = self.run_command(
            "SEM.SURFACE.SPLIT",
            region=str(region.sem_id),
            members=["Body.Face9"],
            name="Nope",
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)


class TestInterfaces(_Naming):
    def test_an_interface_needs_two_distinct_sides(self):
        side = self.create("Rotor side", members=["Body.Face1"])
        result = self.run_command(
            "SEM.INTERFACE.CREATE",
            side_a=str(side.sem_id),
            side_b=str(side.sem_id),
            name="MRF",
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_sides_may_not_share_a_face(self):
        """A face cannot be both sides of an interface."""
        a = self.create(
            "Rotor side",
            members=["Body.Face1", "Body.Face2"],
            intent="authoring_geometry",
        )
        b = self.create(
            "Stator side", members=["Body.Face2"], intent="authoring_geometry"
        )
        result = self.run_command(
            "SEM.INTERFACE.CREATE", side_a=str(a.sem_id), side_b=str(b.sem_id), name="MRF"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_an_empty_side_is_refused(self):
        a = self.create("Rotor side", members=["Body.Face1"])
        b = self.create("Stator side")
        result = self.run_command(
            "SEM.INTERFACE.CREATE", side_a=str(a.sem_id), side_b=str(b.sem_id), name="MRF"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_a_valid_pair_is_created(self):
        a = self.create("Rotor side", members=["Body.Face1"])
        b = self.create("Stator side", members=["Body.Face2"])
        result = self.run_command(
            "SEM.INTERFACE.CREATE", side_a=str(a.sem_id), side_b=str(b.sem_id), name="MRF"
        )
        self.assertTrue(result.succeeded, result.message)
        pair = self.artifact(result, "interface_pair")
        self.assertEqual(pair["faces_a"], 1)


class TestVolumeClassification(_Naming):
    def test_reclassifying_drops_a_stale_review(self):
        """The review approved a different physical claim."""
        result = self.run_command("SEM.VOLUME.CREATE", name="Air", role="fluid_volume")
        region = self.regions.get_region(result.semantic_impacts[0].sem_id)
        region.review_state = __import__(
            "foamcad.semantic.region", fromlist=["ReviewState"]
        ).ReviewState.REVIEWED_OK

        result = self.run_command(
            "SEM.VOLUME.CLASSIFY", region=str(region.sem_id), role="porous_volume"
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(region.review_state.value, "unreviewed")
        self.assertTrue(any("does not carry over" in w for w in result.warnings))

    def test_classifying_a_surface_as_a_volume_is_refused(self):
        region = self.create("Inlet")
        result = self.run_command(
            "SEM.VOLUME.CLASSIFY", region=str(region.sem_id), role="fluid_volume"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)


class TestDetection(_Naming):
    """§20.5 wants 100% detection of these.

    The overlapping state is built directly on the table rather than through
    the Facade, because the Facade is *right* to refuse: §12.16 validates every
    command, so a command that leaves an overlapping published partition never
    commits. That is the product working. It also means the only way to reach
    SEM.DETECT_OVERLAP with something to find is to construct the state the way
    a reload from disk would, which is exactly when a user needs the query.
    """

    def overlap(self):
        housing = self.create("Housing", members=["Body.Face1"])
        inlet = self.create("Inlet", role="inlet", members=["Body.Face2"])
        # Face2 now claimed twice, without going through validation.
        self.regions.membership(housing.sem_id, self.graph.head).add(
            _ref("Body.Face2")
        )
        return housing, inlet

    def test_overlap_is_detected(self):
        self.overlap()
        report = self.artifact(self.run_command("SEM.DETECT_OVERLAP"), "overlap_report")
        self.assertEqual(report["count"], 1)
        self.assertIn("Body.Face2", str(report["overlaps"]))

    def test_a_clean_partition_reports_no_overlap(self):
        self.create("Housing", members=["Body.Face1"])
        self.create("Inlet", role="inlet", members=["Body.Face2"])
        report = self.artifact(self.run_command("SEM.DETECT_OVERLAP"), "overlap_report")
        self.assertEqual(report["count"], 0)

    def test_adding_a_member_that_overlaps_does_not_commit(self):
        """§12.16 validates every command, so the overlap never reaches a
        revision. The warning is raised; the command still refuses."""
        self.create("Housing", members=["Body.Face1"])
        inlet = self.create("Inlet", role="inlet", members=["Body.Face2"])
        result = self.run_command(
            "SEM.SURFACE.ADD_MEMBER", region=str(inlet.sem_id), members=["Body.Face1"]
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertTrue(any("more than one published" in w for w in result.warnings))

    def test_unassigned_faces_report_that_they_could_not_look(self):
        """"I could not look" is a different answer from "there are none".

        With no document there is no face list, and a check that silently
        examined nothing would report a clean partition -- which is exactly the
        false pass §20.5's 100% target is meant to exclude.
        """
        self.create("Housing", members=["Body.Face1"])
        result = self.run_command("SEM.FIND_UNASSIGNED")
        report = self.artifact(result, "unassigned_report")
        self.assertFalse(report["checked"])
        self.assertTrue(any("is no answer" in w for w in result.warnings))


class _FakeShape:
    def __init__(self, faces):
        self.Faces = [object()] * faces

    def isNull(self):
        return False


class _FakeObject:
    def __init__(self, name, faces):
        self.Name = name
        self.Shape = _FakeShape(faces)


class _FakeDocument:
    Name = "doc"

    def __init__(self, objects):
        self.Objects = objects


class TestPartitionWithGeometry(_Naming):
    """The same checks, given something to look at.

    The document is a stub: naming needs face *references*, not a kernel, which
    is why this package stays pure and testable on a bare interpreter.
    """

    def setUp(self):
        super().setUp()
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=_FakeDocument([_FakeObject("Body", 3)]),
        )
        register_all(self.facade)

    def test_unassigned_faces_are_found(self):
        self.create("Housing", members=["doc#Body.Face1"])
        result = self.run_command("SEM.FIND_UNASSIGNED")
        report = self.artifact(result, "unassigned_report")
        self.assertTrue(report["checked"])
        self.assertEqual(report["faces_examined"], 3)
        self.assertEqual(report["count"], 2)

    def test_a_fully_named_partition_has_none(self):
        self.create(
            "Housing", members=["doc#Body.Face1", "doc#Body.Face2", "doc#Body.Face3"]
        )
        report = self.artifact(
            self.run_command("SEM.FIND_UNASSIGNED"), "unassigned_report"
        )
        self.assertEqual(report["count"], 0)

    def test_validate_reports_blockers(self):
        self.create("Housing", members=["doc#Body.Face1"])
        result = self.run_command("SEM.VALIDATE", require_fluid_volume=True)
        report = self.artifact(result, "validation_report")
        self.assertFalse(report["publishable"])
        self.assertGreaterEqual(report["summary"]["blocking_error"], 1)

    def test_an_excluded_object_needs_no_boundary_names(self):
        """§16.4 / §12.5: an object explicitly excluded from publication --
        an extraction's wall solid, an enclosure tool -- must not have its
        faces demanded by the partition gate. Exclusion is a recorded region,
        never a side effect."""
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=_FakeDocument(
                [_FakeObject("Fluid", 3), _FakeObject("WallSolid", 6)]
            ),
        )
        register_all(self.facade)

        self.create(
            "Fluid boundary",
            members=["doc#Fluid.Face1", "doc#Fluid.Face2", "doc#Fluid.Face3"],
        )
        report = self.artifact(
            self.run_command("SEM.FIND_UNASSIGNED"), "unassigned_report"
        )
        self.assertEqual(report["count"], 6)  # the wall solid still counts

        result = self.run_command(
            "SEM.VOLUME.CREATE",
            name="Wall solid",
            role="solid_volume",
            intent="excluded",
            members=["WallSolid"],
        )
        self.assertTrue(result.succeeded, result.message)

        report = self.artifact(
            self.run_command("SEM.FIND_UNASSIGNED"), "unassigned_report"
        )
        self.assertTrue(report["checked"])
        self.assertEqual(report["count"], 0)
        self.assertEqual(report["faces_examined"], 3)


class TestReviewQueue(_Naming):
    """WP-E4 (§12.15): the review queue, and the gate it unlocks.

    The FC8 audit recorded the gap these close: "nothing gates
    ReviewState.PENDING_REVIEW ... this matrix has no operation to review or
    approve a region". The states are set directly on the table here, the way
    reconciliation sets them, because reaching PENDING_REVIEW honestly needs a
    geometry change and these tests run without a kernel.
    """

    def pending(self, name="Inlet", role="inlet", members=("Body.Face1",)):
        region = self.create(name, role=role, members=list(members))
        region.review_state = ReviewState.PENDING_REVIEW
        return region

    def test_a_pending_region_blocks_publication(self):
        """The hardened gate: the recorded FC8 gap, closed."""
        self.pending()
        result = self.run_command("SEM.VALIDATE", require_fluid_volume=False)
        report = self.artifact(result, "validation_report")
        self.assertFalse(report["publishable"])
        self.assertIn(
            "SEMANTIC.UNRESOLVED_REVIEW", [f["id"] for f in report["findings"]]
        )

    def test_a_non_critical_pending_region_blocks_too(self):
        """§12.16 says "no unresolved low-confidence mappings", not "no
        unresolved critical ones". The FC8 case was a *wall* group."""
        self.pending(name="Walls", role="wall")
        result = self.run_command("SEM.VALIDATE", require_fluid_volume=False)
        report = self.artifact(result, "validation_report")
        self.assertFalse(report["publishable"])

    def test_list_shows_the_queue_critical_first(self):
        # All regions are created before any is marked pending: once one is,
        # every later command commits as REQUIRES_REVIEW (the gate working),
        # and create() asserts a clean COMMITTED.
        inlet = self.create("Inlet", role="inlet", members=["Body.Face1"])
        walls = self.create("Walls", role="wall", members=["Body.Face2"])
        self.create("Untouched", members=["Body.Face3"])
        inlet.review_state = ReviewState.PENDING_REVIEW
        walls.review_state = ReviewState.PENDING_REVIEW

        report = self.artifact(self.run_command("SEM.REVIEW.LIST"), "review_queue")
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["entries"][0]["display_name"], "Inlet")
        self.assertTrue(report["entries"][0]["critical"])

    def test_accept_clears_the_block(self):
        region = self.pending()
        result = self.run_command(
            "SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="accept"
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertIs(region.review_state, ReviewState.REVIEWED_OK)

        report = self.artifact(
            self.run_command("SEM.VALIDATE", require_fluid_volume=False),
            "validation_report",
        )
        self.assertTrue(report["publishable"])

    def test_reject_clears_members_and_blocks_as_empty(self):
        """A mapping the reviewer refused must not keep publishing its faces."""
        region = self.pending()
        result = self.run_command(
            "SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="reject"
        )
        self.assertIs(region.review_state, ReviewState.INVALIDATED)
        self.assertTrue(any("blocks publication" in w for w in result.warnings))

        membership = self.regions.membership(region.sem_id, self.graph.head)
        self.assertTrue(membership.is_empty)
        report = self.artifact(
            self.run_command("SEM.VALIDATE", require_fluid_volume=False),
            "validation_report",
        )
        self.assertFalse(report["publishable"])

    def test_a_rejected_region_can_be_reassigned_and_accepted(self):
        """The full repair loop: reject -> reassign -> accept -> publishable."""
        region = self.pending()
        self.run_command(
            "SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="reject"
        )
        self.run_command(
            "SEM.SURFACE.ADD_MEMBER", region=str(region.sem_id), members=["Body.Face9"]
        )
        result = self.run_command(
            "SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="accept"
        )
        self.assertTrue(result.succeeded, result.message)
        report = self.artifact(
            self.run_command("SEM.VALIDATE", require_fluid_volume=False),
            "validation_report",
        )
        self.assertTrue(report["publishable"])

    def test_resolving_an_undoubted_region_is_refused(self):
        """A review record for a region nobody doubted is a counterfeit."""
        region = self.create("Inlet", role="inlet", members=["Body.Face1"])
        result = self.run_command(
            "SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="accept"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_a_third_decision_is_refused(self):
        region = self.pending()
        result = self.run_command(
            "SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="defer"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertIs(region.review_state, ReviewState.PENDING_REVIEW)

    def test_automation_cannot_resolve_a_review(self):
        """§20.4: an agent resolving its own review queue makes the queue
        decoration. `human_decision` blocks every non-human actor."""
        region = self.pending()
        self._keys += 1
        result = self.facade.execute(
            Command(
                command_id="SEM.REVIEW.RESOLVE",
                actor=Actor.AGENT,
                source=Source.FOAMAGENT,
                expected_revision=self.graph.head,
                idempotency_key=f"nm-{self._keys}",
                params={"region": str(region.sem_id), "decision": "accept"},
            )
        )
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("human decision", result.message)
        self.assertIs(region.review_state, ReviewState.PENDING_REVIEW)

    def test_automation_may_still_list_the_queue(self):
        """Reading the queue is not deciding it: an agent may enumerate what
        needs a human, and say so, without being able to clear it."""
        self.pending()
        self._keys += 1
        result = self.facade.execute(
            Command(
                command_id="SEM.REVIEW.LIST",
                actor=Actor.AGENT,
                source=Source.FOAMAGENT,
                expected_revision=self.graph.head,
                idempotency_key=f"nm-{self._keys}",
                params={},
            )
        )
        # Not COMMITTED: the pending region's blocking finding marks every
        # revision REQUIRES_REVIEW while it stands. The query still ran and
        # still answered -- that is the distinction that matters here.
        self.assertIsNot(result.status, LifecycleState.FAILED, result.message)
        self.assertEqual(self.artifact(result, "review_queue")["count"], 1)

    def test_reviewer_identity_is_recorded(self):
        """§12.15: review status and reviewer identity where applicable."""
        region = self.pending()
        result = self.run_command(
            "SEM.REVIEW.RESOLVE",
            region=str(region.sem_id),
            decision="accept",
            note="checked against drawing rev C",
        )
        decision = self.artifact(result, "review_decision")
        self.assertEqual(decision["reviewer"], "user")
        self.assertEqual(decision["note"], "checked against drawing rev C")


if __name__ == "__main__":
    unittest.main(verbosity=2)
