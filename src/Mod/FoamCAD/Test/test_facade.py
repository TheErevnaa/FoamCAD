# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the Facade, revisions, and Observer (Contracts A, B, D).

Defends the FC2 exit criteria:

    GUI and API use the same mutation path.
    Renaming does not change semantic ID.        (covered in test_semantic)
    Save/open preserves semantic entities.       (persistence, FC2 remainder)
    Geometry revision conflicts are detected.

Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import (  # noqa: E402
    BuildProfile,
    CapabilityRegistry,
    Extension,
    ExtensionTrust,
    MutationClass,
    OperatingMode,
    default_policy,
    resolve,
)
from foamcad.semantic.region import (  # noqa: E402
    GeometricSignature,
    SurfaceType,
    signature_hash,
)
from foamcad.facade import (  # noqa: E402
    Actor,
    CancellationToken,
    Command,
    CommandResult,
    Confirmation,
    EntityRef,
    ExecutionMode,
    Facade,
    LifecycleState,
    LifecycleTrace,
    LifecycleViolation,
    Quantity,
    Source,
    can_transition,
)
from foamcad.facade import params  # noqa: E402
from foamcad.observer import (  # noqa: E402
    IMPACT_BC_VALUE,
    IMPACT_DISPLAY_RENAME,
    IMPACT_EXPORT_RENAME,
    IMPACT_FACE_OFFSET,
    IMPACT_MESH_REFINEMENT,
    Artifact,
    ChangeType,
    DependencyState,
    DocumentChangeObserver,
    DocumentSnapshot,
    ImpactDeclaration,
    ObjectSnapshot,
    diff,
)
from foamcad.revision import (  # noqa: E402
    ArtifactStatus,
    OperationJournal,
    RevisionConflict,
    RevisionError,
    RevisionGraph,
    RevisionStatus,
    SoftwareStamp,
)
from foamcad.semantic import (  # noqa: E402
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    new_publication_id,
    new_surface_region_id,
)

STAMP = SoftwareStamp(foamcad="0.0.1", core="1.1.1", occt="7.8.1")


def _registry():
    return CapabilityRegistry.from_csv()


class TestRevisionGraph(unittest.TestCase):
    """Contract D / Master Plan 16.5."""

    def setUp(self):
        self.graph = RevisionGraph(root_actor="user", software=STAMP)

    def test_root_is_committed(self):
        self.assertIs(self.graph.get(self.graph.root).status, RevisionStatus.COMMITTED)
        self.assertEqual(self.graph.head, self.graph.root)

    def test_committed_revision_is_immutable(self):
        """16.5: a committed revision cannot be edited."""
        root = self.graph.get(self.graph.root)
        with self.assertRaises(RevisionError) as ctx:
            root.set_parameter("length", 10)
        self.assertIn("immutable", str(ctx.exception))

    def test_branch_creates_draft_child(self):
        child = self.graph.branch(actor="study")
        self.assertIs(child.status, RevisionStatus.DRAFT)
        self.assertEqual(child.parent, self.graph.root)
        self.assertTrue(child.is_mutable)

    def test_discard_leaves_parent_untouched(self):
        """16.5: failed or cancelled work must not modify the parent."""
        head_before = self.graph.head
        child = self.graph.branch()
        child.set_parameter("length", 10)
        self.graph.discard(child.rev_id)

        self.assertIs(child.status, RevisionStatus.DISCARDED)
        self.assertEqual(self.graph.head, head_before)
        self.assertIs(
            self.graph.get(head_before).status, RevisionStatus.COMMITTED
        )

    def test_commit_advances_head(self):
        child = self.graph.branch()
        self.graph.commit(child.rev_id)
        self.assertEqual(self.graph.head, child.rev_id)

    def test_commit_without_advancing_head(self):
        """A design point's result is real but is not what the user builds on."""
        head_before = self.graph.head
        child = self.graph.branch(actor="study")
        self.graph.commit(child.rev_id, advance_head=False)
        self.assertIs(child.status, RevisionStatus.COMMITTED)
        self.assertEqual(self.graph.head, head_before)

    def test_head_cannot_be_discarded(self):
        child = self.graph.branch()
        self.graph.commit(child.rev_id)
        with self.assertRaises(RevisionError):
            self.graph.discard(child.rev_id)

    def test_branching_is_a_tree(self):
        a = self.graph.branch(actor="study_a")
        b = self.graph.branch(actor="study_b")
        c = self.graph.branch(actor="study_c")
        self.assertEqual(len(self.graph.children(self.graph.root)), 3)
        for point in (a, b, c):
            self.assertEqual(point.parent, self.graph.root)

    def test_branch_inventory_is_copy_on_write(self):
        """BUG-243: a branch shares its parent's entries; editing them never reaches the parent."""
        from types import SimpleNamespace

        from foamcad.revision.model import refresh_body_inventory, update_inventory_entry

        first = self.graph.branch()
        first.body_inventory["Box"] = {"type_id": "Part::Box", "bbox": [0, 0, 0, 1, 1, 1], "volume": 1.0}
        first.body_inventory["Pin"] = {"type_id": "Part::Cylinder", "volume": 2.0}
        self.graph.commit(first.rev_id)
        frozen = {name: dict(entry) for name, entry in first.body_inventory.items()}

        child = self.graph.branch()
        self.assertIs(child.body_inventory["Box"], first.body_inventory["Box"])  # shared, not copied
        update_inventory_entry(child.body_inventory, "Box", {"intent": "construction_only"})
        child.body_inventory.pop("Pin")
        child.body_inventory["New"] = {"type_id": "Part::Box"}
        bbox = SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=2.0, YMax=1.0, ZMax=1.0)
        moved = SimpleNamespace(Shape=SimpleNamespace(isNull=lambda: False, BoundBox=bbox, Solids=[1], Volume=2.0))
        document = SimpleNamespace(getObject={"Box": moved}.get)
        refresh_body_inventory(child, document, ["Box", "New"])

        self.assertEqual(first.body_inventory, frozen)  # the committed parent is unchanged
        self.assertEqual(child.body_inventory["Box"]["intent"], "construction_only")
        self.assertEqual(child.body_inventory["Box"]["volume"], 2.0)
        self.assertNotIn("Pin", child.body_inventory)

    def test_refresh_keeps_an_unchanged_entry_shared(self):
        from types import SimpleNamespace

        from foamcad.revision.model import refresh_body_inventory

        first = self.graph.branch()
        first.body_inventory["Box"] = {"bbox": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0], "volume": 1.0}
        self.graph.commit(first.rev_id)
        child = self.graph.branch()
        bbox = SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=1.0, YMax=1.0, ZMax=1.0)
        same = SimpleNamespace(Shape=SimpleNamespace(isNull=lambda: False, BoundBox=bbox, Solids=[1], Volume=1.0))
        refresh_body_inventory(child, SimpleNamespace(getObject={"Box": same}.get), ["Box"])
        self.assertIs(child.body_inventory["Box"], first.body_inventory["Box"])

    def test_no_inventory_entry_is_edited_in_place(self):
        """BUG-243: entries are shared between revisions, so the source never edits one in place."""
        import re

        root = Path(__file__).resolve().parents[1] / "foamcad"
        in_place = re.compile(r"body_inventory(\[[^\]]+\]|\.get\([^)]*\))\s*(\[|\.(update|setdefault|pop|clear)\()")
        offenders = [f"{path.relative_to(root)}:{number}"
                     for path in root.rglob("*.py")
                     for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                     if in_place.search(line)]
        self.assertEqual(offenders, [])

    def test_ancestry(self):
        a = self.graph.branch()
        self.graph.commit(a.rev_id)
        b = self.graph.branch()
        self.graph.commit(b.rev_id)
        self.assertEqual(
            self.graph.ancestry(b.rev_id), [b.rev_id, a.rev_id, self.graph.root]
        )
        self.assertTrue(self.graph.is_ancestor(self.graph.root, b.rev_id))
        self.assertFalse(self.graph.is_ancestor(b.rev_id, self.graph.root))


