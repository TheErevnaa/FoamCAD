# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clean-build request, observation, and two-host campaign evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, relative_path, revision_text, sha256_text, utc_ns, unique


class CleanBuildError(ReleaseDataError):
    """Clean-build evidence is unsafe, incomplete, or not independent."""


FORBIDDEN_ENVIRONMENT = {
    "PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH",
    "CMAKE_PREFIX_PATH", "VIRTUAL_ENV", "CONDA_PREFIX", "CC", "CXX",
}


@dataclass(frozen=True)
class BuildCommand:
    command_id: str
    argv: tuple[str, ...]
    working_directory: str
    timeout_seconds: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "command_id", identifier(self.command_id))
        if not self.argv or any(not item or "\x00" in item for item in self.argv):
            raise CleanBuildError("build command argv must contain nonempty strings")
        if any(item in {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "sh", "bash"} for item in (self.argv[0].casefold(),)):
            raise CleanBuildError("build commands must invoke tools directly, not a shell")
        if not self.working_directory or self.working_directory.startswith(("/", "\\")) or ":" in self.working_directory:
            raise CleanBuildError("build working directory must be relative")
        if self.timeout_seconds < 1 or self.timeout_seconds > 24 * 60 * 60:
            raise CleanBuildError("build command timeout is outside policy")


@dataclass(frozen=True)
class CleanBuildRequest:
    request_id: str
    candidate_id: str
    source_revision: str
    source_archive_sha256: str
    profile: str
    architecture: str
    commands: tuple[BuildCommand, ...]
    expected_artifacts: tuple[str, ...]
    environment_allowlist: tuple[str, ...]
    network_mode: str = "disabled-after-inputs"

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_id", identifier(self.request_id))
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        object.__setattr__(self, "source_archive_sha256", sha256_text(self.source_archive_sha256))
        if self.profile not in {"standard", "full", "worker"}:
            raise CleanBuildError("build profile must be standard, full, or worker")
        if self.architecture not in {"x64", "arm64"}:
            raise CleanBuildError("build architecture must be x64 or arm64")
        unique((item.command_id for item in self.commands), what="build command IDs")
        if not self.commands:
            raise CleanBuildError("clean build request requires commands")
        object.__setattr__(self, "expected_artifacts", unique(self.expected_artifacts, what="expected artifacts"))
        if not self.expected_artifacts:
            raise CleanBuildError("clean build request requires expected artifacts")
        for path in self.expected_artifacts:
            if path.startswith(("/", "\\")) or ".." in path.replace("\\", "/").split("/"):
                raise CleanBuildError(f"unsafe expected artifact path: {path}")
        allowlist = {item.upper() for item in self.environment_allowlist}
        forbidden = allowlist & FORBIDDEN_ENVIRONMENT
        if forbidden:
            raise CleanBuildError(f"environment allowlist contains contamination variables: {sorted(forbidden)}")
        if self.network_mode not in {"disabled", "disabled-after-inputs"}:
            raise CleanBuildError("clean build network mode must be disabled")

    @property
    def request_sha256(self) -> str:
        return digest_value(asdict(self))

    def to_dict(self) -> dict:
        return asdict(self) | {"request_sha256": self.request_sha256}


@dataclass(frozen=True)
class CommandObservation:
    command_id: str
    exit_code: int | None
    duration_ns: int
    stdout_sha256: str
    stderr_sha256: str
    timed_out: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "command_id", identifier(self.command_id))
        object.__setattr__(self, "stdout_sha256", sha256_text(self.stdout_sha256))
        object.__setattr__(self, "stderr_sha256", sha256_text(self.stderr_sha256))
        if self.duration_ns < 0:
            raise CleanBuildError("command duration cannot be negative")


@dataclass(frozen=True)
class BuildArtifactObservation:
    path: str
    sha256: str
    size: int
    signature_state: str = "unsigned"

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", relative_path(self.path, field_name="build artifact path"))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.size < 0:
            raise CleanBuildError("build artifact size cannot be negative")
        if self.signature_state not in {"unsigned", "signed", "not-signable"}:
            raise CleanBuildError("unknown build artifact signature state")


