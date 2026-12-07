# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offline/air-gapped runtime and qualification observation policy."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class AirgapError(ReleaseDataError):
    """An offline execution observation is invalid or incomplete."""


@dataclass(frozen=True)
class OfflineScenario:
    scenario_id: str
    profile: str
    operation: str
    input_sha256: str
    maximum_seconds: int
    permitted_loopback_ports: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not self.scenario_id.strip() or not self.operation.strip() or self.profile not in {"standard", "full", "worker"}:
            raise AirgapError("offline scenario identity, operation, or profile is invalid")
        object.__setattr__(self, "input_sha256", sha256_text(self.input_sha256, field_name="offline input sha256"))
        if self.maximum_seconds < 1:
            raise AirgapError("offline scenario timebox must be positive")
        if any(port < 1 or port > 65535 for port in self.permitted_loopback_ports):
            raise AirgapError("permitted loopback port is invalid")
        unique((str(item) for item in self.permitted_loopback_ports), what="offline loopback ports")


@dataclass(frozen=True)
class NetworkAttempt:
    process_role: str
    protocol: str
    destination: str
    port: int
    allowed_by_firewall: bool
    bytes_sent: int
    bytes_received: int

    def __post_init__(self) -> None:
        if not self.process_role.strip() or self.protocol not in {"tcp", "udp", "dns", "icmp"} or not self.destination.strip():
            raise AirgapError("network attempt role, protocol, or destination is invalid")
        if self.port < 0 or self.port > 65535 or self.bytes_sent < 0 or self.bytes_received < 0:
            raise AirgapError("network attempt port or byte count is invalid")


@dataclass(frozen=True)
class OfflineObservation:
    observation_id: str
    scenario_id: str
    candidate_id: str
    environment_sha256: str
    firewall_policy_sha256: str
    dns_disabled: bool
    default_route_absent: bool
    network_attempts: tuple[NetworkAttempt, ...]
    exit_code: int
    output_sha256: str
    duration_seconds: int
    external_dependency_prompts: tuple[str, ...]
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.observation_id, self.scenario_id, self.candidate_id)):
            raise AirgapError("offline observation, scenario, and candidate are required")
        for field in ("environment_sha256", "firewall_policy_sha256", "output_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.duration_seconds < 0 or self.started_ns < 1 or self.ended_ns < self.started_ns:
            raise AirgapError("offline duration or timestamps are invalid")


def evaluate(scenario: OfflineScenario, observation: OfflineObservation) -> dict:
    if scenario.scenario_id != observation.scenario_id:
        raise AirgapError("offline scenario and observation differ")
    failures = []
    if not observation.dns_disabled:
        failures.append("DNS was not disabled")
    if not observation.default_route_absent:
        failures.append("default network route remained available")
    if observation.exit_code != 0:
        failures.append(f"offline operation exited with {observation.exit_code}")
    if observation.duration_seconds > scenario.maximum_seconds:
        failures.append("offline operation exceeded its timebox")
    if observation.external_dependency_prompts:
        failures.append("runtime prompted for external dependencies")
    attempt_results = []
    for attempt in observation.network_attempts:
        loopback = attempt.destination.casefold() in {"localhost", "127.0.0.1", "::1"}
        permitted = loopback and attempt.port in scenario.permitted_loopback_ports
        attempt_failures = []
        if not permitted:
            attempt_failures.append("unapproved network attempt")
        if attempt.allowed_by_firewall and not permitted:
            attempt_failures.append("unapproved network attempt was allowed")
        failures.extend(f"{attempt.process_role}: {item}" for item in attempt_failures)
        attempt_results.append(asdict(attempt) | {"permitted": permitted, "failures": attempt_failures})
    body = {"format": "foamcad.airgap-evaluation", "version": 1, "scenario": asdict(scenario), "observation": asdict(observation), "network_results": attempt_results, "failures": failures, "decision": (Decision.PASS if not failures else Decision.FAIL).value, "created_ns": utc_ns()}
    return body | {"evaluation_sha256": digest_value(body)}


def campaign(scenarios: Sequence[OfflineScenario], observations: Sequence[OfflineObservation]) -> dict:
    unique((item.scenario_id for item in scenarios), what="offline scenarios")
    unique((item.observation_id for item in observations), what="offline observations")
    by_id = {item.scenario_id: item for item in scenarios}
    results = []
    failures = []
    observed_ids = set()
    for observation in observations:
        scenario = by_id.get(observation.scenario_id)
        if scenario is None:
            failures.append(f"unknown offline scenario: {observation.scenario_id}")
            continue
        observed_ids.add(observation.scenario_id)
        result = evaluate(scenario, observation)
        results.append(result)
        failures.extend(f"{observation.scenario_id}: {item}" for item in result["failures"])
    failures.extend(f"offline scenario not observed: {item}" for item in sorted(set(by_id) - observed_ids))
    profiles = {item.profile for item in scenarios}
    if profiles != {"standard", "full", "worker"}:
        failures.append("offline campaign does not define all three production profiles")
    body = {"format": "foamcad.airgap-campaign", "version": 1, "results": results, "failures": failures, "decision": (Decision.PASS if observations and not failures else Decision.FAIL).value, "created_ns": utc_ns()}
    return body | {"campaign_sha256": digest_value(body)}