class TestRevisionConflict(unittest.TestCase):
    """FC2 exit criterion: geometry revision conflicts are detected."""

    def setUp(self):
        self.graph = RevisionGraph(software=STAMP)

    def test_stale_expectation_is_rejected(self):
        stale = self.graph.head
        child = self.graph.branch()
        self.graph.commit(child.rev_id)  # head moves

        with self.assertRaises(RevisionConflict) as ctx:
            self.graph.check_expected(stale)
        self.assertEqual(ctx.exception.expected, stale)
        self.assertEqual(ctx.exception.actual, self.graph.head)

    def test_current_expectation_passes(self):
        self.graph.check_expected(self.graph.head)


class TestSingleWriter(unittest.TestCase):
    """3.12 / 15.7: no two writers may hold the same revision."""

    def setUp(self):
        self.graph = RevisionGraph(software=STAMP)

    def test_second_writer_is_rejected(self):
        child = self.graph.branch()
        self.graph.acquire(child.rev_id, "worker_a")
        with self.assertRaises(RevisionError) as ctx:
            self.graph.acquire(child.rev_id, "worker_b")
        self.assertIn("single writer", str(ctx.exception))

    def test_same_writer_is_reentrant(self):
        child = self.graph.branch()
        self.graph.acquire(child.rev_id, "worker_a")
        self.graph.acquire(child.rev_id, "worker_a")

    def test_release_frees_the_lock(self):
        child = self.graph.branch()
        self.graph.acquire(child.rev_id, "worker_a")
        self.graph.release(child.rev_id, "worker_a")
        self.graph.acquire(child.rev_id, "worker_b")
        self.assertEqual(self.graph.holder(child.rev_id), "worker_b")

    def test_foreign_release_is_rejected(self):
        child = self.graph.branch()
        self.graph.acquire(child.rev_id, "worker_a")
        with self.assertRaises(RevisionError):
            self.graph.release(child.rev_id, "worker_b")

    def test_isolated_workers_do_not_collide(self):
        """15.7: each job gets its own child revision."""
        a = self.graph.branch(actor="worker_a")
        b = self.graph.branch(actor="worker_b")
        self.graph.acquire(a.rev_id, "worker_a")
        self.graph.acquire(b.rev_id, "worker_b")  # different revisions: fine


class TestPublicationGate(unittest.TestCase):
    """Contract E.4 / 16.5: what may become a publication."""

    def setUp(self):
        self.graph = RevisionGraph(software=STAMP)

    def _committed(self):
        child = self.graph.branch()
        self.graph.commit(child.rev_id)
        return child

    def test_draft_cannot_publish(self):
        child = self.graph.branch()
        child.validation_status = ArtifactStatus.PUBLISHABLE
        with self.assertRaises(RevisionError):
            child.bind_publication(new_publication_id())

    def test_unvalidated_cannot_publish(self):
        child = self._committed()
        child.validation_status = ArtifactStatus.STALE
        with self.assertRaises(RevisionError) as ctx:
            child.bind_publication(new_publication_id())
        self.assertIn("PUBLISHABLE", str(ctx.exception))

    def test_externally_modified_cannot_publish(self):
        """3.5: external mutation requires full certification first."""
        child = self._committed()
        child.mark_externally_modified()
        # mark_externally_modified downgrades status to REQUIRES_REVIEW. Force
        # PUBLISHABLE afterwards so this test exercises the external-mutation
        # gate specifically, rather than tripping the validation gate first.
        child.validation_status = ArtifactStatus.PUBLISHABLE
        with self.assertRaises(RevisionError) as ctx:
            child.bind_publication(new_publication_id())
        self.assertIn("externally modified", str(ctx.exception))

    def test_publishable_committed_revision_publishes(self):
        child = self._committed()
        child.validation_status = ArtifactStatus.PUBLISHABLE
        pub = new_publication_id()
        child.bind_publication(pub)
        self.assertIs(child.status, RevisionStatus.PUBLISHED)
        self.assertEqual(child.publication, pub)

    def test_published_revision_cannot_be_discarded(self):
        child = self._committed()
        child.validation_status = ArtifactStatus.PUBLISHABLE
        child.bind_publication(new_publication_id())
        with self.assertRaises(RevisionError):
            child.discard()

    def test_external_flag_is_a_one_way_latch(self):
        child = self._committed()
        child.mark_externally_modified()
        self.assertTrue(child.externally_modified)
        child.mark_externally_modified()
        self.assertTrue(child.externally_modified)


