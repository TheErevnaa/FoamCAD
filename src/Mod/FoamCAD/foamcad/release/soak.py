# SPDX-License-Identifier: LGPL-2.1-or-later
"""Repeated-corpus and duration/cycle soak qualification."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns


class SoakError(ReleaseDataError):
    """Soak observations are invalid or internally inconsistent."""


@dataclass(frozen=True)
class CycleObservation:
    cycle: int
    started_ns: int
    finished_ns: int
    exit_code: int
    observation_sha256: str
    artifact_sha256: str
    peak_memory_bytes: int
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.cycle < 1 or self.started_ns <= 0 or self.finished_ns < self.started_ns:
            raise SoakError("cycle number or timestamps are invalid")
        object.__setattr__(self, "observation_sha256", sha256_text(self.observation_sha256))
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256))
        if self.peak_memory_bytes < 0:
            raise SoakError("peak memory cannot be negative")

    @property
    def duration_seconds(self) -> float:
        return (self.finished_ns - self.started_ns) / 1_000_000_000

    def to_dict(self) -> dict:
        return asdict(self) | {"duration_seconds": self.duration_seconds}


@dataclass(frozen=True)
class SoakPolicy:
    minimum_cycles: int = 50
    minimum_duration_seconds: float = 8 * 60 * 60
    maximum_memory_growth_bytes: int = 512 * 1024**2
    require_identical_observations: bool = True
    require_identical_artifacts: bool = True

    def __post_init__(self) -> None:
        if self.minimum_cycles < 1 or self.minimum_duration_seconds <= 0:
            raise SoakError("soak minima must be positive")
        if self.maximum_memory_growth_bytes < 0:
            raise SoakError("memory-growth allowance cannot be negative")


def evaluate(observations: Sequence[CycleObservation], policy: SoakPolicy) -> dict:
    cycles = sorted(observations, key=lambda item: item.cycle)
    failures = []
    if not cycles:
        failures.append("no cycles recorded")
    if [item.cycle for item in cycles] != list(range(1, len(cycles) + 1)):
        failures.append("cycle numbers are not contiguous from one")
    if any(item.exit_code != 0 for item in cycles):
        failures.append("one or more cycles returned nonzero")
    duration = sum(item.duration_seconds for item in cycles)
    if len(cycles) < policy.minimum_cycles:
        failures.append(f"only {len(cycles)} of {policy.minimum_cycles} cycles")
    if duration < policy.minimum_duration_seconds:
        failures.append(f"only {duration:.3f} of {policy.minimum_duration_seconds:.3f} seconds")
    observation_digests = {item.observation_sha256 for item in cycles}
    artifact_digests = {item.artifact_sha256 for item in cycles}
    if policy.require_identical_observations and len(observation_digests) > 1:
        failures.append("contract-visible observations are nondeterministic")
    if policy.require_identical_artifacts and len(artifact_digests) > 1:
        failures.append("artifacts are nondeterministic")
    memory_growth = max((item.peak_memory_bytes for item in cycles), default=0) - min((item.peak_memory_bytes for item in cycles), default=0)
    if memory_growth > policy.maximum_memory_growth_bytes:
        failures.append(f"memory growth {memory_growth} exceeds allowance")
    decision = Decision.FAIL if any(item.exit_code != 0 for item in cycles) or len(observation_digests) > 1 or len(artifact_digests) > 1 else (Decision.INCOMPLETE if failures else Decision.PASS)
    return {
        "format": "foamcad.soak", "version": 1, "policy": asdict(policy),
        "cycles": [item.to_dict() for item in cycles], "cycle_count": len(cycles),
        "duration_seconds": duration, "memory_growth_bytes": memory_growth,
        "observation_digests": sorted(observation_digests),
        "artifact_digests": sorted(artifact_digests), "failures": failures,
        "decision": decision.value, "created_ns": utc_ns(),
    }


def repetition_digest(checks: Mapping[str, Mapping[str, object]]) -> str:
    """Normalize a runner result to contract-visible fields before comparison."""
    normalized = {
        name: {
            "ok": bool(value.get("ok")), "passes": int(value.get("passes", 0)),
            "fails": int(value.get("fails", 0)), "returncode": int(value.get("returncode", 0)),
            "timed_out": bool(value.get("timed_out", False)),
        }
        for name, value in sorted(checks.items())
    }
    return digest_value(normalized)
