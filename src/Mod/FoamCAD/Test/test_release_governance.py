# SPDX-License-Identifier: LGPL-2.1-or-later
"""Governance tests for schemas, baseline, invalidation, approvals and archive."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from foamcad.release.approvals import (
    ApproverIdentity,
    ApprovalError,
    AuthorityPolicy,
    evaluate as evaluate_approvals,
    hardened_authorities,
)
from foamcad.release.archive import ArchiveError, build_manifest, seal, verify
from foamcad.release.baseline import (
    BaselineError,
    SourceEntry,
    attest,
    compare,
    inventory_source,
    parse_porcelain_v2,
)
from foamcad.release.invalidation import (
    EvidenceNode,
    InvalidationError,
    evaluate as evaluate_invalidation,
    snapshot,
)
from foamcad.release.model import Approval, Decision, digest_file, digest_value
from foamcad.release.policy import PolicyError, ReleasePolicy, weakening
from foamcad.release.schemas import SCHEMAS, SchemaError, SchemaRegistry, audit_schema_directory


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64


def policy(**changes) -> ReleasePolicy:
    values = {
        "version": 1,
        "minimum_soak_cycles": 50,
        "minimum_soak_seconds": 28800,
        "minimum_corpus_repetitions": 3,
        "required_profiles": ("standard", "full", "worker"),
        "required_gates": tuple("ABCDEFGHI"),
        "required_authorities": ("architect", "qa", "release", "security", "licensing", "product"),
        "supported_windows": ("windows-10", "windows-11"),
        "lifecycle_privileges": ("administrator", "standard-user"),
        "fail_security_severity": "medium",
        "reject_dirty": True,
        "reject_test_doubles": True,
        "reject_untracked_evidence": True,
    }
    values.update(changes)
    return ReleasePolicy(**values)


class BaselineTests(unittest.TestCase):
    def test_clean_porcelain_is_clean(self):
        state = parse_porcelain_v2("# branch.head release\n", revision="abcdef012345")
        self.assertTrue(state.clean)
        self.assertEqual(state.branch, "release")

    def test_modified_porcelain_is_dirty(self):
        state = parse_porcelain_v2(
            "# branch.head main\n1 .M N... 100644 100644 100644 abc def file.py\n",
            revision="abcdef0",
        )
        self.assertFalse(state.clean)
        self.assertEqual(len(state.dirty_records), 1)

    def test_rejects_non_hex_revision(self):
        with self.assertRaises(BaselineError):
            parse_porcelain_v2("", revision="release")

    def test_inventory_hashes_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.txt").write_text("alpha", "utf-8")
            (root / "b.txt").write_text("beta", "utf-8")
            result = inventory_source(root, ("b.txt", "a.txt"))
            self.assertEqual([item.path for item in result], ["a.txt", "b.txt"])
            self.assertEqual(result[0].sha256, digest_file(root / "a.txt"))

    def test_inventory_rejects_missing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(BaselineError):
                inventory_source(Path(temporary), ("missing.txt",))

    def test_inventory_rejects_case_collision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "Readme").write_text("x", "utf-8")
            with self.assertRaises(BaselineError):
                inventory_source(root, ("Readme", "README"))

    def test_attestation_rejects_dirty_source(self):
        vcs = parse_porcelain_v2("? untracked.txt", revision="abcdef0")
        with self.assertRaises(BaselineError):
            attest(vcs, (SourceEntry("a", ZERO, 0),))

    def test_attestation_binds_inventory(self):
        vcs = parse_porcelain_v2("# branch.head main", revision="abcdef0")
        result = attest(vcs, (SourceEntry("a", ZERO, 0), SourceEntry("b", ONE, 1)))
        self.assertEqual(result["format"], "foamcad.source-baseline")
        self.assertEqual(len(result["attestation_sha256"]), 64)
        self.assertEqual(result["entries"][0]["path"], "a")

    def test_compare_reports_add_remove_change(self):
        left = {"revision": "a", "source_root_sha256": ZERO, "submodules": {}, "entries": [
            {"path": "removed", "sha256": ZERO, "size": 1},
            {"path": "changed", "sha256": ZERO, "size": 1},
        ]}
        right = {"revision": "b", "source_root_sha256": ONE, "submodules": {}, "entries": [
            {"path": "added", "sha256": ZERO, "size": 1},
            {"path": "changed", "sha256": ONE, "size": 1},
        ]}
        result = compare(left, right)
        self.assertIn("revision differs", result)
        self.assertIn("added: added", result)
        self.assertIn("removed: removed", result)
        self.assertIn("changed: changed", result)


class InvalidationTests(unittest.TestCase):
    def test_unchanged_dependency_is_valid(self):
        nodes = (EvidenceNode("source", ZERO), EvidenceNode("build", ONE, ("source",), (("source", ZERO),)))
        self.assertEqual(evaluate_invalidation(nodes), ())

    def test_changed_dependency_invalidates_consumer(self):
        nodes = (EvidenceNode("source", ONE), EvidenceNode("build", TWO, ("source",), (("source", ZERO),)))
        result = evaluate_invalidation(nodes)
        self.assertEqual(result[0].node_id, "build")
        self.assertTrue(result[0].direct)

    def test_staleness_propagates_transitively(self):
        nodes = (
            EvidenceNode("source", ONE),
            EvidenceNode("build", TWO, ("source",), (("source", ZERO),)),
            EvidenceNode("tests", ZERO, ("build",), (("build", TWO),)),
        )
        result = {item.node_id: item for item in evaluate_invalidation(nodes)}
        self.assertIn("build", result)
        self.assertIn("tests", result)
        self.assertFalse(result["tests"].direct)

    def test_missing_dependency_is_error(self):
        node = EvidenceNode("build", ZERO, ("source",), (("source", ZERO),))
        with self.assertRaises(InvalidationError):
            evaluate_invalidation((node,))

    def test_cycle_is_error(self):
        left = EvidenceNode("left", ZERO, ("right",), (("right", ONE),))
        right = EvidenceNode("right", ONE, ("left",), (("left", ZERO),))
        with self.assertRaises(InvalidationError):
            evaluate_invalidation((left, right))

    def test_snapshot_is_fail_closed(self):
        nodes = (EvidenceNode("source", ONE), EvidenceNode("build", TWO, ("source",), (("source", ZERO),)))
        result = snapshot(nodes)
        self.assertFalse(result["valid"])
        self.assertEqual(result["format"], "foamcad.evidence-invalidation")


class ApprovalTests(unittest.TestCase):
    def approval(self, authority="qa", approver="alice", subject=ZERO, decision=Decision.PASS, age=0):
        return Approval(authority, subject, decision, approver, approved_ns=100_000_000_000 - age)

    def test_valid_approval_passes(self):
        rule = AuthorityPolicy("qa", 1, ("alice",))
        result = evaluate_approvals(
            ZERO, (rule,), (self.approval(),), {"alice": ApproverIdentity("alice", ("qa",))},
            now_ns=100_000_000_000,
        )
        self.assertEqual(result["decision"], "pass")

    def test_wrong_subject_does_not_pass(self):
        rule = AuthorityPolicy("qa", 1, ("alice",))
        result = evaluate_approvals(
            ZERO, (rule,), (self.approval(subject=ONE),), {"alice": ApproverIdentity("alice", ("qa",))},
            now_ns=100_000_000_000,
        )
        self.assertEqual(result["decision"], "incomplete")
        self.assertTrue(any("another subject" in item for item in result["failures"]))

    def test_forbidden_role_rejected(self):
        rule = AuthorityPolicy("qa", 1, ("alice",), forbidden_roles=("implementer",))
        result = evaluate_approvals(
            ZERO, (rule,), (self.approval(),), {"alice": ApproverIdentity("alice", ("implementer",))},
            now_ns=100_000_000_000,
        )
        self.assertTrue(any("conflicting role" in item for item in result["failures"]))

    def test_expired_approval_rejected(self):
        rule = AuthorityPolicy("qa", 1, ("alice",), expires_after_seconds=60)
        old = self.approval(age=61_000_000_000)
        result = evaluate_approvals(
            ZERO, (rule,), (old,), {"alice": ApproverIdentity("alice", ("qa",))},
            now_ns=100_000_000_000,
        )
        self.assertTrue(any("expired" in item for item in result["failures"]))

    def test_hardened_policy_has_six_authorities(self):
        result = hardened_authorities()
        self.assertEqual(len(result), 6)
        self.assertEqual({item.authority for item in result}, {"architect", "qa", "release", "security", "licensing", "product"})

    def test_bad_authority_policy_is_rejected(self):
        with self.assertRaises(ApprovalError):
            AuthorityPolicy("qa", 0, ("alice",))


class ArchiveTests(unittest.TestCase):
    def test_manifest_is_sorted_and_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "z.txt").write_text("z", "utf-8")
            (root / "a.json").write_text("{}", "utf-8")
            result = build_manifest(root, candidate_id="rc-1")
            self.assertEqual([item["path"] for item in result["entries"]], ["a.json", "z.txt"])
            self.assertEqual(result["entries"][0]["media_type"], "application/json")

    def test_sealed_archive_verifies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "artifact.bin").write_bytes(b"payload")
            seal(root, candidate_id="rc-1")
            self.assertEqual(verify(root), ())

    def test_changed_archive_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "artifact.bin"
            target.write_bytes(b"payload")
            seal(root, candidate_id="rc-1")
            target.write_bytes(b"changed")
            self.assertTrue(any("changed" in item for item in verify(root)))

    def test_untracked_archive_file_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "artifact.bin").write_bytes(b"payload")
            seal(root, candidate_id="rc-1")
            (root / "late.txt").write_text("late", "utf-8")
            self.assertIn("untracked: late.txt", verify(root))

    def test_archive_cannot_be_resealed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "artifact.bin").write_bytes(b"payload")
            seal(root, candidate_id="rc-1")
            with self.assertRaises(ArchiveError):
                seal(root, candidate_id="rc-1")


class PolicyTests(unittest.TestCase):
    def test_policy_digest_is_stable(self):
        self.assertEqual(policy().policy_sha256, policy().policy_sha256)

    def test_gate_set_must_be_exact(self):
        with self.assertRaises(PolicyError):
            policy(required_gates=tuple("ABCDEFGH"))

    def test_profile_set_must_be_exact(self):
        with self.assertRaises(PolicyError):
            policy(required_profiles=("standard", "worker"))

    def test_stronger_policy_is_accepted(self):
        candidate = policy(version=2, minimum_soak_cycles=60, required_authorities=policy().required_authorities + ("operations",))
        self.assertEqual(weakening(policy(), candidate), ())

    def test_all_weakening_modes_are_reported(self):
        candidate = policy(
            version=1,
            minimum_soak_cycles=1,
            minimum_soak_seconds=1,
            minimum_corpus_repetitions=1,
            required_authorities=("qa",),
            supported_windows=("windows-11",),
            lifecycle_privileges=("administrator",),
            fail_security_severity="critical",
            reject_dirty=False,
            reject_test_doubles=False,
            reject_untracked_evidence=False,
        )
        result = weakening(policy(), candidate)
        self.assertGreaterEqual(len(result), 10)

    def test_load_json_rejects_missing_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "policy.json"
            path.write_text("{}", "utf-8")
            with self.assertRaises(PolicyError):
                ReleasePolicy.from_json(path)


class SchemaTests(unittest.TestCase):
    @property
    def schema_root(self):
        return Path(__file__).parents[1] / "Resources" / "schemas"

    def test_all_registered_schemas_load(self):
        registry = SchemaRegistry(self.schema_root)
        self.assertEqual(len(registry.inventory()), len(SCHEMAS))

    def test_schema_directory_audit_passes(self):
        self.assertEqual(audit_schema_directory(self.schema_root), ())

    def test_unknown_schema_is_rejected(self):
        with self.assertRaises(SchemaError):
            SchemaRegistry(self.schema_root).load("unknown")

    def test_known_envelope_is_identified(self):
        descriptor = SchemaRegistry(self.schema_root).check_envelope({
            "format": "foamcad.release-archive", "version": 1,
        })
        self.assertEqual(descriptor.name, "archive-manifest")

    def test_unknown_envelope_is_rejected(self):
        with self.assertRaises(SchemaError):
            SchemaRegistry(self.schema_root).check_envelope({"format": "vendor.unknown", "version": 1})

    def test_wrong_version_is_rejected(self):
        with self.assertRaises(SchemaError):
            SchemaRegistry(self.schema_root).check_envelope({
                "format": "foamcad.release-archive", "version": 2,
            })

    def test_inventory_digests_are_lowercase_sha256(self):
        for record in SchemaRegistry(self.schema_root).inventory():
            self.assertRegex(record["sha256"], r"^[0-9a-f]{64}$")

    def test_closed_objects_define_every_required_property(self):
        failures = []

        def inspect(value, *, schema_name, path="$"):
            if isinstance(value, dict):
                if value.get("type") == "object" and value.get("additionalProperties") is False:
                    missing = sorted(
                        set(value.get("required", ()))
                        - set(value.get("properties", {}))
                    )
                    if missing:
                        failures.append(f"{schema_name} {path}: {missing}")
                for key, child in value.items():
                    inspect(child, schema_name=schema_name, path=f"{path}.{key}")
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    inspect(child, schema_name=schema_name, path=f"{path}[{index}]")

        registry = SchemaRegistry(self.schema_root)
        for descriptor in SCHEMAS:
            inspect(registry.load(descriptor.name), schema_name=descriptor.name)
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
