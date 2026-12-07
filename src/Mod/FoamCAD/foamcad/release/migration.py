# SPDX-License-Identifier: LGPL-2.1-or-later
"""Schema migration registry with backups, dry runs, and round-trip evidence."""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
from typing import Any, Callable, Mapping

from .model import Decision, ReleaseDataError, digest_value, utc_ns


class MigrationError(ReleaseDataError):
    """No safe deterministic migration path exists."""


MigrationFunction = Callable[[dict], dict]


@dataclass(frozen=True)
class MigrationStep:
    schema: str
    from_version: int
    to_version: int
    name: str
    function: MigrationFunction
    reversible: bool = False

    def __post_init__(self) -> None:
        if self.from_version < 1 or self.to_version != self.from_version + 1:
            raise MigrationError("migration steps must advance exactly one positive version")
        if not self.name.strip():
            raise MigrationError("migration step needs a name")


@dataclass(frozen=True)
class MigrationEvent:
    name: str
    from_version: int
    to_version: int
    before_sha256: str
    after_sha256: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MigrationResult:
    schema: str
    original_version: int
    final_version: int
    original_sha256: str
    final_sha256: str
    events: tuple[MigrationEvent, ...]
    value: Mapping[str, Any]
    backup: Mapping[str, Any]
    dry_run: bool
    decision: Decision
    created_ns: int

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.migration-result", "version": 1,
            "schema": self.schema, "original_version": self.original_version,
            "final_version": self.final_version, "original_sha256": self.original_sha256,
            "final_sha256": self.final_sha256, "events": [item.to_dict() for item in self.events],
            "value": self.value, "backup": self.backup, "dry_run": self.dry_run,
            "decision": self.decision.value, "created_ns": self.created_ns,
        }


class MigrationRegistry:
    def __init__(self):
        self._steps: dict[tuple[str, int], MigrationStep] = {}

    def register(self, step: MigrationStep) -> None:
        key = (step.schema, step.from_version)
        if key in self._steps:
            raise MigrationError(f"migration already registered: {key}")
        self._steps[key] = step

    def path(self, schema: str, current: int, target: int) -> tuple[MigrationStep, ...]:
        if target < current:
            raise MigrationError("downgrade requires an explicit reverse registry")
        result = []
        while current < target:
            step = self._steps.get((schema, current))
            if step is None:
                raise MigrationError(f"no migration for {schema} v{current} -> v{current + 1}")
            result.append(step)
            current = step.to_version
        return tuple(result)

    def migrate(
        self, value: Mapping[str, Any], *, schema: str, target: int, dry_run: bool = False
    ) -> MigrationResult:
        if not isinstance(value, Mapping):
            raise MigrationError("migration input must be an object")
        original = copy.deepcopy(dict(value))
        if original.get("schema") != schema:
            raise MigrationError(f"expected schema {schema!r}")
        try:
            current = int(original["schema_version"])
        except (KeyError, TypeError, ValueError) as exc:
            raise MigrationError("schema_version is missing or invalid") from exc
        working = copy.deepcopy(original)
        events = []
        for step in self.path(schema, current, target):
            before = digest_value(working)
            candidate = step.function(copy.deepcopy(working))
            if not isinstance(candidate, dict):
                raise MigrationError(f"{step.name} did not return an object")
            if candidate.get("schema") != schema or candidate.get("schema_version") != step.to_version:
                raise MigrationError(f"{step.name} did not set the target schema/version")
            again = step.function(copy.deepcopy(working))
            if digest_value(candidate) != digest_value(again):
                raise MigrationError(f"{step.name} is nondeterministic")
            working = candidate
            events.append(MigrationEvent(step.name, step.from_version, step.to_version, before, digest_value(working)))
        return MigrationResult(
            schema=schema, original_version=current, final_version=target,
            original_sha256=digest_value(original), final_sha256=digest_value(working),
            events=tuple(events), value=working, backup=original, dry_run=dry_run,
            decision=Decision.PASS, created_ns=utc_ns(),
        )


def assert_semantic_invariants(before: Mapping[str, Any], after: Mapping[str, Any]) -> tuple[str, ...]:
    """Migration may reshape storage but must preserve authoritative identity."""
    failures = []
    for field in ("document_id", "source_revision"):
        if before.get(field) != after.get(field):
            failures.append(f"{field} changed")
    before_regions = {item.get("sem_id") for item in before.get("regions", [])}
    after_regions = {item.get("sem_id") for item in after.get("regions", [])}
    if before_regions != after_regions:
        failures.append("semantic region IDs changed")
    return tuple(failures)