class TestLifecycle(unittest.TestCase):
    """15.2: the command lifecycle is normative and total."""

    def test_no_state_may_be_skipped(self):
        trace = LifecycleTrace()
        with self.assertRaises(LifecycleViolation):
            trace.to(LifecycleState.COMMITTED)  # skips everything

    def test_happy_path_is_legal(self):
        trace = LifecycleTrace()
        for state in (
            LifecycleState.VALIDATED,
            LifecycleState.PLANNED,
            LifecycleState.PREVIEWED,
            LifecycleState.RUNNING,
            LifecycleState.RECOMPUTING,
            LifecycleState.SEMANTIC_RECONCILIATION,
            LifecycleState.VALIDATING,
            LifecycleState.COMMITTED,
        ):
            trace.to(state)
        self.assertIs(trace.current, LifecycleState.COMMITTED)

    def test_preview_skipped_is_an_explicit_state(self):
        """Contract A.2: skipping preview is recorded, not omitted."""
        self.assertTrue(
            can_transition(
                LifecycleState.PLANNED, LifecycleState.PREVIEW_SKIPPED_BY_POLICY
            )
        )
        self.assertTrue(
            can_transition(
                LifecycleState.PREVIEW_SKIPPED_BY_POLICY, LifecycleState.RUNNING
            )
        )

    def test_reconciliation_cannot_be_bypassed(self):
        """Contract A.2 rule 2: RECOMPUTING must go through reconciliation."""
        self.assertFalse(
            can_transition(LifecycleState.RECOMPUTING, LifecycleState.VALIDATING)
        )
        self.assertTrue(
            can_transition(
                LifecycleState.RECOMPUTING, LifecycleState.SEMANTIC_RECONCILIATION
            )
        )

    def test_terminal_states_are_terminal(self):
        for state in (
            LifecycleState.COMMITTED,
            LifecycleState.FAILED,
            LifecycleState.ROLLED_BACK,
            LifecycleState.CANCELLED,
            LifecycleState.REQUIRES_REVIEW,
        ):
            with self.subTest(state=state):
                self.assertFalse(
                    can_transition(state, LifecycleState.RUNNING)
                )


class _FacadeFixture(unittest.TestCase):
    def setUp(self):
        self.graph = RevisionGraph(root_actor="user", software=STAMP)
        self.regions = RegionTable()
        self.journal = OperationJournal()
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=_registry(),
            journal=self.journal,
        )
        self.calls: list[str] = []

        def handler(ctx):
            self.calls.append(ctx.command.command_id)
            ctx.created.append(EntityRef("object", "Box"))

        self.facade.register("CAD.PRIMITIVE.CREATE", handler)
        self.facade.register("CFD.ENCLOSURE.BOX", handler)
        # The stand-in handlers above read no keys of the real ops, so only
        # CAD.PRIMITIVE.CREATE keeps its declared key set (params.DECLARED, IF-10).
        from unittest import mock
        declared = mock.patch.dict(params.DECLARED)
        declared.start()
        self.addCleanup(declared.stop)
        for op in [op for op in params.DECLARED if op.split(".")[0] in {"CFD", "SEM"}]:
            del params.DECLARED[op]

    def _command(self, command_id="CAD.PRIMITIVE.CREATE", **kw):
        kw.setdefault("actor", Actor.USER)
        kw.setdefault("source", Source.GUI)
        kw.setdefault("expected_revision", self.graph.head)
        kw.setdefault("idempotency_key", f"key-{len(self.journal)}")
        kw.setdefault("params", {"kind": "box", "length": Quantity(10.0, "mm")})
        return Command(command_id=command_id, **kw)


