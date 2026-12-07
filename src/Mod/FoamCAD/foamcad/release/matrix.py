# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic qualification matrices for lifecycle, migration, and recovery."""

from __future__ import annotations

import itertools
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, unique, utc_ns


class MatrixError(ReleaseDataError):
    """A matrix definition or result is incomplete or contradictory."""


_DIMENSION_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class Dimension:
    name: str
    values: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", identifier(self.name, field_name="dimension"))
        if not self.values:
            raise MatrixError(f"dimension {self.name} has no values")
        normalized = tuple(str(value) for value in self.values)
        if any(not _DIMENSION_VALUE.fullmatch(value) for value in normalized):
            raise MatrixError(f"dimension {self.name} contains an unsafe value")
        try:
            normalized = unique(normalized, what=f"{self.name} values")
        except ReleaseDataError as exc:
            raise MatrixError(str(exc)) from exc
        object.__setattr__(self, "values", normalized)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MatrixSpec:
    matrix_id: str
    dimensions: tuple[Dimension, ...]
    required_checks: tuple[str, ...]
    exclusions: tuple[tuple[tuple[str, str], ...], ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "matrix_id", identifier(self.matrix_id))
        if not self.dimensions:
            raise MatrixError("a qualification matrix needs at least one dimension")
        names = unique((item.name for item in self.dimensions), what="dimension names")
        checks = tuple(identifier(item, field_name="check") for item in self.required_checks)
        if not checks:
            raise MatrixError("a qualification matrix needs at least one required check")
        object.__setattr__(self, "required_checks", unique(checks, what="required checks"))
        domains = {item.name: set(item.values) for item in self.dimensions}
        canonical_exclusions = []
        for exclusion in self.exclusions:
            mapping = dict(exclusion)
            unknown = set(mapping) - set(names)
            if unknown:
                raise MatrixError(f"exclusion refers to unknown dimensions: {sorted(unknown)}")
            for name, value in mapping.items():
                if value not in domains[name]:
                    raise MatrixError(f"exclusion value {name}={value} is outside its domain")
            canonical_exclusions.append(tuple(sorted(mapping.items())))
        object.__setattr__(self, "exclusions", tuple(sorted(set(canonical_exclusions))))

    @property
    def spec_sha256(self) -> str:
        return digest_value(self.to_dict())

    def to_dict(self) -> dict:
        return {
            "matrix_id": self.matrix_id,
            "description": self.description,
            "dimensions": [item.to_dict() for item in self.dimensions],
            "required_checks": list(self.required_checks),
            "exclusions": [dict(item) for item in self.exclusions],
        }

    def cells(self) -> tuple["MatrixCell", ...]:
        candidates = itertools.product(*(item.values for item in self.dimensions))
        exclusions = [dict(item) for item in self.exclusions]
        result = []
        for values in candidates:
            axes = dict(zip((item.name for item in self.dimensions), values))
            if any(all(axes.get(key) == value for key, value in excluded.items()) for excluded in exclusions):
                continue
            result.append(MatrixCell.from_axes(self.matrix_id, axes, self.required_checks))
        return tuple(result)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "MatrixSpec":
        try:
            dimensions = tuple(
                Dimension(str(item["name"]), tuple(str(v) for v in item["values"]))
                for item in value["dimensions"]
            )
            exclusions = tuple(
                tuple(sorted((str(key), str(item)) for key, item in exclusion.items()))
                for exclusion in value.get("exclusions", [])
            )
            return cls(
                matrix_id=str(value["matrix_id"]), dimensions=dimensions,
                required_checks=tuple(str(item) for item in value["required_checks"]),
                exclusions=exclusions, description=str(value.get("description", "")),
            )
        except (KeyError, TypeError) as exc:
            raise MatrixError(f"invalid matrix specification: {exc}") from exc


@dataclass(frozen=True)
class MatrixCell:
    cell_id: str
    matrix_id: str
    axes: tuple[tuple[str, str], ...]
    required_checks: tuple[str, ...]

    @classmethod
    def from_axes(
        cls, matrix_id: str, axes: Mapping[str, str], checks: Sequence[str]
    ) -> "MatrixCell":
        canonical = tuple(sorted((str(key), str(value)) for key, value in axes.items()))
        suffix = ".".join(f"{key}-{value}" for key, value in canonical)
        return cls(
            cell_id=f"{matrix_id}/{suffix}", matrix_id=matrix_id,
            axes=canonical, required_checks=tuple(checks),
        )

    def __post_init__(self) -> None:
        object.__setattr__(self, "cell_id", identifier(self.cell_id, field_name="cell_id"))
        object.__setattr__(self, "matrix_id", identifier(self.matrix_id))
        if not self.axes:
            raise MatrixError("matrix cell needs axes")
        if not self.required_checks:
            raise MatrixError("matrix cell needs required checks")

    def to_dict(self) -> dict:
        return {
            "cell_id": self.cell_id, "matrix_id": self.matrix_id,
            "axes": dict(self.axes), "required_checks": list(self.required_checks),
        }


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    decision: Decision
    duration_ms: int
    evidence_id: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "check_id", identifier(self.check_id))
        if self.duration_ms < 0:
            raise MatrixError("check duration cannot be negative")
        if self.evidence_id:
            object.__setattr__(self, "evidence_id", identifier(self.evidence_id))

    def to_dict(self) -> dict:
        return asdict(self) | {"decision": self.decision.value}


