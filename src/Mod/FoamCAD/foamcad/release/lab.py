# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clean Windows lab cell leases, execution observations, and coverage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Mapping, Sequence

from .matrix import MatrixCell, MatrixSpec
from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class LabError(ReleaseDataError):
    """Lab execution state is invalid or cannot establish a clean cell."""


class LeaseState(str, Enum):
    ISSUED = "issued"
    STARTED = "started"
    COMPLETED = "completed"
    ABORTED = "aborted"
    EXPIRED = "expired"


@dataclass(frozen=True)
class EnvironmentIdentity:
    environment_id: str
    image_id: str
    snapshot_id: str
    windows_edition: str
    windows_release: str
    windows_build: str
    architecture: str
    locale: str
    account_id: str
    integrity_level: str
    filesystem: str
    pristine: bool
    inventory_sha256: str

    def __post_init__(self) -> None:
        for field in ("environment_id", "image_id", "snapshot_id", "account_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        if self.architecture not in {"x64", "arm64"}:
            raise LabError("lab architecture must be x64 or arm64")
        if self.integrity_level not in {"low", "medium", "high", "system"}:
            raise LabError("unknown Windows integrity level")
        object.__setattr__(self, "inventory_sha256", sha256_text(self.inventory_sha256))
        for field in ("windows_edition", "windows_release", "windows_build", "locale", "filesystem"):
            if not getattr(self, field).strip():
                raise LabError(f"environment {field} is required")


@dataclass(frozen=True)
class CellLease:
    lease_id: str
    campaign_id: str
    matrix_sha256: str
    cell_id: str
    candidate_sha256: str
    environment_id: str
    issued_ns: int
    expires_ns: int
    nonce_sha256: str

    def __post_init__(self) -> None:
        for field in ("lease_id", "campaign_id", "cell_id", "environment_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        for field in ("matrix_sha256", "candidate_sha256", "nonce_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.issued_ns <= 0 or self.expires_ns <= self.issued_ns:
            raise LabError("lease expiry must follow issue time")

    @property
    def lease_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class AssertionObservation:
    assertion_id: str
    passed: bool
    detail: str
    evidence_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "assertion_id", identifier(self.assertion_id))
        object.__setattr__(self, "evidence_sha256", sha256_text(self.evidence_sha256))
        if not self.detail.strip():
            raise LabError("assertion observation detail is required")


@dataclass(frozen=True)
class CellObservation:
    observation_id: str
    lease_sha256: str
    environment: EnvironmentIdentity
    coordinates: tuple[tuple[str, str], ...]
    assertions: tuple[AssertionObservation, ...]
    started_ns: int
    ended_ns: int
    operator_id: str
    infrastructure_failure: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "observation_id", identifier(self.observation_id))
        object.__setattr__(self, "lease_sha256", sha256_text(self.lease_sha256))
        object.__setattr__(self, "operator_id", identifier(self.operator_id))
        unique((item.assertion_id for item in self.assertions), what="lab assertions")
        unique((key for key, _ in self.coordinates), what="cell coordinates")
        if self.started_ns <= 0 or self.ended_ns < self.started_ns:
            raise LabError("cell observation time range is invalid")


def issue_lease(
    campaign_id: str,
    matrix: MatrixSpec,
    cell: MatrixCell,
    candidate_sha256: str,
    environment_id: str,
    nonce_sha256: str,
    *,
    issued_ns: int | None = None,
    ttl_seconds: int = 4 * 60 * 60,
) -> CellLease:
    issued_ns = issued_ns or utc_ns()
    if ttl_seconds < 60 or ttl_seconds > 24 * 60 * 60:
        raise LabError("lease TTL must be between one minute and one day")
    if cell not in matrix.cells():
        raise LabError("cell does not belong to matrix")
    lease_id = f"lease-{digest_value((campaign_id, cell.cell_id, environment_id, nonce_sha256))[:24]}"
    return CellLease(
        lease_id,
        campaign_id,
        matrix.spec_sha256,
        cell.cell_id,
        candidate_sha256,
        environment_id,
        issued_ns,
        issued_ns + ttl_seconds * 1_000_000_000,
        nonce_sha256,
    )


