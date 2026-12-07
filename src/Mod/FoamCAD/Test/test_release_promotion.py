# SPDX-License-Identifier: LGPL-2.1-or-later
"""Candidate assembly, extensions, publication, and support-bundle tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from foamcad.release.assembly import AssemblyError, CatalogEntry, RequirementBinding, PromotionLock, assemble, create_promotion_lock, evaluate_binding, verify_promotion_lock
from foamcad.release.candidate import RequirementResult
from foamcad.release.extensions import ExtensionDefinition, ExtensionError, ExtensionPermission, ExtensionPolicy, evaluate_extension, evaluate_registry, inventory
from foamcad.release.model import Decision, EvidenceRef, Finding, Provenance, Requirement, Severity, digest_file
from foamcad.release.publication import PublicationArtifact, PublicationError, PublicationObject, PublicationReceipt, PublicationRequest, evaluate as evaluate_publication
from foamcad.release.support_bundle import DiagnosticInput, SupportBundleError, assemble as assemble_support, redact, verify as verify_support


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64
NOW = 10_000_000_000_000


def provenance(**changes):
    values = dict(source_revision="abcdef0", dirty=False, profile="standard", platform="windows-x64", matrix_sha256=ZERO, corpus_sha256=ONE, build_sha256=TWO, created_ns=NOW)
    values.update(changes)
    return Provenance(**values)


def requirement(**changes):
    values = dict(requirement_id="I.TEST", title="Test requirement", gate="I", required_evidence=("foamcad.test",), authorities=())
    values.update(changes)
    return Requirement(**values)


def catalog(**changes):
    evidence = EvidenceRef("EV-1", "evidence/test.json", ZERO, "foamcad.test", 1)
    values = dict(evidence=evidence, candidate_id="rc-1", source_revision="abcdef0", decision=Decision.PASS, verified=True, stale=False, external=True, formal=True, created_ns=NOW)
    values.update(changes)
    return CatalogEntry(**values)


class AssemblyTests(unittest.TestCase):
    def test_valid_binding_passes(self):
        result = evaluate_binding(requirement(), RequirementBinding("I.TEST", ("EV-1",)), {"EV-1": catalog()}, candidate_id="rc-1", source_revision="abcdef0", now_ns=NOW + 1)
        self.assertEqual(result.status, Decision.PASS)

    def test_missing_binding_incomplete(self):
        result = evaluate_binding(requirement(), None, {}, candidate_id="rc-1", source_revision="abcdef0", now_ns=NOW)
        self.assertEqual(result.status, Decision.INCOMPLETE)

    def test_unknown_evidence_fails(self):
        result = evaluate_binding(requirement(), RequirementBinding("I.TEST", ("missing",)), {}, candidate_id="rc-1", source_revision="abcdef0", now_ns=NOW)
        self.assertEqual(result.status, Decision.FAIL)

    def test_stale_evidence_incomplete(self):
        entry = catalog(stale=True)
        result = evaluate_binding(requirement(), RequirementBinding("I.TEST", ("EV-1",)), {"EV-1": entry}, candidate_id="rc-1", source_revision="abcdef0", now_ns=NOW)
        self.assertEqual(result.status, Decision.INCOMPLETE)

    def test_external_requirement_rejects_local_record(self):
        entry = catalog(external=False)
        req = requirement(external=True)
        result = evaluate_binding(req, RequirementBinding("I.TEST", ("EV-1",)), {"EV-1": entry}, candidate_id="rc-1", source_revision="abcdef0", now_ns=NOW)
        self.assertEqual(result.status, Decision.BLOCKED)

    def test_blocking_finding_fails(self):
        finding = Finding("FIND-1", Severity.HIGH, "blocker", "detail")
        entry = catalog(findings=(finding,))
        result = evaluate_binding(requirement(), RequirementBinding("I.TEST", ("EV-1",)), {"EV-1": entry}, candidate_id="rc-1", source_revision="abcdef0", now_ns=NOW)
        self.assertEqual(result.status, Decision.FAIL)

    def test_assemble_reports_unused_evidence(self):
        extra_ref = EvidenceRef("EV-2", "evidence/extra.json", ONE, "foamcad.test", 1)
        extra = catalog(evidence=extra_ref)
        result = assemble("rc-1", provenance(), (catalog(), extra), (RequirementBinding("I.TEST", ("EV-1",)),), requirements=(requirement(),), now_ns=NOW)
        self.assertEqual(result["unused_evidence"], ["EV-2"])

    def test_unknown_requirement_binding_rejected(self):
        with self.assertRaises(AssemblyError):
            assemble("rc-1", provenance(), (catalog(),), (RequirementBinding("UNKNOWN", ("EV-1",)),), requirements=(requirement(),), now_ns=NOW)

    def test_nonpassing_assembly_cannot_lock(self):
        assembly = {"candidate": {"decision": "incomplete"}}
        with self.assertRaises(AssemblyError):
            create_promotion_lock(assembly, ZERO, {"decision": "pass"}, ONE, "v1")

    def test_lock_verification_reports_every_mismatch(self):
        lock = PromotionLock("rc-1", ZERO, ONE, TWO, ZERO, "abcdef0", "v1.0.0", NOW)
        result = verify_promotion_lock(lock, {})
        self.assertEqual(len(result), 6)


class ExtensionTests(unittest.TestCase):
    def policy(self):
        return ExtensionPolicy(("FoamCAD",), ("document.read",), ("process.execute",))

    def definition(self, root, **changes):
        file_path = root / "main.py"
        values = dict(extension_id="example", version="1.0.0", publisher="FoamCAD", root="example", entry_points=("main.py",), permissions=(ExtensionPermission("document.read", "inspect selected document"),), files=(("main.py", digest_file(file_path)),), signature_sha256=ZERO, production_approved=True)
        values.update(changes)
        return ExtensionDefinition(**values)

    def setup_extension(self, temporary):
        root = Path(temporary)
        extension = root / "example"
        extension.mkdir()
        (extension / "main.py").write_text("def activate(): pass\n", "utf-8")
        return root, extension

    def test_approved_locked_extension_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, extension = self.setup_extension(temporary)
            self.assertEqual(evaluate_extension(self.definition(extension), self.policy(), extension)["decision"], "pass")

    def test_untracked_extension_file_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, extension = self.setup_extension(temporary)
            definition = self.definition(extension)
            (extension / "late.py").write_text("late", "utf-8")
            self.assertEqual(evaluate_extension(definition, self.policy(), extension)["decision"], "fail")

    def test_forbidden_permission_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, extension = self.setup_extension(temporary)
            definition = self.definition(extension, permissions=(ExtensionPermission("process.execute", "legacy tool"),))
            self.assertEqual(evaluate_extension(definition, self.policy(), extension)["decision"], "fail")

    def test_missing_signature_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, extension = self.setup_extension(temporary)
            self.assertEqual(evaluate_extension(self.definition(extension, signature_sha256=""), self.policy(), extension)["decision"], "fail")

    def test_worker_rejects_interactive_extensions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, extension = self.setup_extension(temporary)
            result = evaluate_registry((self.definition(extension),), self.policy(), root, profile="worker")
            self.assertEqual(result["decision"], "fail")

    def test_symlink_inventory_rejected_when_supported(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.write_text("x", "utf-8")
            link = root / "link"
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("symlink creation unavailable")
            with self.assertRaises(ExtensionError):
                inventory(root)


class PublicationTests(unittest.TestCase):
    def request(self, **changes):
        values = dict(request_id="publish-1", candidate_id="rc-1", channel="release-candidate", repository_id="repository-1", artifacts=(PublicationArtifact("FoamCAD.zip", ZERO, 100, "application/zip"),), retention_class="candidate", immutable=True, created_ns=NOW)
        values.update(changes)
        return PublicationRequest(**values)

    def receipt(self, request, **changes):
        values = dict(receipt_id="receipt-1", request_sha256=request.request_sha256, repository_id="repository-1", channel="release-candidate", objects=(PublicationObject("FoamCAD.zip", ZERO, ZERO, 100, "object-1", "version-1", True),), published_ns=NOW + 1, operator_id="operator-1")
        values.update(changes)
        return PublicationReceipt(**values)

    def test_valid_publication_passes(self):
        request = self.request()
        self.assertEqual(evaluate_publication(request, self.receipt(request))["decision"], "pass")

    def test_changed_published_bytes_fail(self):
        request = self.request()
        changed = PublicationObject("FoamCAD.zip", ZERO, ONE, 100, "object-1", "version-1", True)
        result = evaluate_publication(request, self.receipt(request, objects=(changed,)))
        self.assertTrue(any("bytes changed" in item for item in result["failures"]))

    def test_mutable_candidate_publication_rejected(self):
        with self.assertRaises(PublicationError):
            self.request(immutable=False)

    def test_wrong_repository_fails(self):
        request = self.request()
        self.assertTrue(evaluate_publication(request, self.receipt(request, repository_id="wrong"))["failures"])

    def test_missing_object_fails(self):
        request = self.request()
        result = evaluate_publication(request, self.receipt(request, objects=()))
        self.assertEqual(result["decision"], "fail")


class SupportBundleTests(unittest.TestCase):
    def test_redact_removes_secret_email_and_user(self):
        content = b"password=supersecret123 user@example.com C:\\Users\\Alice\\file"
        redacted, records = redact(content)
        self.assertNotIn(b"supersecret123", redacted)
        self.assertNotIn(b"user@example.com", redacted)
        self.assertNotIn(b"Alice", redacted)
        self.assertTrue(records)

    def test_support_bundle_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "log.txt").write_text("password=supersecret123", "utf-8")
            output = root / "support.zip"
            result = assemble_support(root, output, (DiagnosticInput("log.txt", "diagnostics/log.txt", "text/plain"),), candidate_id="rc-1", support_case_id="case-1")
            self.assertEqual(len(result["entries"]), 1)
            self.assertEqual(verify_support(output), ())

    def test_required_input_missing_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(SupportBundleError):
                assemble_support(root, root / "support.zip", (DiagnosticInput("missing", "missing", "text/plain"),), candidate_id="rc-1", support_case_id="case-1")

    def test_optional_input_missing_allowed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "support.zip"
            result = assemble_support(root, output, (DiagnosticInput("missing", "missing", "text/plain", required=False),), candidate_id="rc-1", support_case_id="case-1")
            self.assertEqual(result["entries"], [])

    def test_oversized_input_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "big").write_bytes(b"12345")
            with self.assertRaises(SupportBundleError):
                assemble_support(root, root / "support.zip", (DiagnosticInput("big", "big", "application/octet-stream", maximum_bytes=4),), candidate_id="rc-1", support_case_id="case-1")

    def test_existing_output_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "support.zip"
            output.write_bytes(b"old")
            with self.assertRaises(SupportBundleError):
                assemble_support(root, output, (), candidate_id="rc-1", support_case_id="case-1")


if __name__ == "__main__":
    unittest.main()