class TestFacadeExecution(_FacadeFixture):
    """Contract A: the single mutation path."""

    def test_command_commits_and_advances_head(self):
        result = self.facade.execute(self._command())
        self.assertIs(result.status, LifecycleState.COMMITTED)
        self.assertTrue(result.succeeded)
        self.assertEqual(self.graph.head, result.new_revision)
        self.assertEqual(self.calls, ["CAD.PRIMITIVE.CREATE"])

    def test_gui_and_api_use_the_same_path(self):
        """FC2 exit criterion: GUI and API use the same mutation path.

        Structural: the caller's identity is a field, not a code path.
        """
        gui = self.facade.execute(
            self._command(actor=Actor.USER, source=Source.GUI)
        )
        api = self.facade.execute(
            self._command(actor=Actor.CLI, source=Source.API)
        )
        self.assertTrue(gui.succeeded)
        self.assertTrue(api.succeeded)
        self.assertEqual(gui.history, api.history)

    def test_lifecycle_history_is_complete(self):
        """15.2: no state skipped."""
        result = self.facade.execute(self._command())
        self.assertEqual(
            result.history,
            (
                LifecycleState.REQUESTED,
                LifecycleState.VALIDATED,
                LifecycleState.PLANNED,
                LifecycleState.PREVIEWED,
                LifecycleState.RUNNING,
                LifecycleState.RECOMPUTING,
                LifecycleState.SEMANTIC_RECONCILIATION,
                LifecycleState.VALIDATING,
                LifecycleState.COMMITTED,
            ),
        )

    def test_stale_revision_fails_without_mutating(self):
        """FC2 exit criterion: revision conflicts are detected."""
        stale = self.graph.head
        self.facade.execute(self._command())  # head moves
        head_after_first = self.graph.head

        result = self.facade.execute(self._command(expected_revision=stale))
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("revision conflict", result.message)
        self.assertEqual(self.graph.head, head_after_first)

    def test_handler_failure_rolls_back_and_preserves_parent(self):
        """Gate D: failure preserves the previous valid revision."""

        def boom(ctx):
            raise RuntimeError("OCCT said no")

        self.facade.register("CAD.PAD", boom)
        head_before = self.graph.head

        result = self.facade.execute(self._command("CAD.PAD", params={"profile": "Sketch", "length": Quantity(10.0, "mm")}))
        self.assertIs(result.status, LifecycleState.ROLLED_BACK)
        self.assertIsNone(result.new_revision)
        self.assertEqual(self.graph.head, head_before)
        self.assertIn("OCCT said no", result.message)
        self.assertEqual(result.recovery.rolled_back_to, head_before)

    def test_results_report_phase_timings(self):
        """SM-03: a committed and a rolled-back result say where the time went."""

        def recompute(ctx):
            ctx.add_time("recompute_s", 0.25)
            ctx.add_time("recompute_s", 0.5)
            ctx.created.append(EntityRef("object", "Box"))

        self.facade.register("CAD.PRIMITIVE.CREATE", recompute)
        done = self.facade.execute(self._command())
        self.assertEqual(done.timings["recompute_s"], 0.75)
        for key in ("handler_s", "publication_check_s", "commit_s"):
            self.assertGreaterEqual(done.timings[key], 0.0, key)
        self.assertEqual(done.to_dict()["timings"]["recompute_s"], 0.75)

        def boom(ctx):
            ctx.add_time("recompute_s", 1.0)
            raise RuntimeError("OCCT said no")

        self.facade.register("CAD.PAD", boom)
        failed = self.facade.execute(self._command("CAD.PAD", params={"profile": "Sketch", "length": Quantity(10.0, "mm")}))
        self.assertIs(failed.status, LifecycleState.ROLLED_BACK)
        self.assertEqual(failed.timings["recompute_s"], 1.0)
        self.assertIn("rollback_s", failed.timings)
        self.assertNotIn("commit_s", failed.timings)

    def test_rollback_returns_structured_diagnostics(self):
        """SM-04: an exception's diagnostics travel back as a rollback artifact."""
        finding = {"code": "DEPENDENT_INVALID", "object": "Fillet", "chain": ["Pad", "Fillet"]}

        def broken(ctx):
            exc = RuntimeError("Fillet broke")
            exc.diagnostics = [finding]
            raise exc

        self.facade.register("CAD.PAD", broken)
        failed = self.facade.execute(self._command("CAD.PAD", params={"profile": "Sketch", "length": Quantity(10.0, "mm")}))
        self.assertIs(failed.status, LifecycleState.ROLLED_BACK)
        [artifact] = [a for a in failed.artifacts if a.kind == "rollback_diagnostics"]
        self.assertEqual(artifact.payload["findings"], [finding])

    def test_unregistered_command_fails(self):
        result = self.facade.execute(self._command("CAD.LOFT"))
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("no handler", result.message)

    def test_handler_must_be_in_the_matrix(self):
        """6.8: an operation with no matrix row has no declared safety."""
        with self.assertRaises(ValueError) as ctx:
            self.facade.register("MADE.UP.OPERATION", lambda ctx: None)
        self.assertIn("capability matrix", str(ctx.exception))


class TestFacadeUnits(_FacadeFixture):
    """Contract A.3: dimensional parameters carry units."""

    def test_bare_float_is_rejected(self):
        result = self.facade.execute(self._command(params={"length": 10.0}))
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("bare number", result.message)
        self.assertIn("Quantity", result.message)

    def test_quantity_is_accepted(self):
        result = self.facade.execute(
            self._command(params={"kind": "box", "length": Quantity(10.0, "mm")})
        )
        self.assertTrue(result.succeeded)

    def test_bool_and_str_are_not_dimensional(self):
        result = self.facade.execute(
            # An op the fixture leaves undeclared: CAD.PRIMITIVE.CREATE refuses
            # keys it does not read (params.DECLARED, IF-10).
            self._command("CFD.ENCLOSURE.BOX", params={"keep_tool": True, "mode": "symmetric"})
        )
        self.assertTrue(result.succeeded)

    def test_int_is_allowed_as_an_index_or_count(self):
        """Contract A.3 targets measurements, not every number.

        `seed=1` means Face1, not one millimetre. Demanding
        Quantity(1, "count") for an index would be noise that teaches people
        to ignore the rule. Floats are still rejected, and units.to_mm still
        rejects any non-Quantity at the geometry boundary, so a bare `length=10`
        is caught there.
        """
        result = self.facade.execute(
            self._command("CFD.ENCLOSURE.BOX", params={"seed": 1, "faces": [3, 7], "count": 4})
        )
        self.assertTrue(result.succeeded, result.message)

    def test_float_is_still_rejected(self):
        result = self.facade.execute(self._command(params={"radius": 2.5}))
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("bare number", result.message)


class TestFacadeIdempotency(_FacadeFixture):
    """Contract A.5: same key + same revision returns the original result."""

    def test_replay_does_not_re_execute(self):
        command = self._command(idempotency_key="stable-key")
        first = self.facade.execute(command)
        self.assertTrue(first.succeeded)
        self.assertEqual(len(self.calls), 1)

        replay = self.facade.execute(command)
        self.assertEqual(len(self.calls), 1, "handler ran twice on replay")
        self.assertIn("idempotent replay", replay.message)
        self.assertEqual(replay.journal_entry, first.journal_entry)


