# SPDX-License-Identifier: LGPL-2.1-or-later
"""Trusted time, transparency, rehearsal, and artifact-diff tests."""

from __future__ import annotations

import unittest

from foamcad.release.artifact_diff import ArtifactDiffError, DifferencePolicy, compare
from foamcad.release.clock import ClockError, ClockObservation, TimeSource, evaluate as evaluate_clock
from foamcad.release.rehearsals import REQUIRED_SCENARIOS, RehearsalError, RehearsalObservation, campaign, default_definitions, evaluate as evaluate_rehearsal
from foamcad.release.transparency import GENESIS, LogEntry, TransparencyError, Witness, append, checkpoint, evaluate_witnesses, verify_chain


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64
NOW = 10_000_000_000


def source(source_id: str, group: str, kind: str = "ntp") -> TimeSource:
    return TimeSource(source_id, kind, f"authority-{source_id}", ZERO, group)


def clock_observation(observation_id: str, group: str, **changes) -> ClockObservation:
    values = dict(observation_id=observation_id, host_id="host-a", source=source(f"source-{group}", group), local_ns=NOW, authority_ns=NOW - 100, round_trip_ns=20, uncertainty_ns=50, leap_indicator="none", captured_ns=NOW + 1)
    values.update(changes)
    return ClockObservation(**values)


class ClockTests(unittest.TestCase):
    def test_two_independent_sources_pass(self):
        result = evaluate_clock((clock_observation("clock-1", "a"), clock_observation("clock-2", "b")))
        self.assertEqual(result["decision"], "pass")
        self.assertEqual(result["observations"][0]["offset_ns"], 100)

    def test_single_source_group_fails(self):
        result = evaluate_clock((clock_observation("clock-1", "same"), clock_observation("clock-2", "same")))
        self.assertTrue(any("independent" in item for item in result["failures"]))

    def test_excessive_offset_fails(self):
        changed = clock_observation("clock-2", "b", local_ns=NOW + 3_000_000_000)
        result = evaluate_clock((clock_observation("clock-1", "a"), changed))
        self.assertTrue(any("offset" in item for item in result["failures"]))

    def test_unsynchronized_source_fails(self):
        changed = clock_observation("clock-2", "b", leap_indicator="unsynchronized")
        self.assertEqual(evaluate_clock((clock_observation("clock-1", "a"), changed))["decision"], "fail")

    def test_duplicate_observation_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_clock((clock_observation("clock-1", "a"), clock_observation("clock-1", "b")))

    def test_invalid_source_kind_rejected(self):
        with self.assertRaises(ClockError):
            source("bad", "group", kind="web-page")


def log_entries():
    first = append((), candidate_id="rc-1", artifact_name="FoamCAD.zip", artifact_sha256=ZERO, artifact_size=100, publication_receipt_sha256=ONE, published_ns=NOW)
    second = append((first,), candidate_id="rc-1", artifact_name="FoamCAD.exe", artifact_sha256=ONE, artifact_size=200, publication_receipt_sha256=TWO, published_ns=NOW + 1)
    return first, second


class TransparencyTests(unittest.TestCase):
    def test_append_builds_valid_chain(self):
        entries = log_entries()
        self.assertEqual(entries[0].previous_entry_sha256, GENESIS)
        self.assertEqual(entries[1].previous_entry_sha256, entries[0].entry_sha256)
        self.assertEqual(verify_chain(entries), ())

    def test_changed_previous_digest_detected(self):
        first, second = log_entries()
        changed = LogEntry(**({**second.__dict__, "previous_entry_sha256": ZERO}))
        self.assertTrue(any("previous-entry" in item for item in verify_chain((first, changed))))

    def test_duplicate_candidate_artifact_detected(self):
        first, _ = log_entries()
        duplicate = LogEntry(1, "rc-1", "foamcad.ZIP", ONE, 50, TWO, first.entry_sha256, NOW + 1)
        self.assertTrue(any("published twice" in item for item in verify_chain((first, duplicate))))

    def test_checkpoint_binds_log_head(self):
        entries = log_entries()
        record = checkpoint(entries)
        self.assertEqual(record["tree_size"], 2)
        self.assertEqual(record["head_sha256"], entries[-1].entry_sha256)

    def test_two_witness_organizations_pass(self):
        record = checkpoint(log_entries())
        witnesses = (Witness("w-1", "Org A", record["checkpoint_sha256"], ZERO, record["created_ns"] + 1), Witness("w-2", "Org B", record["checkpoint_sha256"], ONE, record["created_ns"] + 2))
        self.assertEqual(evaluate_witnesses(record, witnesses)["decision"], "pass")

    def test_one_witness_organization_fails(self):
        record = checkpoint(log_entries())
        witnesses = (Witness("w-1", "Org A", record["checkpoint_sha256"], ZERO, record["created_ns"] + 1), Witness("w-2", "org a", record["checkpoint_sha256"], ONE, record["created_ns"] + 2))
        self.assertTrue(any("organizations" in item for item in evaluate_witnesses(record, witnesses)["failures"]))

    def test_append_rejects_invalid_existing_chain(self):
        first, second = log_entries()
        bad = LogEntry(**({**second.__dict__, "sequence": 3}))
        with self.assertRaises(TransparencyError):
            append((first, bad), candidate_id="rc-2", artifact_name="a", artifact_sha256=ZERO, artifact_size=1, publication_receipt_sha256=ONE)