def evaluate_cell(
    matrix: MatrixSpec,
    lease: CellLease,
    observation: CellObservation,
    *,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    failures = []
    incomplete = []
    if lease.matrix_sha256 != matrix.spec_sha256:
        failures.append("lease matrix digest mismatch")
    cells = {item.cell_id: item for item in matrix.cells()}
    cell = cells.get(lease.cell_id)
    if cell is None:
        failures.append("lease references unknown matrix cell")
    if observation.lease_sha256 != lease.lease_sha256:
        failures.append("observation lease digest mismatch")
    if observation.environment.environment_id != lease.environment_id:
        failures.append("observation environment does not match lease")
    if not observation.environment.pristine:
        failures.append("environment was not pristine")
    if observation.started_ns < lease.issued_ns or observation.started_ns > lease.expires_ns:
        failures.append("observation started outside lease validity")
    if now_ns < observation.ended_ns:
        failures.append("observation ends in the future")
    if cell is not None:
        if dict(observation.coordinates) != dict(cell.axes):
            failures.append("observation coordinates do not match leased cell")
        expected = set(matrix.required_checks)
        actual = {item.assertion_id for item in observation.assertions}
        if actual != expected:
            failures.append("assertion identifiers do not exactly match matrix checks")
    if observation.infrastructure_failure:
        incomplete.append(observation.infrastructure_failure)
    for assertion in observation.assertions:
        if not assertion.passed:
            failures.append(f"assertion failed: {assertion.assertion_id}")
    if failures:
        decision = Decision.FAIL
    elif incomplete:
        decision = Decision.INCOMPLETE
    else:
        decision = Decision.PASS
    return {
        "format": "foamcad.lab-cell-evaluation",
        "version": 1,
        "lease_id": lease.lease_id,
        "cell_id": lease.cell_id,
        "observation_id": observation.observation_id,
        "failures": failures,
        "incomplete": incomplete,
        "decision": decision.value,
        "evaluated_ns": now_ns,
    }


def evaluate_campaign(
    campaign_id: str,
    matrix: MatrixSpec,
    leases: Sequence[CellLease],
    observations: Sequence[CellObservation],
    *,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    unique((item.lease_id for item in leases), what="cell leases")
    unique((item.observation_id for item in observations), what="cell observations")
    observations_by_lease = {}
    for observation in observations:
        observations_by_lease.setdefault(observation.lease_sha256, []).append(observation)
    results = []
    failures = []
    cell_passes = set()
    for lease in leases:
        if lease.campaign_id != campaign_id:
            failures.append(f"lease belongs to another campaign: {lease.lease_id}")
        matches = observations_by_lease.get(lease.lease_sha256, [])
        if len(matches) != 1:
            failures.append(f"{lease.cell_id}: expected one observation, found {len(matches)}")
            continue
        result = evaluate_cell(matrix, lease, matches[0], now_ns=now_ns)
        results.append(result)
        if result["decision"] == "pass":
            cell_passes.add(lease.cell_id)
    unknown_observations = [
        item.observation_id
        for item in observations
        if item.lease_sha256 not in {lease.lease_sha256 for lease in leases}
    ]
    if unknown_observations:
        failures.append(f"observations reference unknown leases: {sorted(unknown_observations)}")
    expected_cells = {item.cell_id for item in matrix.cells()}
    for missing in sorted(expected_cells - cell_passes):
        failures.append(f"cell not passed: {missing}")
    body = {
        "format": "foamcad.lab-campaign",
        "version": 1,
        "campaign_id": campaign_id,
        "matrix_sha256": matrix.spec_sha256,
        "leases": [asdict(item) | {"lease_sha256": item.lease_sha256} for item in leases],
        "observations": [asdict(item) for item in observations],
        "results": results,
        "passed_cells": len(cell_passes),
        "expected_cells": len(expected_cells),
        "failures": failures,
        "decision": (Decision.PASS if expected_cells and cell_passes == expected_cells and not failures else Decision.INCOMPLETE).value,
        "created_ns": now_ns,
    }
    return body | {"campaign_sha256": digest_value(body)}
