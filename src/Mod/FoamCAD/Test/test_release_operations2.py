# SPDX-License-Identifier: LGPL-2.1-or-later
"""Install probes, retention, repetitions, scheduling, crash, and viewport tests."""

from __future__ import annotations

import unittest

from foamcad.release.crash import CrashError, CrashRecord, RecoveryLink, campaign as crash_campaign, evaluate as evaluate_crash
from foamcad.release.install_probe import FileState, InstallProbeError, OwnershipManifest, RegistrationState, SystemSnapshot, evaluate_install, evaluate_uninstall
from foamcad.release.model import Decision
from foamcad.release.repetitions import CheckObservation, CorpusRepetition, RepetitionError, evaluate as evaluate_repetitions
from foamcad.release.retention import RetentionClass, RetentionError, StoredObject, evaluate as evaluate_retention, inventory as retention_inventory
from foamcad.release.scheduler import AttemptObservation, AttemptState, ScheduledJob, SchedulerError, evaluate_attempt, evaluate_job, issue_lease
from foamcad.release.viewport import ViewportError, ViewportMeasurement, ViewportPolicy, campaign as viewport_campaign, evaluate as evaluate_viewport


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64
NOW = 10_000_000_000_000


def snapshot(snapshot_id, files=(), registrations=(), processes=(), time=NOW):
    return SystemSnapshot(snapshot_id, tuple(files), tuple(registrations), tuple(processes), time)


def ownership():
    return OwnershipManifest("FoamCAD", ("Program/FoamCAD.exe", "Program/runtime.dll"), (("registry", "HKLM/Software/FoamCAD"),), ("Users/operator/Documents/FoamCAD",))


class InstallProbeTests(unittest.TestCase):
    def installed(self):
        files = (FileState("Program/FoamCAD.exe", ZERO, 10, "FoamCAD"), FileState("Program/runtime.dll", ONE, 20, "FoamCAD"), FileState("Users/operator/Documents/FoamCAD/model.FCStd", TWO, 30, "operator"))
        regs = (RegistrationState("registry", "HKLM/Software/FoamCAD", ZERO, "FoamCAD"),)
        return snapshot("installed", files, regs, time=NOW + 1)

    def test_install_expected_state_passes(self):
        result = evaluate_install(snapshot("before"), self.installed(), ownership())
        self.assertEqual(result["decision"], "pass")

    def test_install_missing_owned_file_fails(self):
        result = evaluate_install(snapshot("before"), snapshot("after", time=NOW + 1), ownership())
        self.assertEqual(result["decision"], "fail")

    def test_install_undeclared_product_file_fails(self):
        installed = self.installed()
        extra = FileState("Program/secret.bin", ZERO, 1, "FoamCAD")
        after = snapshot("after", installed.files + (extra,), installed.registrations, time=NOW + 2)
        self.assertTrue(any("undeclared file" in item for item in evaluate_install(snapshot("before"), after, ownership())["findings"]))

    def test_clean_uninstall_preserves_user_data(self):
        user = FileState("Users/operator/Documents/FoamCAD/model.FCStd", TWO, 30, "operator")
        final = snapshot("final", (user,), time=NOW + 2)
        self.assertEqual(evaluate_uninstall(self.installed(), final, ownership())["decision"], "pass")

    def test_uninstall_residual_fails(self):
        final = snapshot("final", (FileState("Program/FoamCAD.exe", ZERO, 10, "FoamCAD"),), time=NOW + 2)
        self.assertTrue(evaluate_uninstall(self.installed(), final, ownership())["residual_files"])

    def test_uninstall_user_data_loss_fails(self):
        result = evaluate_uninstall(self.installed(), snapshot("final", time=NOW + 2), ownership())
        self.assertTrue(result["user_data_removed"])

    def test_uninstall_running_process_fails(self):
        user = FileState("Users/operator/Documents/FoamCAD/model.FCStd", TWO, 30, "operator")
        final = snapshot("final", (user,), processes=("FoamCAD.exe",), time=NOW + 2)
        self.assertTrue(any("processes remain" in item for item in evaluate_uninstall(self.installed(), final, ownership())["findings"]))

    def test_snapshot_time_order_enforced(self):
        with self.assertRaises(InstallProbeError):
            evaluate_install(snapshot("before", time=NOW + 2), snapshot("after", time=NOW), ownership())


