# SPDX-License-Identifier: LGPL-2.1-or-later
"""Adversarial tests for release-domain types and the evidence chain."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

from foamcad.release.evidence import EvidenceError, EvidenceStore, verify_seal
from foamcad.release.model import (
    Approval,
    Decision,
    EvidenceRef,
    Finding,
    Provenance,
    ReleaseDataError,
    Requirement,
    Severity,
    atomic_json,
    canonical_bytes,
    decision_from_findings,
    digest_file,
    digest_value,
    identifier,
    load_json,
    relative_path,
    sha256_text,
    unique,
)


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64


def provenance(*, dirty=False, revision="abcdef123456", build=TWO, profile="standard"):
    return Provenance(
        source_revision=revision, dirty=dirty, profile=profile, platform="windows-x86_64",
        matrix_sha256=ZERO, corpus_sha256=ONE, build_sha256=build, created_ns=1,
    )


class TestCanonicalSerialization(unittest.TestCase):
    def test_mapping_order_does_not_change_digest(self):
        self.assertEqual(digest_value({"b": 2, "a": 1}), digest_value({"a": 1, "b": 2}))

    def test_tuple_and_list_have_same_interchange_digest(self):
        self.assertEqual(digest_value({"x": (1, 2)}), digest_value({"x": [1, 2]}))

    def test_set_is_sorted_for_stability(self):
        self.assertEqual(canonical_bytes({"x": {"b", "a"}}), b'{"x":["a","b"]}')

    def test_non_finite_float_is_refused(self):
        for value in (math.nan, math.inf, -math.inf):
            with self.assertRaises(ReleaseDataError):
                canonical_bytes(value)

    def test_unknown_object_type_is_refused(self):
        with self.assertRaises(ReleaseDataError):
            canonical_bytes(object())

    def test_atomic_json_round_trip(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "nested" / "value.json"
            atomic_json(path, {"z": 1, "a": [2, 3]})
            self.assertEqual(load_json(path), {"a": [2, 3], "z": 1})
            self.assertTrue(path.read_bytes().endswith(b"\n"))

    def test_load_json_wraps_parse_error(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "bad.json"
            path.write_text("{", "utf-8")
            with self.assertRaises(ReleaseDataError):
                load_json(path)


class TestValidationHelpers(unittest.TestCase):
    def test_identifier_accepts_namespaced_release_ids(self):
        self.assertEqual(identifier("I.SECURITY/check-1"), "I.SECURITY/check-1")

    def test_identifier_rejects_spaces_shell_and_empty(self):
        for value in ("", "has space", ";rm", "x" * 129):
            with self.assertRaises(ReleaseDataError, msg=value):
                identifier(value)

    def test_digest_rejects_uppercase_short_and_nonhex(self):
        for value in ("A" * 64, "0" * 63, "g" * 64):
            with self.assertRaises(ReleaseDataError):
                sha256_text(value)

    def test_relative_path_normalizes_separators(self):
        self.assertEqual(relative_path("records\\one.json"), "records/one.json")

    def test_relative_path_rejects_escape_absolute_drive_and_dot(self):
        for value in ("../x", "/x", "C:/x", "a/./x", ""):
            with self.assertRaises(ReleaseDataError, msg=value):
                relative_path(value)

    def test_unique_preserves_order(self):
        self.assertEqual(unique(("b", "a"), what="items"), ("b", "a"))

    def test_unique_rejects_duplicates(self):
        with self.assertRaisesRegex(ReleaseDataError, "duplicate"):
            unique(("a", "b", "a"), what="items")


class TestDomainTypes(unittest.TestCase):
    def test_clean_complete_provenance_is_promotable(self):
        item = provenance()
        self.assertTrue(item.promotable)
        self.assertEqual(len(item.identity), 64)

    def test_dirty_unknown_or_unbuilt_provenance_is_not_promotable(self):
        self.assertFalse(provenance(dirty=True).promotable)
        self.assertFalse(provenance(revision="unknown").promotable)
        self.assertFalse(provenance(build="").promotable)

    def test_provenance_identity_ignores_creation_time(self):
        first = provenance()
        second = Provenance(**{**first.__dict__, "created_ns": 99})
        self.assertEqual(first.identity, second.identity)

    def test_provenance_from_dict_rejects_unknown_field(self):
        value = provenance().to_dict() | {"surprise": 1}
        with self.assertRaises(ReleaseDataError):
            Provenance.from_dict(value)

    def test_evidence_ref_validates_every_boundary_field(self):
        item = EvidenceRef("check-1", "records/check-1.json", ZERO, "foamcad.check", 1, ONE)
        self.assertEqual(item.path, "records/check-1.json")

    def test_evidence_version_must_be_positive(self):
        with self.assertRaises(ReleaseDataError):
            EvidenceRef("check", "r.json", ZERO, "foamcad.check", 0)

    def test_high_finding_blocks_without_waiver(self):
        finding = Finding("SEC-1", Severity.HIGH, "Unsafe", "A real detail")
        self.assertTrue(finding.blocking)
        waived = Finding("SEC-2", Severity.CRITICAL, "Known", "Detail", waiver="W-1")
        self.assertFalse(waived.blocking)

    def test_low_and_medium_findings_do_not_block(self):
        for severity in (Severity.INFO, Severity.LOW, Severity.MEDIUM):
            self.assertFalse(Finding(f"F-{severity.value}", severity, "Title", "Detail").blocking)

    def test_requirement_rejects_duplicate_evidence_formats(self):
        with self.assertRaises(ReleaseDataError):
            Requirement("R.ONE", "One", "A", ("x", "x"))

    def test_approval_requires_identity_and_approver(self):
        approval = Approval("qa", ZERO, Decision.PASS, "Reviewer", 1)
        self.assertEqual(approval.decision, Decision.PASS)
        with self.assertRaises(ReleaseDataError):
            Approval("qa", ZERO, Decision.PASS, "", 1)

    def test_decision_precedence(self):
        blocking = Finding("F-1", Severity.HIGH, "Title", "Detail")
        self.assertEqual(decision_from_findings([blocking], complete=True), Decision.FAIL)
        self.assertEqual(decision_from_findings([], complete=False), Decision.INCOMPLETE)
        self.assertEqual(decision_from_findings([], complete=True, externally_blocked=True), Decision.BLOCKED)
        self.assertEqual(decision_from_findings([], complete=True), Decision.PASS)


class EvidenceStoreCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "evidence"
        self.store = EvidenceStore(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def add(self, evidence_id="unit", prov=None):
        return self.store.add(
            evidence_id, format_name="foamcad.unit", version=1,
            payload={"passed": 10, "failed": 0}, provenance=prov or provenance(),
            created_ns=10,
        )


class TestEvidenceStore(EvidenceStoreCase):
    def test_initialize_creates_empty_verified_index(self):
        self.store.initialize()
        report = self.store.verify(require_clean=False)
        self.assertTrue(report.ok)
        self.assertEqual(report.records, 0)
        self.assertFalse(report.promotable)

    def test_add_get_and_references(self):
        reference = self.add()
        self.assertEqual(reference, self.store.references()[0])
        record = self.store.get("unit")
        self.assertEqual(record["payload"]["passed"], 10)
        self.assertEqual(record["record_sha256"], digest_value({k: v for k, v in record.items() if k != "record_sha256"}))

    def test_clean_single_provenance_verifies_and_promotes(self):
        self.add()
        report = self.store.verify(require_clean=True)
        self.assertTrue(report.ok)
        self.assertTrue(report.promotable)
        self.assertEqual(report.verified, 1)

    def test_dirty_record_is_technically_valid_but_not_promotable(self):
        self.add(prov=provenance(dirty=True))
        ordinary = self.store.verify()
        self.assertTrue(ordinary.ok)
        self.assertFalse(ordinary.promotable)
        strict = self.store.verify(require_clean=True)
        self.assertFalse(strict.ok)
        self.assertIn("DIRTY_PROVENANCE", {item.code for item in strict.issues})

    def test_duplicate_evidence_id_is_refused(self):
        self.add()
        with self.assertRaisesRegex(EvidenceError, "already exists"):
            self.add()

    def test_byte_tampering_is_detected(self):
        reference = self.add()
        path = self.root / reference.path
        path.write_text(path.read_text("utf-8") + " ", "utf-8")
        report = self.store.verify()
        self.assertFalse(report.ok)
        self.assertIn("BYTE_DIGEST_MISMATCH", {item.code for item in report.issues})

    def test_record_body_tampering_cannot_be_hidden_by_reindexing_bytes(self):
        reference = self.add()
        path = self.root / reference.path
        record = load_json(path)
        record["payload"]["failed"] = 1
        atomic_json(path, record)
        index = load_json(self.store.index_path)
        index["records"][0]["sha256"] = digest_file(path)
        index["records_sha256"] = digest_value(index["records"])
        atomic_json(self.store.index_path, index)
        report = self.store.verify()
        self.assertIn("RECORD_INVALID", {item.code for item in report.issues})

    def test_index_body_digest_tampering_is_detected(self):
        self.add()
        index = load_json(self.store.index_path)
        index["records"][0]["format"] = "foamcad.lie"
        atomic_json(self.store.index_path, index)
        report = self.store.verify()
        self.assertIn("INDEX_INVALID", {item.code for item in report.issues})

    def test_missing_record_is_detected(self):
        reference = self.add()
        (self.root / reference.path).unlink()
        report = self.store.verify()
        self.assertIn("RECORD_MISSING", {item.code for item in report.issues})

    def test_untracked_json_is_fail_closed(self):
        self.add()
        atomic_json(self.store.records_dir / "extra.json", {"hello": "world"})
        strict = self.store.verify(reject_untracked=True)
        relaxed = self.store.verify(reject_untracked=False)
        self.assertIn("UNTRACKED_RECORD", {item.code for item in strict.issues})
        self.assertTrue(relaxed.ok)

    def test_mixed_provenance_is_detected(self):
        self.add("one")
        self.add("two", provenance(profile="worker"))
        report = self.store.verify()
        self.assertIn("MIXED_PROVENANCE", {item.code for item in report.issues})

    def test_get_unknown_raises_key_error(self):
        self.store.initialize()
        with self.assertRaises(KeyError):
            self.store.get("missing")

    def test_get_detects_changed_bytes(self):
        reference = self.add()
        (self.root / reference.path).write_text("{}\n", "utf-8")
        with self.assertRaises(EvidenceError):
            self.store.get("unit")

    def test_seal_and_verify_round_trip(self):
        self.add("one")
        self.add("two")
        seal_path = Path(self.temp.name) / "seal.json"
        seal = self.store.seal(seal_path, campaign_id="rc-1")
        self.assertEqual(len(seal["records"]), 2)
        ok, errors = verify_seal(self.root, seal_path)
        self.assertTrue(ok, errors)

    def test_dirty_store_cannot_be_sealed(self):
        self.add(prov=provenance(dirty=True))
        with self.assertRaises(EvidenceError):
            self.store.seal(Path(self.temp.name) / "seal.json", campaign_id="rc-1")

    def test_seal_detects_later_index_change(self):
        self.add("one")
        seal_path = Path(self.temp.name) / "seal.json"
        self.store.seal(seal_path, campaign_id="rc-1")
        self.add("two")
        ok, errors = verify_seal(self.root, seal_path)
        self.assertFalse(ok)
        self.assertTrue(any("changed" in item or "differs" in item for item in errors))

    def test_seal_body_tampering_is_detected(self):
        self.add()
        seal_path = Path(self.temp.name) / "seal.json"
        self.store.seal(seal_path, campaign_id="rc-1")
        value = load_json(seal_path)
        value["campaign_id"] = "rc-2"
        atomic_json(seal_path, value)
        ok, errors = verify_seal(self.root, seal_path)
        self.assertFalse(ok)
        self.assertIn("seal body digest mismatch", errors)


if __name__ == "__main__":
    unittest.main()