class TestFacadeDryRun(_FacadeFixture):
    """15.2: every mutating command supports dry-run."""

    def test_dry_run_does_not_commit(self):
        head_before = self.graph.head
        result = self.facade.execute(self._command(mode=ExecutionMode.DRY_RUN))
        self.assertIs(result.status, LifecycleState.PLANNED)
        self.assertEqual(self.graph.head, head_before)
        self.assertEqual(len(self.calls), 1, "dry run should still plan via handler")

    def test_an_operation_mode_string_is_refused_before_dispatch(self):
        # BUG-143: Project's mode="direction" landed here and failed after commit.
        head_before = self.graph.head
        with self.assertRaises(TypeError):
            self._command(mode="direction")
        self.assertEqual((self.graph.head, self.calls), (head_before, []))

    def test_preview_only_does_not_run_handler(self):
        result = self.facade.execute(self._command(mode=ExecutionMode.PREVIEW_ONLY))
        self.assertIs(result.status, LifecycleState.CANCELLED)
        self.assertEqual(self.calls, [])

    def test_preview_only_with_a_document_is_measured_on_a_clone(self):
        """SM-50: an admitted op is measured by preview_metrics, not run here."""
        from unittest import mock
        from foamcad.facade import preview
        measured = CommandResult(status=LifecycleState.CANCELLED, command_id="CAD.PRIMITIVE.CREATE",
                                 message="preview_only: measured")
        self.facade._document = object()
        with mock.patch.object(preview, "preview_metrics", return_value=measured) as metrics:
            result = self.facade.execute(self._command(mode=ExecutionMode.PREVIEW_ONLY))
        metrics.assert_called_once()
        self.assertEqual(result.message, "preview_only: measured")
        self.assertIs(result.status, LifecycleState.CANCELLED)
        self.assertTrue(result.history)
        self.assertEqual(self.calls, [])

    def test_preview_only_of_a_batch_is_measured_whole(self):
        """SM-50 / plan 17: a CAD.BATCH preview is measured like a single op."""
        from unittest import mock
        from foamcad.facade import preview
        measured = CommandResult(status=LifecycleState.CANCELLED, command_id="CAD.BATCH", message="measured")
        self.facade._document = object()
        self.facade.register("CAD.BATCH", lambda ctx: None)
        with mock.patch.object(preview, "preview_metrics", return_value=measured) as metrics:
            result = self.facade.execute(self._command("CAD.BATCH", mode=ExecutionMode.PREVIEW_ONLY,
                                                       params={"steps": []}))
        metrics.assert_called_once()
        self.assertEqual(result.message, "measured")

    def test_preview_continuity_flattens_handler_seam_reports(self):
        """SM-50: requested and achieved continuity from blend, fill and match reports."""
        from foamcad.facade import preview
        blend = {"continuity": "G2", "seams": [{"achieved": "G2", "max_gap_mm": 0.0, "stations": 9},
                                               {"achieved": "G1", "max_angle_deg": 0.01}]}
        fill = {"boundaries": [{"edge": "A.Edge1", "continuity": "G1", "max_gap_mm": 1e-4}],
                "area_mm2": 5.0}
        match = {"continuity": "G1", "after": {"achieved": "G1", "max_gap_mm": 0.0}, "rounds": 2}
        out = []
        for kind, payload in (("blend_report", blend), ("fill_report", fill), ("match_report", match),
                              ("measure", {"volume": 1.0})):
            preview._continuity(payload, path=kind, out=out)
        self.assertEqual([(r["at"], r["requested"], r.get("achieved")) for r in out],
                         [("blend_report.seams[0]", "G2", "G2"), ("blend_report.seams[1]", "G2", "G1"),
                          ("fill_report.boundaries[0]", "G1", None), ("match_report.after", "G1", "G1")])
        self.assertEqual(out[0]["stations"], 9)

    def test_preview_only_of_an_unadmitted_op_is_not_measured(self):
        from unittest import mock
        from foamcad.facade import preview
        self.facade._document = object()
        with mock.patch.object(preview, "preview_metrics") as metrics,                 mock.patch.object(preview, "METRIC_COMMANDS", frozenset()):
            result = self.facade.execute(self._command(mode=ExecutionMode.PREVIEW_ONLY))
        metrics.assert_not_called()
        self.assertEqual(result.message, "preview_only: no mutation performed")

    def test_a_dry_run_does_not_keep_what_it_did_to_the_region_table(self):
        """15.2: "no mutation committed" has to include the names.

        The revision graph and the document are both transactional. The region
        table is not -- it is an object in memory, and a handler that renamed
        through it kept the rename after the revision was discarded. The
        symptom was specific: preview `SEM.BULK_RENAME`, see
        `interface_rotor_to_stator`, apply the same plan, get
        `interface_rotor_to_stator_01`, because the preview had already taken
        the name it promised.
        """
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple("Rotor side", "interface_rotor"),
        )
        self.regions.add_region(region)

        def rename(ctx):
            ctx.regions.get_region(region.sem_id).names.rename_display("Renamed")
            ctx.regions.__foamcad_scratch__ = "written by the handler"

        self.facade.register("SEM.BULK_RENAME", rename)
        result = self.facade.execute(
            self._command("SEM.BULK_RENAME", mode=ExecutionMode.DRY_RUN)
        )

        self.assertIs(result.status, LifecycleState.PLANNED)
        self.assertEqual(
            self.regions.get_region(region.sem_id).display_name, "Rotor side"
        )
        # Restored by identity too: everything already holding this table --
        # the query facade, the open panels -- must see the restoration.
        self.assertIs(self.facade._regions, self.regions)
        # And anything parked on the table, not merely its declared fields.
        # `param.handlers` keeps the parameter registry here.
        self.assertFalse(hasattr(self.regions, "__foamcad_scratch__"))

    def test_a_failed_commit_does_not_keep_its_partial_renames(self):
        """16.5: a rolled-back command leaves the parent untouched -- names too.

        The document half of this was fixed long ago and the semantic half was
        not, because the snapshot was taken only for dry runs. So a COMMITTED
        command that renamed three regions and failed on the fourth had its
        document restored and its revision discarded, and kept the three
        renames. The result said ROLLED_BACK while the semantics had moved.

        That is worse than the dry-run version it was found beside. A user who
        previews expects nothing to happen; a user whose real operation FAILED
        is told it was rolled back, and would have no reason to go looking.
        """
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple("Rotor side", "interface_rotor"),
        )
        self.regions.add_region(region)

        def rename_then_fail(ctx):
            ctx.regions.get_region(region.sem_id).names.rename_display("Renamed")
            ctx.regions.__foamcad_scratch__ = "written by the handler"
            raise RuntimeError("the fourth region could not be renamed")

        self.facade.register("SEM.BULK_RENAME", rename_then_fail)
        # No mode= : this is an ordinary committed command, which is the point.
        result = self.facade.execute(self._command("SEM.BULK_RENAME"))

        self.assertIs(result.status, LifecycleState.ROLLED_BACK)
        self.assertEqual(
            self.regions.get_region(region.sem_id).display_name, "Rotor side"
        )
        self.assertIs(self.facade._regions, self.regions)
        self.assertFalse(hasattr(self.regions, "__foamcad_scratch__"))

    def test_a_successful_commit_keeps_what_it_did_to_the_region_table(self):
        """The other direction, which the fix above could plausibly break.

        Snapshotting every command rather than only dry runs buys the rollback
        guarantee; restoring on a SUCCESSFUL commit would throw away the whole
        point of the command. The success path is inside `if dry_run:` for that
        reason, and this pins it -- a rename that commits must survive.
        """
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple("Rotor side", "interface_rotor"),
        )
        self.regions.add_region(region)

        def rename(ctx):
            ctx.regions.get_region(region.sem_id).names.rename_display("Renamed")

        self.facade.register("SEM.BULK_RENAME", rename)
        result = self.facade.execute(self._command("SEM.BULK_RENAME"))

        self.assertIn(
            result.status, (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)
        )
        self.assertEqual(
            self.regions.get_region(region.sem_id).display_name, "Renamed"
        )

    def test_a_failed_dry_run_keeps_nothing_either(self):
        """A preview does not get to keep the half it managed before it raised."""
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple("Rotor side", "interface_rotor"),
        )
        self.regions.add_region(region)

        def rename_then_fail(ctx):
            ctx.regions.get_region(region.sem_id).names.rename_display("Renamed")
            raise RuntimeError("the fourth region could not be renamed")

        self.facade.register("SEM.BULK_RENAME", rename_then_fail)
        result = self.facade.execute(
            self._command("SEM.BULK_RENAME", mode=ExecutionMode.DRY_RUN)
        )

        self.assertIs(result.status, LifecycleState.ROLLED_BACK)
        self.assertEqual(
            self.regions.get_region(region.sem_id).display_name, "Rotor side"
        )

    def test_a_committed_command_keeps_what_it_did(self):
        """The restore is the dry run's alone. A commit is the point of a commit."""
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple("Rotor side", "interface_rotor"),
        )
        self.regions.add_region(region)

        def rename(ctx):
            ctx.regions.get_region(region.sem_id).names.rename_display("Renamed")

        self.facade.register("SEM.BULK_RENAME", rename)
        result = self.facade.execute(self._command("SEM.BULK_RENAME"))

        self.assertTrue(result.succeeded or result.needs_review)
        self.assertEqual(
            self.regions.get_region(region.sem_id).display_name, "Renamed"
        )


