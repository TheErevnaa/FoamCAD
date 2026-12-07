# SPDX-License-Identifier: LGPL-2.1-or-later
"""Profile, migration, soak, signing, and operational campaign tests."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from foamcad.release.migration import (
    MigrationError,
    MigrationRegistry,
    MigrationStep,
    assert_semantic_invariants,
)
from foamcad.release.model import Decision, digest_value
from foamcad.release.operations import (
    OperationsError,
    Rehearsal,
    RehearsalResult,
    default_rehearsals,
    evaluate as evaluate_operations,
)
from foamcad.release.profiles import (
    BuildArtifact,
    BuildAttestation,
    ProfileError,
    compare,
    inventory_build,
    profile_campaign,
)
from foamcad.release.signing import (
    SignableArtifact,
    SignatureObservation,
    SigningError,
    SigningPolicy,
    evaluate as evaluate_signing,
    inventory as signing_inventory,
    signtool_commands,
)
from foamcad.release.soak import CycleObservation, SoakError, SoakPolicy, evaluate as evaluate_soak, repetition_digest


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64


def artifact(path="bin/FoamCAD.exe", digest=ZERO, size=10):
    return BuildArtifact(path, digest, size, True)


def attestation(
    *, profile="standard", host="host-a", root="root-a", dirty=False,
    revision="abcdef1", artifacts=None, passed=30, total=30,
):
    return BuildAttestation(
        profile, revision, dirty, host, root, ZERO, ONE, TWO,
        tuple(artifacts or (artifact(),)), passed, total, 1,
    )


class TestProfileAttestation(unittest.TestCase):
    def test_build_artifact_validates_digest_path_and_size(self):
        self.assertEqual(artifact().path, "bin/FoamCAD.exe")
        with self.assertRaises(ProfileError):
            BuildArtifact("../escape", ZERO, 1, False)
        with self.assertRaises(ProfileError):
            BuildArtifact("a", ZERO, -1, False)

    def test_attestation_content_identity_is_stable(self):
        self.assertEqual(attestation().content_identity, attestation(host="other").content_identity)

    def test_clean_passing_attestation_is_promotable(self):
        self.assertTrue(attestation().promotable)

    def test_dirty_unknown_or_failed_attestation_is_not_promotable(self):
        self.assertFalse(attestation(dirty=True).promotable)
        self.assertFalse(attestation(revision="unknown").promotable)
        self.assertFalse(attestation(passed=29).promotable)

    def test_duplicate_artifact_paths_are_refused_case_insensitively(self):
        with self.assertRaises(ProfileError):
            attestation(artifacts=(artifact("bin/A.dll"), artifact("BIN/a.DLL", ONE)))

    def test_matching_two_host_two_root_comparison_passes(self):
        report = compare((attestation(), attestation(host="host-b", root="root-b")))
        self.assertEqual(report.decision, Decision.PASS)

    def test_same_host_or_same_root_is_incomplete(self):
        self.assertEqual(compare((attestation(), attestation(root="root-b"))).decision, Decision.INCOMPLETE)
        self.assertEqual(compare((attestation(), attestation(host="host-b"))).decision, Decision.INCOMPLETE)

    def test_dirty_comparison_is_incomplete_not_promoted(self):
        report = compare((attestation(), attestation(host="b", root="b", dirty=True)))
        self.assertEqual(report.decision, Decision.INCOMPLETE)

    def test_different_artifact_digest_fails(self):
        report = compare((
            attestation(),
            attestation(host="b", root="b", artifacts=(artifact(digest=ONE),)),
        ))
        self.assertEqual(report.decision, Decision.FAIL)
        self.assertEqual(report.differing_paths, ("bin/FoamCAD.exe",))

    def test_missing_artifact_fails(self):
        report = compare((
            attestation(artifacts=(artifact(), artifact("bin/helper.dll", ONE))),
            attestation(host="b", root="b"),
        ))
        self.assertEqual(report.decision, Decision.FAIL)
        self.assertEqual(report.missing_paths, ("bin/helper.dll",))

    def test_different_revision_fails_even_if_bytes_match(self):
        self.assertEqual(compare((attestation(), attestation(host="b", root="b", revision="1234567"))).decision, Decision.FAIL)

    def test_different_profiles_cannot_be_compared(self):
        with self.assertRaises(ProfileError):
            compare((attestation(), attestation(profile="worker", host="b", root="b")))

    def test_inventory_build_hashes_nested_files(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "bin").mkdir()
            (root / "bin" / "a.exe").write_bytes(b"a")
            (root / "data.txt").write_text("data", "utf-8")
            items = inventory_build(root)
            self.assertEqual({item.path for item in items}, {"bin/a.exe", "data.txt"})

    def test_profile_campaign_requires_standard_full_worker(self):
        reports = [compare((attestation(), attestation(host="b", root="b")))]
        campaign = profile_campaign(reports, linux_worker_required=False)
        self.assertEqual(campaign["decision"], Decision.INCOMPLETE.value)
        self.assertEqual(campaign["missing_profiles"], ["full", "worker"])


class TestMigrationRegistry(unittest.TestCase):
    def setUp(self):
        self.registry = MigrationRegistry()

        def one_to_two(value):
            value["schema_version"] = 2
            value["display_name"] = value.pop("name")
            return value

        def two_to_three(value):
            value["schema_version"] = 3
            value.setdefault("flags", [])
            return value

        self.registry.register(MigrationStep("foamcad.project", 1, 2, "rename-name", one_to_two))
        self.registry.register(MigrationStep("foamcad.project", 2, 3, "add-flags", two_to_three))
        self.value = {
            "schema": "foamcad.project", "schema_version": 1, "name": "Project",
            "document_id": "d", "source_revision": "r",
            "regions": [{"sem_id": "s1"}],
        }

    def test_path_is_contiguous(self):
        self.assertEqual([item.name for item in self.registry.path("foamcad.project", 1, 3)], ["rename-name", "add-flags"])

    def test_migrate_preserves_backup_and_records_digests(self):
        result = self.registry.migrate(self.value, schema="foamcad.project", target=3)
        self.assertEqual(result.final_version, 3)
        self.assertEqual(result.value["display_name"], "Project")
        self.assertEqual(result.backup, self.value)
        self.assertEqual(len(result.events), 2)
        self.assertNotEqual(result.original_sha256, result.final_sha256)

    def test_migration_does_not_mutate_input(self):
        before = dict(self.value)
        self.registry.migrate(self.value, schema="foamcad.project", target=3)
        self.assertEqual(self.value, before)

    def test_dry_run_is_explicit_in_result(self):
        self.assertTrue(self.registry.migrate(self.value, schema="foamcad.project", target=3, dry_run=True).dry_run)

    def test_missing_path_is_refused(self):
        with self.assertRaises(MigrationError):
            self.registry.path("foamcad.project", 1, 4)

    def test_downgrade_is_refused_without_reverse_registry(self):
        with self.assertRaises(MigrationError):
            self.registry.path("foamcad.project", 3, 1)

    def test_duplicate_step_is_refused(self):
        with self.assertRaises(MigrationError):
            self.registry.register(MigrationStep("foamcad.project", 1, 2, "again", lambda value: value))

    def test_step_must_advance_exactly_one(self):
        with self.assertRaises(MigrationError):
            MigrationStep("s", 1, 3, "skip", lambda value: value)

    def test_wrong_schema_is_refused(self):
        with self.assertRaises(MigrationError):
            self.registry.migrate(self.value, schema="other", target=3)

    def test_step_must_return_mapping_with_target_version(self):
        registry = MigrationRegistry()
        registry.register(MigrationStep("s", 1, 2, "bad", lambda value: []))
        with self.assertRaises(MigrationError):
            registry.migrate({"schema": "s", "schema_version": 1}, schema="s", target=2)

    def test_nondeterministic_step_is_refused(self):
        counter = [0]
        def bad(value):
            counter[0] += 1
            value.update(schema_version=2, counter=counter[0])
            return value
        registry = MigrationRegistry()
        registry.register(MigrationStep("s", 1, 2, "nondeterministic", bad))
        with self.assertRaisesRegex(MigrationError, "nondeterministic"):
            registry.migrate({"schema": "s", "schema_version": 1}, schema="s", target=2)

    def test_semantic_invariant_checker_accepts_storage_only_change(self):
        result = self.registry.migrate(self.value, schema="foamcad.project", target=3)
        self.assertEqual(assert_semantic_invariants(self.value, result.value), ())

    def test_semantic_invariant_checker_detects_identity_loss(self):
        after = {**self.value, "document_id": "other", "regions": []}
        failures = assert_semantic_invariants(self.value, after)
        self.assertIn("document_id changed", failures)
        self.assertIn("semantic region IDs changed", failures)


def cycle(index, *, exit_code=0, observation=ZERO, artifact=ONE, memory=100, seconds=10):
    start = index * 1_000_000_000
    return CycleObservation(index, start, start + int(seconds * 1e9), exit_code, observation, artifact, memory)


class TestSoakQualification(unittest.TestCase):
    def test_complete_deterministic_campaign_passes(self):
        policy = SoakPolicy(minimum_cycles=3, minimum_duration_seconds=30)
        report = evaluate_soak([cycle(1), cycle(2), cycle(3)], policy)
        self.assertEqual(report["decision"], Decision.PASS.value)

    def test_too_few_cycles_is_incomplete(self):
        report = evaluate_soak([cycle(1)], SoakPolicy(minimum_cycles=2, minimum_duration_seconds=1))
        self.assertEqual(report["decision"], Decision.INCOMPLETE.value)

    def test_too_short_duration_is_incomplete(self):
        report = evaluate_soak([cycle(1)], SoakPolicy(minimum_cycles=1, minimum_duration_seconds=11))
        self.assertEqual(report["decision"], Decision.INCOMPLETE.value)

    def test_nonzero_exit_fails(self):
        report = evaluate_soak([cycle(1, exit_code=1)], SoakPolicy(minimum_cycles=1, minimum_duration_seconds=1))
        self.assertEqual(report["decision"], Decision.FAIL.value)

    def test_nondeterministic_observation_fails(self):
        report = evaluate_soak([cycle(1), cycle(2, observation=TWO)], SoakPolicy(minimum_cycles=2, minimum_duration_seconds=1))
        self.assertEqual(report["decision"], Decision.FAIL.value)

    def test_nondeterministic_artifact_fails(self):
        report = evaluate_soak([cycle(1), cycle(2, artifact=TWO)], SoakPolicy(minimum_cycles=2, minimum_duration_seconds=1))
        self.assertEqual(report["decision"], Decision.FAIL.value)

    def test_memory_growth_over_limit_is_incomplete(self):
        policy = SoakPolicy(minimum_cycles=2, minimum_duration_seconds=1, maximum_memory_growth_bytes=10)
        report = evaluate_soak([cycle(1, memory=100), cycle(2, memory=111)], policy)
        self.assertEqual(report["decision"], Decision.INCOMPLETE.value)

    def test_noncontiguous_cycles_are_reported(self):
        report = evaluate_soak([cycle(1), cycle(3)], SoakPolicy(minimum_cycles=2, minimum_duration_seconds=1))
        self.assertTrue(any("contiguous" in item for item in report["failures"]))

    def test_policy_rejects_nonpositive_minima(self):
        with self.assertRaises(SoakError):
            SoakPolicy(minimum_cycles=0)

    def test_repetition_digest_ignores_noncontract_noise(self):
        first = {"check": {"ok": True, "passes": 1, "fails": 0, "returncode": 0, "output_tail": "a"}}
        second = {"check": {"ok": True, "passes": 1, "fails": 0, "returncode": 0, "output_tail": "b"}}
        self.assertEqual(repetition_digest(first), repetition_digest(second))


class TestSigningPolicy(unittest.TestCase):
    def policy(self):
        return SigningPolicy("A" * 40, "https://timestamp.example.invalid")

    def test_policy_requires_full_thumbprint(self):
        with self.assertRaises(SigningError):
            SigningPolicy("ABC", "https://timestamp.example.invalid")

    def test_policy_requires_https_timestamp(self):
        with self.assertRaises(SigningError):
            SigningPolicy("A" * 40, "http://timestamp.example.invalid")

    def test_policy_requires_sha256(self):
        with self.assertRaises(SigningError):
            SigningPolicy("A" * 40, "https://timestamp.example.invalid", digest_algorithm="SHA1")

    def test_inventory_finds_only_signable_nonempty_files(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "a.exe").write_bytes(b"a")
            (root / "b.dll").write_bytes(b"b")
            (root / "c.txt").write_text("c", "utf-8")
            self.assertEqual({item.path for item in signing_inventory(root)}, {"a.exe", "b.dll"})

    def test_signtool_plan_is_argv_not_shell_text(self):
        artifact = SignableArtifact("a.exe", ZERO, 1)
        command = signtool_commands((artifact,), self.policy(), stage=Path("C:/stage"))[0]
        self.assertIsInstance(command, tuple)
        self.assertEqual(command[0:2], ("signtool.exe", "sign"))
        self.assertIn("/tr", command)

    def test_valid_observation_passes(self):
        artifact = SignableArtifact("a.exe", ZERO, 1)
        observation = SignatureObservation("a.exe", ZERO, ONE, True, True, True, "2026-01-01T00:00:00Z", "A" * 40, "clean-vm")
        self.assertEqual(evaluate_signing((artifact,), (observation,), self.policy())["decision"], Decision.PASS.value)

    def test_missing_observation_is_incomplete(self):
        artifact = SignableArtifact("a.exe", ZERO, 1)
        report = evaluate_signing((artifact,), (), self.policy())
        self.assertEqual(report["decision"], Decision.INCOMPLETE.value)

    def test_wrong_signer_or_missing_timestamp_is_incomplete(self):
        artifact = SignableArtifact("a.exe", ZERO, 1)
        observation = SignatureObservation("a.exe", ZERO, ONE, True, True, False, "", "B" * 40, "vm")
        report = evaluate_signing((artifact,), (observation,), self.policy())
        self.assertGreaterEqual(len(report["failures"]), 2)


class TestOperationalRehearsals(unittest.TestCase):
    def test_default_set_contains_exactly_ten_rehearsals(self):
        self.assertEqual(len(default_rehearsals()), 10)
        self.assertEqual(len({item.rehearsal_id for item in default_rehearsals()}), 10)

    def test_rehearsal_requires_procedure_and_assertions(self):
        with self.assertRaises(OperationsError):
            Rehearsal("bad", "Bad", (), ("a",), "qa")

    def test_complete_campaign_passes(self):
        definitions = default_rehearsals()
        results = tuple(
            RehearsalResult(item.rehearsal_id, "Operator", "clean-vm", ZERO, {assertion: True for assertion in item.assertions}, 1.0)
            for item in definitions
        )
        report = evaluate_operations(definitions, results)
        self.assertEqual(report["decision"], Decision.PASS.value)

    def test_missing_rehearsal_is_incomplete(self):
        definitions = default_rehearsals()
        report = evaluate_operations(definitions, ())
        self.assertEqual(len(report["missing"]), 10)
        self.assertEqual(report["decision"], Decision.INCOMPLETE.value)

    def test_assertion_set_must_match_definition(self):
        definition = default_rehearsals()[0]
        result = RehearsalResult(definition.rehearsal_id, "O", "H", ZERO, {"other": True}, 1)
        report = evaluate_operations((definition,), (result,))
        self.assertTrue(any("assertion set" in item for item in report["invalid"]))

    def test_failed_assertion_invalidates_rehearsal(self):
        definition = default_rehearsals()[0]
        assertions = {item: True for item in definition.assertions}
        assertions[definition.assertions[0]] = False
        result = RehearsalResult(definition.rehearsal_id, "O", "H", ZERO, assertions, 1)
        report = evaluate_operations((definition,), (result,))
        self.assertTrue(any("failed" in item for item in report["invalid"]))


if __name__ == "__main__":
    unittest.main()
