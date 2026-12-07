# SPDX-License-Identifier: LGPL-2.1-or-later
"""Production-closure control plane, persistence, policy, and CLI tests."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
ROOT = next(item for item in HERE.parents if (item / "corpus").is_dir() and (item / "src").is_dir())
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.release.control import (  # noqa: E402
    CampaignEvent,
    CampaignSnapshot,
    CampaignSpec,
    ControlError,
    Decision,
    EventKind,
    EvidenceReceipt,
    RetryPolicy,
    TaskRecord,
    TaskSpec,
    TaskState,
    attach_receipt,
    block_task,
    create_snapshot,
    expire_leases,
    fail_task,
    invalidate,
    lease,
    pass_task,
    refresh,
    start,
    summary,
    verify,
)
from foamcad.release.control_codec import (  # noqa: E402
    receipt_from_dict,
    snapshot_from_dict,
    spec_from_dict,
    task_spec_from_dict,
)
from foamcad.release.control_policy import (  # noqa: E402
    ClosurePolicy,
    campaign_spec,
    compiled_policy,
    hardened_v1_tasks,
    policy_inventory,
)
from foamcad.release.control_store import CampaignStore  # noqa: E402
from foamcad.release.schemas import SchemaRegistry  # noqa: E402
from foamcad.release.model import ReleaseDataError  # noqa: E402


SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64
REVISION = "b0434f78d14a08dc567af825e812019e81883dbf"
T0 = 1_800_000_000_000_000_000


def mini_spec(*, external: bool = False, attempts: int = 2) -> CampaignSpec:
    tasks = (
        TaskSpec(
            "freeze",
            "Freeze source",
            "baseline",
            "A",
            required_formats=("foamcad.source-baseline",),
            capabilities=("git",),
            retry=RetryPolicy(attempts, True, True),
        ),
        TaskSpec(
            "build",
            "Build product",
            "profiles",
            "A",
            dependencies=("freeze",),
            required_formats=("foamcad.profile-attestation",),
            capabilities=("cmake", "compiler"),
            external=external,
            timeout_seconds=600,
            retry=RetryPolicy(attempts, True, True),
        ),
        TaskSpec(
            "package",
            "Package product",
            "distribution",
            "I",
            dependencies=("build",),
            required_formats=("foamcad.zip-bundle",),
            capabilities=("zip",),
            retry=RetryPolicy(attempts, False, True),
        ),
    )
    return CampaignSpec("campaign-one", "candidate-one", REVISION, SHA_A, tasks, T0)


def receipt(
    receipt_id: str,
    artifact_format: str,
    *,
    external: bool = False,
    decision: Decision = Decision.PASS,
    verified: bool = True,
    clean_source: bool = True,
    real_environment: bool = True,
    created_ns: int = T0 + 10,
    imported_ns: int = T0 + 20,
    attachment_sha256: str = "",
) -> EvidenceReceipt:
    return EvidenceReceipt(
        receipt_id,
        artifact_format,
        SHA_B,
        "candidate-one",
        REVISION,
        "producer-one",
        "environment-one",
        created_ns,
        imported_ns,
        decision,
        verified,
        external,
        clean_source,
        real_environment,
        attachment_sha256,
    )


def activate(
    spec: CampaignSpec,
    snapshot: CampaignSnapshot,
    task_id: str,
    capabilities: tuple[str, ...],
    *,
    now_ns: int,
) -> tuple[CampaignSnapshot, str]:
    snapshot = lease(
        spec,
        snapshot,
        task_id,
        worker_id="worker-one",
        worker_environment_sha256=SHA_C,
        nonce_sha256=SHA_A,
        worker_capabilities=capabilities,
        now_ns=now_ns,
    )
    digest = snapshot.record(task_id).lease.lease_sha256
    snapshot = start(spec, snapshot, task_id, digest, actor="worker-one", now_ns=now_ns + 1)
    return snapshot, digest


def complete(
    spec: CampaignSpec,
    snapshot: CampaignSnapshot,
    task_id: str,
    artifact_format: str,
    capabilities: tuple[str, ...],
    *,
    now_ns: int,
    external: bool = False,
) -> CampaignSnapshot:
    snapshot, digest = activate(spec, snapshot, task_id, capabilities, now_ns=now_ns)
    item = receipt(f"receipt-{task_id}", artifact_format, external=external, created_ns=now_ns + 2, imported_ns=now_ns + 3)
    snapshot = attach_receipt(spec, snapshot, task_id, item, actor="worker-one", now_ns=now_ns + 3)
    return pass_task(spec, snapshot, task_id, digest, detail="verified", actor="worker-one", now_ns=now_ns + 4)


class TaskSpecTests(unittest.TestCase):
    def test_identifier_validation(self):
        with self.assertRaises(ReleaseDataError):
            TaskSpec("bad task", "Bad", "stage", "A")

    def test_title_required(self):
        with self.assertRaises(ControlError):
            TaskSpec("task", " ", "stage", "A")

    def test_self_dependency_rejected(self):
        with self.assertRaises(ControlError):
            TaskSpec("task", "Task", "stage", "A", dependencies=("task",))

    def test_duplicate_dependencies_rejected(self):
        with self.assertRaises(ReleaseDataError):
            TaskSpec("task", "Task", "stage", "A", dependencies=("one", "one"))

    def test_external_requires_format(self):
        with self.assertRaises(ControlError):
            TaskSpec("task", "Task", "stage", "A", external=True)

    def test_manual_requires_authority(self):
        with self.assertRaises(ControlError):
            TaskSpec("task", "Task", "stage", "A", manual=True)

    def test_timeout_bounds(self):
        with self.assertRaises(ControlError):
            TaskSpec("task", "Task", "stage", "A", timeout_seconds=1)
        with self.assertRaises(ControlError):
            TaskSpec("task", "Task", "stage", "A", timeout_seconds=8 * 24 * 3600)

    def test_attempt_bounds(self):
        with self.assertRaises(ControlError):
            RetryPolicy(0)
        with self.assertRaises(ControlError):
            RetryPolicy(21)

    def test_to_dict_is_stable(self):
        task = TaskSpec("task", "Task", "stage", "A")
        self.assertEqual(task.to_dict()["retry"]["maximum_attempts"], 1)


class CampaignSpecTests(unittest.TestCase):
    def test_topological_order(self):
        self.assertEqual(mini_spec().topological_order(), ("freeze", "build", "package"))

    def test_unknown_dependency_rejected(self):
        with self.assertRaises(ControlError):
            CampaignSpec(
                "campaign", "candidate", REVISION, SHA_A,
                (TaskSpec("task", "Task", "stage", "A", dependencies=("missing",)),), T0,
            )

    def test_cycle_rejected(self):
        with self.assertRaises(ControlError):
            CampaignSpec(
                "campaign", "candidate", REVISION, SHA_A,
                (
                    TaskSpec("one", "One", "stage", "A", dependencies=("two",)),
                    TaskSpec("two", "Two", "stage", "A", dependencies=("one",)),
                ), T0,
            )

    def test_duplicate_tasks_rejected(self):
        task = TaskSpec("task", "Task", "stage", "A")
        with self.assertRaises(ReleaseDataError):
            CampaignSpec("campaign", "candidate", REVISION, SHA_A, (task, task), T0)

    def test_descendants(self):
        self.assertEqual(mini_spec().descendants(("build",)), ("build", "package"))

    def test_unknown_descendant_root(self):
        with self.assertRaises(ControlError):
            mini_spec().descendants(("missing",))

    def test_spec_digest_excludes_creation_time(self):
        first = mini_spec()
        second = replace(first, created_ns=T0 + 100)
        self.assertEqual(first.spec_sha256, second.spec_sha256)

    def test_task_lookup(self):
        self.assertEqual(mini_spec().task("build").title, "Build product")
        with self.assertRaises(ControlError):
            mini_spec().task("missing")


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.spec = mini_spec()
        self.snapshot = create_snapshot(self.spec, now_ns=T0)

    def test_initial_root_ready(self):
        self.assertEqual(self.snapshot.record("freeze").state, TaskState.READY)
        self.assertEqual(self.snapshot.record("build").state, TaskState.PENDING)
        self.assertEqual(self.snapshot.record("package").state, TaskState.PENDING)

    def test_initial_event_chain(self):
        self.assertGreaterEqual(len(self.snapshot.events), 1)
        self.assertEqual(self.snapshot.events[0].kind, EventKind.CREATED)
        verify(self.spec, self.snapshot)

    def test_lease_requires_capabilities(self):
        with self.assertRaises(ControlError):
            lease(
                self.spec, self.snapshot, "freeze", worker_id="worker",
                worker_environment_sha256=SHA_A, nonce_sha256=SHA_B,
                worker_capabilities=(), now_ns=T0 + 10,
            )

    def test_lease_start_attach_pass(self):
        finished = complete(
            self.spec, self.snapshot, "freeze", "foamcad.source-baseline", ("git",), now_ns=T0 + 10,
        )
        self.assertEqual(finished.record("freeze").state, TaskState.PASSED)
        self.assertEqual(finished.record("build").state, TaskState.READY)
        self.assertEqual(len(finished.record("freeze").attempts), 1)
        verify(self.spec, finished)

    def test_pass_requires_receipt(self):
        snapshot, digest = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            pass_task(self.spec, snapshot, "freeze", digest, detail="no proof", actor="worker", now_ns=T0 + 20)

    def test_wrong_lease_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            pass_task(self.spec, snapshot, "freeze", SHA_A, detail="wrong lease", actor="worker", now_ns=T0 + 20)

    def test_receipt_format_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            attach_receipt(self.spec, snapshot, "freeze", receipt("wrong", "foamcad.wrong"), actor="worker", now_ns=T0 + 20)

    def test_failed_receipt_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            attach_receipt(self.spec, snapshot, "freeze", receipt("failed", "foamcad.source-baseline", decision=Decision.FAIL), actor="worker", now_ns=T0 + 20)

    def test_unverified_receipt_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            attach_receipt(self.spec, snapshot, "freeze", receipt("unverified", "foamcad.source-baseline", verified=False), actor="worker", now_ns=T0 + 20)

    def test_dirty_receipt_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            attach_receipt(self.spec, snapshot, "freeze", receipt("dirty", "foamcad.source-baseline", clean_source=False), actor="worker", now_ns=T0 + 20)

    def test_simulated_receipt_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            attach_receipt(self.spec, snapshot, "freeze", receipt("simulated", "foamcad.source-baseline", real_environment=False), actor="worker", now_ns=T0 + 20)

    def test_external_task_rejects_local_receipt(self):
        spec = mini_spec(external=True)
        snapshot = create_snapshot(spec, now_ns=T0)
        snapshot = complete(spec, snapshot, "freeze", "foamcad.source-baseline", ("git",), now_ns=T0 + 10)
        snapshot, _ = activate(spec, snapshot, "build", ("cmake", "compiler"), now_ns=T0 + 30)
        with self.assertRaises(ControlError):
            attach_receipt(spec, snapshot, "build", receipt("build-local", "foamcad.profile-attestation"), actor="worker", now_ns=T0 + 40)

    def test_external_task_accepts_external_receipt(self):
        spec = mini_spec(external=True)
        snapshot = create_snapshot(spec, now_ns=T0)
        snapshot = complete(spec, snapshot, "freeze", "foamcad.source-baseline", ("git",), now_ns=T0 + 10)
        snapshot, digest = activate(spec, snapshot, "build", ("cmake", "compiler"), now_ns=T0 + 30)
        snapshot = attach_receipt(spec, snapshot, "build", receipt("build-external", "foamcad.profile-attestation", external=True), actor="worker", now_ns=T0 + 40)
        snapshot = pass_task(spec, snapshot, "build", digest, detail="clean host", actor="worker", now_ns=T0 + 41)
        self.assertEqual(snapshot.record("build").state, TaskState.PASSED)

    def test_fail_blocks_descendant(self):
        snapshot, digest = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        snapshot = fail_task(self.spec, snapshot, "freeze", digest, detail="broken", actor="worker", now_ns=T0 + 20)
        self.assertEqual(snapshot.record("freeze").state, TaskState.FAILED)
        self.assertEqual(snapshot.record("build").state, TaskState.BLOCKED)

    def test_failure_retry(self):
        snapshot, digest = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        snapshot = fail_task(self.spec, snapshot, "freeze", digest, detail="transient", actor="worker", retry=True, now_ns=T0 + 20)
        self.assertEqual(snapshot.record("freeze").state, TaskState.READY)
        self.assertEqual(len(snapshot.record("freeze").attempts), 1)

    def test_retry_policy_enforced(self):
        spec = CampaignSpec(
            "campaign", "candidate-one", REVISION, SHA_A,
            (TaskSpec("task", "Task", "stage", "A", retry=RetryPolicy(2, False, True)),), T0,
        )
        snapshot = create_snapshot(spec, now_ns=T0)
        snapshot, digest = activate(spec, snapshot, "task", (), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            fail_task(spec, snapshot, "task", digest, detail="fail", actor="worker", retry=True, now_ns=T0 + 20)

    def test_block_task(self):
        snapshot, digest = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        snapshot = block_task(self.spec, snapshot, "freeze", digest, detail="external authority unavailable", actor="worker", now_ns=T0 + 20)
        self.assertEqual(snapshot.record("freeze").state, TaskState.BLOCKED)

    def test_expired_lease_retries(self):
        snapshot = lease(
            self.spec, self.snapshot, "freeze", worker_id="worker", worker_environment_sha256=SHA_A,
            nonce_sha256=SHA_B, worker_capabilities=("git",), now_ns=T0 + 10,
        )
        expiry = snapshot.record("freeze").lease.expires_ns
        snapshot = expire_leases(self.spec, snapshot, now_ns=expiry + 1)
        self.assertEqual(snapshot.record("freeze").state, TaskState.READY)
        self.assertEqual(len(snapshot.record("freeze").attempts), 1)

    def test_expired_final_lease_fails(self):
        spec = mini_spec(attempts=1)
        snapshot = create_snapshot(spec, now_ns=T0)
        snapshot = lease(spec, snapshot, "freeze", worker_id="worker", worker_environment_sha256=SHA_A, nonce_sha256=SHA_B, worker_capabilities=("git",), now_ns=T0 + 10)
        expiry = snapshot.record("freeze").lease.expires_ns
        snapshot = expire_leases(spec, snapshot, now_ns=expiry + 1)
        self.assertEqual(snapshot.record("freeze").state, TaskState.FAILED)

    def test_invalidation_propagates(self):
        snapshot = complete(self.spec, self.snapshot, "freeze", "foamcad.source-baseline", ("git",), now_ns=T0 + 10)
        snapshot = complete(self.spec, snapshot, "build", "foamcad.profile-attestation", ("cmake", "compiler"), now_ns=T0 + 30)
        snapshot = complete(self.spec, snapshot, "package", "foamcad.zip-bundle", ("zip",), now_ns=T0 + 50)
        snapshot = invalidate(self.spec, snapshot, ("build",), reason="compiler changed", actor="release", now_ns=T0 + 70)
        self.assertEqual(snapshot.record("freeze").state, TaskState.PASSED)
        self.assertEqual(snapshot.record("build").state, TaskState.READY)
        self.assertEqual(snapshot.record("package").state, TaskState.PENDING)
        self.assertEqual(snapshot.record("build").receipt_ids, ())

    def test_active_invalidation_rejected(self):
        snapshot, _ = activate(self.spec, self.snapshot, "freeze", ("git",), now_ns=T0 + 10)
        with self.assertRaises(ControlError):
            invalidate(self.spec, snapshot, ("freeze",), reason="changed", actor="release", now_ns=T0 + 20)

    def test_empty_invalidation_reason(self):
        with self.assertRaises(ControlError):
            invalidate(self.spec, self.snapshot, ("freeze",), reason=" ", actor="release", now_ns=T0 + 10)

    def test_summary_counts(self):
        result = summary(self.spec, self.snapshot, now_ns=T0 + 1)
        self.assertEqual(result["counts"]["ready"], 1)
        self.assertEqual(result["counts"]["pending"], 2)
        self.assertEqual(result["decision"], "incomplete")

    def test_complete_summary_passes(self):
        snapshot = complete(self.spec, self.snapshot, "freeze", "foamcad.source-baseline", ("git",), now_ns=T0 + 10)
        snapshot = complete(self.spec, snapshot, "build", "foamcad.profile-attestation", ("cmake", "compiler"), now_ns=T0 + 30)
        snapshot = complete(self.spec, snapshot, "package", "foamcad.zip-bundle", ("zip",), now_ns=T0 + 50)
        self.assertEqual(summary(self.spec, snapshot, now_ns=T0 + 80)["decision"], "pass")


class CodecTests(unittest.TestCase):
    def test_spec_round_trip(self):
        spec = mini_spec()
        self.assertEqual(spec_from_dict(spec.to_dict()), spec)

    def test_snapshot_round_trip(self):
        spec = mini_spec()
        snapshot = create_snapshot(spec, now_ns=T0)
        decoded = snapshot_from_dict(snapshot.to_dict())
        self.assertEqual(decoded.snapshot_sha256, snapshot.snapshot_sha256)

    def test_receipt_round_trip(self):
        item = receipt("receipt-one", "foamcad.source-baseline")
        self.assertEqual(receipt_from_dict(item.to_dict()), item)

    def test_unknown_task_field_rejected(self):
        value = TaskSpec("task", "Task", "stage", "A").to_dict()
        value["surprise"] = True
        with self.assertRaises(ControlError):
            task_spec_from_dict(value)

    def test_spec_digest_tamper_rejected(self):
        value = mini_spec().to_dict()
        value["spec_sha256"] = SHA_B
        with self.assertRaises(ControlError):
            spec_from_dict(value)

    def test_snapshot_digest_tamper_rejected(self):
        snapshot = create_snapshot(mini_spec(), now_ns=T0).to_dict()
        snapshot["snapshot_sha256"] = SHA_B
        with self.assertRaises(ControlError):
            snapshot_from_dict(snapshot)

    def test_event_chain_tamper_rejected(self):
        snapshot = create_snapshot(mini_spec(), now_ns=T0).to_dict()
        snapshot["events"][0]["payload_sha256"] = SHA_B
        with self.assertRaises(ControlError):
            snapshot_from_dict(snapshot)

    def test_unknown_enum_rejected(self):
        snapshot = create_snapshot(mini_spec(), now_ns=T0).to_dict()
        snapshot["records"][0]["state"] = "probably"
        with self.assertRaises(ControlError):
            snapshot_from_dict(snapshot)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "campaign"
        self.store = CampaignStore(self.root)
        self.spec = mini_spec()
        self.snapshot = create_snapshot(self.spec, now_ns=T0)
        self.store.initialize(self.spec, self.snapshot)

    def tearDown(self):
        self.temporary.cleanup()

    def test_initialize_layout(self):
        self.assertTrue(self.store.spec_path.is_file())
        self.assertTrue(self.store.snapshot_path.is_file())
        self.assertTrue(self.store.journal_path.is_file())
        self.assertTrue(self.store.attachments.is_dir())

    def test_nonempty_initialize_rejected(self):
        with self.assertRaises(ControlError):
            self.store.initialize(self.spec, self.snapshot)

    def test_load_round_trip(self):
        self.assertEqual(self.store.load_spec(), self.spec)
        self.assertEqual(self.store.load_snapshot().snapshot_sha256, self.snapshot.snapshot_sha256)

    def test_update_advances_generation(self):
        after = self.store.update(
            lambda spec, snapshot: lease(
                spec, snapshot, "freeze", worker_id="worker", worker_environment_sha256=SHA_A,
                nonce_sha256=SHA_B, worker_capabilities=("git",), now_ns=T0 + 10,
            ), actor="test",
        )
        self.assertGreater(after.generation, self.snapshot.generation)
        self.assertEqual(self.store.load_snapshot().snapshot_sha256, after.snapshot_sha256)

    def test_generation_guard(self):
        with self.assertRaises(ControlError):
            self.store.update(lambda spec, snapshot: refresh(spec, snapshot, now_ns=T0 + 10), actor="test", expected_generation=999)

    def test_transform_must_advance(self):
        with self.assertRaises(ControlError):
            self.store.update(lambda spec, snapshot: snapshot, actor="test")

    def test_journal_chain(self):
        entries = self.store.read_journal()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["generation"], self.snapshot.generation)

    def test_journal_tamper_detected(self):
        value = json.loads(self.store.journal_path.read_text("utf-8"))
        value["generation"] = 99
        self.store.journal_path.write_text(json.dumps(value) + "\n", "utf-8")
        with self.assertRaises(ControlError):
            self.store.read_journal()

    def test_snapshot_tamper_detected(self):
        value = json.loads(self.store.snapshot_path.read_text("utf-8"))
        value["records"][0]["detail"] = "tampered"
        self.store.snapshot_path.write_text(json.dumps(value), "utf-8")
        with self.assertRaises(ControlError):
            self.store.load_snapshot()

    def test_lock_exclusion(self):
        with self.store.lock(actor="one"):
            with self.assertRaises(ControlError):
                with self.store.lock(actor="two"):
                    pass

    def test_attachment_import(self):
        source = Path(self.temporary.name) / "evidence.bin"
        source.write_bytes(b"immutable evidence")
        item = self.store.import_attachment(source)
        self.assertEqual(item.sha256, hashlib.sha256(b"immutable evidence").hexdigest())
        self.assertTrue((self.root / item.relative_path).is_file())
        self.assertEqual(self.store.verify_attachments()["decision"], "pass")

    def test_attachment_deduplication(self):
        first = Path(self.temporary.name) / "first.bin"
        second = Path(self.temporary.name) / "second.bin"
        first.write_bytes(b"same")
        second.write_bytes(b"same")
        a = self.store.import_attachment(first)
        b = self.store.import_attachment(second)
        self.assertEqual(a.relative_path, b.relative_path)

    def test_attachment_expected_digest(self):
        source = Path(self.temporary.name) / "evidence.bin"
        source.write_bytes(b"evidence")
        with self.assertRaises(ControlError):
            self.store.import_attachment(source, expected_sha256=SHA_A)

    def test_attachment_symlink_rejected(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unavailable")
        source = Path(self.temporary.name) / "source.bin"
        link = Path(self.temporary.name) / "link.bin"
        source.write_bytes(b"evidence")
        try:
            os.symlink(source, link)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        with self.assertRaises(ControlError):
            self.store.import_attachment(link)

    def test_store_audit(self):
        result = self.store.audit()
        self.assertEqual(result["decision"], "pass")
        self.assertEqual(result["campaign_id"], self.spec.campaign_id)


class PolicyTests(unittest.TestCase):
    def test_default_inventory(self):
        inventory = policy_inventory()
        self.assertEqual(inventory["lifecycle_cells"], 30)
        self.assertEqual(inventory["recovery_cells"], 27)
        self.assertEqual(inventory["migration_cells"], 30)
        self.assertEqual(inventory["integration_journeys"], 3)
        self.assertGreaterEqual(inventory["task_count"], 160)

    def test_integration_can_be_deferred(self):
        policy = ClosurePolicy(include_product_integration=False)
        tasks = hardened_v1_tasks(policy)
        self.assertFalse(any(item.stage == "integration" for item in tasks))
        self.assertNotIn("integration-campaign", campaign_spec("candidate", REVISION, policy=policy, created_ns=T0).task("candidate-assemble").dependencies)

    def test_soak_can_be_imported_or_omitted(self):
        policy = ClosurePolicy(include_completed_soak=False)
        task_ids = {item.task_id for item in hardened_v1_tasks(policy)}
        self.assertNotIn("assurance-soak", task_ids)
        self.assertNotIn("assurance-repetitions", task_ids)

    def test_linux_worker_adds_task(self):
        policy = ClosurePolicy(linux_worker_required=True)
        task_ids = {item.task_id for item in hardened_v1_tasks(policy)}
        self.assertIn("build-worker-linux", task_ids)

    def test_two_hosts_required(self):
        with self.assertRaises(ValueError):
            ClosurePolicy(build_hosts=("only-host",))

    def test_custom_predecessors_expand_migration(self):
        policy = ClosurePolicy(predecessor_versions=("1.0.0", "1.1.0"))
        inventory = policy_inventory(policy)
        self.assertEqual(inventory["migration_cells"], 60)

    def test_every_external_task_requires_evidence(self):
        for task in hardened_v1_tasks():
            if task.external:
                self.assertTrue(task.required_formats, task.task_id)

    def test_every_manual_task_has_authority(self):
        for task in hardened_v1_tasks():
            if task.manual:
                self.assertTrue(task.authorities, task.task_id)

    def test_real_integration_is_final_dependency(self):
        spec = campaign_spec("candidate", REVISION, created_ns=T0)
        assembly = spec.task("candidate-assemble")
        self.assertIn("integration-campaign", assembly.dependencies)
        self.assertIn("distribution-close", spec.task("integration-package-export-complete").dependencies)

    def test_full_policy_graph_is_acyclic(self):
        spec = campaign_spec("candidate", REVISION, created_ns=T0)
        self.assertEqual(len(spec.topological_order()), len(spec.tasks))

    def test_compiled_policy_matches_shipped_resource(self):
        expected = compiled_policy()
        path = MODULE / "Resources" / "closure-control-policy.json"
        self.assertTrue(path.is_file())
        self.assertEqual(json.loads(path.read_text("utf-8")), expected)

    def test_compiled_policy_is_complete(self):
        value = compiled_policy()
        self.assertEqual(value["inventory"]["task_count"], len(value["tasks"]))
        self.assertEqual(len(value["topological_order"]), len(value["tasks"]))
        self.assertEqual(set(value["topological_order"]), {item["task_id"] for item in value["tasks"]})


class SchemaAndCliTests(unittest.TestCase):
    def test_registered_schemas_load(self):
        registry = SchemaRegistry(MODULE / "Resources" / "schemas")
        for name in (
            "closure-campaign-snapshot", "closure-campaign-summary",
            "closure-control-policy", "closure-store-audit",
        ):
            self.assertEqual(registry.load(name)["type"], "object")

    def test_cli_policy(self):
        script = MODULE / "Distribution" / "closure_control.py"
        result = subprocess.run(
            [sys.executable, str(script), "policy", "--omit-integration"],
            capture_output=True, text=True, cwd=ROOT, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["integration_journeys"], 0)

    def test_cli_init_status_and_audit(self):
        script = MODULE / "Distribution" / "closure_control.py"
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "campaign"
            init = subprocess.run(
                [sys.executable, str(script), "init", "--store", str(store), "--candidate", "candidate-one", "--revision", REVISION, "--omit-integration"],
                capture_output=True, text=True, cwd=ROOT, timeout=30,
            )
            self.assertEqual(init.returncode, 0, init.stderr)
            status = subprocess.run(
                [sys.executable, str(script), "status", "--store", str(store)],
                capture_output=True, text=True, cwd=ROOT, timeout=30,
            )
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertEqual(json.loads(status.stdout)["decision"], "incomplete")
            audit = subprocess.run(
                [sys.executable, str(script), "audit", "--store", str(store)],
                capture_output=True, text=True, cwd=ROOT, timeout=30,
            )
            self.assertEqual(audit.returncode, 0, audit.stderr)
            self.assertEqual(json.loads(audit.stdout)["decision"], "pass")


if __name__ == "__main__":
    unittest.main()
