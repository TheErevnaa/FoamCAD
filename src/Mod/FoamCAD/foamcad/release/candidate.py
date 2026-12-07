# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fail-closed RC1/RC2/RC3 and Gates A-I aggregation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable, Mapping, Sequence

from .model import Approval, Decision, EvidenceRef, Finding, Provenance, ReleaseDataError, Requirement, digest_value, unique, utc_ns


class CandidateError(ReleaseDataError):
    """Release candidate inputs do not form a trustworthy decision."""


@dataclass(frozen=True)
class RequirementResult:
    requirement_id: str
    status: Decision
    evidence_ids: tuple[str, ...]
    findings: tuple[Finding, ...] = ()
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "requirement_id": self.requirement_id, "status": self.status.value,
            "evidence_ids": list(self.evidence_ids),
            "findings": [item.to_dict() for item in self.findings], "detail": self.detail,
        }


@dataclass(frozen=True)
class GateResult:
    gate: str
    decision: Decision
    requirements: tuple[str, ...]
    met: int
    total: int

    def to_dict(self) -> dict:
        return asdict(self) | {"decision": self.decision.value}


@dataclass(frozen=True)
class CandidateReport:
    candidate_id: str
    provenance: Provenance
    requirements: tuple[RequirementResult, ...]
    gates: tuple[GateResult, ...]
    approvals: tuple[Approval, ...]
    decision: Decision
    created_ns: int

    def to_dict(self) -> dict:
        body = {
            "format": "foamcad.release-candidate", "version": 1,
            "candidate_id": self.candidate_id, "provenance": self.provenance.to_dict(),
            "requirements": [item.to_dict() for item in self.requirements],
            "gates": [item.to_dict() for item in self.gates],
            "approvals": [item.to_dict() for item in self.approvals],
            "decision": self.decision.value, "created_ns": self.created_ns,
        }
        return body | {"report_sha256": digest_value(body)}


def aggregate(
    candidate_id: str,
    provenance: Provenance,
    requirements: Sequence[Requirement],
    results: Sequence[RequirementResult],
    evidence: Sequence[EvidenceRef],
    approvals: Sequence[Approval] = (),
) -> CandidateReport:
    unique((item.requirement_id for item in requirements), what="requirement definitions")
    unique((item.requirement_id for item in results), what="requirement results")
    definitions = {item.requirement_id: item for item in requirements}
    supplied = {item.requirement_id: item for item in results}
    evidence_by_id = {item.evidence_id: item for item in evidence}
    normalized = []
    for requirement in requirements:
        result = supplied.get(requirement.requirement_id)
        if result is None:
            result = RequirementResult(requirement.requirement_id, Decision.INCOMPLETE, (), detail="no result supplied")
        unknown_evidence = set(result.evidence_ids) - set(evidence_by_id)
        formats = {evidence_by_id[item].format for item in result.evidence_ids if item in evidence_by_id}
        missing_formats = set(requirement.required_evidence) - formats
        findings = list(result.findings)
        status = result.status
        detail = result.detail
        if unknown_evidence:
            status, detail = Decision.FAIL, f"unknown evidence IDs: {sorted(unknown_evidence)}"
        elif missing_formats:
            status, detail = Decision.INCOMPLETE, f"missing evidence formats: {sorted(missing_formats)}"
        if any(item.blocking for item in findings):
            status = Decision.FAIL
        normalized.append(RequirementResult(
            requirement.requirement_id, status, result.evidence_ids, tuple(findings), detail,
        ))
    for unexpected in sorted(set(supplied) - set(definitions)):
        raise CandidateError(f"result supplied for undefined requirement {unexpected}")
    by_gate: dict[str, list[RequirementResult]] = {}
    for item in normalized:
        by_gate.setdefault(definitions[item.requirement_id].gate, []).append(item)
    gates = []
    for gate, items in sorted(by_gate.items()):
        decisions = {item.status for item in items}
        if Decision.FAIL in decisions:
            decision = Decision.FAIL
        elif Decision.BLOCKED in decisions:
            decision = Decision.BLOCKED
        elif Decision.INCOMPLETE in decisions:
            decision = Decision.INCOMPLETE
        else:
            decision = Decision.PASS
        gates.append(GateResult(
            gate, decision, tuple(item.requirement_id for item in items),
            sum(item.status is Decision.PASS for item in items), len(items),
        ))
    subject = digest_value({
        "candidate_id": candidate_id, "provenance": provenance.to_dict(),
        "requirements": [item.to_dict() for item in normalized],
        "gates": [item.to_dict() for item in gates],
    })
    required_authorities = {authority for requirement in requirements for authority in requirement.authorities}
    valid_approvals = {
        item.authority for item in approvals
        if item.subject_sha256 == subject and item.decision is Decision.PASS
    }
    gate_decisions = {item.decision for item in gates}
    if Decision.FAIL in gate_decisions:
        final = Decision.FAIL
    elif not provenance.promotable or Decision.BLOCKED in gate_decisions:
        final = Decision.BLOCKED
    elif Decision.INCOMPLETE in gate_decisions or required_authorities - valid_approvals:
        final = Decision.INCOMPLETE
    else:
        final = Decision.PASS
    return CandidateReport(
        candidate_id=candidate_id, provenance=provenance,
        requirements=tuple(normalized), gates=tuple(gates), approvals=tuple(approvals),
        decision=final, created_ns=utc_ns(),
    )


