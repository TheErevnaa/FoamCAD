# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamStudy-to-Worker scheduling contracts and attempt evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class SchedulerError(ReleaseDataError):
    """Scheduled job or worker attempt violates the execution contract."""


class AttemptState(str, Enum):
    LEASED = "leased"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


@dataclass(frozen=True)
class ScheduledJob:
    job_id: str
    candidate_id: str
    study_contract_sha256: str
    document_sha256: str
    parameter_set_sha256: str
    impact_contract_sha256: str
    operation: str
    priority: int
    maximum_attempts: int
    wall_seconds: int
    memory_bytes: int
    output_bytes: int
    created_ns: int

    def __post_init__(self) -> None:
        for field in ("job_id", "candidate_id", "operation"):
            object.__setattr__(self, field, identifier(getattr(self, field)))
        for field in ("study_contract_sha256", "document_sha256", "parameter_set_sha256", "impact_contract_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if not 0 <= self.priority <= 100:
            raise SchedulerError("job priority must be between 0 and 100")
        if not 1 <= self.maximum_attempts <= 10:
            raise SchedulerError("job maximum attempts must be between 1 and 10")
        if self.wall_seconds < 1 or self.memory_bytes < 1024**2 or self.output_bytes < 1 or self.created_ns <= 0:
            raise SchedulerError("job resource limits and creation time are invalid")

    @property
    def job_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class WorkerLease:
    lease_id: str
    job_sha256: str
    worker_id: str
    worker_environment_sha256: str
    attempt: int
    issued_ns: int
    expires_ns: int
    nonce_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "lease_id", identifier(self.lease_id))
        object.__setattr__(self, "worker_id", identifier(self.worker_id))
        for field in ("job_sha256", "worker_environment_sha256", "nonce_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.attempt < 1 or self.issued_ns <= 0 or self.expires_ns <= self.issued_ns:
            raise SchedulerError("worker lease attempt or time range is invalid")

    @property
    def lease_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class AttemptObservation:
    attempt_id: str
    lease_sha256: str
    state: AttemptState
    started_ns: int
    ended_ns: int
    exit_code: int | None
    peak_memory_bytes: int
    output_sha256: str
    output_bytes: int
    publication_receipt_sha256: str = ""
    cancellation_sha256: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "attempt_id", identifier(self.attempt_id))
        object.__setattr__(self, "lease_sha256", sha256_text(self.lease_sha256))
        object.__setattr__(self, "output_sha256", sha256_text(self.output_sha256))
        for field in ("publication_receipt_sha256", "cancellation_sha256"):
            value = getattr(self, field)
            if value:
                object.__setattr__(self, field, sha256_text(value, field_name=field))
        if self.started_ns <= 0 or self.ended_ns < self.started_ns or self.peak_memory_bytes < 0 or self.output_bytes < 0:
            raise SchedulerError("attempt time or resource observation is invalid")
        if self.state is AttemptState.CANCELLED and not self.cancellation_sha256:
            raise SchedulerError("cancelled attempt requires cancellation evidence")
        if self.state is AttemptState.SUCCEEDED and not self.publication_receipt_sha256:
            raise SchedulerError("successful attempt requires immutable publication receipt")


def issue_lease(job: ScheduledJob, worker_id: str, worker_environment_sha256: str, nonce_sha256: str, attempt: int, *, issued_ns: int | None = None) -> WorkerLease:
    issued_ns = issued_ns or utc_ns()
    if attempt > job.maximum_attempts:
        raise SchedulerError("attempt exceeds job maximum")
    lease_id = f"worker-lease-{digest_value((job.job_sha256, worker_id, nonce_sha256, attempt))[:20]}"
    return WorkerLease(lease_id, job.job_sha256, worker_id, worker_environment_sha256, attempt, issued_ns, issued_ns + job.wall_seconds * 1_000_000_000, nonce_sha256)


def evaluate_attempt(job: ScheduledJob, lease: WorkerLease, observation: AttemptObservation) -> dict:
    failures = []
    if lease.job_sha256 != job.job_sha256:
        failures.append("lease job digest mismatch")
    if observation.lease_sha256 != lease.lease_sha256:
        failures.append("attempt lease digest mismatch")
    if observation.started_ns < lease.issued_ns or observation.started_ns > lease.expires_ns:
        failures.append("attempt started outside lease validity")
    if observation.ended_ns > lease.expires_ns:
        failures.append("attempt exceeded wall-time lease")
    if observation.peak_memory_bytes > job.memory_bytes:
        failures.append("attempt exceeded memory limit")
    if observation.output_bytes > job.output_bytes:
        failures.append("attempt exceeded output limit")
    if observation.state is AttemptState.SUCCEEDED and observation.exit_code != 0:
        failures.append("successful attempt has nonzero exit code")
    if observation.state in {AttemptState.LEASED, AttemptState.RUNNING}:
        failures.append("attempt observation is not terminal")
    return {
        "job_id": job.job_id,
        "lease_id": lease.lease_id,
        "attempt_id": observation.attempt_id,
        "failures": failures,
        "decision": (Decision.PASS if observation.state is AttemptState.SUCCEEDED and not failures else Decision.FAIL).value,
    }


def evaluate_job(job: ScheduledJob, leases: Sequence[WorkerLease], attempts: Sequence[AttemptObservation]) -> dict:
    unique((item.lease_id for item in leases), what="worker leases")
    unique((item.attempt_id for item in attempts), what="worker attempts")
    lease_by_digest = {item.lease_sha256: item for item in leases}
    results = []
    failures = []
    for attempt in attempts:
        lease = lease_by_digest.get(attempt.lease_sha256)
        if lease is None:
            failures.append(f"{attempt.attempt_id}: unknown lease")
            continue
        result = evaluate_attempt(job, lease, attempt)
        results.append(result)
    passed = [item for item in results if item["decision"] == "pass"]
    if len(passed) > 1:
        failures.append("job has multiple successful terminal attempts")
    if not passed:
        failures.append("job has no successful terminal attempt")
    if len(leases) > job.maximum_attempts:
        failures.append("job exceeded maximum attempts")
    body = {
        "format": "foamcad.scheduler-job",
        "version": 1,
        "job": asdict(job) | {"job_sha256": job.job_sha256},
        "leases": [asdict(item) | {"lease_sha256": item.lease_sha256} for item in leases],
        "attempts": [asdict(item) | {"state": item.state.value} for item in attempts],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"evaluation_sha256": digest_value(body)}