class RetentionTests(unittest.TestCase):
    def policy(self):
        return RetentionClass("release", 3600, 2, True, "records-authority")

    def stored(self, **changes):
        values = dict(object_id="archive-1", sha256=ZERO, retention_class="release", created_ns=NOW, immutable_until_ns=NOW + 3600 * 1_000_000_000, replica_ids=("primary", "secondary"), superseded=True)
        values.update(changes)
        return StoredObject(**values)

    def test_compliant_object_passes(self):
        self.assertEqual(evaluate_retention(self.policy(), self.stored(), now_ns=NOW)["decision"], "pass")

    def test_insufficient_replicas_fail(self):
        result = evaluate_retention(self.policy(), self.stored(replica_ids=("primary",)), now_ns=NOW)
        self.assertTrue(any("replicas" in item for item in result["failures"]))

    def test_short_immutability_fails(self):
        result = evaluate_retention(self.policy(), self.stored(immutable_until_ns=NOW + 1), now_ns=NOW)
        self.assertTrue(any("immutability" in item for item in result["failures"]))

    def test_legal_hold_prevents_deletion(self):
        stored = self.stored(legal_holds=("litigation-1",))
        result = evaluate_retention(self.policy(), stored, now_ns=NOW + 4000 * 1_000_000_000)
        self.assertFalse(result["deletion_eligible"])

    def test_expired_superseded_object_eligible(self):
        result = evaluate_retention(self.policy(), self.stored(), now_ns=NOW + 4000 * 1_000_000_000)
        self.assertTrue(result["deletion_eligible"])

    def test_unknown_retention_class_fails_inventory(self):
        result = retention_inventory((self.policy(),), (self.stored(retention_class="unknown"),), now_ns=NOW)
        self.assertEqual(result["decision"], "fail")

    def test_minimum_policy_duration_enforced(self):
        with self.assertRaises(RetentionError):
            RetentionClass("bad", 1, 1, True, "owner")


def check(check_id="check-1", artifact=ONE, decision=Decision.PASS):
    return CheckObservation(check_id, decision, 10, 0 if decision is Decision.PASS else 1, ZERO, artifact)


def repetition(number, **changes):
    values = dict(repetition_id=f"repetition-{number}", candidate_id="rc-1", source_revision="abcdef0", source_clean=True, host_id=f"host-{number}", root_id=f"root-{number}", corpus_sha256=TWO, checks=(check(),), started_ns=NOW + number * 10, ended_ns=NOW + number * 10 + 1)
    values.update(changes)
    return CorpusRepetition(**values)


class RepetitionTests(unittest.TestCase):
    def test_three_identical_clean_repetitions_pass(self):
        self.assertEqual(evaluate_repetitions(tuple(repetition(item) for item in range(1, 4)))["decision"], "pass")

    def test_two_repetitions_incomplete(self):
        self.assertEqual(evaluate_repetitions((repetition(1), repetition(2)))["decision"], "incomplete")

    def test_dirty_repetition_incomplete(self):
        reps = (repetition(1), repetition(2), repetition(3, source_clean=False))
        self.assertEqual(evaluate_repetitions(reps)["decision"], "incomplete")

    def test_contract_nondeterminism_detected(self):
        changed = repetition(3, checks=(CheckObservation("check-1", Decision.PASS, 10, 0, ONE, ONE),))
        result = evaluate_repetitions((repetition(1), repetition(2), changed))
        self.assertTrue(result["nondeterminism"])

    def test_artifact_nondeterminism_detected(self):
        changed = repetition(3, checks=(check(artifact=TWO),))
        self.assertTrue(evaluate_repetitions((repetition(1), repetition(2), changed))["nondeterminism"])

    def test_failed_check_incomplete(self):
        failed = repetition(3, checks=(check(decision=Decision.FAIL),))
        self.assertEqual(evaluate_repetitions((repetition(1), repetition(2), failed))["decision"], "incomplete")

    def test_repetition_requires_checks(self):
        with self.assertRaises(RepetitionError):
            repetition(1, checks=())


def job(**changes):
    values = dict(job_id="job-1", candidate_id="rc-1", study_contract_sha256=ZERO, document_sha256=ONE, parameter_set_sha256=TWO, impact_contract_sha256=ZERO, operation="regenerate", priority=50, maximum_attempts=3, wall_seconds=60, memory_bytes=1024**3, output_bytes=1024**2, created_ns=NOW)
    values.update(changes)
    return ScheduledJob(**values)


