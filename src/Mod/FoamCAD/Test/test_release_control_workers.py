# SPDX-License-Identifier: LGPL-2.1-or-later
"""Closure worker matching, custody, metrics, and reconciliation tests."""

from __future__ import annotations

import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

import sys

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.release.control import (  # noqa: E402
    CampaignSpec,
    ControlError,
    RetryPolicy,
    TaskSpec,
    TaskState,
    attach_receipt,
    create_snapshot,
    fail_task,
    lease,
    start,
)
from foamcad.release.control_metrics import (  # noqa: E402
    attempt_metrics,
    campaign_metrics,
    event_metrics,
)
from foamcad.release.control_reconcile import (  # noqa: E402
    changed_task_overlap,
    delta,
    receipt_overlap,
    reconcile,
)
from foamcad.release.control_worker import (  # noqa: E402
    WorkerHeartbeat,
    WorkerIdentity,
    WorkerPolicy,
    WorkerState,
    WorkspaceCustodian,
    compatible_tasks,
    evaluate_worker,
)


REVISION = "b0434f78d14a08dc567af825e812019e81883dbf"
SHA_A = "a" * 64
SHA_B = "b" * 64
T0 = 1_800_000_000_000_000_000


def spec() -> CampaignSpec:
    return CampaignSpec(
        "campaign",
        "candidate",
        REVISION,
        SHA_A,
        (
            TaskSpec("local", "Local", "baseline", "A", capabilities=("git",), retry=RetryPolicy(2, True, True)),
            TaskSpec("external", "External", "profiles", "A", dependencies=("local",), required_formats=("foamcad.profile-attestation",), capabilities=("cmake",), external=True, retry=RetryPolicy(2, True, True)),
            TaskSpec("manual", "Manual", "promotion", "I", dependencies=("external",), required_formats=("foamcad.release-approval",), authorities=("release",), capabilities=("approval",), external=True, manual=True, retry=RetryPolicy(2, True, True)),
        ),
        T0,
    )


def worker(root: Path, *, external: bool = True, clean_boot: bool = True, capabilities=("git", "cmake", "approval")) -> WorkerIdentity:
    return WorkerIdentity(
        "worker-one",
        "host-one",
        SHA_A,
        "Windows",
        "x64",
        tuple(capabilities),
        (("python", SHA_B),),
        str(root.resolve()),
        clean_boot,
        external,
        T0,
    )


def heartbeat(identity: WorkerIdentity, *, state: WorkerState = WorkerState.AVAILABLE, now_ns: int = T0 + 10, free=10 * 1024**3, load=10.0, active="") -> WorkerHeartbeat:
    return WorkerHeartbeat(identity.worker_id, identity.identity_sha256, state, active, free, load, now_ns)


class WorkerIdentityTests(unittest.TestCase):
    def test_relative_workspace_rejected(self):
        with self.assertRaises(ControlError):
            WorkerIdentity("worker", "host", SHA_A, "Windows", "x64", (), (), "relative", True, False, T0)

    def test_duplicate_capabilities_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(Exception):
                worker(Path(temporary), capabilities=("git", "git"))

    def test_bad_tool_digest_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(Exception):
                WorkerIdentity("worker", "host", SHA_A, "Windows", "x64", (), (("python", "bad"),), str(Path(temporary).resolve()), True, False, T0)

    def test_busy_requires_lease(self):
        with tempfile.TemporaryDirectory() as temporary:
            identity = worker(Path(temporary))
            with self.assertRaises(ControlError):
                heartbeat(identity, state=WorkerState.BUSY)

    def test_available_refuses_lease(self):
        with tempfile.TemporaryDirectory() as temporary:
            identity = worker(Path(temporary))
            with self.assertRaises(ControlError):
                heartbeat(identity, state=WorkerState.AVAILABLE, active=SHA_B)


class WorkerEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.identity = worker(Path(self.temporary.name))
        self.policy = WorkerPolicy(heartbeat_ttl_seconds=120, minimum_free_bytes=1024, maximum_load_percent=90)

    def tearDown(self):
        self.temporary.cleanup()

    def test_healthy_worker(self):
        result = evaluate_worker(self.identity, heartbeat(self.identity), self.policy, now_ns=T0 + 20)
        self.assertEqual(result["decision"], "pass")

    def test_identity_change(self):
        beat = replace(heartbeat(self.identity), identity_sha256=SHA_B)
        self.assertEqual(evaluate_worker(self.identity, beat, self.policy, now_ns=T0 + 20)["decision"], "fail")

    def test_stale_heartbeat(self):
        beat = heartbeat(self.identity, now_ns=T0)
        result = evaluate_worker(self.identity, beat, self.policy, now_ns=T0 + 121 * 1_000_000_000)
        self.assertEqual(result["decision"], "incomplete")

    def test_future_heartbeat(self):
        beat = heartbeat(self.identity, now_ns=T0 + 100)
        self.assertEqual(evaluate_worker(self.identity, beat, self.policy, now_ns=T0 + 10)["decision"], "fail")

    def test_low_disk(self):
        beat = heartbeat(self.identity, free=1)
        self.assertEqual(evaluate_worker(self.identity, beat, self.policy, now_ns=T0 + 20)["decision"], "incomplete")

    def test_high_load(self):
        beat = heartbeat(self.identity, load=95)
        self.assertEqual(evaluate_worker(self.identity, beat, self.policy, now_ns=T0 + 20)["decision"], "incomplete")

    def test_quarantine(self):
        beat = heartbeat(self.identity, state=WorkerState.QUARANTINED)
        self.assertEqual(evaluate_worker(self.identity, beat, self.policy, now_ns=T0 + 20)["decision"], "fail")

    def test_platform_policy(self):
        identity = replace(self.identity, platform="UnknownOS")
        beat = heartbeat(identity)
        self.assertEqual(evaluate_worker(identity, beat, self.policy, now_ns=T0 + 20)["decision"], "fail")


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.spec = spec()
        self.snapshot = create_snapshot(self.spec, now_ns=T0)

    def tearDown(self):
        self.temporary.cleanup()

    def test_matches_ready_local_task(self):
        identity = worker(Path(self.temporary.name))
        matches = compatible_tasks(self.spec, self.snapshot, identity, heartbeat(identity), now_ns=T0 + 20)
        self.assertEqual([item["task_id"] for item in matches], ["local"])

    def test_missing_capability(self):
        identity = worker(Path(self.temporary.name), capabilities=("cmake",))
        self.assertEqual(compatible_tasks(self.spec, self.snapshot, identity, heartbeat(identity), now_ns=T0 + 20), ())

    def test_local_worker_cannot_run_external(self):
        identity = worker(Path(self.temporary.name), external=False)
        record = self.snapshot.record("local")
        records = tuple(replace(record, state=TaskState.PASSED) if item.task_id == "local" else item for item in self.snapshot.records)
        snapshot = replace(self.snapshot, records=records)
        snapshot = __import__("foamcad.release.control", fromlist=["refresh"]).refresh(self.spec, snapshot, now_ns=T0 + 30)
        self.assertEqual(compatible_tasks(self.spec, snapshot, identity, heartbeat(identity, now_ns=T0 + 30), now_ns=T0 + 31), ())

    def test_dirty_boot_cannot_run_external(self):
        identity = worker(Path(self.temporary.name), clean_boot=False)
        record = self.snapshot.record("local")
        records = tuple(replace(record, state=TaskState.PASSED) if item.task_id == "local" else item for item in self.snapshot.records)
        snapshot = replace(self.snapshot, records=records)
        snapshot = __import__("foamcad.release.control", fromlist=["refresh"]).refresh(self.spec, snapshot, now_ns=T0 + 30)
        self.assertEqual(compatible_tasks(self.spec, snapshot, identity, heartbeat(identity, now_ns=T0 + 30), now_ns=T0 + 31), ())

    def test_offline_worker_has_no_matches(self):
        identity = worker(Path(self.temporary.name))
        beat = heartbeat(identity, state=WorkerState.OFFLINE)
        self.assertEqual(compatible_tasks(self.spec, self.snapshot, identity, beat, now_ns=T0 + 20), ())


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.identity = worker(Path(self.temporary.name) / "workspaces")
        self.custodian = WorkspaceCustodian(self.identity)

    def tearDown(self):
        self.temporary.cleanup()

    def test_allocate_layout(self):
        path = self.custodian.allocate(SHA_A)
        for name in ("input", "work", "output", "logs"):
            self.assertTrue((path / name).is_dir())
        self.assertEqual(self.custodian.locate(SHA_A), path)

    def test_duplicate_allocate(self):
        self.custodian.allocate(SHA_A)
        with self.assertRaises(ControlError):
            self.custodian.allocate(SHA_A)

    def test_successful_finish(self):
        self.custodian.allocate(SHA_A)
        target = self.custodian.finish(SHA_A, successful=True)
        self.assertEqual(target.parent.name, "completed")

    def test_failure_quarantined(self):
        self.custodian.allocate(SHA_A)
        target = self.custodian.finish(SHA_A, successful=False, reason="failed")
        self.assertEqual(target.parent.name, "quarantine")

    def test_marker_tamper(self):
        path = self.custodian.allocate(SHA_A)
        (path / "LEASE").write_text(SHA_B, "ascii")
        with self.assertRaises(ControlError):
            self.custodian.locate(SHA_A)

    def test_inventory(self):
        path = self.custodian.allocate(SHA_A)
        (path / "output/result").write_bytes(b"result")
        result = self.custodian.inventory()
        self.assertEqual(result["decision"], "pass")
        self.assertEqual(len(result["records"]), 1)


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.spec = spec()
        self.base = create_snapshot(self.spec, now_ns=T0)

    def branch_with_state(self, task_id: str, state: TaskState, generation: int):
        records = tuple(replace(item, state=state, detail=state.value, updated_ns=T0 + generation) if item.task_id == task_id else item for item in self.base.records)
        return replace(self.base, generation=generation, records=records, updated_ns=T0 + generation)

    def test_delta(self):
        target = self.branch_with_state("local", TaskState.PASSED, self.base.generation + 1)
        result = delta(self.spec, self.base, target)
        self.assertEqual(result.changed_tasks, ("local",))

    def test_disjoint_merge(self):
        left = self.branch_with_state("local", TaskState.PASSED, self.base.generation + 1)
        right = self.branch_with_state("manual", TaskState.BLOCKED, self.base.generation + 1)
        result = reconcile(self.spec, self.base, left, right, actor="release", now_ns=T0 + 100)
        self.assertEqual(result["decision"], "pass")
        self.assertEqual(len(result["merged_records"]), 3)

    def test_conflicting_merge(self):
        left = self.branch_with_state("local", TaskState.PASSED, self.base.generation + 1)
        right = self.branch_with_state("local", TaskState.FAILED, self.base.generation + 1)
        result = reconcile(self.spec, self.base, left, right, actor="release", now_ns=T0 + 100)
        self.assertEqual(result["decision"], "fail")
        self.assertEqual(result["conflicts"][0]["kind"], "task")

    def test_active_merge_rejected_as_conflict(self):
        # Constructing an active record without a lease is itself invalid,
        # before reconciliation can accidentally accept it.
        with self.assertRaises(ControlError):
            self.branch_with_state("local", TaskState.LEASED, self.base.generation + 1)

    def test_changed_overlap(self):
        left = self.branch_with_state("local", TaskState.PASSED, self.base.generation + 1)
        right = self.branch_with_state("local", TaskState.FAILED, self.base.generation + 1)
        self.assertEqual(changed_task_overlap(delta(self.spec, self.base, left), delta(self.spec, self.base, right)), ("local",))

    def test_receipt_overlap_empty(self):
        left = self.branch_with_state("local", TaskState.PASSED, self.base.generation + 1)
        right = self.branch_with_state("manual", TaskState.BLOCKED, self.base.generation + 1)
        self.assertEqual(receipt_overlap(delta(self.spec, self.base, left), delta(self.spec, self.base, right)), ())


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.spec = spec()
        self.snapshot = create_snapshot(self.spec, now_ns=T0)

    def test_empty_attempt_metrics(self):
        result = attempt_metrics(self.spec, self.snapshot)
        self.assertEqual(result["attempts"], 0)
        self.assertEqual(result["duration_seconds"]["p95"], 0.0)

    def test_event_metrics(self):
        result = event_metrics(self.snapshot)
        self.assertGreaterEqual(result["events"], 1)
        self.assertEqual(result["counts"]["created"], 1)

    def test_campaign_metrics(self):
        result = campaign_metrics(self.spec, self.snapshot, now_ns=T0 + 100)
        self.assertEqual(result["states"]["ready"], 1)
        self.assertEqual(result["states"]["pending"], 2)
        self.assertEqual(len(result["metrics_sha256"]), 64)

    def test_failed_attempt_metrics(self):
        snapshot = lease(self.spec, self.snapshot, "local", worker_id="worker", worker_environment_sha256=SHA_A, nonce_sha256=SHA_B, worker_capabilities=("git",), now_ns=T0 + 10)
        digest = snapshot.record("local").lease.lease_sha256
        snapshot = start(self.spec, snapshot, "local", digest, actor="worker", now_ns=T0 + 11)
        snapshot = fail_task(self.spec, snapshot, "local", digest, detail="failure", actor="worker", retry=True, now_ns=T0 + 21)
        result = attempt_metrics(self.spec, snapshot)
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["failures"], 1)
        self.assertEqual(result["duration_seconds"]["maximum"], 10 / 1_000_000_000)


if __name__ == "__main__":
    unittest.main()