class TestFacadeCancellation(_FacadeFixture):
    """15.2: safe cancellation at declared checkpoints."""

    def test_cancelled_command_rolls_back(self):
        token = CancellationToken()
        token.cancel()
        head_before = self.graph.head

        result = self.facade.execute(self._command(cancellation_token=token))
        self.assertIs(result.status, LifecycleState.CANCELLED)
        self.assertEqual(self.graph.head, head_before)


class TestFacadeGovernance(_FacadeFixture):
    """15.5: agent safety."""

    def test_agent_blocked_from_human_review_operation(self):
        self.facade.register("SEM.AUTO_GROUP", lambda ctx: None)
        result = self.facade.execute(
            self._command(
                "SEM.AUTO_GROUP", actor=Actor.AGENT, source=Source.FOAMAGENT
            )
        )
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("human", result.message.lower())

    def test_agent_allowed_automation_safe_operation(self):
        result = self.facade.execute(
            self._command(
                "CFD.ENCLOSURE.BOX", actor=Actor.AGENT, source=Source.FOAMAGENT
            )
        )
        self.assertTrue(result.succeeded)

    def test_user_may_run_advisory_op_but_result_enters_review(self):
        """12.11: automatic naming is advisory.

        A user may run it -- they are the human review. But the result is a
        suggestion, so it must never commit as publishable unreviewed. 20.4:
        incorrect automatic mapping is more dangerous than asking for review.
        """
        self.facade.register("SEM.AUTO_GROUP", lambda ctx: None)
        result = self.facade.execute(
            self._command("SEM.AUTO_GROUP", actor=Actor.USER, source=Source.GUI)
        )
        self.assertIs(result.status, LifecycleState.REQUIRES_REVIEW)
        self.assertTrue(result.needs_review)
        self.assertFalse(result.succeeded)
        # The work still happened and produced a revision; only publication is
        # gated.
        self.assertIsNotNone(result.new_revision)
        self.assertIn("SEM.AUTO_GROUP is advisory", result.message)

    def test_review_message_names_the_region_that_could_not_be_mapped(self):
        """'0 blocking finding(s); revision requires review' gave no reason."""
        from foamcad.facade.envelope import SemanticImpact
        from foamcad.semantic.ids import new_surface_region_id

        sem_id = new_surface_region_id()
        self.facade.register(
            "CFD.ENCLOSURE.BOX",
            lambda ctx: ctx.impacts.append(SemanticImpact(sem_id=sem_id, effect="unmapped")),
        )
        result = self.facade.execute(self._command("CFD.ENCLOSURE.BOX"))
        self.assertIs(result.status, LifecycleState.REQUIRES_REVIEW)
        self.assertIn(f"region(s) {sem_id} could not be mapped", result.message)