class SchedulerTests(unittest.TestCase):
    def successful(self):
        scheduled = job()
        lease = issue_lease(scheduled, "worker-1", ZERO, ONE, 1, issued_ns=NOW)
        attempt = AttemptObservation("attempt-1", lease.lease_sha256, AttemptState.SUCCEEDED, NOW + 1, NOW + 2, 0, 1024, TWO, 100, publication_receipt_sha256=ONE)
        return scheduled, lease, attempt

    def test_successful_attempt_passes(self):
        scheduled, lease, attempt = self.successful()
        self.assertEqual(evaluate_attempt(scheduled, lease, attempt)["decision"], "pass")

    def test_successful_attempt_requires_publication(self):
        scheduled, lease, _ = self.successful()
        with self.assertRaises(SchedulerError):
            AttemptObservation("attempt-1", lease.lease_sha256, AttemptState.SUCCEEDED, NOW + 1, NOW + 2, 0, 1, ZERO, 1)

    def test_cancelled_attempt_requires_evidence(self):
        scheduled, lease, _ = self.successful()
        with self.assertRaises(SchedulerError):
            AttemptObservation("attempt-1", lease.lease_sha256, AttemptState.CANCELLED, NOW + 1, NOW + 2, -1, 1, ZERO, 0)

    def test_memory_limit_enforced(self):
        scheduled, lease, attempt = self.successful()
        excessive = AttemptObservation("attempt-2", lease.lease_sha256, AttemptState.SUCCEEDED, NOW + 1, NOW + 2, 0, scheduled.memory_bytes + 1, ZERO, 1, publication_receipt_sha256=ONE)
        self.assertTrue(any("memory" in item for item in evaluate_attempt(scheduled, lease, excessive)["failures"]))

    def test_attempt_limit_enforced(self):
        with self.assertRaises(SchedulerError):
            issue_lease(job(maximum_attempts=1), "worker-1", ZERO, ONE, 2, issued_ns=NOW)

    def test_complete_job_passes(self):
        scheduled, lease, attempt = self.successful()
        self.assertEqual(evaluate_job(scheduled, (lease,), (attempt,))["decision"], "pass")

    def test_no_successful_attempt_fails(self):
        scheduled, lease, _ = self.successful()
        failed = AttemptObservation("attempt-fail", lease.lease_sha256, AttemptState.FAILED, NOW + 1, NOW + 2, 1, 1, ZERO, 0)
        self.assertEqual(evaluate_job(scheduled, (lease,), (failed,))["decision"], "fail")


def crash(**changes):
    values = dict(crash_id="crash-1", candidate_id="rc-1", process_role="worker", executable_sha256=ZERO, environment_sha256=ONE, exit_code=-1, exception_code="0xC0000005", dump_sha256=TWO, dump_size=100, contains_user_geometry=False, contains_secrets=False, forced_termination=True, occurred_ns=NOW)
    values.update(changes)
    return CrashRecord(**values)


def recovery(**changes):
    values = dict(recovery_id="recovery-1", crash_id="crash-1", discovery_sha256=ZERO, restored_document_sha256=ONE, backup_sha256=TWO, original_preserved=True, structure_valid=True, semantic_loss_count=0, recovered_ns=NOW + 1)
    values.update(changes)
    return RecoveryLink(**values)


class CrashTests(unittest.TestCase):
    def test_forced_termination_with_recovery_passes(self):
        self.assertEqual(evaluate_crash(crash(), recovery())["decision"], "pass")

    def test_missing_recovery_incomplete(self):
        self.assertEqual(evaluate_crash(crash(), None)["decision"], "incomplete")

    def test_secret_dump_fails(self):
        self.assertEqual(evaluate_crash(crash(contains_secrets=True), recovery())["decision"], "fail")

    def test_geometry_dump_requires_approval(self):
        self.assertEqual(evaluate_crash(crash(contains_user_geometry=True), recovery())["decision"], "fail")

    def test_semantic_loss_fails(self):
        self.assertTrue(evaluate_crash(crash(), recovery(semantic_loss_count=1))["failures"])

    def test_campaign_passes(self):
        self.assertEqual(crash_campaign((crash(),), (recovery(),))["decision"], "pass")

    def test_duplicate_recovery_rejected(self):
        with self.assertRaises(CrashError):
            crash_campaign((crash(),), (recovery(), recovery(recovery_id="recovery-2")))


def viewport_policy():
    return ViewportPolicy("viewport-1000", 1000, 30.0, 50.0, 100.0, 30.0, 5, 30)


def viewport(**changes):
    values = dict(measurement_id="viewport-1", candidate_id="rc-1", environment_sha256=ZERO, model_sha256=ONE, parts=1000, visible_parts=1000, triangles=1_000_000, load_seconds=10.0, frames_per_second=60.0, p95_frame_ms=20.0, input_p95_ms=40.0, crashes=0, remote_session=False, vsync_enabled=False, duration_seconds=30, captured_ns=NOW)
    values.update(changes)
    return ViewportMeasurement(**values)


class ViewportTests(unittest.TestCase):
    def test_passing_measurement(self):
        self.assertEqual(evaluate_viewport(viewport_policy(), viewport())["decision"], "pass")

    def test_remote_session_fails(self):
        self.assertTrue(evaluate_viewport(viewport_policy(), viewport(remote_session=True))["failures"])

    def test_frame_rate_threshold_enforced(self):
        self.assertTrue(evaluate_viewport(viewport_policy(), viewport(frames_per_second=1.0))["failures"])

    def test_part_limit_enforced(self):
        measurement = viewport(parts=1001, visible_parts=1001)
        self.assertTrue(evaluate_viewport(viewport_policy(), measurement)["failures"])

    def test_campaign_requires_every_model(self):
        result = viewport_campaign(viewport_policy(), (viewport(),), (ONE, TWO))
        self.assertEqual(result["decision"], "incomplete")

    def test_complete_campaign_passes(self):
        self.assertEqual(viewport_campaign(viewport_policy(), (viewport(),), (ONE,))["decision"], "pass")

    def test_invalid_visible_count_rejected(self):
        with self.assertRaises(ViewportError):
            viewport(parts=10, visible_parts=11)


if __name__ == "__main__":
    unittest.main()
