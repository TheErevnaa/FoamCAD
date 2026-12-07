# SPDX-License-Identifier: LGPL-2.1-or-later
"""Threat-model inventory, mitigation coverage, and formal-review readiness."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, utc_ns, unique


class ThreatModelError(ReleaseDataError):
    """Threat model is incomplete or internally inconsistent."""


class ThreatState(str, Enum):
    IDENTIFIED = "identified"
    MITIGATED = "mitigated"
    ACCEPTED = "accepted"
    TRANSFERRED = "transferred"
    CLOSED = "closed"


@dataclass(frozen=True)
class TrustBoundary:
    boundary_id: str
    source_zone: str
    destination_zone: str
    data_classes: tuple[str, ...]
    authentication: str
    authorization: str
    confidentiality: str
    integrity: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "boundary_id", identifier(self.boundary_id))
        if self.source_zone == self.destination_zone:
            raise ThreatModelError("trust boundary must cross distinct zones")
        if not self.data_classes:
            raise ThreatModelError("trust boundary requires data classes")
        for field in ("authentication", "authorization", "confidentiality", "integrity"):
            if not getattr(self, field).strip():
                raise ThreatModelError(f"trust boundary {field} control is required")


@dataclass(frozen=True)
class Mitigation:
    mitigation_id: str
    title: str
    implementation: str
    verification: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "mitigation_id", identifier(self.mitigation_id))
        if not self.title.strip() or not self.implementation.strip() or not self.verification.strip():
            raise ThreatModelError("mitigation title, implementation, and verification are required")
        object.__setattr__(self, "evidence_ids", unique(self.evidence_ids, what="mitigation evidence"))


@dataclass(frozen=True)
class Threat:
    threat_id: str
    title: str
    category: str
    boundary_id: str
    asset: str
    preconditions: str
    impact: str
    likelihood: str
    severity: str
    mitigation_ids: tuple[str, ...]
    state: ThreatState
    owner: str
    acceptance_authority: str = ""
    expires_ns: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "threat_id", identifier(self.threat_id))
        object.__setattr__(self, "boundary_id", identifier(self.boundary_id))
        if self.category not in {"spoofing", "tampering", "repudiation", "information-disclosure", "denial-of-service", "elevation-of-privilege", "supply-chain", "privacy"}:
            raise ThreatModelError(f"unknown threat category: {self.category}")
        if self.severity not in {"low", "medium", "high", "critical"}:
            raise ThreatModelError("unknown threat severity")
        if self.likelihood not in {"rare", "unlikely", "possible", "likely", "almost-certain"}:
            raise ThreatModelError("unknown threat likelihood")
        if not all((self.title.strip(), self.asset.strip(), self.preconditions.strip(), self.impact.strip(), self.owner.strip())):
            raise ThreatModelError("threat descriptive fields and owner are required")
        object.__setattr__(self, "mitigation_ids", unique(self.mitigation_ids, what="threat mitigations"))
        if self.state in {ThreatState.ACCEPTED, ThreatState.TRANSFERRED}:
            if not self.acceptance_authority or self.expires_ns <= 0:
                raise ThreatModelError("accepted/transferred threat needs authority and expiry")
        elif self.acceptance_authority or self.expires_ns:
            raise ThreatModelError("only accepted/transferred threats may carry acceptance metadata")


def evaluate(
    boundaries: Sequence[TrustBoundary],
    mitigations: Sequence[Mitigation],
    threats: Sequence[Threat],
    *,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    unique((item.boundary_id for item in boundaries), what="trust boundaries")
    unique((item.mitigation_id for item in mitigations), what="mitigations")
    unique((item.threat_id for item in threats), what="threats")
    boundary_ids = {item.boundary_id for item in boundaries}
    mitigation_by_id = {item.mitigation_id: item for item in mitigations}
    findings = []
    results = []
    for threat in threats:
        reasons = []
        if threat.boundary_id not in boundary_ids:
            reasons.append("threat references unknown boundary")
        missing = set(threat.mitigation_ids) - set(mitigation_by_id)
        if missing:
            reasons.append(f"unknown mitigations: {sorted(missing)}")
        if threat.state in {ThreatState.MITIGATED, ThreatState.CLOSED}:
            if not threat.mitigation_ids:
                reasons.append("mitigated/closed threat has no mitigation")
            for mitigation_id in threat.mitigation_ids:
                mitigation = mitigation_by_id.get(mitigation_id)
                if mitigation and not mitigation.evidence_ids:
                    reasons.append(f"mitigation lacks evidence: {mitigation_id}")
        if threat.state in {ThreatState.ACCEPTED, ThreatState.TRANSFERRED} and threat.expires_ns < now_ns:
            reasons.append("risk acceptance expired")
        if threat.state is ThreatState.IDENTIFIED and threat.severity in {"high", "critical"}:
            reasons.append("high/critical threat remains only identified")
        if reasons:
            findings.extend(f"{threat.threat_id}: {item}" for item in reasons)
        results.append({
            "threat_id": threat.threat_id,
            "state": threat.state.value,
            "findings": reasons,
            "ready": not reasons,
        })
    covered_boundaries = {item.boundary_id for item in threats}
    for boundary_id in sorted(boundary_ids - covered_boundaries):
        findings.append(f"trust boundary has no threats: {boundary_id}")
    if not boundaries:
        findings.append("threat model has no trust boundaries")
    if not threats:
        findings.append("threat model has no threats")
    body = {
        "format": "foamcad.threat-model",
        "version": 1,
        "boundaries": [asdict(item) for item in boundaries],
        "mitigations": [asdict(item) for item in mitigations],
        "threats": [asdict(item) | {"state": item.state.value} for item in threats],
        "results": results,
        "findings": findings,
        "decision": (Decision.PASS if not findings else Decision.FAIL).value,
        "formal_approval": "required-external",
        "created_ns": now_ns,
    }
    return body | {"model_sha256": digest_value(body)}


def default_boundaries() -> tuple[TrustBoundary, ...]:
    return (
        TrustBoundary("TB.GUI.CORE", "interactive-ui", "foamcad-core", ("commands", "documents"), "local-session", "facade-policy", "process-memory", "typed-envelope"),
        TrustBoundary("TB.CORE.WORKER", "foamcad-core", "worker-process", ("jobs", "geometry", "results"), "job-nonce", "operation-allowlist", "approved-directory", "content-digests"),
        TrustBoundary("TB.WORKER.PRODUCT", "worker-process", "product-family", ("handoffs", "mapping", "reports"), "pinned-environment", "contract-version", "controlled-channel", "request-response-digests"),
        TrustBoundary("TB.EXTERNAL.EVIDENCE", "external-producer", "evidence-store", ("qualification-evidence",), "producer-identity", "import-expectation", "quarantine", "schema-and-sha256"),
        TrustBoundary("TB.SIGNING", "release-stage", "signing-service", ("binaries", "signatures"), "certificate-identity", "signing-policy", "secure-service", "authenticode-timestamp"),
        TrustBoundary("TB.EXTENSION", "extension-package", "foamcad-process", ("code", "resources"), "publisher-signature", "locked-manifest", "package-scan", "file-digests"),
    )
