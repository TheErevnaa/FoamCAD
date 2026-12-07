# SPDX-License-Identifier: LGPL-2.1-or-later
"""Versioned, non-evidentiary templates for external closure execution.

Templates make required laboratory and review inputs reproducible, but they
must never be confused with observations.  Every packaged template therefore
carries ``template_only: true`` and contains no release decision.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .model import ReleaseDataError, digest_file, digest_value, relative_path


class TemplateError(ReleaseDataError):
    """A packaged execution template is malformed or unsafe."""


@dataclass(frozen=True)
class TemplateDescriptor:
    name: str
    filename: str
    format: str
    version: int = 1


TEMPLATES = (
    TemplateDescriptor("runtime-stage-plan", "release-stage-plan.template.json", "foamcad.runtime-stage-plan-template"),
    TemplateDescriptor("windows-lab-policy", "windows-lab-policy.template.json", "foamcad.windows-lab-policy-template"),
    TemplateDescriptor("threat-review", "threat-review.template.json", "foamcad.threat-review-template"),
    TemplateDescriptor("formal-review", "formal-review.template.json", "foamcad.formal-review-template"),
    TemplateDescriptor("notice-catalog", "notice-catalog.template.json", "foamcad.notice-catalog-template"),
    TemplateDescriptor("extension-policy", "extension-policy.template.json", "foamcad.extension-policy-template"),
    TemplateDescriptor("toolchain-policy", "toolchain-policy.template.json", "foamcad.toolchain-policy-template"),
    TemplateDescriptor("lineage-policy", "lineage-policy.template.json", "foamcad.lineage-policy-template"),
)


class TemplateRegistry:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self._items = {item.name: item for item in TEMPLATES}

    def path(self, name: str) -> Path:
        descriptor = self._items.get(name)
        if descriptor is None:
            raise TemplateError(f"unknown release template: {name}")
        path = (self.root / relative_path(descriptor.filename)).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise TemplateError("template path escaped resource root") from exc
        return path

    def load(self, name: str) -> dict[str, Any]:
        descriptor = self._items.get(name)
        if descriptor is None:
            raise TemplateError(f"unknown release template: {name}")
        path = self.path(name)
        try:
            value = json.loads(path.read_text("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise TemplateError(f"template {name} is unreadable: {exc}") from exc
        if not isinstance(value, dict):
            raise TemplateError(f"template {name} must be an object")
        if value.get("format") != descriptor.format or value.get("version") != descriptor.version:
            raise TemplateError(f"template {name} format or version mismatch")
        if value.get("template_only") is not True:
            raise TemplateError(f"template {name} must declare template_only")
        forbidden = {"decision", "approved", "passed", "observed_ns", "evidence_sha256"}
        contaminated = sorted(forbidden & set(value))
        if contaminated:
            raise TemplateError(f"template {name} contains evidentiary fields: {contaminated}")
        return value

    def inventory(self) -> tuple[dict[str, Any], ...]:
        records = []
        for descriptor in TEMPLATES:
            value = self.load(descriptor.name)
            path = self.path(descriptor.name)
            records.append({
                "name": descriptor.name,
                "filename": descriptor.filename,
                "format": descriptor.format,
                "version": descriptor.version,
                "sha256": digest_file(path),
                "size": path.stat().st_size,
                "content_sha256": digest_value(value),
            })
        return tuple(records)


def audit_template_directory(root: Path) -> tuple[str, ...]:
    expected = {item.filename for item in TEMPLATES}
    actual = {item.name for item in root.glob("*.template.json") if item.is_file()}
    failures = [f"missing template: {name}" for name in sorted(expected - actual)]
    failures.extend(f"unregistered template: {name}" for name in sorted(actual - expected))
    registry = TemplateRegistry(root)
    for descriptor in TEMPLATES:
        try:
            registry.load(descriptor.name)
        except TemplateError as exc:
            failures.append(str(exc))
    return tuple(failures)
