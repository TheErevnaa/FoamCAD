# SPDX-License-Identifier: LGPL-2.1-or-later
"""Independent clean-build profile attestation and reproducibility comparison."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, relative_path, sha256_text, utc_ns


class ProfileError(ReleaseDataError):
    """Build-profile evidence is incomplete or inconsistent."""


@dataclass(frozen=True)
class BuildArtifact:
    path: str
    sha256: str
    size: int
    executable: bool

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "path", relative_path(self.path))
        except ReleaseDataError as exc:
            raise ProfileError(str(exc)) from exc
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.size < 0:
            raise ProfileError("artifact size cannot be negative")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class BuildAttestation:
    profile: str
    source_revision: str
    source_dirty: bool
    host_id: str
    root_id: str
    toolchain_sha256: str
    configure_sha256: str
    matrix_sha256: str
    artifacts: tuple[BuildArtifact, ...]
    checks_passed: int
    checks_total: int
    created_ns: int

    def __post_init__(self) -> None:
        for name in ("toolchain_sha256", "configure_sha256", "matrix_sha256"):
            object.__setattr__(self, name, sha256_text(getattr(self, name), field_name=name))
        if self.checks_passed < 0 or self.checks_total < self.checks_passed:
            raise ProfileError("build check counts are invalid")
        paths = [item.path.casefold() for item in self.artifacts]
        if len(paths) != len(set(paths)):
            raise ProfileError("build attestation has duplicate artifact paths")

    @property
    def content_identity(self) -> str:
        return digest_value([item.to_dict() for item in self.artifacts])

    @property
    def technically_passed(self) -> bool:
        return self.checks_total > 0 and self.checks_passed == self.checks_total

    @property
    def promotable(self) -> bool:
        return self.technically_passed and not self.source_dirty and self.source_revision != "unknown"

    def to_dict(self) -> dict:
        return {
            **asdict(self), "artifacts": [item.to_dict() for item in self.artifacts],
            "content_identity": self.content_identity,
            "technically_passed": self.technically_passed, "promotable": self.promotable,
        }


@dataclass(frozen=True)
class ReproducibilityReport:
    profile: str
    attestations: tuple[BuildAttestation, ...]
    differing_paths: tuple[str, ...]
    missing_paths: tuple[str, ...]
    decision: Decision
    created_ns: int

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.profile-reproducibility", "version": 1,
            "profile": self.profile, "attestations": [item.to_dict() for item in self.attestations],
            "differing_paths": list(self.differing_paths), "missing_paths": list(self.missing_paths),
            "decision": self.decision.value, "created_ns": self.created_ns,
        }


def inventory_build(root: Path) -> tuple[BuildArtifact, ...]:
    root = root.resolve()
    result = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        result.append(BuildArtifact(
            relative, digest_file(path), path.stat().st_size,
            path.suffix.lower() in {".exe", ".dll", ".pyd", ".bat", ".cmd", ".sh"},
        ))
    return tuple(result)


def compare(attestations: Sequence[BuildAttestation]) -> ReproducibilityReport:
    if len(attestations) < 2:
        raise ProfileError("reproducibility comparison requires at least two builds")
    profiles = {item.profile for item in attestations}
    revisions = {item.source_revision for item in attestations}
    matrices = {item.matrix_sha256 for item in attestations}
    hosts = {item.host_id for item in attestations}
    roots = {item.root_id for item in attestations}
    if len(profiles) != 1:
        raise ProfileError("cannot compare different profiles")
    maps = [{item.path: item.sha256 for item in attestation.artifacts} for attestation in attestations]
    union = set().union(*(set(item) for item in maps))
    missing = sorted(path for path in union if any(path not in item for item in maps))
    differing = sorted(path for path in union if len({item.get(path) for item in maps}) > 1 and path not in missing)
    if len(revisions) != 1 or len(matrices) != 1:
        decision = Decision.FAIL
    elif any(not item.technically_passed for item in attestations) or differing or missing:
        decision = Decision.FAIL
    elif len(hosts) < 2 or len(roots) < 2 or any(not item.promotable for item in attestations):
        decision = Decision.INCOMPLETE
    else:
        decision = Decision.PASS
    return ReproducibilityReport(
        profile=attestations[0].profile, attestations=tuple(attestations),
        differing_paths=tuple(differing), missing_paths=tuple(missing),
        decision=decision, created_ns=utc_ns(),
    )


def profile_campaign(reports: Sequence[ReproducibilityReport], *, linux_worker_required: bool) -> dict:
    expected = {"standard", "full", "worker"}
    supplied = {item.profile: item for item in reports}
    missing = sorted(expected - set(supplied))
    decisions = {item.decision for item in reports}
    linux_worker = any(
        item.profile == "worker" and any("linux" in att.host_id.casefold() for att in item.attestations)
        for item in reports
    )
    if Decision.FAIL in decisions:
        decision = Decision.FAIL
    elif missing or Decision.INCOMPLETE in decisions or (linux_worker_required and not linux_worker):
        decision = Decision.INCOMPLETE
    else:
        decision = Decision.PASS
    return {
        "format": "foamcad.profile-campaign", "version": 1,
        "reports": [item.to_dict() for item in sorted(reports, key=lambda item: item.profile)],
        "missing_profiles": missing, "linux_worker_required": linux_worker_required,
        "linux_worker_present": linux_worker, "decision": decision.value,
        "created_ns": utc_ns(),
    }
