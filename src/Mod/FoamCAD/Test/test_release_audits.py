# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for release audits, finding lifecycle, and quarantine imports."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from foamcad.release.confidentiality import ConfidentialityError, audit as confidentiality_audit
from foamcad.release.documentation import audit as documentation_audit, hardened_requirements
from foamcad.release.findings import (
    FindingDefinition,
    FindingLedgerError,
    FindingState,
    FindingTransition,
    delta,
    evaluate as evaluate_findings,
    report as findings_report,
)
from foamcad.release.importer import ImportError, ImportExpectation, audit_imports, import_artifact, inspect
from foamcad.release.installer import RelocationObservation, audit_nsis, evaluate_relocation
from foamcad.release.model import Severity, digest_file
from foamcad.release.security import AuditPolicy, SecurityAuditError, Waiver, audit_bundle, audit_source, report


ZERO = "0" * 64
ONE = "1" * 64


class FakeSchemas:
    def check_envelope(self, value):
        return SimpleNamespace(artifact_format=value.get("format"))

    def validate(self, value):
        return ()


class ConfidentialityTests(unittest.TestCase):
    def test_runtime_authoring_file_blocks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "design.FCStd").write_bytes(b"model")
            result = confidentiality_audit(root, package_kind="runtime")
            self.assertEqual(result["decision"], "fail")
            self.assertEqual(result["findings"][0]["code"], "CONF-AUTHORING-IN-RUNTIME")

    def test_explicit_authoring_allowlist_works(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "example.FCStd").write_bytes(b"model")
            result = confidentiality_audit(
                root, package_kind="runtime", allowed_authoring=("example.FCStd",),
            )
            self.assertEqual(result["decision"], "pass")

    def test_private_key_signature_blocks_without_echo(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "ordinary.bin").write_bytes(b"-----BEGIN PRIVATE KEY-----\nmaterial")
            result = confidentiality_audit(root, package_kind="authoring")
            finding = result["findings"][0]
            self.assertEqual(finding["code"], "PRIVATE-KEY")
            self.assertNotIn("material", finding["detail"])

    def test_sensitive_filename_blocks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "customer-secret.txt").write_text("redacted", "utf-8")
            result = confidentiality_audit(root, package_kind="authoring")
            self.assertTrue(any(item["code"] == "CONF-SENSITIVE-NAME" for item in result["findings"]))

    def test_unknown_package_kind_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ConfidentialityError):
                confidentiality_audit(Path(temporary), package_kind="mixed")


class DocumentationTests(unittest.TestCase):
    def test_complete_document_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "guide.md").write_text("install repair uninstall user data", "utf-8")
            result = documentation_audit(root, {"guide.md": ("install", "repair", "uninstall", "user data")})
            self.assertEqual(result["decision"], "pass")

    def test_missing_document_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = documentation_audit(Path(temporary), {"missing.md": ("term",)})
            self.assertEqual(result["missing_documents"], ["missing.md"])
            self.assertEqual(result["decision"], "fail")

    def test_missing_term_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "guide.md").write_text("install only", "utf-8")
            result = documentation_audit(root, {"guide.md": ("install", "rollback")})
            self.assertEqual(result["documents"][0]["missing_terms"], ("rollback",))

    def test_broken_local_link_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "guide.md").write_text("term [missing](absent.md)", "utf-8")
            result = documentation_audit(root, {"guide.md": ("term",)})
            self.assertEqual(result["documents"][0]["broken_links"], ("absent.md",))

    def test_external_link_is_not_resolved_locally(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "guide.md").write_text("term [site](https://example.invalid)", "utf-8")
            result = documentation_audit(root, {"guide.md": ("term",)})
            self.assertEqual(result["decision"], "pass")

    def test_unqualified_completion_claim_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "guide.md").write_text("term. The product is fully production-ready.", "utf-8")
            result = documentation_audit(root, {"guide.md": ("term",)})
            self.assertTrue(result["documents"][0]["unqualified_claims"])

    def test_hardened_document_set_has_six_core_guides(self):
        requirements = hardened_requirements()
        self.assertEqual(len(requirements), 6)
        self.assertIn("RECOVERY.md", requirements)


