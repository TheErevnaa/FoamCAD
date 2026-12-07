# SPDX-License-Identifier: LGPL-2.1-or-later
"""Release-candidate evidence catalog, requirement binding, and promotion lock."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .candidate import RequirementResult, aggregate, hardened_v1_requirements
from .model import Approval, Decision, EvidenceRef, Finding, Provenance, ReleaseDataError, Requirement, digest_value, identifier, sha256_text, utc_ns, unique


class AssemblyError(ReleaseDataError):
    """Release candidate cannot be assembled from the supplied evidence."""


@dataclass(frozen=True)
class CatalogEntry:
    evidence: EvidenceRef
    candidate_id: str
    source_revision: str
    decision: Decision
    verified: bool
    stale: bool
    external: bool
    formal: bool
    created_ns: int
    expires_ns: int = 0
    findings: tuple[Finding, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        if not self.source_revision.strip():
            raise AssemblyError("catalog source revision is required")
        if self.created_ns <= 0:
            raise AssemblyError("catalog creation time must be positive")
        if self.expires_ns and self.expires_ns <= self.created_ns:
            raise AssemblyError("catalog expiry must follow creation")

    def to_dict(self) -> dict:
        return {
            "evidence": self.evidence.to_dict(),
            "candidate_id": self.candidate_id,
            "source_revision": self.source_revision,
            "decision": self.decision.value,
            "verified": self.verified,
            "stale": self.stale,
            "external": self.external,
            "formal": self.formal,
            "created_ns": self.created_ns,
            "expires_ns": self.expires_ns,
            "findings": [item.to_dict() for item in self.findings],
        }


@dataclass(frozen=True)
class RequirementBinding:
    requirement_id: str
    evidence_ids: tuple[str, ...]
    require_external: bool = False
    require_formal: bool = False
    minimum_records: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "requirement_id", identifier(self.requirement_id))
        object.__setattr__(self, "evidence_ids", unique(self.evidence_ids, what="bound evidence"))
        if self.minimum_records < 1:
            raise AssemblyError("minimum bound records must be positive")


def evaluate_binding(
    requirement: Requirement,
    binding: RequirementBinding | None,
    catalog: Mapping[str, CatalogEntry],
    *,
    candidate_id: str,
    source_revision: str,
    now_ns: int,
) -> RequirementResult:
    if binding is None:
        return RequirementResult(
            requirement.requirement_id,
            Decision.INCOMPLETE,
            (),
            detail="no evidence binding supplied",
        )
    failures = []
    incomplete = []
    selected = []
    findings = []
    for evidence_id in binding.evidence_ids:
        entry = catalog.get(evidence_id)
        if entry is None:
            failures.append(f"unknown evidence: {evidence_id}")
            continue
        selected.append(entry)
        findings.extend(entry.findings)
        if entry.candidate_id != candidate_id:
            failures.append(f"{evidence_id}: different candidate")
        if entry.source_revision != source_revision:
            failures.append(f"{evidence_id}: different source revision")
        if entry.evidence.format not in requirement.required_evidence:
            failures.append(f"{evidence_id}: format not accepted by requirement")
        if not entry.verified:
            failures.append(f"{evidence_id}: verification failed")
        if entry.stale:
            incomplete.append(f"{evidence_id}: evidence is stale")
        if entry.expires_ns and entry.expires_ns < now_ns:
            incomplete.append(f"{evidence_id}: evidence expired")
        if entry.decision is Decision.FAIL:
            failures.append(f"{evidence_id}: evidence decision is fail")
        elif entry.decision is not Decision.PASS:
            incomplete.append(f"{evidence_id}: evidence decision is {entry.decision.value}")
        if (binding.require_external or requirement.external) and not entry.external:
            incomplete.append(f"{evidence_id}: external evidence required")
        if binding.require_formal and not entry.formal:
            incomplete.append(f"{evidence_id}: formal review required")
    if len(selected) < binding.minimum_records:
        incomplete.append(f"needs {binding.minimum_records} records, has {len(selected)}")
    supplied_formats = {item.evidence.format for item in selected}
    missing_formats = set(requirement.required_evidence) - supplied_formats
    if missing_formats:
        incomplete.append(f"missing required formats: {sorted(missing_formats)}")
    if any(item.blocking for item in findings):
        failures.append("bound evidence contains blocking findings")
    if failures:
        decision = Decision.FAIL
    elif incomplete:
        decision = Decision.BLOCKED if requirement.external else Decision.INCOMPLETE
    else:
        decision = Decision.PASS
    detail = "; ".join((*failures, *incomplete))
    return RequirementResult(
        requirement.requirement_id,
        decision,
        tuple(item.evidence.evidence_id for item in selected),
        tuple(findings),
        detail,
    )


def assemble(
    candidate_id: str,
    provenance: Provenance,
    catalog_entries: Sequence[CatalogEntry],
    bindings: Sequence[RequirementBinding],
    approvals: Sequence[Approval] = (),
    requirements: Sequence[Requirement] | None = None,
    *,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    requirements = tuple(requirements or hardened_v1_requirements())
    unique((item.evidence.evidence_id for item in catalog_entries), what="catalog evidence")
    unique((item.requirement_id for item in bindings), what="requirement bindings")
    catalog = {item.evidence.evidence_id: item for item in catalog_entries}
    binding_by_requirement = {item.requirement_id: item for item in bindings}
    unknown = set(binding_by_requirement) - {item.requirement_id for item in requirements}
    if unknown:
        raise AssemblyError(f"bindings reference unknown requirements: {sorted(unknown)}")
    results = tuple(
        evaluate_binding(
            requirement,
            binding_by_requirement.get(requirement.requirement_id),
            catalog,
            candidate_id=candidate_id,
            source_revision=provenance.source_revision,
            now_ns=now_ns,
        )
        for requirement in requirements
    )
    report = aggregate(
        candidate_id,
        provenance,
        requirements,
        results,
        tuple(item.evidence for item in catalog_entries),
        approvals,
    )
    unused = sorted(set(catalog) - {item for binding in bindings for item in binding.evidence_ids})
    body = {
        "format": "foamcad.candidate-assembly",
        "version": 1,
        "candidate": report.to_dict(),
        "catalog": [item.to_dict() for item in catalog_entries],
        "bindings": [asdict(item) for item in bindings],
        "unused_evidence": unused,
        "created_ns": now_ns,
    }
    return body | {"assembly_sha256": digest_value(body)}


@dataclass(frozen=True)
class PromotionLock:
    candidate_id: str
    candidate_sha256: str
    archive_sha256: str
    approval_ledger_sha256: str
    policy_sha256: str
    source_revision: str
    tag: str
    created_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        for field in ("candidate_sha256", "archive_sha256", "approval_ledger_sha256", "policy_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if not self.source_revision.strip() or not self.tag.strip():
            raise AssemblyError("promotion lock requires source revision and tag")
        if self.created_ns <= 0:
            raise AssemblyError("promotion lock time must be positive")

    @property
    def lock_sha256(self) -> str:
        return digest_value(asdict(self))

    def to_dict(self) -> dict:
        return asdict(self) | {"lock_sha256": self.lock_sha256}


def create_promotion_lock(
    assembly: Mapping,
    archive_sha256: str,
    approval_ledger: Mapping,
    policy_sha256: str,
    tag: str,
    *,
    created_ns: int | None = None,
) -> PromotionLock:
    candidate = assembly.get("candidate", {})
    if candidate.get("decision") != Decision.PASS.value:
        raise AssemblyError("only a passing candidate may be promotion-locked")
    if approval_ledger.get("decision") != Decision.PASS.value:
        raise AssemblyError("only a passing approval ledger may be promotion-locked")
    candidate_id = candidate.get("candidate_id")
    candidate_sha256 = candidate.get("report_sha256")
    provenance = candidate.get("provenance", {})
    if not provenance.get("promotable"):
        raise AssemblyError("candidate provenance is not promotable")
    if approval_ledger.get("subject_sha256") != candidate_sha256:
        raise AssemblyError("approval ledger does not bind candidate report")
    return PromotionLock(
        candidate_id,
        candidate_sha256,
        archive_sha256,
        approval_ledger.get("ledger_sha256", approval_ledger.get("subject_sha256", "")),
        policy_sha256,
        provenance.get("source_revision", ""),
        tag,
        created_ns or utc_ns(),
    )


def verify_promotion_lock(lock: PromotionLock, inputs: Mapping[str, str]) -> tuple[str, ...]:
    failures = []
    expected = {
        "candidate_sha256": lock.candidate_sha256,
        "archive_sha256": lock.archive_sha256,
        "approval_ledger_sha256": lock.approval_ledger_sha256,
        "policy_sha256": lock.policy_sha256,
        "source_revision": lock.source_revision,
        "tag": lock.tag,
    }
    for key, value in expected.items():
        if inputs.get(key) != value:
            failures.append(f"promotion input mismatch: {key}")
    return tuple(failures)
