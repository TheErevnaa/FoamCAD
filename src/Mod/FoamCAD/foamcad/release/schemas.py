# SPDX-License-Identifier: LGPL-2.1-or-later
"""Versioned artifact schema registry and dependency-free envelope checks.

Full JSON Schema validation is intentionally performed by CI with a Draft
2020-12 implementation.  Runtime code still performs the security-critical
envelope checks here so an optional validator can never turn malformed input
into accepted evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .model import ReleaseDataError, digest_file, relative_path


class SchemaError(ReleaseDataError):
    """A schema registry or artifact envelope is invalid."""


@dataclass(frozen=True)
class SchemaDescriptor:
    name: str
    filename: str
    artifact_format: str | None
    version: int = 1


SCHEMAS = (
    SchemaDescriptor("provenance", "provenance.schema.json", None),
    SchemaDescriptor("evidence-index", "evidence-index.schema.json", "foamcad.evidence-index"),
    SchemaDescriptor("matrix-spec", "matrix-spec.schema.json", None),
    SchemaDescriptor("matrix-campaign", "matrix-campaign.schema.json", "foamcad.matrix-campaign"),
    SchemaDescriptor("worker-request", "worker-request.schema.json", "foamcad.worker-request"),
    SchemaDescriptor("worker-result", "worker-result.schema.json", "foamcad.worker-result"),
    SchemaDescriptor("release-candidate", "release-candidate.schema.json", "foamcad.release-candidate"),
    SchemaDescriptor("archive-manifest", "archive-manifest.schema.json", "foamcad.release-archive"),
    SchemaDescriptor("approval-ledger", "approval-ledger.schema.json", "foamcad.approval-ledger"),
    SchemaDescriptor("soak-report", "soak-report.schema.json", "foamcad.soak-report"),
    SchemaDescriptor("sbom", "sbom.schema.json", "CycloneDX"),
    SchemaDescriptor("source-baseline", "source-baseline.schema.json", "foamcad.source-baseline"),
    SchemaDescriptor("findings-ledger", "findings-ledger.schema.json", "foamcad.findings-ledger"),
    SchemaDescriptor("qualification-gap-report", "qualification-gap-report.schema.json", "foamcad.qualification-gap-report"),
    SchemaDescriptor("runtime-stage", "runtime-stage.schema.json", "foamcad.runtime-stage"),
    SchemaDescriptor("zip-bundle", "zip-bundle.schema.json", "foamcad.zip-bundle"),
    SchemaDescriptor("native-closure", "native-closure.schema.json", "foamcad.native-closure"),
    SchemaDescriptor("notices-audit", "notices-audit.schema.json", "foamcad.notices-audit"),
    SchemaDescriptor("clean-build-campaign", "clean-build-campaign.schema.json", "foamcad.clean-build-campaign"),
    SchemaDescriptor("closure-campaign-snapshot", "closure-campaign-snapshot.schema.json", "foamcad.closure-campaign-snapshot"),
    SchemaDescriptor("closure-campaign-summary", "closure-campaign-summary.schema.json", "foamcad.closure-campaign-summary"),
    SchemaDescriptor("closure-control-policy", "closure-control-policy.schema.json", "foamcad.closure-control-policy"),
    SchemaDescriptor("closure-store-audit", "closure-store-audit.schema.json", "foamcad.closure-store-audit"),
    SchemaDescriptor("compiled-closure-policy", "compiled-closure-policy.schema.json", "foamcad.compiled-closure-policy"),
    SchemaDescriptor("closure-execution", "closure-execution.schema.json", "foamcad.closure-execution"),
    SchemaDescriptor("closure-worker-run", "closure-worker-run.schema.json", "foamcad.closure-worker-run"),
    SchemaDescriptor("lab-campaign", "lab-campaign.schema.json", "foamcad.lab-campaign"),
    SchemaDescriptor("threat-model", "threat-model.schema.json", "foamcad.threat-model"),
    SchemaDescriptor("trust-evaluation", "trust-evaluation.schema.json", "foamcad.trust-evaluation"),
    SchemaDescriptor("extension-registry-audit", "extension-registry-audit.schema.json", "foamcad.extension-registry-audit"),
    SchemaDescriptor("windows-coverage", "windows-coverage.schema.json", "foamcad.windows-coverage"),
    SchemaDescriptor("tutorial-campaign", "tutorial-campaign.schema.json", "foamcad.tutorial-campaign"),
    SchemaDescriptor("formal-review-campaign", "formal-review-campaign.schema.json", "foamcad.formal-review-campaign"),
    SchemaDescriptor("publication-evaluation", "publication-evaluation.schema.json", "foamcad.publication-evaluation"),
    SchemaDescriptor("support-bundle", "support-bundle.schema.json", "foamcad.support-bundle"),
    SchemaDescriptor("candidate-assembly", "candidate-assembly.schema.json", "foamcad.candidate-assembly"),
    SchemaDescriptor("install-probe", "install-probe.schema.json", "foamcad.install-probe"),
    SchemaDescriptor("retention-inventory", "retention-inventory.schema.json", "foamcad.retention-inventory"),
    SchemaDescriptor("corpus-repetitions", "corpus-repetitions.schema.json", "foamcad.corpus-repetitions"),
    SchemaDescriptor("scheduler-job", "scheduler-job.schema.json", "foamcad.scheduler-job"),
    SchemaDescriptor("crash-recovery-campaign", "crash-recovery-campaign.schema.json", "foamcad.crash-recovery-campaign"),
    SchemaDescriptor("viewport-campaign", "viewport-campaign.schema.json", "foamcad.viewport-campaign"),
    SchemaDescriptor("source-material-audit", "source-material-audit.schema.json", "foamcad.source-material-audit"),
    SchemaDescriptor("installer-compile", "installer-compile.schema.json", "foamcad.installer-compile"),
    SchemaDescriptor("installer-reproducibility", "installer-reproducibility.schema.json", "foamcad.installer-reproducibility"),
    SchemaDescriptor("clock-evaluation", "clock-evaluation.schema.json", "foamcad.clock-evaluation"),
    SchemaDescriptor("transparency-checkpoint", "transparency-checkpoint.schema.json", "foamcad.transparency-checkpoint"),
    SchemaDescriptor("transparency-witness-evaluation", "transparency-witness-evaluation.schema.json", "foamcad.transparency-witness-evaluation"),
    SchemaDescriptor("rehearsal-campaign", "rehearsal-campaign.schema.json", "foamcad.rehearsal-campaign"),
    SchemaDescriptor("artifact-diff", "artifact-diff.schema.json", "foamcad.artifact-diff"),
    SchemaDescriptor("toolchain-campaign", "toolchain-campaign.schema.json", "foamcad.toolchain-campaign"),
    SchemaDescriptor("recall-campaign", "recall-campaign.schema.json", "foamcad.recall-campaign"),
    SchemaDescriptor("relocation-campaign", "relocation-campaign.schema.json", "foamcad.relocation-campaign"),
    SchemaDescriptor("scope-catalog", "scope-catalog.schema.json", "foamcad.scope-catalog"),
    SchemaDescriptor("airgap-campaign", "airgap-campaign.schema.json", "foamcad.airgap-campaign"),
    SchemaDescriptor("handoff-evaluation", "handoff-evaluation.schema.json", "foamcad.handoff-evaluation"),
    SchemaDescriptor("artifact-lineage", "artifact-lineage.schema.json", "foamcad.artifact-lineage"),
    # Registered when a stash restore reintroduced them: the registry audit is
    # fail-closed, so a schema shipped in Resources/ but absent here holds the
    # whole contract inventory red rather than silently going unvalidated.
    SchemaDescriptor("corpus-campaign", "corpus-campaign.schema.json", "foamcad.corpus-campaign"),
    SchemaDescriptor("evidence-archive", "evidence-archive.schema.json", "foamcad.evidence-archive"),
    SchemaDescriptor("extension-registry", "extension-registry.schema.json", "foamcad.extension-registry"),
    SchemaDescriptor("finding-dispositions", "finding-dispositions.schema.json", "foamcad.finding-dispositions"),
    SchemaDescriptor("migration-cell-result", "migration-cell-result.schema.json", "foamcad.migration-cell-result"),
    SchemaDescriptor("operational-readiness-input", "operational-readiness-input.schema.json", "foamcad.operational-readiness-input"),
    SchemaDescriptor("package-export-journey", "package-export-journey.schema.json", "foamcad.package-export-journey"),
    SchemaDescriptor("profile-attestation", "profile-attestation.schema.json", "foamcad.profile-attestation"),
    SchemaDescriptor("recovery-drill-plan", "recovery-drill-plan.schema.json", "foamcad.recovery-drill-plan"),
    SchemaDescriptor("recovery-drill-result", "recovery-drill-result.schema.json", "foamcad.recovery-drill-result"),
    SchemaDescriptor("release-approval", "release-approval.schema.json", "foamcad.release-approval"),
    SchemaDescriptor("release-input-manifest", "release-input-manifest.schema.json", "foamcad.release-input-manifest"),
    SchemaDescriptor("release-invalidation-policy", "release-invalidation-policy.schema.json", "foamcad.release-invalidation-policy"),
    SchemaDescriptor("release-invalidation", "release-invalidation.schema.json", "foamcad.release-invalidation"),
    SchemaDescriptor("release-soak", "release-soak.schema.json", "foamcad.release-soak"),
    SchemaDescriptor("windows-cell-result", "windows-cell-result.schema.json", "foamcad.windows-cell-result"),
    SchemaDescriptor("confidentiality-review", "confidentiality-review.schema.json", "foamcad.confidentiality-review"),
    SchemaDescriptor("documentation-audit", "documentation-audit.schema.json", "foamcad.documentation-audit"),
    SchemaDescriptor("gui-evidence", "gui-evidence.schema.json", "foamcad.gui-evidence"),
    SchemaDescriptor("integration-campaign", "integration-campaign.schema.json", "foamcad.integration-campaign"),
    SchemaDescriptor("migration-campaign", "migration-campaign.schema.json", "foamcad.migration-campaign"),
    SchemaDescriptor("operations-campaign", "operations-campaign.schema.json", "foamcad.operations-campaign"),
    SchemaDescriptor("package-qualification", "package-qualification.schema.json", "foamcad.package-qualification"),
    SchemaDescriptor("parity-campaign", "parity-campaign.schema.json", "foamcad.parity-campaign"),
    SchemaDescriptor("performance-campaign", "performance-campaign.schema.json", "foamcad.performance-campaign"),
    SchemaDescriptor("profile-campaign", "profile-campaign.schema.json", "foamcad.profile-campaign"),
    SchemaDescriptor("promotion-lock", "promotion-lock.schema.json", "foamcad.promotion-lock"),
    SchemaDescriptor("recovery-campaign", "recovery-campaign.schema.json", "foamcad.recovery-campaign"),
    SchemaDescriptor("security-audit", "security-audit.schema.json", "foamcad.security-audit"),
    SchemaDescriptor("signing-evidence", "signing-evidence.schema.json", "foamcad.signing-evidence"),
    SchemaDescriptor("evidence-contract-catalog", "evidence-contract-catalog.schema.json", "foamcad.evidence-contract-catalog"),
    SchemaDescriptor("evidence-acceptance-result", "evidence-acceptance-result.schema.json", "foamcad.evidence-acceptance-result"),
    SchemaDescriptor("evidence-contract-coverage", "evidence-contract-coverage.schema.json", "foamcad.evidence-contract-coverage"),
    SchemaDescriptor("evidence-campaign-evaluation", "evidence-campaign-evaluation.schema.json", "foamcad.evidence-campaign-evaluation"),
    SchemaDescriptor("evidence-campaign-dashboard", "evidence-campaign-dashboard.schema.json", "foamcad.evidence-campaign-dashboard"),
    SchemaDescriptor("evidence-contract-store-audit", "evidence-contract-store-audit.schema.json", "foamcad.evidence-contract-store-audit"),
    SchemaDescriptor("contracted-evidence-acceptance", "contracted-evidence-acceptance.schema.json", "foamcad.contracted-evidence-acceptance"),
    SchemaDescriptor("contracted-task-finish", "contracted-task-finish.schema.json", "foamcad.contracted-task-finish"),
)


class SchemaRegistry:
    """Loads only the schemas compiled into the release distribution."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self._by_name = {item.name: item for item in SCHEMAS}
        self._by_format = {item.artifact_format: item for item in SCHEMAS if item.artifact_format}

    def path(self, name: str) -> Path:
        descriptor = self._by_name.get(name)
        if descriptor is None:
            raise SchemaError(f"unknown schema: {name}")
        path = (self.root / relative_path(descriptor.filename)).resolve()
        if path.parent != self.root:
            raise SchemaError("schema escaped registry root")
        return path

    def load(self, name: str) -> dict[str, Any]:
        path = self.path(name)
        try:
            value = json.loads(path.read_text("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SchemaError(f"schema {name} is unreadable: {exc}") from exc
        if not isinstance(value, dict):
            raise SchemaError(f"schema {name} must be an object")
        if value.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
            raise SchemaError(f"schema {name} does not declare Draft 2020-12")
        if value.get("type") != "object":
            raise SchemaError(f"schema {name} must describe an object")
        return value

    def inventory(self) -> tuple[dict[str, Any], ...]:
        records = []
        for descriptor in SCHEMAS:
            path = self.path(descriptor.name)
            schema = self.load(descriptor.name)
            records.append({
                "name": descriptor.name,
                "path": descriptor.filename,
                "schema_id": schema.get("$id", ""),
                "artifact_format": descriptor.artifact_format,
                "version": descriptor.version,
                "sha256": digest_file(path),
                "size": path.stat().st_size,
            })
        return tuple(records)

    def identify(self, artifact: Mapping[str, Any]) -> SchemaDescriptor:
        artifact_format = artifact.get("format")
        descriptor = self._by_format.get(artifact_format)
        if descriptor is None and artifact.get("bomFormat") == "CycloneDX":
            descriptor = self._by_name["sbom"]
        if descriptor is None:
            raise SchemaError(f"unsupported artifact format: {artifact_format!r}")
        return descriptor

    def check_envelope(self, artifact: Mapping[str, Any]) -> SchemaDescriptor:
        if not isinstance(artifact, Mapping):
            raise SchemaError("artifact must be an object")
        descriptor = self.identify(artifact)
        if descriptor.name != "sbom" and artifact.get("version") != descriptor.version:
            raise SchemaError(
                f"{descriptor.name} version must be {descriptor.version}, got {artifact.get('version')!r}"
            )
        return descriptor

    def validate(self, artifact: Mapping[str, Any]) -> tuple[str, ...]:
        """Validate with jsonschema when installed, else return a clear blocker."""
        descriptor = self.check_envelope(artifact)
        schema = self.load(descriptor.name)
        try:
            import jsonschema  # type: ignore
        except ImportError:
            return ("Draft 2020-12 validator is not installed",)
        validator = jsonschema.Draft202012Validator(schema)
        return tuple(
            f"{'.'.join(str(part) for part in error.absolute_path) or '$'}: {error.message}"
            for error in sorted(validator.iter_errors(dict(artifact)), key=lambda item: list(item.absolute_path))
        )


def audit_schema_directory(root: Path) -> tuple[str, ...]:
    """Return deterministic registry failures without aborting at the first file."""
    failures = []
    registry = SchemaRegistry(root)
    expected = {item.filename for item in SCHEMAS}
    actual = {item.name for item in root.glob("*.schema.json") if item.is_file()}
    for missing in sorted(expected - actual):
        failures.append(f"missing schema: {missing}")
    for unknown in sorted(actual - expected):
        failures.append(f"unregistered schema: {unknown}")
    seen_ids = set()
    for descriptor in SCHEMAS:
        try:
            schema = registry.load(descriptor.name)
            schema_id = schema.get("$id")
            if not schema_id:
                failures.append(f"{descriptor.name}: missing $id")
            elif schema_id in seen_ids:
                failures.append(f"{descriptor.name}: duplicate $id")
            seen_ids.add(schema_id)
            if descriptor.artifact_format:
                properties = schema.get("properties", {})
                key = "bomFormat" if descriptor.name == "sbom" else "format"
                if properties.get(key, {}).get("const") != descriptor.artifact_format:
                    failures.append(f"{descriptor.name}: format const does not match registry")
        except SchemaError as exc:
            failures.append(str(exc))
    return tuple(failures)