class TestOpenReview(_FacadeFixture):
    """BUG-020: a review one command opened failed every later command."""

    def setUp(self):
        super().setUp()

        def clash(ctx):
            for _ in range(2):
                self.regions.add_region(SemanticRegion(
                    sem_id=new_surface_region_id(),
                    names=NameTriple.from_display("Wall"),
                    role=SemanticRole.WALL,
                    intent=PublishIntent.PUBLISH_AS_SURFACE,
                ))

        self.facade.register("CFD.ENCLOSURE.BOX", clash)
        opened = self.facade.execute(self._command("CFD.ENCLOSURE.BOX"))
        self.assertIs(opened.status, LifecycleState.REQUIRES_REVIEW)
        self.assertNotIn("pre-date", opened.message)

    def test_a_display_only_command_commits_and_names_the_open_review(self):
        self.facade.register("CAD.VISIBILITY.SET", lambda ctx: None)
        result = self.facade.execute(self._command("CAD.VISIBILITY.SET", params={"objects": ["Box"]}))
        self.assertIs(result.status, LifecycleState.COMMITTED)
        self.assertTrue(any("NAME.DUPLICATE_EXPORT" in w and "open review" in w
                            for w in result.warnings), result.warnings)
        # The revision itself is still not publishable.
        self.assertIs(self.graph.get(result.new_revision).validation_status,
                      ArtifactStatus.REQUIRES_REVIEW)

    def test_another_command_says_the_findings_pre_date_it(self):
        result = self.facade.execute(self._command())
        self.assertIs(result.status, LifecycleState.REQUIRES_REVIEW)
        self.assertIn("all of them pre-date this command", result.message)
        self.assertIn("NAME.DUPLICATE_EXPORT", result.message)

    def test_modified_lists_each_entity_once(self):
        def twice(ctx):
            ctx.modified.extend([EntityRef("object", "Box"), EntityRef("object", "Box")])

        self.facade.register("CAD.PRIMITIVE.CREATE", twice)
        result = self.facade.execute(self._command())
        self.assertEqual(result.modified, [EntityRef("object", "Box")])


class TestFacadeJournal(_FacadeFixture):
    """21.1 / 16.1: every mutation is recorded."""

    def test_success_is_journaled(self):
        result = self.facade.execute(self._command())
        entry = next(e for e in self.journal if e.entry_id == result.journal_entry)
        self.assertEqual(entry.command_id, "CAD.PRIMITIVE.CREATE")
        self.assertEqual(entry.actor, "user")
        self.assertIs(entry.mutation_class, MutationClass.GOVERNED)

    def test_failure_is_journaled(self):
        """A log that records only successes is not an audit trail."""
        self.facade.execute(self._command(expected_revision=self.graph.root))
        self.facade.execute(self._command("CAD.LOFT"))
        statuses = {e.status for e in self.journal}
        self.assertIn("FAILED", statuses)

    def test_facade_mutations_are_governed(self):
        self.facade.execute(self._command())
        self.assertFalse(self.journal.has_ungoverned_mutations)


class TestDependencyPropagation(unittest.TestCase):
    """3.11 / 14.5: stale-state propagation."""

    def setUp(self):
        self.state = DependencyState()
        for artifact in Artifact:
            self.state.mark_current(artifact)

    def test_display_rename_leaves_geometry_current(self):
        """14.5: a display-name change updates UI and reports only."""
        self.state.apply(IMPACT_DISPLAY_RENAME)
        self.assertTrue(self.state.is_current(Artifact.EVALUATED_GEOMETRY))
        self.assertTrue(self.state.is_current(Artifact.MESH_REVISION))
        self.assertFalse(self.state.is_current(Artifact.REPORT_REVISION))

    def test_export_rename_skips_geometry_recompute(self):
        """14.5: an export-name change requires no geometric recomputation."""
        self.state.apply(IMPACT_EXPORT_RENAME)
        self.assertTrue(self.state.is_current(Artifact.EVALUATED_GEOMETRY))
        self.assertTrue(self.state.is_current(Artifact.SEMANTIC_MEMBERSHIPS))
        self.assertFalse(self.state.is_current(Artifact.GEOMETRY_PUBLICATION))
        self.assertFalse(self.state.is_current(Artifact.MESH_REVISION))

    def test_face_offset_invalidates_everything_downstream(self):
        self.state.apply(IMPACT_FACE_OFFSET)
        for artifact in Artifact:
            with self.subTest(artifact=artifact):
                self.assertFalse(self.state.is_current(artifact))

    def test_mesh_refinement_leaves_geometry_current(self):
        """14.5: FoamCAD geometry stays CURRENT; mesh and downstream do not."""
        self.state.apply(IMPACT_MESH_REFINEMENT)
        self.assertTrue(self.state.is_current(Artifact.EVALUATED_GEOMETRY))
        self.assertTrue(self.state.is_current(Artifact.GEOMETRY_PUBLICATION))
        self.assertFalse(self.state.is_current(Artifact.MESH_REVISION))
        self.assertFalse(self.state.is_current(Artifact.RESULT_REVISION))

    def test_bc_value_leaves_geometry_and_mesh_current(self):
        """14.5: geometry and mesh stay current; results and reports do not."""
        self.state.apply(IMPACT_BC_VALUE)
        self.assertTrue(self.state.is_current(Artifact.GEOMETRY_PUBLICATION))
        self.assertTrue(self.state.is_current(Artifact.MESH_REVISION))
        self.assertFalse(self.state.is_current(Artifact.RESULT_REVISION))
        self.assertFalse(self.state.is_current(Artifact.REPORT_REVISION))

    def test_invalidation_is_forward_only(self):
        self.state.invalidate_from(Artifact.MESH_REVISION)
        self.assertTrue(self.state.is_current(Artifact.EVALUATED_GEOMETRY))
        self.assertFalse(self.state.is_current(Artifact.SOLVER_CASE_REVISION))

    def test_unknown_impact_invalidates_everything(self):
        """3.14: conservative broad invalidation is the sanctioned fallback."""
        self.state.apply(ImpactDeclaration.everything())
        self.assertEqual(len(self.state.stale_artifacts()), len(Artifact))

    def test_publishable_requires_current_prefix(self):
        self.assertTrue(self.state.is_publishable)
        self.state.invalidate_from(Artifact.SEMANTIC_MEMBERSHIPS)
        self.assertFalse(self.state.is_publishable)