class InstallerTests(unittest.TestCase):
    def test_minimal_safe_nsis_passes(self):
        text = "\n".join((
            "RequestExecutionLevel admin", "InstallDir $PROGRAMFILES64\\FoamCAD", "SetRegView 64",
            "!insertmacro MUI_PAGE_LICENSE license.txt", "!insertmacro MUI_PAGE_DIRECTORY",
            "SetOutPath $INSTDIR", "WriteUninstaller $INSTDIR\\uninstall.exe", 'Section "Uninstall"', "SectionEnd",
        ))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "installer.nsi"
            path.write_text(text, "utf-8")
            self.assertEqual(audit_nsis(path)["decision"], "pass")

    def test_multiuser_installer_passes_without_a_fixed_execution_level(self):
        # BUG-900: MultiUser.nsh sets the execution level itself (user or admin
        # per chosen scope), so the shipped per-user installer must pass.
        result = audit_nsis(Path(__file__).resolve().parents[1] / "Distribution" / "FoamCAD-installer.nsi")
        self.assertEqual(result["findings"], [])

    def test_installer_without_any_execution_level_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "installer.nsi"
            path.write_text("InstallDir $INSTDIR\nSetRegView 64", "utf-8")
            details = [item["detail"] for item in audit_nsis(path)["findings"]]
            self.assertTrue(any("execution level" in item for item in details))

    def test_shell_execution_is_forbidden(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "installer.nsi"
            path.write_text("ExecWait 'powershell.exe -File install.ps1'", "utf-8")
            result = audit_nsis(path)
            self.assertTrue(any(item["code"] == "NSIS-FORBIDDEN" for item in result["findings"]))

    def test_hardcoded_drive_is_forbidden(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "installer.nsi"
            path.write_text('SetOutPath "C:\\FoamCAD"', "utf-8")
            result = audit_nsis(path)
            self.assertEqual(result["decision"], "fail")

    def test_valid_relocation_passes(self):
        observation = RelocationObservation("C:/stage", "D:/moved", 0, 12, 12, (), ZERO)
        self.assertEqual(evaluate_relocation((observation,))["decision"], "pass")

    def test_same_root_relocation_is_incomplete(self):
        observation = RelocationObservation("C:/stage", "C:/stage", 0, 12, 12, (), ZERO)
        self.assertEqual(evaluate_relocation((observation,))["decision"], "incomplete")

    def test_empty_relocation_set_is_incomplete(self):
        self.assertEqual(evaluate_relocation(())["decision"], "incomplete")


class SecurityTests(unittest.TestCase):
    def test_sensitive_import_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "worker.py").write_text("import subprocess\n", "utf-8")
            findings = audit_source(root, AuditPolicy())
            self.assertEqual(findings[0].rule, "SOURCE-IMPORT-SUBPROCESS")
            self.assertTrue(findings[0].blocking)

    def test_explicit_import_allowlist_suppresses_finding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "worker.py").write_text("import subprocess\n", "utf-8")
            policy = AuditPolicy(allowed_imports=(("worker.py", "subprocess"),))
            self.assertEqual(audit_source(root, policy), ())

    def test_eval_is_critical(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "unsafe.py").write_text("eval('1')\n", "utf-8")
            finding = audit_source(root, AuditPolicy())[0]
            self.assertEqual(finding.rule, "SOURCE-CALL-EVAL")
            self.assertEqual(finding.severity, "critical")

    def test_secret_bundle_scan_does_not_echo_secret(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config.txt").write_text("password=super-secret-password", "utf-8")
            finding = audit_bundle(root, AuditPolicy())[0]
            self.assertEqual(finding.rule, "SECRET-TOKEN")
            self.assertNotIn("super-secret-password", finding.detail)

    def test_expired_waiver_does_not_apply(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "unsafe.py").write_text("eval('1')\n", "utf-8")
            policy = AuditPolicy(waivers=(Waiver("SOURCE-CALL-EVAL", "unsafe.py", "security", "legacy", 1),))
            finding = audit_source(root, policy, now_ns=2)[0]
            self.assertEqual(finding.waiver, "")

    def test_invalid_policy_severity_is_rejected(self):
        with self.assertRaises(SecurityAuditError):
            AuditPolicy(fail_severity="unknown")

    def test_report_requires_external_formal_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = report(Path(temporary), AuditPolicy())
            self.assertEqual(result["decision"], "pass")
            self.assertEqual(result["formal_approval"], "required-external")


class FindingTests(unittest.TestCase):
    def definition(self, blocking=True):
        return FindingDefinition("FIND-1", "example", Severity.HIGH, "I.SECURITY", blocking, 10)

    def transition(self, sequence, before, after, time, digest="", expires=0):
        return FindingTransition("FIND-1", sequence, before, after, "reviewer", time, "evidence reviewed", digest, expires)

    def test_new_finding_is_open_and_blocking(self):
        result = evaluate_findings((self.definition(),), (), now_ns=20)[0]
        self.assertEqual(result.state, FindingState.OPEN)
        self.assertTrue(result.effective_blocking)

    def test_verified_then_closed_is_nonblocking(self):
        transitions = (
            self.transition(1, FindingState.OPEN, FindingState.REMEDIATED, 20),
            self.transition(2, FindingState.REMEDIATED, FindingState.VERIFIED, 30, ZERO),
            self.transition(3, FindingState.VERIFIED, FindingState.CLOSED, 40, ONE),
        )
        result = evaluate_findings((self.definition(),), transitions, now_ns=50)[0]
        self.assertFalse(result.effective_blocking)

    def test_verified_without_evidence_is_rejected(self):
        with self.assertRaises(FindingLedgerError):
            self.transition(1, FindingState.REMEDIATED, FindingState.VERIFIED, 20)

    def test_expired_waiver_reopens_blocker_effectively(self):
        waiver = self.transition(1, FindingState.OPEN, FindingState.WAIVED, 20, expires=30)
        result = evaluate_findings((self.definition(),), (waiver,), now_ns=31)[0]
        self.assertTrue(result.stale_waiver)
        self.assertTrue(result.effective_blocking)

    def test_active_waiver_is_nonblocking(self):
        waiver = self.transition(1, FindingState.OPEN, FindingState.WAIVED, 20, expires=30)
        result = evaluate_findings((self.definition(),), (waiver,), now_ns=25)[0]
        self.assertFalse(result.effective_blocking)

    def test_sequence_gap_is_rejected(self):
        transition = self.transition(2, FindingState.OPEN, FindingState.REMEDIATED, 20)
        with self.assertRaises(FindingLedgerError):
            evaluate_findings((self.definition(),), (transition,))

    def test_illegal_transition_is_rejected(self):
        transition = self.transition(1, FindingState.OPEN, FindingState.CLOSED, 20, ZERO)
        with self.assertRaises(FindingLedgerError):
            evaluate_findings((self.definition(),), (transition,))

    def test_report_digest_and_counts(self):
        result = findings_report((self.definition(),), (), now_ns=20)
        self.assertEqual(result["summary"]["blocking"], 1)
        self.assertRegex(result["ledger_sha256"], r"^[0-9a-f]{64}$")

    def test_delta_reports_state_change(self):
        before = findings_report((self.definition(),), (), now_ns=20)
        remediation = self.transition(1, FindingState.OPEN, FindingState.REMEDIATED, 30)
        after = findings_report((self.definition(),), (remediation,), now_ns=40)
        self.assertEqual(delta(before, after)["changed"], ["FIND-1"])


class ImportTests(unittest.TestCase):
    def artifact(self, root: Path, **changes):
        value = {
            "format": "foamcad.matrix-campaign",
            "version": 1,
            "candidate_id": "rc-1",
            "producer": {"producer_id": "lab-a", "environment_id": "env-1", "test_double": False},
            "decision": "pass",
        }
        value.update(changes)
        path = root / "external.json"
        path.write_text(json.dumps(value), "utf-8")
        return path

    def expectation(self, path, **changes):
        values = dict(
            artifact_format="foamcad.matrix-campaign",
            artifact_sha256=digest_file(path),
            candidate_id="rc-1",
            producer_id="lab-a",
            environment_id="env-1",
        )
        values.update(changes)
        return ImportExpectation(**values)

    def test_valid_external_artifact_imports_content_addressed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.artifact(root)
            record = import_artifact(source, root / "store", self.expectation(source), FakeSchemas())
            self.assertTrue((root / "store" / record.stored_path).is_file())
            self.assertEqual(audit_imports(root / "store"), ())

    def test_transport_digest_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.artifact(root)
            expectation = self.expectation(source, artifact_sha256=ZERO)
            self.assertIn("transport digest", inspect(source, expectation, FakeSchemas())[1][0])

    def test_wrong_candidate_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.artifact(root, candidate_id="rc-2")
            failures = inspect(source, self.expectation(source), FakeSchemas())[1]
            self.assertIn("candidate binding does not match expectation", failures)

    def test_test_double_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.artifact(root, producer={"producer_id": "lab-a", "environment_id": "env-1", "test_double": True})
            failures = inspect(source, self.expectation(source), FakeSchemas())[1]
            self.assertIn("test-double evidence is not permitted", failures)

    def test_import_rejection_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.artifact(root, candidate_id="wrong")
            destination = root / "store"
            with self.assertRaises(ImportError):
                import_artifact(source, destination, self.expectation(source), FakeSchemas())
            self.assertFalse(destination.exists())

    def test_tampered_stored_artifact_fails_audit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.artifact(root)
            destination = root / "store"
            record = import_artifact(source, destination, self.expectation(source), FakeSchemas())
            (destination / record.stored_path).write_text("{}", "utf-8")
            self.assertTrue(any("digest mismatch" in item for item in audit_imports(destination)))


if __name__ == "__main__":
    unittest.main()
