# SPDX-License-Identifier: LGPL-2.1-or-later
"""Trusted-time observations for time-sensitive release evidence."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class ClockError(ReleaseDataError):
    """Clock evidence cannot establish bounded, independent time."""


@dataclass(frozen=True)
class TimeSource:
    source_id: str
    kind: str
    authority: str
    trust_anchor_sha256: str
    independent_group: str

    def __post_init__(self) -> None:
        if self.kind not in {"ntp", "rfc3161", "hypervisor", "hardware"}:
            raise ClockError(f"unsupported time source kind: {self.kind}")
        if not all(item.strip() for item in (self.source_id, self.authority, self.independent_group)):
            raise ClockError("time source identity, authority, and independence group are required")
        object.__setattr__(self, "trust_anchor_sha256", sha256_text(self.trust_anchor_sha256, field_name="time trust anchor"))


@dataclass(frozen=True)
class ClockObservation:
    observation_id: str
    host_id: str
    source: TimeSource
    local_ns: int
    authority_ns: int
    round_trip_ns: int
    uncertainty_ns: int
    leap_indicator: str
    captured_ns: int

    def __post_init__(self) -> None:
        if not self.observation_id.strip() or not self.host_id.strip():
            raise ClockError("clock observation and host identities are required")
        if min(self.local_ns, self.authority_ns, self.captured_ns) < 1:
            raise ClockError("clock timestamps must be positive")
        if self.round_trip_ns < 0 or self.uncertainty_ns < 0:
            raise ClockError("clock latency and uncertainty cannot be negative")
        if self.leap_indicator not in {"none", "add-second", "remove-second", "unsynchronized"}:
            raise ClockError("invalid leap indicator")

    @property
    def offset_ns(self) -> int:
        return self.local_ns - self.authority_ns


def evaluate(
    observations: Sequence[ClockObservation],
    *,
    maximum_absolute_offset_ns: int = 2_000_000_000,
    maximum_uncertainty_ns: int = 500_000_000,
    minimum_independent_sources: int = 2,
) -> dict:
    unique((item.observation_id for item in observations), what="clock observations")
    failures = []
    results = []
    groups = {item.source.independent_group for item in observations}
    hosts = {item.host_id for item in observations}
    if len(groups) < minimum_independent_sources:
        failures.append(f"only {len(groups)} independent time-source groups observed")
    if not hosts:
        failures.append("no host clock was observed")
    for item in observations:
        item_failures = []
        effective_uncertainty = item.uncertainty_ns + item.round_trip_ns // 2
        if abs(item.offset_ns) > maximum_absolute_offset_ns:
            item_failures.append("absolute clock offset exceeds policy")
        if effective_uncertainty > maximum_uncertainty_ns:
            item_failures.append("effective time uncertainty exceeds policy")
        if item.leap_indicator == "unsynchronized":
            item_failures.append("time source reports unsynchronized")
        failures.extend(f"{item.observation_id}: {failure}" for failure in item_failures)
        results.append(asdict(item) | {"offset_ns": item.offset_ns, "effective_uncertainty_ns": effective_uncertainty, "failures": item_failures})
    body = {
        "format": "foamcad.clock-evaluation", "version": 1,
        "policy": {"maximum_absolute_offset_ns": maximum_absolute_offset_ns, "maximum_uncertainty_ns": maximum_uncertainty_ns, "minimum_independent_sources": minimum_independent_sources},
        "observations": results, "failures": failures,
        "decision": (Decision.PASS if observations and not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"evaluation_sha256": digest_value(body)}