def rehearsal_observation(definition, **changes):
    values = dict(observation_id=f"obs-{definition.scenario_id}", scenario_id=definition.scenario_id, candidate_id="rc-1", operator_id="operator-1", environment_sha256=ZERO, completed_steps=definition.required_steps, artifact_digests=tuple((name, ONE) for name in definition.required_artifacts), duration_minutes=definition.maximum_minutes, unexpected_events=(), started_ns=NOW, ended_ns=NOW + 1)
    values.update(changes)
    return RehearsalObservation(**values)


class RehearsalTests(unittest.TestCase):
    def test_default_definitions_cover_exact_ten_scenarios(self):
        definitions = default_definitions()
        self.assertEqual(len(definitions), 10)
        self.assertEqual({item.scenario_id for item in definitions}, set(REQUIRED_SCENARIOS))

    def test_complete_campaign_passes(self):
        definitions = default_definitions()
        observations = tuple(rehearsal_observation(item) for item in definitions)
        self.assertEqual(campaign(definitions, observations)["decision"], "pass")

    def test_missing_scenario_is_incomplete(self):
        definitions = default_definitions()
        observations = tuple(rehearsal_observation(item) for item in definitions[:-1])
        result = campaign(definitions, observations)
        self.assertEqual(result["decision"], "incomplete")
        self.assertTrue(any("missing observation" in item for item in result["failures"]))

    def test_missing_step_fails_rehearsal(self):
        definition = default_definitions()[0]
        observation = rehearsal_observation(definition, completed_steps=definition.required_steps[:-1])
        self.assertEqual(evaluate_rehearsal(definition, observation)["decision"], "fail")

    def test_missing_artifact_fails_rehearsal(self):
        definition = default_definitions()[0]
        observation = rehearsal_observation(definition, artifact_digests=())
        self.assertTrue(evaluate_rehearsal(definition, observation)["failures"])

    def test_unexpected_event_requires_disposition(self):
        definition = default_definitions()[0]
        observation = rehearsal_observation(definition, unexpected_events=("network outage",))
        self.assertTrue(any("unexpected" in item for item in evaluate_rehearsal(definition, observation)["failures"]))

    def test_scenario_mismatch_rejected(self):
        definition = default_definitions()[0]
        observation = rehearsal_observation(default_definitions()[1])
        with self.assertRaises(RehearsalError):
            evaluate_rehearsal(definition, observation)


def manifest(revision="abcdef0", profile="standard", entries=()):
    return {"manifest_sha256": ZERO, "source_revision": revision, "profile": profile, "entries": list(entries)}


def entry(path, digest=ZERO, size=1):
    return {"path": path, "sha256": digest, "size": size}


class ArtifactDiffTests(unittest.TestCase):
    def test_identical_manifests_pass(self):
        value = manifest(entries=(entry("bin/app.exe"),))
        self.assertEqual(compare(value, value)["decision"], "pass")

    def test_changed_artifact_fails(self):
        left = manifest(entries=(entry("bin/app.exe", ZERO),))
        right = manifest(entries=(entry("bin/app.exe", ONE),))
        self.assertEqual(compare(left, right)["decision"], "fail")

    def test_explicit_changed_path_can_be_accepted(self):
        left = manifest(entries=(entry("data/build.txt", ZERO),))
        right = manifest(entries=(entry("data/build.txt", ONE),))
        result = compare(left, right, DifferencePolicy(allowed_changed_paths=("data/build.txt",)))
        self.assertEqual(result["decision"], "pass")
        self.assertTrue(result["differences"][0]["accepted"])

    def test_addition_not_accepted_by_changed_path_allowlist(self):
        left = manifest()
        right = manifest(entries=(entry("data/build.txt", ONE),))
        self.assertEqual(compare(left, right, DifferencePolicy(allowed_changed_paths=("data/build.txt",)))["decision"], "fail")

    def test_revision_difference_fails(self):
        self.assertTrue(any("revision" in item for item in compare(manifest(), manifest(revision="1234567"))["failures"]))

    def test_casefolded_duplicate_rejected(self):
        value = manifest(entries=(entry("bin/A.dll"), entry("BIN/a.dll")))
        with self.assertRaises(ArtifactDiffError):
            compare(value, manifest())


if __name__ == "__main__":
    unittest.main()
