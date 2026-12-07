# SPDX-License-Identifier: LGPL-2.1-or-later
"""Locked release policy loading and anti-weakening comparison."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from .model import ReleaseDataError, digest_value


class PolicyError(ReleaseDataError):
    """Release policy is invalid or weakens its frozen baseline."""


@dataclass(frozen=True)
class ReleasePolicy:
    version: int
    minimum_soak_cycles: int
    minimum_soak_seconds: int
    minimum_corpus_repetitions: int
    required_profiles: tuple[str, ...]
    required_gates: tuple[str, ...]
    required_authorities: tuple[str, ...]
    supported_windows: tuple[str, ...]
    lifecycle_privileges: tuple[str, ...]
    fail_security_severity: str
    reject_dirty: bool
    reject_test_doubles: bool
    reject_untracked_evidence: bool

    def __post_init__(self) -> None:
        if self.version < 1:
            raise PolicyError("policy version must be positive")
        if self.minimum_soak_cycles < 1 or self.minimum_soak_seconds < 1:
            raise PolicyError("soak minima must be positive")
        if self.minimum_corpus_repetitions < 1:
            raise PolicyError("corpus repetition minimum must be positive")
        if set(self.required_gates) != set("ABCDEFGHI"):
            raise PolicyError("required_gates must contain exactly A through I")
        if set(self.required_profiles) != {"standard", "full", "worker"}:
            raise PolicyError("required_profiles must contain standard, full, worker")
        if self.fail_security_severity not in {"medium", "high", "critical"}:
            raise PolicyError("security threshold must be medium, high, or critical")

    @property
    def policy_sha256(self) -> str:
        return digest_value(asdict(self))

    def to_dict(self) -> dict:
        return asdict(self) | {"policy_sha256": self.policy_sha256}

    @classmethod
    def from_json(cls, path: Path) -> "ReleasePolicy":
        try:
            value = json.loads(path.read_text("utf-8"))
            return cls(**{name: value[name] for name in cls.__dataclass_fields__})
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PolicyError(f"invalid release policy: {exc}") from exc


def weakening(baseline: ReleasePolicy, candidate: ReleasePolicy) -> tuple[str, ...]:
    failures = []
    if candidate.version <= baseline.version:
        failures.append("candidate policy version must increase")
    for field in ("minimum_soak_cycles", "minimum_soak_seconds", "minimum_corpus_repetitions"):
        if getattr(candidate, field) < getattr(baseline, field):
            failures.append(f"{field} decreased")
    for field in ("required_profiles", "required_gates", "required_authorities", "supported_windows", "lifecycle_privileges"):
        removed = set(getattr(baseline, field)) - set(getattr(candidate, field))
        if removed:
            failures.append(f"{field} removed {sorted(removed)}")
    order = {"medium": 0, "high": 1, "critical": 2}
    if order[candidate.fail_security_severity] > order[baseline.fail_security_severity]:
        failures.append("security failure threshold became less strict")
    for field in ("reject_dirty", "reject_test_doubles", "reject_untracked_evidence"):
        if getattr(baseline, field) and not getattr(candidate, field):
            failures.append(f"{field} was disabled")
    return tuple(failures)
