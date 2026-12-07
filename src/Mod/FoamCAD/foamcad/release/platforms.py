# SPDX-License-Identifier: LGPL-2.1-or-later
"""Supported Windows environment policy and captured-probe evaluation."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class PlatformError(ReleaseDataError):
    """Platform policy or captured environment observation is invalid."""


BUILD = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}$")


@dataclass(frozen=True)
class WindowsPolicy:
    policy_id: str
    edition: str
    release: str
    minimum_build: tuple[int, ...]
    architectures: tuple[str, ...]
    locales: tuple[str, ...]
    filesystems: tuple[str, ...]
    long_paths_required: bool
    secure_boot_required: bool
    minimum_free_bytes: int
    allowed_integrity_levels: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "policy_id", identifier(self.policy_id))
        if not self.edition.strip() or not self.release.strip() or not self.minimum_build:
            raise PlatformError("Windows edition, release, and minimum build are required")
        if any(item < 0 for item in self.minimum_build):
            raise PlatformError("minimum Windows build components cannot be negative")
        if not set(self.architectures) <= {"x64", "arm64"} or not self.architectures:
            raise PlatformError("Windows policy architecture is invalid")
        if not self.locales or not self.filesystems:
            raise PlatformError("Windows policy needs locale and filesystem coverage")
        if self.minimum_free_bytes < 1024**3:
            raise PlatformError("Windows policy requires at least one GiB free space")
        if not set(self.allowed_integrity_levels) <= {"medium", "high", "system"}:
            raise PlatformError("Windows policy integrity level is invalid")


@dataclass(frozen=True)
class WindowsObservation:
    observation_id: str
    environment_id: str
    edition: str
    release: str
    build: str
    architecture: str
    locale: str
    filesystem: str
    long_paths_enabled: bool
    secure_boot_enabled: bool
    free_bytes: int
    integrity_level: str
    elevated: bool
    pending_reboot: bool
    interactive_session: bool
    remote_session: bool
    inventory_sha256: str
    captured_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "observation_id", identifier(self.observation_id))
        object.__setattr__(self, "environment_id", identifier(self.environment_id))
        if not BUILD.fullmatch(self.build):
            raise PlatformError("Windows build must be a dotted numeric version")
        if self.architecture not in {"x64", "arm64"}:
            raise PlatformError("unknown observed Windows architecture")
        if self.integrity_level not in {"low", "medium", "high", "system"}:
            raise PlatformError("unknown observed integrity level")
        if self.free_bytes < 0 or self.captured_ns <= 0:
            raise PlatformError("free bytes and capture time are invalid")
        object.__setattr__(self, "inventory_sha256", sha256_text(self.inventory_sha256))


def _build_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(item) for item in value.split("."))


def evaluate(policy: WindowsPolicy, observation: WindowsObservation) -> dict:
    failures = []
    warnings = []
    if observation.edition.casefold() != policy.edition.casefold():
        failures.append("Windows edition is unsupported")
    if observation.release.casefold() != policy.release.casefold():
        failures.append("Windows release is unsupported")
    if _build_tuple(observation.build) < policy.minimum_build:
        failures.append("Windows build is below minimum")
    if observation.architecture not in policy.architectures:
        failures.append("architecture is unsupported")
    if observation.locale not in policy.locales:
        failures.append("locale is outside qualification policy")
    if observation.filesystem.casefold() not in {item.casefold() for item in policy.filesystems}:
        failures.append("filesystem is unsupported")
    if policy.long_paths_required and not observation.long_paths_enabled:
        failures.append("long-path support is disabled")
    if policy.secure_boot_required and not observation.secure_boot_enabled:
        failures.append("Secure Boot is disabled")
    if observation.free_bytes < policy.minimum_free_bytes:
        failures.append("free disk space is below policy")
    if observation.integrity_level not in policy.allowed_integrity_levels:
        failures.append("integrity level is not permitted")
    if observation.pending_reboot:
        failures.append("environment has a pending reboot")
    if observation.remote_session:
        warnings.append("remote session may invalidate GUI/performance evidence")
    return {
        "policy_id": policy.policy_id,
        "observation_id": observation.observation_id,
        "failures": failures,
        "warnings": warnings,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
    }


def evaluate_coverage(policies: Sequence[WindowsPolicy], observations: Sequence[WindowsObservation]) -> dict:
    unique((item.policy_id for item in policies), what="Windows policies")
    unique((item.observation_id for item in observations), what="Windows observations")
    results = []
    failures = []
    for policy in policies:
        matching = [item for item in observations if not evaluate(policy, item)["failures"]]
        results.extend(evaluate(policy, item) for item in observations)
        if not matching:
            failures.append(f"{policy.policy_id}: no conforming observation")
        architectures = {item.architecture for item in matching}
        missing_architectures = set(policy.architectures) - architectures
        if missing_architectures:
            failures.append(f"{policy.policy_id}: architecture coverage missing {sorted(missing_architectures)}")
        locales = {item.locale for item in matching}
        missing_locales = set(policy.locales) - locales
        if missing_locales:
            failures.append(f"{policy.policy_id}: locale coverage missing {sorted(missing_locales)}")
    body = {
        "format": "foamcad.windows-coverage",
        "version": 1,
        "policies": [asdict(item) for item in policies],
        "observations": [asdict(item) for item in observations],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if policies and not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"coverage_sha256": digest_value(body)}
