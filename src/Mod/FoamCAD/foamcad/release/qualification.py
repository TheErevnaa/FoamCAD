# SPDX-License-Identifier: LGPL-2.1-or-later
"""Evidence acceptance rules and actionable production-closure gap report."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, revision_text, sha256_text, utc_ns, unique


class QualificationError(ReleaseDataError):
    """Qualification observations or acceptance rules are inconsistent."""


@dataclass(frozen=True)
class ArtifactObservation:
    artifact_id: str
    artifact_format: str
    artifact_sha256: str
    candidate_id: str
    source_revision: str
    producer_id: str
    environment_id: str
    decision: Decision
    created_ns: int
    imported_ns: int
    verified: bool
    clean_source: bool
    real_environment: bool
    external: bool
    supersedes: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifact_id", identifier(self.artifact_id))
        object.__setattr__(self, "artifact_format", identifier(self.artifact_format))
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256))
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        object.__setattr__(self, "producer_id", identifier(self.producer_id))
        object.__setattr__(self, "environment_id", identifier(self.environment_id))
        if self.supersedes:
            object.__setattr__(self, "supersedes", identifier(self.supersedes))
        if self.created_ns <= 0 or self.imported_ns <= 0:
            raise QualificationError("observation timestamps must be positive")
        if self.imported_ns < self.created_ns:
            raise QualificationError("artifact cannot be imported before it was created")

    def to_dict(self) -> dict:
        return asdict(self) | {"decision": self.decision.value}


@dataclass(frozen=True)
class AcceptanceRule:
    requirement_id: str
    title: str
    gate: str
    formats: tuple[str, ...]
    minimum_artifacts: int = 1
    distinct_producers: int = 1
    distinct_environments: int = 1
    maximum_age_seconds: int = 30 * 24 * 60 * 60
    require_external: bool = False
    require_clean_source: bool = True
    require_real_environment: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "requirement_id", identifier(self.requirement_id))
        if not self.title.strip():
            raise QualificationError("acceptance rule title must not be empty")
        if self.gate not in tuple("ABCDEFGHI"):
            raise QualificationError("acceptance rule gate must be A through I")
        object.__setattr__(self, "formats", unique(self.formats, what="accepted formats"))
        if not self.formats:
            raise QualificationError("acceptance rule requires at least one format")
        for artifact_format in self.formats:
            identifier(artifact_format, field_name="artifact format")
        if self.minimum_artifacts < 1:
            raise QualificationError("minimum_artifacts must be positive")
        if self.distinct_producers < 1 or self.distinct_environments < 1:
            raise QualificationError("producer and environment minima must be positive")
        if self.maximum_age_seconds < 60:
            raise QualificationError("maximum evidence age must be at least one minute")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RuleEvaluation:
    requirement_id: str
    gate: str
    decision: Decision
    accepted_artifact_ids: tuple[str, ...]
    rejected: tuple[tuple[str, tuple[str, ...]], ...]
    gaps: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "requirement_id": self.requirement_id,
            "gate": self.gate,
            "decision": self.decision.value,
            "accepted_artifact_ids": list(self.accepted_artifact_ids),
            "rejected": [
                {"artifact_id": artifact_id, "reasons": list(reasons)}
                for artifact_id, reasons in self.rejected
            ],
            "gaps": list(self.gaps),
        }


def _superseded(observations: Sequence[ArtifactObservation]) -> set[str]:
    by_id = {item.artifact_id: item for item in observations}
    result = set()
    for item in observations:
        if not item.supersedes:
            continue
        if item.supersedes not in by_id:
            raise QualificationError(
                f"{item.artifact_id} supersedes unknown artifact {item.supersedes}"
            )
        if item.supersedes == item.artifact_id:
            raise QualificationError(f"{item.artifact_id} cannot supersede itself")
        previous = by_id[item.supersedes]
        if previous.artifact_format != item.artifact_format:
            raise QualificationError(
                f"{item.artifact_id} cannot supersede a different artifact format"
            )
        if previous.created_ns >= item.created_ns:
            raise QualificationError(
                f"{item.artifact_id} must be newer than the artifact it supersedes"
            )
        result.add(item.supersedes)
    return result


def evaluate_rule(
    rule: AcceptanceRule,
    observations: Sequence[ArtifactObservation],
    *,
    candidate_id: str,
    source_revision: str,
    now_ns: int | None = None,
) -> RuleEvaluation:
    now_ns = now_ns or utc_ns()
    superseded = _superseded(observations)
    accepted = []
    rejected = []
    for item in sorted(observations, key=lambda observation: observation.artifact_id):
        if item.artifact_format not in rule.formats:
            continue
        reasons = []
        if item.artifact_id in superseded:
            reasons.append("superseded")
        if item.candidate_id != candidate_id:
            reasons.append("different candidate")
        if item.source_revision != source_revision:
            reasons.append("different source revision")
        if item.decision is not Decision.PASS:
            reasons.append(f"decision is {item.decision.value}")
        if not item.verified:
            reasons.append("artifact verification failed")
        if rule.require_clean_source and not item.clean_source:
            reasons.append("source was dirty")
        if rule.require_real_environment and not item.real_environment:
            reasons.append("environment is a test double or simulation")
        if rule.require_external and not item.external:
            reasons.append("external production result is required")
        age_ns = now_ns - item.created_ns
        if age_ns < 0:
            reasons.append("artifact timestamp is in the future")
        elif age_ns > rule.maximum_age_seconds * 1_000_000_000:
            reasons.append("artifact is stale")
        if reasons:
            rejected.append((item.artifact_id, tuple(reasons)))
        else:
            accepted.append(item)
    gaps = []
    if len(accepted) < rule.minimum_artifacts:
        gaps.append(
            f"needs {rule.minimum_artifacts} accepted artifact(s), has {len(accepted)}"
        )
    producers = {item.producer_id for item in accepted}
    if len(producers) < rule.distinct_producers:
        gaps.append(
            f"needs {rule.distinct_producers} distinct producer(s), has {len(producers)}"
        )
    environments = {item.environment_id for item in accepted}
    if len(environments) < rule.distinct_environments:
        gaps.append(
            f"needs {rule.distinct_environments} distinct environment(s), has {len(environments)}"
        )
    has_failed_current = any(
        item.artifact_format in rule.formats
        and item.candidate_id == candidate_id
        and item.source_revision == source_revision
        and item.decision is Decision.FAIL
        and item.artifact_id not in superseded
        for item in observations
    )
    if has_failed_current:
        decision = Decision.FAIL
    elif gaps:
        decision = Decision.BLOCKED if rule.require_external else Decision.INCOMPLETE
    else:
        decision = Decision.PASS
    return RuleEvaluation(
        rule.requirement_id,
        rule.gate,
        decision,
        tuple(item.artifact_id for item in accepted),
        tuple(rejected),
        tuple(gaps),
    )


def evaluate_programme(
    rules: Sequence[AcceptanceRule],
    observations: Sequence[ArtifactObservation],
    *,
    candidate_id: str,
    source_revision: str,
    now_ns: int | None = None,
) -> dict:
    unique((item.requirement_id for item in rules), what="acceptance rules")
    unique((item.artifact_id for item in observations), what="artifact observations")
    now_ns = now_ns or utc_ns()
    evaluations = tuple(
        evaluate_rule(
            rule,
            observations,
            candidate_id=candidate_id,
            source_revision=source_revision,
            now_ns=now_ns,
        )
        for rule in rules
    )
    by_gate = {}
    for gate in tuple("ABCDEFGHI"):
        items = [item for item in evaluations if item.gate == gate]
        if not items:
            by_gate[gate] = Decision.INCOMPLETE.value
        elif any(item.decision is Decision.FAIL for item in items):
            by_gate[gate] = Decision.FAIL.value
        elif any(item.decision is Decision.BLOCKED for item in items):
            by_gate[gate] = Decision.BLOCKED.value
        elif any(item.decision is Decision.INCOMPLETE for item in items):
            by_gate[gate] = Decision.INCOMPLETE.value
        else:
            by_gate[gate] = Decision.PASS.value
    decisions = {item.decision for item in evaluations}
    if Decision.FAIL in decisions:
        programme_decision = Decision.FAIL
    elif Decision.BLOCKED in decisions:
        programme_decision = Decision.BLOCKED
    elif Decision.INCOMPLETE in decisions or len(set(item.gate for item in rules)) != 9:
        programme_decision = Decision.INCOMPLETE
    else:
        programme_decision = Decision.PASS
    body = {
        "format": "foamcad.qualification-gap-report",
        "version": 1,
        "candidate_id": candidate_id,
        "source_revision": source_revision,
        "rules": [item.to_dict() for item in rules],
        "observations": [item.to_dict() for item in observations],
        "evaluations": [item.to_dict() for item in evaluations],
        "gates": by_gate,
        "decision": programme_decision.value,
        "created_ns": now_ns,
    }
    return body | {"report_sha256": digest_value(body)}
