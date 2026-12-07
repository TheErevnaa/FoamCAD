# SPDX-License-Identifier: LGPL-2.1-or-later
"""Strict placeholder rendering and inventory for worker recipe templates."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .control import CampaignSpec, ControlError
from .control_recipe import ArtifactExpectation, CommandStep, ExecutionRecipe
from .model import digest_value, identifier, relative_path, unique


PLACEHOLDER = re.compile(r"\{([A-Z][A-Z0-9_]{0,63})\}")
UNRESOLVED = re.compile(r"[{}]")


@dataclass(frozen=True)
class StepTemplate:
    step_id: str
    argv: tuple[str, ...]
    working_directory: str = "work"
    timeout_seconds: int = 3600
    expected_exit_codes: tuple[int, ...] = (0,)
    environment: tuple[tuple[str, str], ...] = ()
    output_limit_bytes: int = 16 * 1024 * 1024

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_id", identifier(self.step_id))
        if not self.argv:
            raise ControlError("step template requires argv")
        object.__setattr__(self, "working_directory", relative_path(self.working_directory))

    @property
    def placeholders(self) -> tuple[str, ...]:
        values = []
        for text in (*self.argv, *(item for pair in self.environment for item in pair)):
            values.extend(PLACEHOLDER.findall(text))
        return tuple(sorted(set(values)))


@dataclass(frozen=True)
class ArtifactTemplate:
    artifact_id: str
    path: str
    artifact_format: str
    minimum_bytes: int = 1
    maximum_bytes: int = 64 * 1024 * 1024 * 1024

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifact_id", identifier(self.artifact_id))
        object.__setattr__(self, "artifact_format", identifier(self.artifact_format))

    @property
    def placeholders(self) -> tuple[str, ...]:
        return tuple(sorted(set(PLACEHOLDER.findall(self.path))))


@dataclass(frozen=True)
class RecipeTemplate:
    template_id: str
    task_id: str
    steps: tuple[StepTemplate, ...]
    artifacts: tuple[ArtifactTemplate, ...]
    required_variables: tuple[str, ...] = ()
    clean_workspace_required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "template_id", identifier(self.template_id))
        object.__setattr__(self, "task_id", identifier(self.task_id))
        unique((item.step_id for item in self.steps), what="template step IDs")
        unique((item.artifact_id for item in self.artifacts), what="template artifact IDs")
        required = unique(self.required_variables, what="template variables")
        for variable in required:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", variable):
                raise ControlError(f"invalid recipe variable: {variable}")
        object.__setattr__(self, "required_variables", required)
        discovered = {item for step in self.steps for item in step.placeholders}
        discovered.update(item for artifact in self.artifacts for item in artifact.placeholders)
        undeclared = discovered - set(required)
        unused = set(required) - discovered
        if undeclared:
            raise ControlError(f"recipe placeholders are undeclared: {sorted(undeclared)}")
        if unused:
            raise ControlError(f"recipe variables are unused: {sorted(unused)}")

    @property
    def template_sha256(self) -> str:
        return digest_value(asdict(self))


def _render(text: str, variables: Mapping[str, str], *, field: str) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name not in variables:
            raise ControlError(f"missing recipe variable {name} for {field}")
        value = variables[name]
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ControlError(f"recipe variable {name} is empty or unsafe")
        return value

    rendered = PLACEHOLDER.sub(replace, text)
    if UNRESOLVED.search(rendered):
        raise ControlError(f"unresolved or unsupported placeholder syntax in {field}")
    return rendered


def render_template(
    spec: CampaignSpec,
    template: RecipeTemplate,
    variables: Mapping[str, str],
) -> ExecutionRecipe:
    task = spec.task(template.task_id)
    missing = set(template.required_variables) - set(variables)
    unexpected = set(variables) - set(template.required_variables)
    if missing or unexpected:
        raise ControlError(f"recipe variable mismatch: missing={sorted(missing)}, unexpected={sorted(unexpected)}")
    steps = []
    for step in template.steps:
        argv = tuple(_render(item, variables, field=f"{step.step_id}.argv") for item in step.argv)
        environment = tuple(
            (
                _render(name, variables, field=f"{step.step_id}.environment-name"),
                _render(value, variables, field=f"{step.step_id}.environment-value"),
            )
            for name, value in step.environment
        )
        steps.append(CommandStep(step.step_id, argv, step.working_directory, step.timeout_seconds, step.expected_exit_codes, environment, step.output_limit_bytes))
    artifacts = tuple(
        ArtifactExpectation(
            item.artifact_id,
            _render(item.path, variables, field=f"{item.artifact_id}.path"),
            item.artifact_format,
            item.minimum_bytes,
            item.maximum_bytes,
        )
        for item in template.artifacts
    )
    formats = {item.artifact_format for item in artifacts}
    missing_formats = set(task.required_formats) - formats
    if missing_formats:
        raise ControlError(f"recipe template does not produce task formats: {sorted(missing_formats)}")
    return ExecutionRecipe(
        f"recipe-{template.template_id}",
        template.task_id,
        spec.source_revision,
        spec.spec_sha256,
        tuple(steps),
        artifacts,
        template.clean_workspace_required,
    )


class RecipeCatalog:
    def __init__(self, templates: Sequence[RecipeTemplate] = ()):
        unique((item.template_id for item in templates), what="recipe template IDs")
        unique((item.task_id for item in templates), what="recipe template task IDs")
        self._by_id = {item.template_id: item for item in templates}
        self._by_task = {item.task_id: item for item in templates}

    def template(self, template_id: str) -> RecipeTemplate:
        try:
            return self._by_id[template_id]
        except KeyError as exc:
            raise ControlError(f"unknown recipe template: {template_id}") from exc

    def for_task(self, task_id: str) -> RecipeTemplate:
        try:
            return self._by_task[task_id]
        except KeyError as exc:
            raise ControlError(f"task has no recipe template: {task_id}") from exc

    def audit(self, spec: CampaignSpec) -> dict:
        unknown = sorted(set(self._by_task) - {item.task_id for item in spec.tasks})
        format_failures = []
        for task_id, template in sorted(self._by_task.items()):
            if task_id not in {item.task_id for item in spec.tasks}:
                continue
            required = set(spec.task(task_id).required_formats)
            produced = {item.artifact_format for item in template.artifacts}
            if required - produced:
                format_failures.append({"task_id": task_id, "missing_formats": sorted(required - produced)})
        body = {
            "format": "foamcad.closure-recipe-catalog",
            "version": 1,
            "spec_sha256": spec.spec_sha256,
            "templates": [asdict(item) | {"template_sha256": item.template_sha256} for item in sorted(self._by_id.values(), key=lambda item: item.template_id)],
            "unknown_tasks": unknown,
            "format_failures": format_failures,
            "decision": "pass" if not unknown and not format_failures else "fail",
        }
        return body | {"catalog_sha256": digest_value(body)}