@dataclass(frozen=True)
class CellResult:
    cell_id: str
    spec_sha256: str
    checks: tuple[CheckResult, ...]
    environment: Mapping[str, str]
    started_ns: int
    finished_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "cell_id", identifier(self.cell_id, field_name="cell_id"))
        if self.started_ns <= 0 or self.finished_ns < self.started_ns:
            raise MatrixError("cell timestamps are invalid")
        ids = tuple(item.check_id for item in self.checks)
        unique(ids, what="check results")
        if not self.environment:
            raise MatrixError("cell result must identify its environment")

    @property
    def decision(self) -> Decision:
        decisions = {item.decision for item in self.checks}
        if Decision.FAIL in decisions:
            return Decision.FAIL
        if Decision.BLOCKED in decisions:
            return Decision.BLOCKED
        if Decision.INCOMPLETE in decisions:
            return Decision.INCOMPLETE
        return Decision.PASS

    def to_dict(self) -> dict:
        return {
            "cell_id": self.cell_id, "spec_sha256": self.spec_sha256,
            "decision": self.decision.value,
            "checks": [item.to_dict() for item in self.checks],
            "environment": dict(sorted(self.environment.items())),
            "started_ns": self.started_ns, "finished_ns": self.finished_ns,
        }


@dataclass(frozen=True)
class CampaignReport:
    matrix_id: str
    spec_sha256: str
    expected_cells: int
    results: tuple[CellResult, ...]
    missing_cells: tuple[str, ...]
    unexpected_cells: tuple[str, ...]
    invalid_cells: tuple[str, ...]
    created_ns: int = field(default_factory=utc_ns)

    @property
    def complete(self) -> bool:
        return not (self.missing_cells or self.unexpected_cells or self.invalid_cells)

    @property
    def decision(self) -> Decision:
        decisions = {item.decision for item in self.results}
        if self.invalid_cells or Decision.FAIL in decisions:
            return Decision.FAIL
        if Decision.BLOCKED in decisions:
            return Decision.BLOCKED
        if not self.complete or Decision.INCOMPLETE in decisions:
            return Decision.INCOMPLETE
        return Decision.PASS

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.matrix-campaign", "version": 1,
            "matrix_id": self.matrix_id, "spec_sha256": self.spec_sha256,
            "expected_cells": self.expected_cells,
            "results": [item.to_dict() for item in self.results],
            "missing_cells": list(self.missing_cells),
            "unexpected_cells": list(self.unexpected_cells),
            "invalid_cells": list(self.invalid_cells),
            "complete": self.complete, "decision": self.decision.value,
            "created_ns": self.created_ns,
        }


def assemble_campaign(spec: MatrixSpec, results: Iterable[CellResult]) -> CampaignReport:
    expected = {item.cell_id: item for item in spec.cells()}
    supplied: dict[str, CellResult] = {}
    invalid: list[str] = []
    for result in results:
        if result.cell_id in supplied:
            invalid.append(f"{result.cell_id}:duplicate")
            continue
        supplied[result.cell_id] = result
        cell = expected.get(result.cell_id)
        if cell is None:
            continue
        if result.spec_sha256 != spec.spec_sha256:
            invalid.append(f"{result.cell_id}:spec-digest")
        required = set(cell.required_checks)
        actual = {item.check_id for item in result.checks}
        if required != actual:
            invalid.append(f"{result.cell_id}:checks")
    return CampaignReport(
        matrix_id=spec.matrix_id, spec_sha256=spec.spec_sha256,
        expected_cells=len(expected),
        results=tuple(sorted(supplied.values(), key=lambda item: item.cell_id)),
        missing_cells=tuple(sorted(set(expected) - set(supplied))),
        unexpected_cells=tuple(sorted(set(supplied) - set(expected))),
        invalid_cells=tuple(sorted(invalid)),
    )


def windows_lifecycle_spec() -> MatrixSpec:
    """The 30-cell supported Windows lifecycle matrix from Closure Phase 6."""
    return MatrixSpec(
        matrix_id="windows-lifecycle",
        description="Install/upgrade/rollback/uninstall qualification",
        dimensions=(
            Dimension("windows", ("win10-22h2", "win11-23h2", "win11-24h2")),
            Dimension("privilege", ("standard-user", "administrator")),
            Dimension("journey", ("clean-install", "upgrade", "repair", "rollback", "uninstall")),
        ),
        required_checks=(
            "bundle-verified", "operation-complete", "user-data-preserved",
            "registry-consistent", "moved-path-launch", "event-log-clean",
        ),
    )


def recovery_spec() -> MatrixSpec:
    """The 27-cell crash/recovery campaign: nine fault points × three modes."""
    return MatrixSpec(
        matrix_id="recovery",
        description="Forced termination and deterministic recovery",
        dimensions=(
            Dimension("mode", ("standard", "full", "worker")),
            Dimension(
                "fault",
                (
                    "after-journal", "during-copy", "before-activation",
                    "after-activation", "during-save", "during-publish",
                    "worker-timeout", "worker-crash", "disk-full",
                ),
            ),
        ),
        required_checks=(
            "recovery-discovered", "last-good-opens", "partial-quarantined",
            "semantic-state-valid", "user-data-preserved",
        ),
    )
