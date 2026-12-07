# SPDX-License-Identifier: LGPL-2.1-or-later
"""Immutable, shell-free command recipes for closure workers."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .control import ControlError
from .model import digest_value, identifier, relative_path, sha256_text, unique


SENSITIVE_ENVIRONMENT = {
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    "AZURE_CLIENT_SECRET", "GITHUB_TOKEN", "GH_TOKEN", "GIT_ASKPASS",
    "GOOGLE_APPLICATION_CREDENTIALS", "NPM_TOKEN", "PIP_INDEX_URL",
    "SSH_AUTH_SOCK", "SSLKEYLOGFILE", "SYSTEM_ACCESSTOKEN",
}


@dataclass(frozen=True)
class CommandStep:
    step_id: str
    argv: tuple[str, ...]
    working_directory: str
    timeout_seconds: int
    expected_exit_codes: tuple[int, ...] = (0,)
    environment: tuple[tuple[str, str], ...] = ()
    output_limit_bytes: int = 16 * 1024 * 1024

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_id", identifier(self.step_id))
        if not self.argv or any(not isinstance(item, str) or not item for item in self.argv):
            raise ControlError("command argv must contain non-empty strings")
        object.__setattr__(self, "working_directory", relative_path(self.working_directory))
        codes = unique(self.expected_exit_codes, what="expected exit codes")
        if not codes or any(not isinstance(item, int) or not -255 <= item <= 255 for item in codes):
            raise ControlError("expected exit codes are invalid")
        object.__setattr__(self, "expected_exit_codes", codes)
        names = [item[0] for item in self.environment]
        unique(names, what="step environment variables")
        for name, value in self.environment:
            if not name or "=" in name or "\x00" in name or "\x00" in value:
                raise ControlError("step environment entry is unsafe")
            if name.upper() in SENSITIVE_ENVIRONMENT:
                raise ControlError(f"recipe may not inject sensitive environment variable {name}")
        if not 1 <= self.timeout_seconds <= 24 * 60 * 60:
            raise ControlError("step timeout must be between one second and one day")
        if not 1024 <= self.output_limit_bytes <= 1024 * 1024 * 1024:
            raise ControlError("step output limit must be between 1 KiB and 1 GiB")


@dataclass(frozen=True)
class ArtifactExpectation:
    artifact_id: str
    path: str
    artifact_format: str
    minimum_bytes: int = 1
    maximum_bytes: int = 64 * 1024 * 1024 * 1024

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifact_id", identifier(self.artifact_id))
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "artifact_format", identifier(self.artifact_format))
        if self.minimum_bytes < 0 or self.maximum_bytes < self.minimum_bytes:
            raise ControlError("artifact size bounds are invalid")


@dataclass(frozen=True)
class ExecutionRecipe:
    recipe_id: str
    task_id: str
    source_revision: str
    spec_sha256: str
    steps: tuple[CommandStep, ...]
    artifacts: tuple[ArtifactExpectation, ...]
    clean_workspace_required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "recipe_id", identifier(self.recipe_id))
        object.__setattr__(self, "task_id", identifier(self.task_id))
        object.__setattr__(self, "spec_sha256", sha256_text(self.spec_sha256))
        unique((item.step_id for item in self.steps), what="recipe step IDs")
        unique((item.artifact_id for item in self.artifacts), what="recipe artifact IDs")
        unique((item.path for item in self.artifacts), what="recipe artifact paths")
        if not self.steps:
            raise ControlError("execution recipe requires at least one command step")

    @property
    def recipe_sha256(self) -> str:
        return digest_value(asdict(self))


def _mapping(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise ControlError(f"{field} must be an object")
    return value


def _array(value: object, field: str) -> tuple:
    if not isinstance(value, (list, tuple)):
        raise ControlError(f"{field} must be an array")
    return tuple(value)


def command_step_from_dict(value: dict, field: str = "step") -> CommandStep:
    value = _mapping(value, field)
    allowed = {"step_id", "argv", "working_directory", "timeout_seconds", "expected_exit_codes", "environment", "output_limit_bytes"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    environment = []
    for index, item in enumerate(_array(value.get("environment", ()), f"{field}.environment")):
        pair = _array(item, f"{field}.environment[{index}]")
        if len(pair) != 2 or not all(isinstance(part, str) for part in pair):
            raise ControlError(f"{field}.environment[{index}] must be a string pair")
        environment.append((pair[0], pair[1]))
    argv = _array(value.get("argv"), f"{field}.argv")
    if not all(isinstance(item, str) for item in argv):
        raise ControlError(f"{field}.argv must contain strings")
    exit_codes = _array(value.get("expected_exit_codes", (0,)), f"{field}.expected_exit_codes")
    return CommandStep(
        str(value.get("step_id", "")),
        tuple(argv),
        str(value.get("working_directory", "")),
        int(value.get("timeout_seconds", 0)),
        tuple(exit_codes),
        tuple(environment),
        int(value.get("output_limit_bytes", 16 * 1024 * 1024)),
    )


def artifact_expectation_from_dict(value: dict, field: str = "artifact") -> ArtifactExpectation:
    value = _mapping(value, field)
    allowed = {"artifact_id", "path", "artifact_format", "minimum_bytes", "maximum_bytes"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    return ArtifactExpectation(
        str(value.get("artifact_id", "")),
        str(value.get("path", "")),
        str(value.get("artifact_format", "")),
        int(value.get("minimum_bytes", 1)),
        int(value.get("maximum_bytes", 64 * 1024 * 1024 * 1024)),
    )


def recipe_from_dict(value: dict) -> ExecutionRecipe:
    value = _mapping(value, "recipe")
    allowed = {"recipe_id", "task_id", "source_revision", "spec_sha256", "steps", "artifacts", "clean_workspace_required", "recipe_sha256"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"recipe has unknown fields: {sorted(unknown)}")
    recipe = ExecutionRecipe(
        str(value.get("recipe_id", "")),
        str(value.get("task_id", "")),
        str(value.get("source_revision", "")),
        str(value.get("spec_sha256", "")),
        tuple(command_step_from_dict(item, f"steps[{index}]") for index, item in enumerate(_array(value.get("steps"), "steps"))),
        tuple(artifact_expectation_from_dict(item, f"artifacts[{index}]") for index, item in enumerate(_array(value.get("artifacts", ()), "artifacts"))),
        bool(value.get("clean_workspace_required", True)),
    )
    claimed = value.get("recipe_sha256")
    if claimed is not None and claimed != recipe.recipe_sha256:
        raise ControlError("recipe digest mismatch")
    return recipe
