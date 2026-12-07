# SPDX-License-Identifier: LGPL-2.1-or-later
"""Agent and headless automation (FC10, §15.4-§15.7).

Two things worth reading here.

`TestProposeIsTheRealThing` — the agent protocol is propose-then-confirm, and
the proposal is a dry run through the *same* Facade the execution uses. A
proposal that could pass where the execution would fail is not a proposal; it
is a guess with a nicer name. So the tests check that a proposal refuses what
the execution would refuse, and that it commits nothing.

`TestAtomicityIsReported` — §15.7 asks for "atomic commit or discard" and FC10
does not deliver it. A job of Facade commands cannot be wrapped in one
transaction, because each command commits and advances the head. The tests
therefore pin the *honest* behaviour: a failed job stops, reports exactly which
steps landed, and `atomic` says False rather than pretending.

Runs without FoamCAD: a job is command envelopes, and deciding whether one is
safe needs no kernel.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import JobError, JobManager, JobStep, discover, summary, view  # noqa: E402
from foamcad.capability import (  # noqa: E402
    BuildProfile,
    CapabilityRegistry,
    OperatingMode,
    default_policy,
    resolve,
)
from foamcad.facade import (  # noqa: E402
    Actor,
    CancellationToken,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def _registry():
    return CapabilityRegistry.from_csv()


# ===========================================================================
# §15.6 discovery
# ===========================================================================


class TestDiscovery(unittest.TestCase):
    def setUp(self):
        self.registry = _registry()

    def test_it_reports_every_operation(self):
        self.assertEqual(len(discover(self.registry, default_policy())), len(self.registry))

    def test_a_worker_build_hides_gui_only_operations(self):
        """§19.5: a Worker has no GUI. An agent that read 'available' from the
        matrix alone would propose a sketch edit to a headless job and find out
        at execution."""
        worker = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        standard = default_policy()

        gui_only = [
            v.operation_id
            for v in discover(self.registry, standard)
            if v.execution == "gui" and v.available
        ]
        self.assertTrue(gui_only, "the corpus should contain some GUI-only rows")

        in_worker = {v.operation_id: v for v in discover(self.registry, worker)}
        for operation in gui_only:
            self.assertFalse(
                in_worker[operation].available,
                f"{operation} is GUI-only but reported available in a Worker",
            )
            self.assertIn("Worker", in_worker[operation].reason)

    def test_headless_operations_survive_a_worker_build(self):
        worker = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        views = [v for v in discover(self.registry, worker) if v.available]
        self.assertTrue(views)
        self.assertTrue(all(v.execution in ("headless", "both") for v in views))

    def test_an_unregistered_operation_reports_unavailable_not_certified(self):
        """The honest failure mode ADR-FC6-001 relies on: the matrix says what
        should exist, the Facade says what does, and the difference must not be
        discovered at run time."""
        views = discover(self.registry, default_policy(), bound={"CAD.PAD"})
        by_id = {v.operation_id: v for v in views}
        self.assertTrue(by_id["CAD.PAD"].available)
        self.assertFalse(by_id["CAD.POCKET"].available)
        self.assertIn("not registered", by_id["CAD.POCKET"].reason)

    def test_automation_safe_only_filters(self):
        views = discover(self.registry, default_policy(), automation_safe_only=True)
        self.assertTrue(views)
        self.assertTrue(all(v.automation_safe and v.available for v in views))

    def test_a_family_filter(self):
        views = discover(self.registry, default_policy(), family="semantics")
        self.assertTrue(views)
        self.assertTrue(all(v.family == "semantics" for v in views))

    def test_discovery_is_sorted(self):
        views = discover(self.registry, default_policy())
        self.assertEqual([v.operation_id for v in views], sorted(v.operation_id for v in views))

    def test_summary_counts(self):
        counts = summary(discover(self.registry, default_policy()))
        self.assertEqual(counts["total"], len(self.registry))
        self.assertGreaterEqual(counts["available"], counts["automation_safe"])


# ===========================================================================
# §15.5 and §15.7: jobs
# ===========================================================================


class _Job(unittest.TestCase):
    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=_registry(),
            journal=OperationJournal(),
        )
        register_naming(self.facade)
        register_param(self.facade)
        self.jobs = JobManager(self.facade)

    def steps(self):
        return [
            JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
            JobStep("SEM.SURFACE.CREATE", {"name": "Outlet", "role": "outlet"}),
        ]


class TestProposeIsTheRealThing(_Job):
    """§15.5: an agent proposes, a human confirms."""

    def test_a_proposal_commits_nothing(self):
        head = self.graph.head
        result = self.jobs.propose(self.steps())
        self.assertEqual(self.graph.head, head)
        self.assertFalse(result.committed)

    def test_a_proposal_reports_every_step(self):
        result = self.jobs.propose(self.steps())
        self.assertEqual(len(result.steps), 2)
        self.assertEqual(
            [s.command_id for s in result.steps],
            ["SEM.SURFACE.CREATE", "SEM.SURFACE.CREATE"],
        )

    def test_a_proposal_refuses_what_execution_would_refuse(self):
        """The property that makes a proposal worth anything. If a dry run
        could pass where the real thing fails, confirming it means nothing."""
        bad = [JobStep("SEM.SURFACE.CREATE", {"name": "Bad", "role": "not_a_role"})]
        proposed = self.jobs.propose(bad)
        self.assertFalse(proposed.steps[0].committed)

        executed = self.jobs.run(bad)
        self.assertFalse(executed.steps[0].committed)

    def test_an_unknown_operation_is_refused_in_a_proposal(self):
        result = self.jobs.propose([JobStep("SEM.NOPE", {})])
        self.assertFalse(result.steps[0].committed)

    def test_an_empty_job_is_refused(self):
        with self.assertRaises(JobError):
            self.jobs.propose([])


class TestBatchExecution(_Job):
    def test_a_clean_job_commits_every_step(self):
        result = self.jobs.run(self.steps())
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(len(result.committed), 2)
        self.assertNotEqual(result.final_head, result.started_head)

    def test_progress_is_reported_per_step(self):
        seen = []
        self.jobs.run(self.steps(), on_progress=lambda i, n, c: seen.append((i, n, c)))
        self.assertEqual([(1, 2, "SEM.SURFACE.CREATE"), (2, 2, "SEM.SURFACE.CREATE")], seen)

    def test_a_job_stops_at_the_first_failure(self):
        """§20.4: a job whose step 2 needed review must not run step 3 against
        a model it did not expect."""
        steps = [
            JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
            JobStep("SEM.SURFACE.CREATE", {"name": "Bad", "role": "not_a_role"}),
            JobStep("SEM.SURFACE.CREATE", {"name": "Never", "role": "wall"}),
        ]
        result = self.jobs.run(steps)
        # PLAN-022 R4: step 3 is reported, as skipped (never run), after the failed step 2.
        self.assertEqual(len(result.steps), 3)
        self.assertEqual([s.committed for s in result.steps], [True, False, False])
        self.assertNotEqual(result.steps[1].status, "skipped")
        self.assertEqual(result.steps[2].status, "skipped")
        self.assertEqual(len(result.failed), 1)
        self.assertFalse(result.ok)
        self.assertIsNone(self.regions.find_by_export_name("never"))

    def test_a_raising_handler_is_a_failed_step_not_a_crashed_job(self):
        result = self.jobs.run([JobStep("PARAM.SET", {"parameter": "nope", "value": Quantity(1.0, "mm")})])
        self.assertEqual(len(result.steps), 1)
        self.assertFalse(result.steps[0].committed)


class TestCancellation(_Job):
    """§15.7: safe cancellation."""

    def test_a_cancelled_job_stops_between_steps(self):
        token = CancellationToken()
        token.cancel()
        result = self.jobs.run(self.steps(), token=token)
        self.assertTrue(result.cancelled)
        self.assertFalse(result.steps)
        self.assertEqual(result.final_head, result.started_head)

    def test_cancelling_during_a_step_cancels_that_step_cleanly(self):
        """Cancellation is honoured at two levels, and this is the inner one.

        The job hands its token to every Command, so a token cancelled while a
        command is running is seen by the *Facade*, which cancels it and rolls
        its revision back (§16.5). The job's own between-steps check never
        fires here -- there is no gap between steps to catch it in.

        That is the safer of the two: the command is unwound by the code that
        started it, rather than abandoned by a caller who then has to guess
        whether it landed.
        """
        token = CancellationToken()

        def cancel_during_first(index, _total, _command):
            if index == 1:
                token.cancel()

        result = self.jobs.run(self.steps(), token=token, on_progress=cancel_during_first)
        # PLAN-022 R4: the step after the cancelled one is reported, as skipped (never run).
        self.assertEqual(len(result.steps), 2)
        self.assertEqual(result.steps[0].status, "CANCELLED")
        self.assertEqual(result.steps[1].status, "skipped")
        self.assertEqual(len(result.failed), 1)
        self.assertFalse(result.committed)
        self.assertEqual(result.final_head, result.started_head)


class TestAtomicityIsReported(_Job):
    """§15.7 asks for "atomic commit or discard". FC10 does not deliver it.

    These tests pin the honest behaviour rather than the requirement. A
    property that claimed atomicity while producing partial jobs would be worse
    than the gap: a caller would trust it.
    """

    def test_a_clean_job_is_atomic(self):
        self.assertTrue(self.jobs.run(self.steps()).atomic)

    def test_a_job_failing_on_the_first_step_is_atomic(self):
        """Nothing committed, so nothing to roll back."""
        result = self.jobs.run([JobStep("SEM.SURFACE.CREATE", {"name": "X", "role": "bad"})])
        self.assertTrue(result.atomic)
        self.assertFalse(result.committed)

    def test_a_partial_job_is_reported_as_not_atomic(self):
        """Default mode keeps the honest partial behaviour: step 1 committed,
        step 2 did not, and the job says so instead of implying otherwise."""
        steps = [
            JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
            JobStep("SEM.SURFACE.CREATE", {"name": "Bad", "role": "not_a_role"}),
        ]
        result = self.jobs.run(steps)
        self.assertFalse(result.atomic)
        self.assertEqual(len(result.committed), 1)
        self.assertEqual(len(result.failed), 1)
        # And the caller is told exactly what landed.
        self.assertEqual(result.committed[0].command_id, "SEM.SURFACE.CREATE")
        self.assertTrue(result.committed[0].revision)


class TestAtomicDiscard(_Job):
    """§15.7's other half, delivered: run(atomic=True) discards on failure.

    The FC10 audit recorded job-level atomicity as not delivered; these pin
    the delivery. The committed steps' semantic effects are undone, the head
    is rewound to where the job started, and the abandoned revisions drop to
    INVALID (§3.11) rather than lingering as current-looking history.
    """

    def failing_steps(self):
        return [
            JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
            JobStep("SEM.SURFACE.CREATE", {"name": "Bad", "role": "not_a_role"}),
        ]

    def test_a_failed_atomic_job_discards_everything(self):
        head = self.graph.head
        result = self.jobs.run(self.failing_steps(), atomic=True)
        self.assertFalse(result.ok)
        self.assertTrue(result.rolled_back)
        self.assertTrue(result.atomic)
        self.assertEqual(self.graph.head, head)
        self.assertEqual(len(self.regions.regions), 0)

    def test_the_abandoned_revisions_are_invalid_not_current(self):
        from foamcad.revision import ArtifactStatus  # noqa: PLC0415

        head = self.graph.head
        result = self.jobs.run(self.failing_steps(), atomic=True)
        abandoned = [s.revision for s in result.committed if s.revision]
        self.assertTrue(abandoned)
        for rev_text in abandoned:
            revision = next(
                r
                for r in self.graph.to_dict()["revisions"]
                if r["rev_id"] == rev_text
            )
            self.assertEqual(revision["validation_status"], "INVALID")
        self.assertEqual(self.graph.head, head)

    def test_a_clean_atomic_job_commits_normally(self):
        result = self.jobs.run(self.steps(), atomic=True)
        self.assertTrue(result.ok)
        self.assertFalse(result.rolled_back)
        self.assertEqual(len(self.regions.regions), 2)

    def test_atomic_is_refused_on_a_document_that_cannot_undo(self):
        """A promise the mode cannot keep must not be accepted."""

        class _NoUndoDocument:
            Name = "doc"
            Objects = []

        facade = Facade(
            graph=RevisionGraph(root_actor="user"),
            regions=RegionTable(),
            capabilities=_registry(),
            journal=OperationJournal(),
            document=_NoUndoDocument(),
        )
        register_naming(facade)
        with self.assertRaises(JobError):
            JobManager(facade).run(self.steps(), atomic=True)


class TestDiagnosticBundles(_Job):
    """§15.7: a failed job leaves evidence a human can carry."""

    def test_a_failed_job_writes_a_bundle(self):
        import json  # noqa: PLC0415
        import tempfile  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        target = tempfile.mkdtemp(prefix="foamcad_bundle_")
        result = self.jobs.run(
            [
                JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
                JobStep("SEM.SURFACE.CREATE", {"name": "Bad", "role": "not_a_role"}),
            ],
            job_id="j1",
            bundle_dir=target,
        )
        self.assertTrue(result.bundle)
        bundle = Path(result.bundle)
        for name in ("job.json", "result.json", "journal-tail.json", "semantic-state.json"):
            self.assertTrue((bundle / name).exists(), name)

        recorded = json.loads((bundle / "result.json").read_text(encoding="utf-8"))
        self.assertFalse(recorded["ok"])
        self.assertEqual(recorded["failed"], 1)
        journal_tail = json.loads(
            (bundle / "journal-tail.json").read_text(encoding="utf-8")
        )
        self.assertTrue(journal_tail, "the journal tail must not be empty")

    def test_a_successful_job_writes_no_bundle(self):
        import tempfile  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        target = tempfile.mkdtemp(prefix="foamcad_bundle_")
        result = self.jobs.run(self.steps(), bundle_dir=target)
        self.assertTrue(result.ok)
        self.assertEqual(result.bundle, "")
        self.assertFalse(list(Path(target).iterdir()))


class TestNoArbitraryPython(_Job):
    """FC10 exit criterion 3: arbitrary script execution is not required.

    A job is data -- command IDs and parameters. There is no step type that
    takes code, which is the only way §15.5's "production automation should not
    expose unrestricted Python execution" can be true of the automation surface
    itself rather than of a setting.
    """

    def test_a_step_carries_no_executable(self):
        step = JobStep("SEM.SURFACE.CREATE", {"name": "Inlet"})
        self.assertEqual(
            set(step.to_dict()), {"command_id", "params", "confirmed", "note", "schema_version", "step_id"}
        )

    def test_a_whole_naming_workflow_runs_as_data(self):
        result = self.jobs.run(
            [
                JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
                JobStep("SEM.VOLUME.CREATE", {"name": "Air", "role": "fluid_volume"}),
                JobStep("SEM.DETECT_OVERLAP", {}),
                JobStep("SEM.VALIDATE", {"require_fluid_volume": False}),
            ]
        )
        self.assertTrue(result.ok, result.to_dict())


class TestRollbackFailure(unittest.TestCase):
    def test_failed_undo_does_not_rewind_semantics_or_claim_atomicity(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from foamcad.agent.job import JobResult, StepOutcome

        graph = Mock(head="after")
        facade = SimpleNamespace(document=Mock(), _graph=graph)
        facade.document.undo.side_effect = RuntimeError("undo unavailable")
        manager = JobManager(facade)
        manager._restore_semantics = Mock()
        result = JobResult(steps=[
            StepOutcome(1, "CAD.PAD", "COMMITTED", True, revision="after"),
            StepOutcome(2, "CAD.CUT", "error", False),
        ])
        manager._discard_committed(result, (), "before")
        self.assertFalse(result.rolled_back)
        self.assertFalse(result.atomic)
        manager._restore_semantics.assert_not_called()
        graph.rewind.assert_not_called()
        self.assertIn("Rollback incomplete", result.steps[-1].warnings[0])

    def test_artifact_payload_survives_serialization(self):
        from foamcad.agent.job import StepOutcome
        outcome = StepOutcome(1, "CAD.PAD", "COMMITTED", True,
                              artifacts=[{"kind": "preview", "payload": {"volume": 42}}])
        result = outcome.to_dict()
        self.assertEqual(result["artifacts"][0]["payload"]["volume"], 42)
        result["artifacts"][0]["payload"]["volume"] = 0
        self.assertEqual(outcome.artifact("preview")["volume"], 42)


if __name__ == "__main__":
    unittest.main(verbosity=2)
