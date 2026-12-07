# SPDX-License-Identifier: LGPL-2.1-or-later
"""Support/operations rehearsal definitions and completion evidence."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, unique, utc_ns


class OperationsError(ReleaseDataError):
    """An operations rehearsal is incomplete or not independently evidenced."""


@dataclass(frozen=True)
class Rehearsal:
    rehearsal_id: str
    title: str
    procedure: tuple[str, ...]
    assertions: tuple[str, ...]
    authority: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "rehearsal_id", identifier(self.rehearsal_id))
        if not self.title.strip() or not self.procedure or not self.assertions:
            raise OperationsError("rehearsal needs a title, procedure, and assertions")
        object.__setattr__(self, "authority", identifier(self.authority))

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RehearsalResult:
    rehearsal_id: str
    operator: str
    host: str
    artifact_sha256: str
    assertions: Mapping[str, bool]
    duration_seconds: float
    notes: str = ""

    @property
    def passed(self) -> bool:
        return bool(self.assertions) and all(self.assertions.values())

    def to_dict(self) -> dict:
        return asdict(self) | {"passed": self.passed}


def default_rehearsals() -> tuple[Rehearsal, ...]:
    rows = (
        ("clean-install", "Clean install and first launch", ("verify media", "install", "launch", "create project"), ("signature trusted", "workspace opens", "project saves"), "support"),
        ("upgrade", "Upgrade preserving projects", ("create old project", "upgrade", "open", "save copy"), ("project preserved", "migration disclosed", "new copy opens"), "support"),
        ("rollback", "Rollback application version", ("upgrade", "induce regression", "rollback", "launch"), ("old version active", "user data preserved", "diagnostics retained"), "release"),
        ("recovery", "Recover forced-termination autosave", ("edit", "force terminate", "restart", "restore"), ("candidate discovered", "last good preserved", "restored copy valid"), "support"),
        ("repair", "Repair corrupted installation", ("corrupt file", "detect", "repair", "verify"), ("corruption found", "slot restored", "user data preserved"), "release"),
        ("uninstall", "Uninstall preserving user data", ("uninstall", "inspect roots", "reinstall", "open project"), ("application removed", "user data retained", "project reopens"), "support"),
        ("diagnostics", "Collect confidential-safe diagnostics", ("induce failure", "collect bundle", "inspect", "submit"), ("secrets absent", "revision present", "failure reproducible"), "security"),
        ("worker-failure", "Contain worker crash", ("submit job", "crash worker", "observe host", "retry"), ("host survives", "workspace quarantined", "retry succeeds"), "qa"),
        ("package-rejection", "Resolve a refused package export", ("publish", "validation refuses", "review", "republish"), ("invalid blocked", "finding actionable", "revision traceable"), "product"),
        ("license-request", "Fulfil corresponding-source request", ("locate build", "resolve manifest", "assemble source", "verify"), ("versions exact", "patches included", "instructions complete"), "licensing"),
    )
    return tuple(Rehearsal(row[0], row[1], tuple(row[2]), tuple(row[3]), row[4]) for row in rows)


def evaluate(rehearsals: Sequence[Rehearsal], results: Sequence[RehearsalResult]) -> dict:
    unique((item.rehearsal_id for item in rehearsals), what="rehearsal definitions")
    unique((item.rehearsal_id for item in results), what="rehearsal results")
    expected = {item.rehearsal_id: item for item in rehearsals}
    supplied = {item.rehearsal_id: item for item in results}
    missing = sorted(set(expected) - set(supplied))
    unexpected = sorted(set(supplied) - set(expected))
    invalid = []
    for rid in sorted(set(expected) & set(supplied)):
        definition, result = expected[rid], supplied[rid]
        if set(result.assertions) != set(definition.assertions):
            invalid.append(f"{rid}: assertion set differs")
        if not result.operator or not result.host or len(result.artifact_sha256) != 64:
            invalid.append(f"{rid}: operator/host/evidence missing")
        if not result.passed:
            invalid.append(f"{rid}: one or more assertions failed")
    decision = Decision.PASS if not (missing or unexpected or invalid) else Decision.INCOMPLETE
    return {
        "format": "foamcad.operations-campaign", "version": 1,
        "rehearsals": [item.to_dict() for item in rehearsals],
        "results": [item.to_dict() for item in results], "missing": missing,
        "unexpected": unexpected, "invalid": invalid, "decision": decision.value,
        "created_ns": utc_ns(),
    }