class TestObserver(unittest.TestCase):
    """Contract B: native and external mutation."""

    def setUp(self):
        self.journal = OperationJournal()
        self.graph = RevisionGraph(software=STAMP)
        self.observer = DocumentChangeObserver(
            journal=self.journal, policy=default_policy()
        )

    def _snapshot(self, **objects) -> DocumentSnapshot:
        snap = DocumentSnapshot()
        for name, shape in objects.items():
            snap.add(
                ObjectSnapshot.of(name, "Part::Feature", shape_bytes=shape.encode())
            )
        return snap

    def test_shape_change_detected(self):
        self.observer.set_baseline(self._snapshot(Box="v1"))
        changes = self.observer.observe(
            self._snapshot(Box="v2"), revision=self.graph.head
        )
        self.assertEqual(len(changes), 1)
        self.assertIs(changes[0].change_type, ChangeType.SHAPE_CHANGED)

    def test_creation_and_deletion_detected(self):
        self.observer.set_baseline(self._snapshot(Box="v1"))
        changes = self.observer.observe(
            self._snapshot(Cylinder="v1"), revision=self.graph.head
        )
        types = {c.change_type for c in changes}
        self.assertEqual(
            types, {ChangeType.OBJECT_CREATED, ChangeType.OBJECT_DELETED}
        )

    def test_no_change_is_no_event(self):
        self.observer.set_baseline(self._snapshot(Box="v1"))
        self.assertEqual(
            self.observer.observe(self._snapshot(Box="v1"), revision=self.graph.head),
            [],
        )

    def test_native_change_is_journaled_and_invalidates(self):
        """3.5 class 2: observed native mutation."""
        self.observer.set_baseline(self._snapshot(Box="v1"))
        for artifact in Artifact:
            self.observer.dependencies.mark_current(artifact)

        self.observer.observe(self._snapshot(Box="v2"), revision=self.graph.head)

        self.assertTrue(self.journal.has_ungoverned_mutations)
        entry = next(iter(self.journal))
        self.assertIs(entry.mutation_class, MutationClass.OBSERVED_NATIVE)
        self.assertFalse(self.observer.dependencies.is_publishable)

    def test_unknown_extension_makes_mutation_external(self):
        """3.5 class 3 / 21.4."""
        policy = resolve(BuildProfile.FULL, OperatingMode.ADVANCED)
        policy.register(Extension("mystery", "1.0", ExtensionTrust.UNKNOWN))
        observer = DocumentChangeObserver(journal=self.journal, policy=policy)

        observer.set_baseline(self._snapshot(Box="v1"))
        observer.observe(self._snapshot(Box="v2"), revision=self.graph.head)

        self.assertTrue(self.journal.has_external_mutations)
        needs_cert, reason = observer.requires_certification()
        self.assertTrue(needs_cert)
        self.assertIn("full certification", reason)

    def test_placement_change_detected(self):
        before = DocumentSnapshot()
        before.add(ObjectSnapshot.of("Box", "Part::Box", placement=(0, 0, 0)))
        after = DocumentSnapshot()
        after.add(ObjectSnapshot.of("Box", "Part::Box", placement=(10, 0, 0)))
        self.assertIs(
            diff(before, after)[0].change_type, ChangeType.PLACEMENT_CHANGED
        )

    def test_type_change_is_source_replacement(self):
        before = DocumentSnapshot()
        before.add(ObjectSnapshot.of("Part", "Part::Box"))
        after = DocumentSnapshot()
        after.add(ObjectSnapshot.of("Part", "Part::Cylinder"))
        change = diff(before, after)[0]
        self.assertIs(change.change_type, ChangeType.SOURCE_REPLACED)

    def test_first_observation_sets_baseline(self):
        observer = DocumentChangeObserver(
            journal=self.journal, policy=default_policy()
        )
        self.assertEqual(
            observer.observe(self._snapshot(Box="v1"), revision=self.graph.head), []
        )


# ===========================================================================
# Neighbour capture: the raw material for reconciliation's rung 8
#
# `_with_neighbors` is where adjacency is read off the shape, and the only
# place OCCT's per-session edge hash codes are allowed to be believed. It reads
# nothing but `.edge_hashes`, so it is tested on stubs and needs no kernel.
# ===========================================================================


class _Face:
    """Just enough FaceInfo for neighbour resolution."""

    def __init__(self, reference, edge_hashes):
        self.reference = reference
        self.edge_hashes = frozenset(edge_hashes)


def _sig(area):
    return GeometricSignature(
        surface_type=SurfaceType.PLANE, area=area, centroid=(area, 0, 0)
    )


class TestNeighbourCapture(unittest.TestCase):
    def setUp(self):
        # A strip: F1 -- F2 -- F3. F1 and F3 do not touch.
        self.infos = [
            _Face("Face1", {10}),
            _Face("Face2", {10, 20}),
            _Face("Face3", {20}),
        ]
        self.built = [_sig(1.0), _sig(2.0), _sig(3.0)]
        self.out = Facade._with_neighbors(self.infos, self.built)

    def test_a_shared_edge_makes_two_faces_neighbours(self):
        self.assertEqual(self.out[0].neighbor_hashes, (signature_hash(self.built[1]),))

    def test_a_face_between_two_others_has_both(self):
        self.assertEqual(
            self.out[1].neighbor_hashes,
            tuple(sorted((signature_hash(self.built[0]), signature_hash(self.built[2])))),
        )

    def test_faces_that_share_no_edge_are_not_neighbours(self):
        self.assertNotIn(signature_hash(self.built[2]), self.out[0].neighbor_hashes)

    def test_a_face_is_not_its_own_neighbour(self):
        for index, signature in enumerate(self.out):
            self.assertNotIn(signature_hash(self.built[index]), signature.neighbor_hashes)

    def test_neighbours_are_sorted(self):
        """The tuple is persisted and compared. Set iteration order must not
        reach a stored artefact, or a reopened document reconciles differently
        from the one that was saved."""
        for signature in self.out:
            self.assertEqual(
                list(signature.neighbor_hashes), sorted(signature.neighbor_hashes)
            )

    def test_the_rest_of_the_signature_is_untouched(self):
        for original, updated in zip(self.built, self.out):
            self.assertEqual(updated.area, original.area)
            self.assertEqual(updated.centroid, original.centroid)

    def test_a_lone_face_has_no_neighbours(self):
        out = Facade._with_neighbors([_Face("Face1", {1})], [_sig(1.0)])
        self.assertEqual(out[0].neighbor_hashes, ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