@dataclass(frozen=True)
class CleanBuildObservation:
    observation_id: str
    request_sha256: str
    host_id: str
    root_id: str
    image_id: str
    source_clean: bool
    source_revision: str
    environment: tuple[tuple[str, str], ...]
    commands: tuple[CommandObservation, ...]
    artifacts: tuple[BuildArtifactObservation, ...]
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "observation_id", identifier(self.observation_id))
        object.__setattr__(self, "request_sha256", sha256_text(self.request_sha256))
        for field in ("host_id", "root_id", "image_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        unique((item.command_id for item in self.commands), what="command observations")
        unique((item.path.casefold() for item in self.artifacts), what="artifact observations")
        keys = [key.upper() for key, _ in self.environment]
        unique(keys, what="environment keys")
        if self.started_ns <= 0 or self.ended_ns < self.started_ns:
            raise CleanBuildError("clean build observation time range is invalid")

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_observation(request: CleanBuildRequest, observation: CleanBuildObservation) -> tuple[str, ...]:
    failures = []
    if observation.request_sha256 != request.request_sha256:
        failures.append("request digest mismatch")
    if observation.source_revision != request.source_revision:
        failures.append("source revision mismatch")
    if not observation.source_clean:
        failures.append("source was dirty")
    allowed_environment = {item.upper() for item in request.environment_allowlist}
    for key, _ in observation.environment:
        if key.upper() not in allowed_environment:
            failures.append(f"unapproved environment variable: {key}")
        if key.upper() in FORBIDDEN_ENVIRONMENT:
            failures.append(f"contaminating environment variable: {key}")
    expected_commands = [item.command_id for item in request.commands]
    actual_commands = [item.command_id for item in observation.commands]
    if actual_commands != expected_commands:
        failures.append("command observations do not exactly match request order")
    for command in observation.commands:
        if command.timed_out:
            failures.append(f"command timed out: {command.command_id}")
        elif command.exit_code != 0:
            failures.append(f"command failed: {command.command_id} ({command.exit_code})")
    expected_artifacts = {item.casefold() for item in request.expected_artifacts}
    actual_artifacts = {item.path.casefold() for item in observation.artifacts}
    for missing in sorted(expected_artifacts - actual_artifacts):
        failures.append(f"expected artifact missing: {missing}")
    for extra in sorted(actual_artifacts - expected_artifacts):
        failures.append(f"unexpected artifact: {extra}")
    return tuple(failures)


def evaluate_campaign(
    requests: Sequence[CleanBuildRequest],
    observations: Sequence[CleanBuildObservation],
) -> dict:
    unique((item.request_id for item in requests), what="clean build requests")
    unique((item.observation_id for item in observations), what="clean build observations")
    by_digest = {item.request_sha256: item for item in requests}
    results = []
    for observation in observations:
        request = by_digest.get(observation.request_sha256)
        if request is None:
            results.append({
                "observation_id": observation.observation_id,
                "request_id": None,
                "failures": ["observation references unknown request"],
                "decision": Decision.FAIL.value,
            })
            continue
        failures = evaluate_observation(request, observation)
        results.append({
            "observation_id": observation.observation_id,
            "request_id": request.request_id,
            "failures": list(failures),
            "decision": (Decision.PASS if not failures else Decision.FAIL).value,
        })
    profiles = {item.profile for item in requests}
    failures = []
    if profiles != {"standard", "full", "worker"}:
        failures.append("campaign must request Standard, Full, and Worker profiles")
    for request in requests:
        matching = [item for item in observations if item.request_sha256 == request.request_sha256]
        valid = [item for item in matching if not evaluate_observation(request, item)]
        if len(valid) < 2:
            failures.append(f"{request.profile}: needs two valid observations, has {len(valid)}")
            continue
        if len({item.host_id for item in valid}) < 2:
            failures.append(f"{request.profile}: observations do not use two hosts")
        if len({item.root_id for item in valid}) < 2:
            failures.append(f"{request.profile}: observations do not use two roots")
        reference = {item.path.casefold(): (item.sha256, item.size) for item in valid[0].artifacts}
        for other in valid[1:]:
            candidate = {item.path.casefold(): (item.sha256, item.size) for item in other.artifacts}
            if candidate != reference:
                failures.append(f"{request.profile}: artifact bytes are not reproducible")
    body = {
        "format": "foamcad.clean-build-campaign",
        "version": 1,
        "requests": [item.to_dict() for item in requests],
        "observations": [item.to_dict() for item in observations],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if requests and observations and not failures and all(item["decision"] == "pass" for item in results) else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}