def hardened_v1_requirements() -> tuple[Requirement, ...]:
    """Machine-readable RC conditions derived from Gates A-I."""
    rows = (
        ("A.PROFILES", "Three clean reproducible profiles", "A", ("foamcad.profile-campaign",), ("release",), False),
        ("A.UPSTREAM", "Upstream integration rehearsal", "A", ("foamcad.upstream-rehearsal",), ("architect",), False),
        ("B.PROVENANCE", "Revision-bound clean provenance", "B", ("foamcad.provenance",), ("release",), False),
        ("C.CAD", "Certified CAD corpus", "C", ("foamcad.corpus-campaign",), ("qa",), False),
        ("D.DIRECT", "Certified direct modelling corpus", "D", ("foamcad.corpus-campaign",), ("qa",), False),
        ("E.PREP", "Certified preparation corpus", "E", ("foamcad.corpus-campaign",), ("qa",), False),
        ("F.SEMANTIC", "Semantic safety thresholds", "F", ("foamcad.semantic-campaign",), ("qa", "product"), False),
        ("G.PARITY", "GUI/headless parity and study contract", "G", ("foamcad.parity",), ("architect",), False),
        ("H.INTEGRATION", "Package export validated", "H", ("foamcad.integration-campaign",), ("integration", "product"), True),
        ("I.PERFORMANCE", "Frozen performance envelope", "I", ("foamcad.performance",), ("qa",), False),
        ("I.LIFECYCLE", "Windows lifecycle matrix", "I", ("foamcad.matrix-campaign",), ("release",), True),
        ("I.RECOVERY", "Recovery matrix and soak", "I", ("foamcad.recovery-campaign", "foamcad.soak"), ("qa",), True),
        ("I.SECURITY", "Security and confidentiality review", "I", ("foamcad.security-audit",), ("security",), True),
        ("I.SUPPLY", "SBOM, notices, and source compliance", "I", ("foamcad.sbom",), ("licensing",), True),
        ("I.DISTRIBUTION", "Signed installer and ZIP", "I", ("foamcad.signature", "foamcad.installer"), ("release",), True),
        ("I.DOCS", "Clean-install documentation rehearsals", "I", ("foamcad.documentation-audit", "foamcad.operations-campaign"), ("support",), True),
    )
    return tuple(Requirement(row[0], row[1], row[2], row[3], row[4], external=row[5]) for row in rows)
