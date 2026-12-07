# SPDX-License-Identifier: LGPL-2.1-or-later
"""Compile Master Plan closure requirements into evidence contracts.

The compiler intentionally derives task coverage from the campaign policy and
keeps format-specific semantic requirements explicit.  Adding a new task or
evidence format therefore makes the catalog audit fail until its proof contract
is defined; no generic "JSON exists" fallback can silently certify it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .control import CampaignSpec, TaskSpec
from .control_policy import ClosurePolicy, campaign_spec, hardened_v1_tasks
from .evidence_contract import (
    AggregateContract,
    ArtifactContract,
    Binding,
    BindingRule,
    ContractCatalog,
    ContractError,
    FieldRule,
    IndependenceDimension,
    IndependenceRule,
    Operator,
    Severity,
    TaskProofContract,
)
from .model import digest_value
from .schemas import SCHEMAS


MISSING_SCHEMA_NAMES = {
    "foamcad.confidentiality-review": "confidentiality-review",
    "foamcad.documentation-audit": "documentation-audit",
    "foamcad.gui-evidence": "gui-evidence",
    "foamcad.integration-campaign": "integration-campaign",
    "foamcad.migration-campaign": "migration-campaign",
    "foamcad.operations-campaign": "operations-campaign",
    "foamcad.package-qualification": "package-qualification",
    "foamcad.parity-campaign": "parity-campaign",
    "foamcad.performance-campaign": "performance-campaign",
    "foamcad.profile-campaign": "profile-campaign",
    "foamcad.promotion-lock": "promotion-lock",
    "foamcad.recovery-campaign": "recovery-campaign",
    "foamcad.security-audit": "security-audit",
    "foamcad.signing-evidence": "signing-evidence",
}


FORMAT_SCHEMA_NAMES = {
    item.artifact_format: item.name for item in SCHEMAS if item.artifact_format
} | MISSING_SCHEMA_NAMES


SOURCE_PATHS = ("source_revision", "revision", "source.revision", "provenance.source_revision")
CANDIDATE_PATHS = ("candidate_id", "candidate", "release_candidate")
POLICY_PATHS = ("policy_sha256", "policy.sha256", "provenance.policy_sha256")


def rule(rule_id: str, path: str, operator: Operator, expected=None, message: str = "", severity: Severity = Severity.BLOCKER) -> FieldRule:
    return FieldRule(rule_id, path, operator, expected, severity, message)


FORMAT_RULES: dict[str, tuple[FieldRule, ...]] = {
    "foamcad.source-baseline": (
        rule("clean", "clean", Operator.EQUALS, True, "source baseline must be clean"),
        rule("tracked-revision", "source_revision", Operator.MATCHES, r"[0-9a-f]{40,64}"),
        rule("dirty-paths", "dirty_paths", Operator.EMPTY),
    ),
    "foamcad.scope-catalog": (
        rule("operation-count", "operation_count", Operator.MINIMUM, 127),
        rule("v1-count", "v1_count", Operator.MINIMUM, 104),
        rule("matrix-parity", "matrices_identical", Operator.EQUALS, True),
        rule("target-count", "v1_target_count", Operator.EQUALS, 0),
    ),
    "foamcad.toolchain-campaign": (
        rule("pinned", "pinned", Operator.EQUALS, True),
        rule("two-hosts", "hosts", Operator.LENGTH_MINIMUM, 2),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.artifact-lineage": (
        rule("lineage-complete", "complete", Operator.EQUALS, True),
        rule("unknown-patches", "unknown_patches", Operator.EMPTY),
    ),
    "foamcad.profile-attestation": (
        rule("profile", "profile", Operator.IN, ["standard", "full", "worker"]),
        rule("clean", "clean_source", Operator.EQUALS, True),
        rule("copied-build", "copied_build", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.profile-campaign": (
        rule("profiles", "profiles", Operator.LENGTH_MINIMUM, 3),
        rule("hosts", "hosts", Operator.LENGTH_MINIMUM, 2),
        rule("attestations", "attestations", Operator.LENGTH_MINIMUM, 6),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.corpus-campaign": (
        rule("qualified-cases", "qualified_cases", Operator.MINIMUM, 109),
        rule("class-count", "classes", Operator.LENGTH_MINIMUM, 15),
        rule("critical-remaps", "incorrect_critical_remaps", Operator.EQUALS, 0),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.corpus-repetitions": (
        rule("repetitions", "repetitions", Operator.LENGTH_MINIMUM, 3),
        rule("clean-runs", "repetitions.*.clean_source", Operator.EQUALS, True),
        rule("same-digest", "deterministic", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.soak-report": (
        rule("cycles", "cycles", Operator.MINIMUM, 50),
        rule("duration", "duration_seconds", Operator.MINIMUM, 28800),
        rule("failures", "failures", Operator.EMPTY),
        rule("sut-stable", "system_under_test_stable", Operator.EQUALS, True),
    ),
    "foamcad.parity-campaign": (
        rule("required-coverage", "required_operations", Operator.MINIMUM, 104),
        rule("target-count", "target_operations", Operator.EQUALS, 0),
        rule("divergence", "contract_divergences", Operator.EQUALS, 0),
        rule("cycles", "unattended_cycles", Operator.MINIMUM, 3),
        rule("gui-record", "gui_record", Operator.NONEMPTY),
        rule("headless-record", "headless_record", Operator.NONEMPTY),
    ),
    "foamcad.gui-evidence": (
        rule("display-backed", "display_backed", Operator.EQUALS, True),
        rule("assertions", "assertions", Operator.MINIMUM, 26),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.performance-campaign": (
        rule("frozen-thresholds", "thresholds_frozen", Operator.EQUALS, True),
        rule("interactive-limit", "interactive_part_limit", Operator.EQUALS, 1000),
        rule("classes", "assembly_classes", Operator.LENGTH_MINIMUM, 4),
        rule("viewport-measured", "large_viewport_measured", Operator.EQUALS, True),
        rule("deferred", "deferred_dimensions", Operator.EMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.zip-bundle": (
        rule("relocatable", "relocatable", Operator.EQUALS, True),
        rule("manifest", "manifest_sha256", Operator.SHA256),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.installer-compile": (
        rule("compiled", "compiled", Operator.EQUALS, True),
        rule("installer-digest", "installer_sha256", Operator.SHA256),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.installer-reproducibility": (
        rule("reproductions", "reproductions", Operator.LENGTH_MINIMUM, 2),
        rule("identical", "identical", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.signing-evidence": (
        rule("signed-files", "signed_files", Operator.NONEMPTY),
        rule("timestamped", "timestamped", Operator.EQUALS, True),
        rule("trusted", "trusted_on_clean_host", Operator.EQUALS, True),
        rule("certificate-valid", "certificate_valid", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.trust-evaluation": (
        rule("trusted", "trusted", Operator.EQUALS, True),
        rule("revocation", "revocation_checked", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.relocation-campaign": (
        rule("moved-path", "moved_path", Operator.EQUALS, True),
        rule("clean-host", "clean_host", Operator.EQUALS, True),
        rule("journeys", "journeys", Operator.NONEMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.package-qualification": (
        rule("zip", "zip_passed", Operator.EQUALS, True),
        rule("installer", "installer_passed", Operator.EQUALS, True),
        rule("signatures", "signatures_passed", Operator.EQUALS, True),
        rule("relocation", "relocation_passed", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.windows-cell-result": (
        rule("windows", "windows_release", Operator.IN, ["win10-22h2", "win11-23h2", "win11-24h2"]),
        rule("privilege", "privilege", Operator.IN, ["standard-user", "administrator"]),
        rule("journey", "journey", Operator.IN, ["clean-install", "upgrade", "repair", "rollback", "uninstall"]),
        rule("clean-host", "clean_host", Operator.EQUALS, True),
        rule("user-data", "user_data_preserved", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.recovery-drill-result": (
        rule("forced-failure", "fault_injected", Operator.EQUALS, True),
        rule("recovered", "recovered", Operator.EQUALS, True),
        rule("data-loss", "data_loss", Operator.EQUALS, False),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.migration-cell-result": (
        rule("predecessor", "predecessor_version", Operator.NONEMPTY),
        rule("fixture", "fixture", Operator.IN, ["minimal", "representative", "adversarial"]),
        rule("context", "context", Operator.IN, ["gui", "headless"]),
        rule("preserved", "preserved", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.migration-campaign": (
        rule("cells", "cells", Operator.LENGTH_MINIMUM, 30),
        rule("passed", "passed_cells", Operator.MINIMUM, 30),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.recovery-campaign": (
        rule("cells", "cells", Operator.LENGTH_MINIMUM, 27),
        rule("passed", "passed_cells", Operator.MINIMUM, 27),
        rule("data-loss", "data_loss_events", Operator.EQUALS, 0),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.native-closure": (
        rule("components", "components", Operator.NONEMPTY),
        rule("unresolved", "unresolved", Operator.EMPTY),
    ),
    "CycloneDX": (
        rule("components", "components", Operator.NONEMPTY),
        rule("dependencies", "dependencies", Operator.NONEMPTY),
        rule("serial", "serialNumber", Operator.NONEMPTY),
    ),
    "foamcad.notices-audit": (
        rule("complete", "complete", Operator.EQUALS, True),
        rule("missing", "missing_notices", Operator.EMPTY),
    ),
    "foamcad.source-material-audit": (
        rule("complete", "complete", Operator.EQUALS, True),
        rule("missing", "missing_material", Operator.EMPTY),
    ),
    "foamcad.threat-model": (
        rule("approved", "approved", Operator.EQUALS, True),
        rule("open-high", "open_high_findings", Operator.EQUALS, 0),
        rule("open-critical", "open_critical_findings", Operator.EQUALS, 0),
    ),
    "foamcad.confidentiality-review": (
        rule("approved", "approved", Operator.EQUALS, True),
        rule("open-blockers", "open_blockers", Operator.EQUALS, 0),
        rule("reviewer", "reviewer_id", Operator.NONEMPTY),
    ),
    "foamcad.extension-registry-audit": (
        rule("approved", "approved", Operator.EQUALS, True),
        rule("unapproved", "unapproved_extensions", Operator.EMPTY),
    ),
    "foamcad.security-audit": (
        rule("threat", "threat_review_passed", Operator.EQUALS, True),
        rule("confidentiality", "confidentiality_review_passed", Operator.EQUALS, True),
        rule("extensions", "extension_review_passed", Operator.EQUALS, True),
        rule("open-blockers", "open_blockers", Operator.EQUALS, 0),
    ),
    "foamcad.documentation-audit": (
        rule("tutorials", "tutorials_validated", Operator.EQUALS, True),
        rule("support", "support_procedures_validated", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.rehearsal-campaign": (
        rule("completed", "completed", Operator.EQUALS, True),
        rule("clean-install", "clean_install", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.tutorial-campaign": (
        rule("clean-install", "clean_install", Operator.EQUALS, True),
        rule("tutorial-count", "tutorials", Operator.NONEMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.operations-campaign": (
        rule("rehearsals", "rehearsals", Operator.LENGTH_MINIMUM, 10),
        rule("passed", "passed_rehearsals", Operator.MINIMUM, 10),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.package-export-journey": (
        rule("exports-validated", "export_validated", Operator.EQUALS, True),
        rule("test-doubles", "test_doubles", Operator.EQUALS, False),
        rule("versioned", "versioned_environment", Operator.EQUALS, True),
        rule("provenance", "provenance_complete", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.integration-campaign": (
        rule("journeys", "journeys", Operator.LENGTH_MINIMUM, 3),
        rule("passed", "passed_journeys", Operator.MINIMUM, 3),
        rule("exports-validated", "exports_validated", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.candidate-assembly": (
        rule("inputs-valid", "inputs_valid", Operator.EQUALS, True),
        rule("stale-inputs", "stale_inputs", Operator.EMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.findings-ledger": (
        rule("blocking", "blocking_open", Operator.EQUALS, 0),
        rule("unresolved", "unresolved_blocking", Operator.EMPTY),
    ),
    "foamcad.release-approval": (
        rule("approved", "approved", Operator.EQUALS, True),
        rule("independent", "independent", Operator.EQUALS, True),
        rule("authority", "authority", Operator.NONEMPTY),
    ),
    "foamcad.approval-ledger": (
        rule("approvals", "approvals", Operator.LENGTH_MINIMUM, 6),
        rule("roles", "roles", Operator.LENGTH_MINIMUM, 6),
        rule("rejections", "rejections", Operator.EMPTY),
    ),
    "foamcad.release-archive": (
        rule("sealed", "sealed", Operator.EQUALS, True),
        rule("signed", "signed", Operator.EQUALS, True),
        rule("manifest", "manifest_sha256", Operator.SHA256),
        rule("stale-inputs", "stale_inputs", Operator.EMPTY),
    ),
    "foamcad.promotion-lock": (
        rule("gates", "gates_passed", Operator.LENGTH_MINIMUM, 9),
        rule("rc1", "rc1", Operator.EQUALS, True),
        rule("rc2", "rc2", Operator.EQUALS, True),
        rule("rc3", "rc3", Operator.EQUALS, True),
        rule("blocking", "blocking_findings", Operator.EQUALS, 0),
        rule("locked", "locked", Operator.EQUALS, True),
    ),
}

# Older release artifacts predate the closure controller and deliberately use
# their existing schema vocabulary.  These overrides express the same closure
# claims using fields those producers actually emit.  Keeping this table
# explicit prevents the contract compiler from demanding invented fields that
# strict ``additionalProperties: false`` schemas would reject.
SCHEMA_ALIGNED_RULES: dict[str, tuple[FieldRule, ...]] = {
    "CycloneDX": (
        rule("components", "components", Operator.NONEMPTY),
        rule("serial", "serialNumber", Operator.NONEMPTY),
        rule("metadata", "metadata", Operator.NONEMPTY),
    ),
    "foamcad.approval-ledger": (
        rule("policies", "policies", Operator.LENGTH_MINIMUM, 6),
        rule("results", "results", Operator.LENGTH_MINIMUM, 6),
        rule("authorities-met", "results.*.met", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.artifact-lineage": (
        rule("nodes", "nodes", Operator.NONEMPTY),
        rule("published", "published_node_ids", Operator.NONEMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.candidate-assembly": (
        rule("candidate", "candidate", Operator.NONEMPTY),
        rule("catalog", "catalog", Operator.NONEMPTY),
        rule("bindings", "bindings", Operator.NONEMPTY),
        rule("unused", "unused_evidence", Operator.EMPTY),
        rule("verified", "catalog.*.verified", Operator.EQUALS, True),
        rule("fresh", "catalog.*.stale", Operator.EQUALS, False),
        rule("passing", "catalog.*.decision", Operator.EQUALS, "pass"),
    ),
    "foamcad.corpus-campaign": (
        rule("minimum", "minimum_repetitions", Operator.MINIMUM, 3),
        rule("repetitions", "repetitions", Operator.LENGTH_MINIMUM, 3),
        rule("clean", "repetitions.*.dirty", Operator.EQUALS, False),
        rule("passing", "repetitions.*.overall_ok", Operator.EQUALS, True),
        rule("stable-binary", "stability.same_binary", Operator.EQUALS, True),
        rule("stable-revision", "stability.same_revision", Operator.EQUALS, True),
        rule("stable-results", "stability.same_check_results", Operator.EQUALS, True),
        rule("clean-provenance", "stability.clean_provenance", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.corpus-repetitions": (
        rule("minimum", "minimum_repetitions", Operator.MINIMUM, 3),
        rule("repetitions", "repetitions", Operator.LENGTH_MINIMUM, 3),
        rule("clean-runs", "repetitions.*.source_clean", Operator.EQUALS, True),
        rule("nondeterminism", "nondeterminism", Operator.EMPTY),
    ),
    "foamcad.extension-registry-audit": (
        rule("formal-approval", "formal_approval", Operator.EQUALS, True),
        rule("findings", "findings", Operator.EMPTY),
    ),
    "foamcad.finding-dispositions": (
        rule("dispositions", "dispositions", Operator.NONEMPTY),
        rule("closed", "dispositions.*.decision", Operator.IN, ["fixed", "accepted", "not-a-defect", "deferred-post-v1"]),
    ),
    "foamcad.installer-compile": (
        rule("exit-code", "observation.exit_code", Operator.EQUALS, 0),
        rule("output", "observation.output_sha256", Operator.SHA256),
        rule("output-size", "observation.output_size", Operator.MINIMUM, 1),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.installer-reproducibility": (
        rule("observations", "observations", Operator.LENGTH_MINIMUM, 2),
        rule("outputs", "observations.*.output_sha256", Operator.SHA256),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.matrix-campaign": (
        rule("results", "results", Operator.NONEMPTY),
        rule("passed", "summary.failed", Operator.EQUALS, 0),
        rule("blocked", "summary.blocked", Operator.EQUALS, 0),
    ),
    "foamcad.migration-cell-result": (
        rule("source-preserved", "source_preserved", Operator.EQUALS, True),
        rule("user-data", "user_data_preserved", Operator.EQUALS, True),
        rule("critical-remaps", "automatic_critical_remaps", Operator.EQUALS, 0),
        rule("real", "test_double", Operator.EQUALS, False),
        rule("assertions", "assertions", Operator.LENGTH_MINIMUM, 10),
        rule("assertions-pass", "assertions.*.passed", Operator.EQUALS, True),
        rule("attachments", "attachments", Operator.LENGTH_MINIMUM, 2),
    ),
    "foamcad.native-closure": (
        rule("binaries", "binaries", Operator.NONEMPTY),
        rule("findings", "findings", Operator.EMPTY),
    ),
    "foamcad.notices-audit": (
        rule("components", "components", Operator.NONEMPTY),
        rule("files", "files", Operator.NONEMPTY),
        rule("findings", "findings", Operator.EMPTY),
    ),
    "foamcad.package-export-journey": (
        rule("real", "test_double", Operator.EQUALS, False),
        rule("overall", "overall_ok", Operator.EQUALS, True),
        rule("no-authoring-history", "runtime_package.authoring_history_included", Operator.EQUALS, False),
        rule("confidentiality-reviewed", "runtime_package.confidentiality_reviewed", Operator.EQUALS, True),
        rule("attachments", "attachments", Operator.LENGTH_MINIMUM, 1),
    ),
    "foamcad.profile-attestation": (
        rule("profiles", "profiles", Operator.LENGTH_MINIMUM, 3),
        rule("profile-status", "profiles.*.status", Operator.EQUALS, "pass"),
        rule("clean-primary", "profiles.*.primary.dirty", Operator.EQUALS, False),
        rule("clean-independent", "profiles.*.independent.dirty", Operator.EQUALS, False),
        rule("production-primary", "profiles.*.primary.production", Operator.EQUALS, True),
        rule("production-independent", "profiles.*.independent.production", Operator.EQUALS, True),
        rule("roots", "comparisons.independent_roots", Operator.EQUALS, True),
        rule("worker-gui", "comparisons.worker_excludes_gui", Operator.EQUALS, True),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.recovery-drill-result": (
        rule("real", "test_double", Operator.EQUALS, False),
        rule("injected", "failure_actually_injected", Operator.EQUALS, True),
        rule("intervention", "operator_intervention_before_detection", Operator.EQUALS, False),
        rule("data-loss", "data_loss_bytes", Operator.EQUALS, 0),
        rule("divergence", "silent_state_divergence", Operator.EQUALS, False),
        rule("assertions", "assertions", Operator.LENGTH_MINIMUM, 6),
        rule("assertions-pass", "assertions.*.passed", Operator.EQUALS, True),
        rule("attachments", "attachments", Operator.LENGTH_MINIMUM, 3),
    ),
    "foamcad.rehearsal-campaign": (
        rule("required", "required_scenarios", Operator.NONEMPTY),
        rule("results", "results", Operator.NONEMPTY),
        rule("results-pass", "results.*.decision", Operator.EQUALS, "pass"),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.release-soak": (
        rule("cycles", "summary.completed_cycles", Operator.MINIMUM, 50),
        rule("cycle-records", "cycles", Operator.LENGTH_MINIMUM, 50),
        rule("passed", "summary.passed_cycles", Operator.MINIMUM, 50),
        rule("failed", "summary.failed_cycles", Operator.EQUALS, 0),
        rule("duration", "summary.elapsed_s", Operator.MINIMUM, 28800),
        rule("policy-cycles", "summary.minimum_cycles", Operator.MINIMUM, 50),
        rule("required-duration", "summary.required_duration_s", Operator.MINIMUM, 28800),
        rule("release-class", "policy.qualification_class", Operator.EQUALS, "release"),
        rule("policy-duration", "policy.duration_s", Operator.MINIMUM, 28800),
        rule("policy-timeout", "policy.cycle_timeout_s", Operator.MAXIMUM, 900),
        rule("zero-failure-policy", "policy.maximum_failures", Operator.EQUALS, 0),
        rule("deterministic-policy", "policy.require_deterministic_artifacts", Operator.EQUALS, True),
        rule("policy-working-set", "policy.max_working_set_bytes", Operator.MAXIMUM, 8589934592),
        rule("policy-handles", "policy.max_handle_count", Operator.MAXIMUM, 10000),
        rule("policy-children", "policy.max_child_count", Operator.MAXIMUM, 32),
        rule("policy-output", "policy.output_limit_bytes", Operator.MAXIMUM, 8388608),
        rule("deterministic", "summary.deterministic_artifacts", Operator.EQUALS, True),
        rule("peak-working-set", "summary.peak_working_set_bytes", Operator.MAXIMUM, 8589934592),
        rule("peak-handles", "summary.peak_handle_count", Operator.MAXIMUM, 10000),
        rule("sut-unchanged", "sut_changed_at", Operator.EMPTY),
        rule("cycle-status", "cycles.*.status", Operator.EQUALS, "pass"),
        rule("cycle-timeout", "cycles.*.timed_out", Operator.EQUALS, False),
        rule("cycle-limits", "cycles.*.limit_violation", Operator.EMPTY),
        rule("cycle-children", "cycles.*.sample_summary.peak_child_count", Operator.MAXIMUM, 32),
        rule("cycle-failures", "cycles.*.failures", Operator.EMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.release-approval": (
        rule("approve", "decision", Operator.EQUALS, "approve"),
        rule("role", "authority.role", Operator.NONEMPTY),
        rule("identity", "authority.identity", Operator.NONEMPTY),
        rule("independence", "authority.independence_group", Operator.NONEMPTY),
        rule("scope", "scope", Operator.NONEMPTY),
        rule("signature", "signature.signature", Operator.NONEMPTY),
    ),
    "foamcad.release-archive": (
        rule("entries", "entries", Operator.NONEMPTY),
        rule("content-root", "content_root_sha256", Operator.SHA256),
        rule("manifest", "manifest_sha256", Operator.SHA256),
    ),
    "foamcad.relocation-campaign": (
        rule("classes", "required_classes", Operator.NONEMPTY),
        rule("results", "results", Operator.NONEMPTY),
        rule("results-pass", "results.*.decision", Operator.EQUALS, "pass"),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.runtime-stage": (
        rule("entries", "entries", Operator.NONEMPTY),
        rule("content-root", "content_root_sha256", Operator.SHA256),
        rule("manifest", "manifest_sha256", Operator.SHA256),
    ),
    "foamcad.scope-catalog": (
        rule("claims", "claims", Operator.LENGTH_MINIMUM, 127),
        rule("certified-evidence", "claims.*.evidence_ids", Operator.NONEMPTY),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.soak-report": (
        rule("policy-cycles", "policy.minimum_cycles", Operator.MINIMUM, 50),
        rule("policy-duration", "policy.minimum_duration_seconds", Operator.MINIMUM, 28800),
        rule("cycles", "cycles", Operator.LENGTH_MINIMUM, 50),
        rule("cycles-pass", "cycles.*.decision", Operator.EQUALS, "pass"),
        rule("elapsed", "summary.duration_seconds", Operator.MINIMUM, 28800),
        rule("failures", "summary.failures", Operator.EMPTY),
    ),
    "foamcad.source-baseline": (
        rule("clean", "vcs.clean", Operator.EQUALS, True),
        rule("dirty-count", "vcs.dirty_count", Operator.EQUALS, 0),
        rule("tracked-revision", "revision", Operator.MATCHES, r"[0-9a-f]{7,64}"),
        rule("entries", "entries", Operator.NONEMPTY),
    ),
    "foamcad.source-material-audit": (
        rule("components", "components", Operator.NONEMPTY),
        rule("findings", "findings", Operator.EMPTY),
    ),
    "foamcad.threat-model": (
        rule("formal", "formal_approval", Operator.EQUALS, True),
        rule("boundaries", "boundaries", Operator.NONEMPTY),
        rule("threats", "threats", Operator.NONEMPTY),
        rule("findings", "findings", Operator.EMPTY),
    ),
    "foamcad.toolchain-campaign": (
        rule("requirements", "requirements", Operator.NONEMPTY),
        rule("two-hosts", "minimum_hosts", Operator.MINIMUM, 2),
        rule("results", "results", Operator.LENGTH_MINIMUM, 2),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.trust-evaluation": (
        rule("observations", "observations", Operator.NONEMPTY),
        rule("results", "results", Operator.NONEMPTY),
        rule("results-pass", "results.*.decision", Operator.EQUALS, "pass"),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.tutorial-campaign": (
        rule("tutorials", "tutorials", Operator.NONEMPTY),
        rule("rehearsals", "rehearsals", Operator.NONEMPTY),
        rule("results", "results", Operator.NONEMPTY),
        rule("results-pass", "results.*.decision", Operator.EQUALS, "pass"),
        rule("failures", "failures", Operator.EMPTY),
    ),
    "foamcad.viewport-campaign": (
        rule("models", "required_models", Operator.NONEMPTY),
        rule("results", "results", Operator.NONEMPTY),
        rule("missing", "missing_models", Operator.EMPTY),
    ),
    "foamcad.windows-cell-result": (
        rule("real", "test_double", Operator.EQUALS, False),
        rule("clean", "machine.clean_image", Operator.EQUALS, True),
        rule("windows", "machine.real_windows", Operator.EQUALS, True),
        rule("scenarios", "scenarios", Operator.NONEMPTY),
        rule("scenario-status", "scenarios.*.status", Operator.EQUALS, "pass"),
        rule("assertions", "scenarios.*.assertions.*.passed", Operator.EQUALS, True),
        rule("attachments", "attachments", Operator.NONEMPTY),
    ),
    "foamcad.zip-bundle": (
        rule("digest", "sha256", Operator.SHA256),
        rule("size", "size", Operator.MINIMUM, 1),
        rule("members", "members", Operator.NONEMPTY),
        rule("source-manifest", "source_manifest_sha256", Operator.SHA256),
    ),
}


FORMAT_BINDINGS: dict[str, tuple[BindingRule, ...]] = {
    "foamcad.source-baseline": (BindingRule(Binding.SOURCE_REVISION, ("revision",), True),),
    "foamcad.profile-attestation": (BindingRule(Binding.SOURCE_REVISION, ("profiles.*.primary.revision", "profiles.*.independent.revision"), True),),
    "foamcad.corpus-campaign": (BindingRule(Binding.SOURCE_REVISION, ("repetitions.*.revision",), True),),
    "foamcad.candidate-assembly": (
        BindingRule(Binding.SOURCE_REVISION, ("candidate.source_revision",), True),
        BindingRule(Binding.CANDIDATE_ID, ("candidate.candidate_id",), True),
    ),
    "foamcad.installer-compile": (BindingRule(Binding.CANDIDATE_ID, ("observation.candidate_id",), True),),
}


NO_DECISION_FORMATS = {
    "CycloneDX", "foamcad.candidate-assembly", "foamcad.finding-dispositions",
    "foamcad.migration-cell-result", "foamcad.package-export-journey", "foamcad.recovery-drill-result",
    "foamcad.release-archive", "foamcad.runtime-stage",
    "foamcad.source-baseline", "foamcad.windows-cell-result", "foamcad.zip-bundle",
}


EXTERNAL_FORMATS = {
    "foamcad.toolchain-campaign", "foamcad.profile-attestation", "foamcad.gui-evidence",
    "foamcad.performance-campaign", "foamcad.installer-compile", "foamcad.installer-reproducibility",
    "foamcad.signing-evidence", "foamcad.trust-evaluation", "foamcad.relocation-campaign",
    "foamcad.windows-cell-result", "foamcad.recovery-drill-result", "foamcad.migration-cell-result",
    "foamcad.threat-model", "foamcad.confidentiality-review", "foamcad.extension-registry-audit",
    "foamcad.rehearsal-campaign", "foamcad.tutorial-campaign", "foamcad.package-export-journey",
    "foamcad.release-approval",
}


def _default_rules(artifact_format: str) -> tuple[FieldRule, ...]:
    explicit = SCHEMA_ALIGNED_RULES.get(artifact_format, FORMAT_RULES.get(artifact_format))
    if explicit is not None:
        return explicit
    return (
        rule("decision", "decision", Operator.IN, ["pass", "passed", "complete", "met", "ready"]),
        rule("failures", "failures", Operator.EMPTY),
    )


def _bindings(artifact_format: str) -> tuple[BindingRule, ...]:
    if artifact_format in FORMAT_BINDINGS:
        return FORMAT_BINDINGS[artifact_format]
    result = []
    if artifact_format in set(MISSING_SCHEMA_NAMES) | {"foamcad.scope-catalog", "foamcad.runtime-stage", "foamcad.corpus-repetitions"}:
        result.append(BindingRule(Binding.SOURCE_REVISION, ("source_revision",), True))
    if artifact_format in set(MISSING_SCHEMA_NAMES) | {"foamcad.scope-catalog", "foamcad.runtime-stage", "foamcad.corpus-repetitions", "foamcad.release-archive"}:
        result.append(BindingRule(Binding.CANDIDATE_ID, ("candidate_id",), True))
    return tuple(result)


def artifact_contracts(tasks: Sequence[TaskSpec]) -> tuple[ArtifactContract, ...]:
    formats = sorted({artifact_format for task in tasks for artifact_format in task.required_formats})
    contracts = []
    for artifact_format in formats:
        schema_name = FORMAT_SCHEMA_NAMES.get(artifact_format)
        if not schema_name:
            raise ContractError(f"required artifact format has no schema mapping: {artifact_format}")
        contracts.append(ArtifactContract(
            f"contract-{artifact_format.lower().replace('.', '-').replace('_', '-')}",
            artifact_format,
            schema_name,
            rules=_default_rules(artifact_format),
            bindings=_bindings(artifact_format),
            allowed_decisions=("unknown",) if artifact_format in NO_DECISION_FORMATS else (("approve",) if artifact_format == "foamcad.release-approval" else ("pass",)),
            maximum_age_seconds=90 * 24 * 60 * 60 if artifact_format in {"foamcad.threat-model", "foamcad.confidentiality-review", "foamcad.release-approval"} else 30 * 24 * 60 * 60,
            require_external_producer=artifact_format in EXTERNAL_FORMATS,
            description=f"Hardened-V1 acceptance contract for {artifact_format}.",
        ))
    return tuple(contracts)


def task_contracts(tasks: Sequence[TaskSpec], contracts: Sequence[ArtifactContract]) -> tuple[TaskProofContract, ...]:
    by_format = {item.artifact_format: item.contract_id for item in contracts}
    result = []
    for task in tasks:
        contract_ids = tuple(by_format[item] for item in task.required_formats)
        minimum = max(1, len(contract_ids))
        result.append(TaskProofContract(
            task.task_id,
            contract_ids,
            minimum_receipts=minimum,
            maximum_receipts=max(minimum, 20),
            require_external=task.external,
            distinct_producers=1,
            distinct_environments=1,
            distinct_hosts=1,
            authorities=task.authorities if task.manual else (),
            evidence_window_seconds=90 * 24 * 60 * 60 if task.manual else 30 * 24 * 60 * 60,
        ))
    return tuple(result)


def aggregate_contracts(tasks: Sequence[TaskSpec]) -> tuple[AggregateContract, ...]:
    aggregates = []
    by_id = {item.task_id: item for item in tasks}
    # D-G are research/capability gates rather than the primary release-gate
    # column carried by TaskSpec.  Their proof sets intentionally overlap the
    # release gates: the same immutable evidence may advance more than one
    # Master Plan claim, but every gate still receives an explicit evaluation.
    aliases = {
        "D": ("assurance-corpus", "assurance-repetitions"),
        "E": ("assurance-corpus", "assurance-gui"),
        "F": ("assurance-corpus", "assurance-repetitions"),
        "G": tuple(sorted(
            item.task_id for item in tasks
            if item.task_id.startswith("build-worker-")
            or item.task_id in {"assurance-parity", "integration-campaign"}
        )),
    }
    for gate in "ABCDEFGHI":
        selected = tuple(item.task_id for item in tasks if item.gate == gate) or aliases.get(gate, ())
        if not selected:
            continue
        missing = set(selected) - set(by_id)
        if missing:
            raise ContractError(f"gate {gate} references unknown tasks: {sorted(missing)}")
        aggregates.append(AggregateContract(f"gate-{gate.lower()}", f"Master Plan Gate {gate}", selected, len(selected)))
    for stage in sorted({item.stage for item in tasks}):
        selected = tuple(item.task_id for item in tasks if item.stage == stage)
        aggregates.append(AggregateContract(f"stage-{stage}", f"Closure stage: {stage}", selected, len(selected)))
    rc1_stages = {"baseline", "profiles", "assurance"}
    rc2_stages = {"integration", "lifecycle", "migration", "recovery"}
    rc3_stages = {"distribution", "security", "operations", "promotion"}
    for aggregate_id, title, stages in (
        ("rc1-functional", "RC1 Functional", rc1_stages),
        ("rc2-certification", "RC2 Certification", rc2_stages),
        ("rc3-release", "RC3 Release", rc3_stages),
    ):
        selected = tuple(item.task_id for item in tasks if item.stage in stages)
        aggregates.append(AggregateContract(aggregate_id, title, selected, len(selected)))
    aggregates.append(AggregateContract("hardened-v1", "Hardened-V1 production parity", tuple(item.task_id for item in tasks), len(tasks)))
    return tuple(aggregates)


def independence_rules(tasks: Sequence[TaskSpec]) -> tuple[IndependenceRule, ...]:
    profile_tasks = tuple(item.task_id for item in tasks if item.task_id.startswith("build-"))
    approvals = tuple(item.task_id for item in tasks if item.task_id.startswith("approval-") and item.task_id != "approval-ledger")
    return (
        IndependenceRule(IndependenceDimension.HOST, 2, task_ids=profile_tasks),
        IndependenceRule(IndependenceDimension.ROOT, 2, task_ids=profile_tasks),
        IndependenceRule(IndependenceDimension.OPERATOR, 6, task_ids=approvals),
        IndependenceRule(IndependenceDimension.ENVIRONMENT, 2, formats=("foamcad.corpus-repetitions",)),
    )


def build_contract_catalog(policy: ClosurePolicy | None = None) -> ContractCatalog:
    policy = policy or ClosurePolicy()
    tasks = hardened_v1_tasks(policy)
    artifacts = artifact_contracts(tasks)
    proofs = task_contracts(tasks, artifacts)
    return ContractCatalog(
        "hardened-v1-evidence-contracts",
        policy.policy_sha256,
        artifacts,
        proofs,
        aggregate_contracts(tasks),
        independence_rules(tasks),
    )


def compiled_contract_catalog(policy: ClosurePolicy | None = None) -> dict:
    """Return literal JSON containers suitable for clean-host distribution."""
    value = build_contract_catalog(policy).to_dict()
    return json.loads(json.dumps(value, sort_keys=True))


def contract_inventory(policy: ClosurePolicy | None = None) -> dict:
    catalog = build_contract_catalog(policy)
    by_stage = {}
    tasks = hardened_v1_tasks(policy or ClosurePolicy())
    for task in tasks:
        by_stage[task.stage] = by_stage.get(task.stage, 0) + 1
    body = {
        "format": "foamcad.evidence-contract-inventory",
        "version": 1,
        "catalog_id": catalog.catalog_id,
        "catalog_sha256": catalog.catalog_sha256,
        "policy_sha256": catalog.policy_sha256,
        "artifact_contracts": len(catalog.artifact_contracts),
        "task_contracts": len(catalog.task_contracts),
        "aggregates": len(catalog.aggregates),
        "independence_rules": len(catalog.independence),
        "stages": dict(sorted(by_stage.items())),
    }
    return body | {"inventory_sha256": digest_value(body)}
