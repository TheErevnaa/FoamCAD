# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operational rehearsal definitions and completeness evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class RehearsalError(ReleaseDataError):
    """Operational rehearsal evidence is malformed or incomplete."""


REQUIRED_SCENARIOS = (
    "clean-install", "upgrade", "rollback", "uninstall", "crash-recovery",
    "worker-failure", "signing-outage", "artifact-recall", "support-escalation", "archive-restore",
)


@dataclass(frozen=True)
class RehearsalDefinition:
    scenario_id: str
    owner_role: str
    objective: str
    maximum_minutes: int
    required_steps: tuple[str, ...]
    required_artifacts: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.scenario_id not in REQUIRED_SCENARIOS:
            raise RehearsalError(f"unknown operational rehearsal: {self.scenario_id}")
        if not self.owner_role.strip() or not self.objective.strip() or self.maximum_minutes < 1:
            raise RehearsalError("rehearsal owner, objective, and timebox are required")
        if not self.required_steps or not self.required_artifacts:
            raise RehearsalError("rehearsal must define steps and artifacts")
        unique(self.required_steps, what=f"{self.scenario_id} steps")
        unique(self.required_artifacts, what=f"{self.scenario_id} artifacts")


@dataclass(frozen=True)
class RehearsalObservation:
    observation_id: str
    scenario_id: str
    candidate_id: str
    operator_id: str
    environment_sha256: str
    completed_steps: tuple[str, ...]
    artifact_digests: tuple[tuple[str, str], ...]
    duration_minutes: int
    unexpected_events: tuple[str, ...]
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        if self.scenario_id not in REQUIRED_SCENARIOS or not all(item.strip() for item in (self.observation_id, self.candidate_id, self.operator_id)):
            raise RehearsalError("valid scenario, observation, candidate, and operator are required")
        object.__setattr__(self, "environment_sha256", sha256_text(self.environment_sha256, field_name="rehearsal environment"))
        if self.duration_minutes < 0 or self.started_ns < 1 or self.ended_ns < self.started_ns:
            raise RehearsalError("rehearsal duration or timestamps are invalid")
        unique(self.completed_steps, what="completed rehearsal steps")
        unique((name for name, _ in self.artifact_digests), what="rehearsal artifacts")
        for name, digest in self.artifact_digests:
            if not name.strip():
                raise RehearsalError("rehearsal artifact name is required")
            sha256_text(digest, field_name=f"artifact {name}")


def evaluate(definition: RehearsalDefinition, observation: RehearsalObservation) -> dict:
    if definition.scenario_id != observation.scenario_id:
        raise RehearsalError("rehearsal definition and observation scenario differ")
    failures = []
    missing_steps = sorted(set(definition.required_steps) - set(observation.completed_steps))
    observed_artifacts = {name for name, _ in observation.artifact_digests}
    missing_artifacts = sorted(set(definition.required_artifacts) - observed_artifacts)
    if missing_steps:
        failures.append(f"missing required steps: {missing_steps}")
    if missing_artifacts:
        failures.append(f"missing required artifacts: {missing_artifacts}")
    if observation.duration_minutes > definition.maximum_minutes:
        failures.append("rehearsal exceeded its recovery time objective")
    if observation.unexpected_events:
        failures.append("unexpected events require disposition")
    return {"definition": asdict(definition), "observation": asdict(observation), "failures": failures, "decision": (Decision.PASS if not failures else Decision.FAIL).value}


def campaign(definitions: Sequence[RehearsalDefinition], observations: Sequence[RehearsalObservation]) -> dict:
    unique((item.scenario_id for item in definitions), what="rehearsal definitions")
    unique((item.observation_id for item in observations), what="rehearsal observations")
    by_scenario = {item.scenario_id: item for item in definitions}
    observed = {item.scenario_id for item in observations}
    missing_definitions = sorted(set(REQUIRED_SCENARIOS) - set(by_scenario))
    missing_observations = sorted(set(REQUIRED_SCENARIOS) - observed)
    results = []
    for observation in observations:
        definition = by_scenario.get(observation.scenario_id)
        if definition is None:
            continue
        results.append(evaluate(definition, observation))
    failures = [f"missing definition: {item}" for item in missing_definitions]
    failures.extend(f"missing observation: {item}" for item in missing_observations)
    failures.extend(f"{item['observation']['scenario_id']}: {failure}" for item in results for failure in item["failures"])
    body = {"format": "foamcad.rehearsal-campaign", "version": 1, "required_scenarios": list(REQUIRED_SCENARIOS), "results": results, "failures": failures, "decision": (Decision.PASS if not failures else Decision.INCOMPLETE).value, "created_ns": utc_ns()}
    return body | {"campaign_sha256": digest_value(body)}


def default_definitions() -> tuple[RehearsalDefinition, ...]:
    objectives = {
        "clean-install": ("desktop-operations", "Install and launch on a clean host", 30, ("verify-signature", "install", "launch", "run-smoke"), ("install-probe", "smoke-record")),
        "upgrade": ("desktop-operations", "Upgrade while preserving governed user data", 45, ("capture-before", "upgrade", "validate-documents"), ("migration-record", "install-probe")),
        "rollback": ("desktop-operations", "Restore the supported prior version", 60, ("trigger-rollback", "restore", "validate-original"), ("rollback-record", "document-diff")),
        "uninstall": ("desktop-operations", "Remove owned resources and preserve user data", 30, ("capture-before", "uninstall", "probe-residuals"), ("uninstall-probe", "user-data-inventory")),
        "crash-recovery": ("support", "Recover a document after forced termination", 30, ("force-termination", "restart", "restore-backup", "validate-document"), ("crash-record", "recovery-link")),
        "worker-failure": ("platform-operations", "Contain and retry a failed Worker job", 20, ("inject-failure", "revoke-lease", "retry", "verify-idempotence"), ("job-evaluation", "worker-log")),
        "signing-outage": ("release-engineering", "Fail closed during signing-service outage", 30, ("disable-service", "attempt-sign", "verify-no-publication", "restore-service"), ("signing-failure", "publication-audit")),
        "artifact-recall": ("release-management", "Recall a compromised published artifact", 45, ("declare-incident", "disable-download", "publish-advisory", "verify-recall"), ("recall-record", "advisory")),
        "support-escalation": ("support", "Escalate a privacy-redacted diagnostic case", 30, ("collect-bundle", "verify-redaction", "escalate", "acknowledge"), ("support-bundle", "case-timeline")),
        "archive-restore": ("records-management", "Restore and verify a sealed release archive", 60, ("select-replica", "restore", "verify-manifest", "verify-signatures"), ("restore-record", "archive-verification")),
    }
    return tuple(RehearsalDefinition(scenario, *objectives[scenario]) for scenario in REQUIRED_SCENARIOS)
