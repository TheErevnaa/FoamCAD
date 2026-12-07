# SPDX-License-Identifier: LGPL-2.1-or-later
"""Published-artifact recall and replacement qualification."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class RecallError(ReleaseDataError):
    """A recall declaration or endpoint observation is malformed."""


@dataclass(frozen=True)
class RecallDeclaration:
    recall_id: str
    candidate_id: str
    artifact_name: str
    artifact_sha256: str
    severity: str
    reason_code: str
    summary: str
    replacement_candidate_id: str
    declared_by: str
    declared_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.recall_id, self.candidate_id, self.artifact_name, self.reason_code, self.summary, self.declared_by)):
            raise RecallError("recall identity, artifact, reason, summary, and declarer are required")
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256, field_name="recalled artifact sha256"))
        if self.severity not in {"low", "medium", "high", "critical"} or self.declared_ns < 1:
            raise RecallError("recall severity or declaration timestamp is invalid")
        if self.replacement_candidate_id and self.replacement_candidate_id == self.candidate_id:
            raise RecallError("replacement candidate must differ from recalled candidate")


@dataclass(frozen=True)
class RecallEndpointObservation:
    observation_id: str
    recall_id: str
    endpoint_id: str
    channel: str
    artifact_available: bool
    advisory_available: bool
    advisory_sha256: str
    cache_purged: bool
    replacement_available: bool
    replacement_sha256: str
    observed_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.observation_id, self.recall_id, self.endpoint_id, self.channel)) or self.observed_ns < 1:
            raise RecallError("recall endpoint observation identities and time are required")
        object.__setattr__(self, "advisory_sha256", sha256_text(self.advisory_sha256, field_name="recall advisory sha256"))
        if self.replacement_sha256:
            object.__setattr__(self, "replacement_sha256", sha256_text(self.replacement_sha256, field_name="replacement artifact sha256"))
        if self.replacement_available and not self.replacement_sha256:
            raise RecallError("available replacement requires a digest")


def evaluate(
    declaration: RecallDeclaration,
    observations: Sequence[RecallEndpointObservation],
    required_endpoints: Sequence[str],
    *,
    expected_advisory_sha256: str,
    expected_replacement_sha256: str = "",
    maximum_minutes: int = 60,
) -> dict:
    unique((item.observation_id for item in observations), what="recall endpoint observations")
    expected_advisory_sha256 = sha256_text(expected_advisory_sha256, field_name="expected advisory sha256")
    if expected_replacement_sha256:
        expected_replacement_sha256 = sha256_text(expected_replacement_sha256, field_name="expected replacement sha256")
    required = {item.casefold(): item for item in required_endpoints}
    observed = {item.endpoint_id.casefold(): item for item in observations}
    failures = [f"required endpoint not observed: {required[key]}" for key in sorted(set(required) - set(observed))]
    results = []
    deadline_ns = declaration.declared_ns + maximum_minutes * 60 * 1_000_000_000
    for item in observations:
        item_failures = []
        if item.recall_id != declaration.recall_id:
            item_failures.append("recall identity mismatch")
        if item.artifact_available:
            item_failures.append("recalled artifact remains available")
        if not item.advisory_available or item.advisory_sha256 != expected_advisory_sha256:
            item_failures.append("approved advisory is unavailable or mismatched")
        if not item.cache_purged:
            item_failures.append("endpoint cache was not purged")
        if item.observed_ns > deadline_ns:
            item_failures.append("recall recovery time objective exceeded")
        if declaration.replacement_candidate_id:
            if not item.replacement_available:
                item_failures.append("declared replacement is unavailable")
            elif expected_replacement_sha256 and item.replacement_sha256 != expected_replacement_sha256:
                item_failures.append("replacement artifact digest mismatch")
        elif item.replacement_available:
            item_failures.append("undeclared replacement is available")
        failures.extend(f"{item.endpoint_id}: {failure}" for failure in item_failures)
        results.append({"observation": asdict(item), "failures": item_failures, "decision": (Decision.PASS if not item_failures else Decision.FAIL).value})
    body = {
        "format": "foamcad.recall-campaign", "version": 1,
        "declaration": asdict(declaration), "required_endpoints": list(required_endpoints),
        "maximum_minutes": maximum_minutes, "results": results, "failures": failures,
        "decision": (Decision.PASS if observations and not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}
