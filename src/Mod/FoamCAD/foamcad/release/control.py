# SPDX-License-Identifier: LGPL-2.1-or-later
"""Durable, fail-closed orchestration for production-closure campaigns.

The release package already contains domain evaluators for clean builds,
installers, lifecycle matrices, security reviews, rehearsals, archives, and
promotion.  This module supplies the missing control plane: a deterministic
dependency graph, exclusive leases, bounded retries, immutable evidence
receipts, downstream invalidation, and a hash-chained event history.

The control plane deliberately does not manufacture evidence.  A task may only
pass when receipts satisfying its declared formats are attached, and external
tasks require receipts explicitly marked as externally produced.  This keeps a
locally convenient campaign runner from turning simulations into release proof.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Iterable, Mapping, Sequence

from .model import (
    Decision,
    ReleaseDataError,
    digest_value,
    identifier,
    revision_text,
    sha256_text,
    utc_ns,
    unique,
)


class ControlError(ReleaseDataError):
    """Campaign state is malformed or a requested transition is illegal."""


class TaskState(str, Enum):
    PENDING = "pending"
    READY = "ready"
    LEASED = "leased"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    INVALIDATED = "invalidated"

    @property
    def terminal(self) -> bool:
        return self in {
            TaskState.PASSED,
            TaskState.FAILED,
            TaskState.BLOCKED,
            TaskState.CANCELLED,
        }


class EventKind(str, Enum):
    CREATED = "created"
    REFRESHED = "refreshed"
    LEASED = "leased"
    STARTED = "started"
    RECEIPT_ATTACHED = "receipt-attached"
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    INVALIDATED = "invalidated"
    LEASE_EXPIRED = "lease-expired"
    RETRIED = "retried"


@dataclass(frozen=True)
class RetryPolicy:
    maximum_attempts: int = 1
    retry_on_failure: bool = False
    retry_on_expiry: bool = True

    def __post_init__(self) -> None:
        if not 1 <= self.maximum_attempts <= 20:
            raise ControlError("maximum attempts must be between 1 and 20")


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    title: str
    stage: str
    gate: str
    dependencies: tuple[str, ...] = ()
    required_formats: tuple[str, ...] = ()
    authorities: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    external: bool = False
    manual: bool = False
    timeout_seconds: int = 60 * 60
    retry: RetryPolicy = RetryPolicy()

    def __post_init__(self) -> None:
        for field in ("task_id", "stage", "gate"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        if not self.title.strip():
            raise ControlError("task title must not be empty")
        for field, what in (
            ("dependencies", "task dependencies"),
            ("required_formats", "required evidence formats"),
            ("authorities", "task authorities"),
            ("capabilities", "worker capabilities"),
        ):
            values = unique(getattr(self, field), what=what)
            for value in values:
                identifier(value, field_name=what)
            object.__setattr__(self, field, values)
        if self.task_id in self.dependencies:
            raise ControlError(f"task {self.task_id} cannot depend on itself")
        if not 30 <= self.timeout_seconds <= 7 * 24 * 60 * 60:
            raise ControlError("task timeout must be between 30 seconds and seven days")
        if self.external and not self.required_formats:
            raise ControlError("external task must require evidence")
        if self.manual and not self.authorities:
            raise ControlError("manual task must identify an authority")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CampaignSpec:
    campaign_id: str
    candidate_id: str
    source_revision: str
    policy_sha256: str
    tasks: tuple[TaskSpec, ...]
    created_ns: int

    def __post_init__(self) -> None:
        for field in ("campaign_id", "candidate_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        object.__setattr__(self, "policy_sha256", sha256_text(self.policy_sha256, field_name="policy_sha256"))
        if self.created_ns <= 0:
            raise ControlError("campaign creation time must be positive")
        unique((item.task_id for item in self.tasks), what="campaign task IDs")
        known = {item.task_id for item in self.tasks}
        for task in self.tasks:
            missing = set(task.dependencies) - known
            if missing:
                raise ControlError(f"{task.task_id} has unknown dependencies: {sorted(missing)}")
        self.topological_order()

    @property
    def spec_sha256(self) -> str:
        return digest_value({
            "campaign_id": self.campaign_id,
            "candidate_id": self.candidate_id,
            "source_revision": self.source_revision,
            "policy_sha256": self.policy_sha256,
            "tasks": [item.to_dict() for item in self.tasks],
        })

    def task(self, task_id: str) -> TaskSpec:
        for task in self.tasks:
            if task.task_id == task_id:
                return task
        raise ControlError(f"unknown campaign task: {task_id}")

    def topological_order(self) -> tuple[str, ...]:
        dependencies = {item.task_id: set(item.dependencies) for item in self.tasks}
        result: list[str] = []
        while dependencies:
            ready = sorted(task_id for task_id, needs in dependencies.items() if not needs)
            if not ready:
                cycle = sorted(dependencies)
                raise ControlError(f"campaign task graph contains a cycle: {cycle}")
            result.extend(ready)
            for task_id in ready:
                dependencies.pop(task_id)
            for needs in dependencies.values():
                needs.difference_update(ready)
        return tuple(result)

    def descendants(self, task_ids: Iterable[str]) -> tuple[str, ...]:
        selected = set(task_ids)
        unknown = selected - {item.task_id for item in self.tasks}
        if unknown:
            raise ControlError(f"unknown invalidation roots: {sorted(unknown)}")
        changed = True
        while changed:
            changed = False
            for task in self.tasks:
                if task.task_id not in selected and selected.intersection(task.dependencies):
                    selected.add(task.task_id)
                    changed = True
        order = self.topological_order()
        return tuple(item for item in order if item in selected)

    def to_dict(self) -> dict:
        return {
            "campaign_id": self.campaign_id,
            "candidate_id": self.candidate_id,
            "source_revision": self.source_revision,
            "policy_sha256": self.policy_sha256,
            "tasks": [item.to_dict() for item in self.tasks],
            "created_ns": self.created_ns,
            "spec_sha256": self.spec_sha256,
        }


@dataclass(frozen=True)
class EvidenceReceipt:
    receipt_id: str
    artifact_format: str
    artifact_sha256: str
    candidate_id: str
    source_revision: str
    producer_id: str
    environment_id: str
    created_ns: int
    imported_ns: int
    decision: Decision
    verified: bool
    external: bool
    clean_source: bool
    real_environment: bool
    attachment_sha256: str = ""
    evaluation_sha256: str = ""
    contract_sha256: str = ""
    catalog_sha256: str = ""

    def __post_init__(self) -> None:
        for field in ("receipt_id", "artifact_format", "candidate_id", "producer_id", "environment_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256))
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        for field in ("attachment_sha256", "evaluation_sha256", "contract_sha256", "catalog_sha256"):
            if getattr(self, field):
                object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.created_ns <= 0 or self.imported_ns < self.created_ns:
            raise ControlError("receipt timestamps are invalid")

    @property
    def receipt_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = asdict(self) | {"decision": self.decision.value}
        return body | ({"receipt_sha256": digest_value(body)} if include_digest else {})


@dataclass(frozen=True)
class TaskLease:
    lease_id: str
    task_id: str
    worker_id: str
    worker_environment_sha256: str
    attempt: int
    issued_ns: int
    expires_ns: int
    nonce_sha256: str

    def __post_init__(self) -> None:
        for field in ("lease_id", "task_id", "worker_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        for field in ("worker_environment_sha256", "nonce_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.attempt < 1 or self.issued_ns <= 0 or self.expires_ns <= self.issued_ns:
            raise ControlError("lease attempt or validity range is invalid")

    @property
    def lease_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class AttemptRecord:
    attempt: int
    worker_id: str
    lease_sha256: str
    started_ns: int
    ended_ns: int
    decision: Decision
    detail: str
    receipt_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.attempt < 1 or self.started_ns <= 0 or self.ended_ns < self.started_ns:
            raise ControlError("attempt number or time range is invalid")
        object.__setattr__(self, "worker_id", identifier(self.worker_id))
        object.__setattr__(self, "lease_sha256", sha256_text(self.lease_sha256))
        object.__setattr__(self, "receipt_ids", unique(self.receipt_ids, what="attempt receipt IDs"))


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    state: TaskState
    attempts: tuple[AttemptRecord, ...] = ()
    lease: TaskLease | None = None
    receipt_ids: tuple[str, ...] = ()
    detail: str = ""
    updated_ns: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", identifier(self.task_id))
        object.__setattr__(self, "receipt_ids", unique(self.receipt_ids, what="task receipt IDs"))
        if self.updated_ns <= 0:
            raise ControlError("task update time must be positive")
        if self.state in {TaskState.LEASED, TaskState.RUNNING} and self.lease is None:
            raise ControlError(f"{self.state.value} task requires a lease")
        if self.state not in {TaskState.LEASED, TaskState.RUNNING} and self.lease is not None:
            raise ControlError(f"{self.state.value} task must not retain a lease")

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "state": self.state.value,
            "attempts": [asdict(item) | {"decision": item.decision.value} for item in self.attempts],
            "lease": asdict(self.lease) | {"lease_sha256": self.lease.lease_sha256} if self.lease else None,
            "receipt_ids": list(self.receipt_ids),
            "detail": self.detail,
            "updated_ns": self.updated_ns,
        }


@dataclass(frozen=True)
class CampaignEvent:
    sequence: int
    kind: EventKind
    task_id: str
    actor: str
    created_ns: int
    detail: str
    previous_sha256: str
    payload_sha256: str

    def __post_init__(self) -> None:
        if self.sequence < 1 or self.created_ns <= 0:
            raise ControlError("event sequence and timestamp must be positive")
        if self.task_id:
            object.__setattr__(self, "task_id", identifier(self.task_id))
        object.__setattr__(self, "actor", identifier(self.actor))
        for field in ("previous_sha256", "payload_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))

    @property
    def event_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = asdict(self) | {"kind": self.kind.value}
        return body | ({"event_sha256": digest_value(body)} if include_digest else {})


GENESIS_SHA256 = "0" * 64


@dataclass(frozen=True)
class CampaignSnapshot:
    spec_sha256: str
    generation: int
    records: tuple[TaskRecord, ...]
    receipts: tuple[EvidenceReceipt, ...]
    events: tuple[CampaignEvent, ...]
    created_ns: int
    updated_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "spec_sha256", sha256_text(self.spec_sha256))
        if self.generation < 1 or self.created_ns <= 0 or self.updated_ns < self.created_ns:
            raise ControlError("snapshot generation or timestamps are invalid")
        unique((item.task_id for item in self.records), what="snapshot task IDs")
        unique((item.receipt_id for item in self.receipts), what="snapshot receipt IDs")
        expected_sequence = tuple(range(1, len(self.events) + 1))
        if tuple(item.sequence for item in self.events) != expected_sequence:
            raise ControlError("campaign event sequence is not contiguous")
        previous = GENESIS_SHA256
        for event in self.events:
            if event.previous_sha256 != previous:
                raise ControlError("campaign event hash chain is broken")
            previous = event.event_sha256

    @property
    def snapshot_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def record(self, task_id: str) -> TaskRecord:
        for record in self.records:
            if record.task_id == task_id:
                return record
        raise ControlError(f"snapshot has no task record: {task_id}")

    def receipt(self, receipt_id: str) -> EvidenceReceipt:
        for receipt in self.receipts:
            if receipt.receipt_id == receipt_id:
                return receipt
        raise ControlError(f"snapshot has no receipt: {receipt_id}")

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = {
            "format": "foamcad.closure-campaign-snapshot",
            "version": 1,
            "spec_sha256": self.spec_sha256,
            "generation": self.generation,
            "records": [item.to_dict() for item in self.records],
            "receipts": [item.to_dict() for item in self.receipts],
            "events": [item.to_dict() for item in self.events],
            "created_ns": self.created_ns,
            "updated_ns": self.updated_ns,
        }
        return body | ({"snapshot_sha256": digest_value(body)} if include_digest else {})


def _event(
    snapshot: CampaignSnapshot | None,
    kind: EventKind,
    *,
    task_id: str = "",
    actor: str,
    detail: str,
    payload: object,
    now_ns: int,
) -> CampaignEvent:
    events = snapshot.events if snapshot else ()
    return CampaignEvent(
        len(events) + 1,
        kind,
        task_id,
        actor,
        now_ns,
        detail,
        events[-1].event_sha256 if events else GENESIS_SHA256,
        digest_value(payload),
    )


def _replace_record(snapshot: CampaignSnapshot, replacement: TaskRecord, event: CampaignEvent) -> CampaignSnapshot:
    records = tuple(replacement if item.task_id == replacement.task_id else item for item in snapshot.records)
    return CampaignSnapshot(
        snapshot.spec_sha256,
        snapshot.generation + 1,
        records,
        snapshot.receipts,
        snapshot.events + (event,),
        snapshot.created_ns,
        event.created_ns,
    )


def create_snapshot(spec: CampaignSpec, *, actor: str = "release", now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    records = tuple(TaskRecord(item.task_id, TaskState.PENDING, updated_ns=now_ns) for item in spec.tasks)
    provisional = CampaignSnapshot(spec.spec_sha256, 1, records, (), (), now_ns, now_ns)
    event = _event(provisional, EventKind.CREATED, actor=actor, detail="campaign created", payload=spec.to_dict(), now_ns=now_ns)
    snapshot = CampaignSnapshot(spec.spec_sha256, 1, records, (), (event,), now_ns, now_ns)
    return refresh(spec, snapshot, actor=actor, now_ns=now_ns)


def refresh(spec: CampaignSpec, snapshot: CampaignSnapshot, *, actor: str = "release", now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    by_id = {item.task_id: item for item in snapshot.records}
    changed = []
    records = []
    for task_id in spec.topological_order():
        task = spec.task(task_id)
        record = by_id[task_id]
        if record.state in {TaskState.PENDING, TaskState.READY, TaskState.INVALIDATED}:
            dependencies = [by_id[item].state for item in task.dependencies]
            if any(item in {TaskState.FAILED, TaskState.BLOCKED, TaskState.CANCELLED} for item in dependencies):
                state = TaskState.BLOCKED
                detail = "one or more dependencies cannot pass"
            elif all(item is TaskState.PASSED for item in dependencies):
                state = TaskState.READY
                detail = "dependencies satisfied"
            else:
                state = TaskState.PENDING
                detail = "waiting for dependencies"
            if state != record.state or detail != record.detail:
                record = replace(record, state=state, detail=detail, updated_ns=now_ns)
                changed.append(task_id)
        by_id[task_id] = record
        records.append(record)
    if not changed:
        return snapshot
    event = _event(snapshot, EventKind.REFRESHED, actor=actor, detail=f"refreshed {len(changed)} task(s)", payload=changed, now_ns=now_ns)
    return CampaignSnapshot(snapshot.spec_sha256, snapshot.generation + 1, tuple(records), snapshot.receipts, snapshot.events + (event,), snapshot.created_ns, now_ns)


def lease(
    spec: CampaignSpec,
    snapshot: CampaignSnapshot,
    task_id: str,
    *,
    worker_id: str,
    worker_environment_sha256: str,
    nonce_sha256: str,
    worker_capabilities: Sequence[str] = (),
    actor: str = "scheduler",
    now_ns: int | None = None,
) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    snapshot = refresh(spec, snapshot, actor=actor, now_ns=now_ns)
    task = spec.task(task_id)
    record = snapshot.record(task_id)
    if record.state is not TaskState.READY:
        raise ControlError(f"task {task_id} is {record.state.value}, not ready")
    missing = set(task.capabilities) - set(worker_capabilities)
    if missing:
        raise ControlError(f"worker lacks task capabilities: {sorted(missing)}")
    attempt = len(record.attempts) + 1
    if attempt > task.retry.maximum_attempts:
        raise ControlError(f"task {task_id} exhausted its attempt limit")
    lease_id = f"closure-lease-{digest_value((spec.spec_sha256, task_id, worker_id, nonce_sha256, attempt))[:24]}"
    task_lease = TaskLease(lease_id, task_id, worker_id, worker_environment_sha256, attempt, now_ns, now_ns + task.timeout_seconds * 1_000_000_000, nonce_sha256)
    replacement = replace(record, state=TaskState.LEASED, lease=task_lease, detail=f"leased to {worker_id}", updated_ns=now_ns)
    event = _event(snapshot, EventKind.LEASED, task_id=task_id, actor=actor, detail=replacement.detail, payload=asdict(task_lease), now_ns=now_ns)
    return _replace_record(snapshot, replacement, event)


def start(spec: CampaignSpec, snapshot: CampaignSnapshot, task_id: str, lease_sha256: str, *, actor: str, now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    record = snapshot.record(task_id)
    if record.state is not TaskState.LEASED or record.lease is None:
        raise ControlError("only a leased task may start")
    if record.lease.lease_sha256 != lease_sha256:
        raise ControlError("lease digest mismatch")
    if now_ns > record.lease.expires_ns:
        raise ControlError("lease expired before task start")
    replacement = replace(record, state=TaskState.RUNNING, detail=f"running on {record.lease.worker_id}", updated_ns=now_ns)
    event = _event(snapshot, EventKind.STARTED, task_id=task_id, actor=actor, detail=replacement.detail, payload=lease_sha256, now_ns=now_ns)
    return _replace_record(snapshot, replacement, event)


def attach_receipt(spec: CampaignSpec, snapshot: CampaignSnapshot, task_id: str, receipt: EvidenceReceipt, *, actor: str, now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    task = spec.task(task_id)
    record = snapshot.record(task_id)
    if record.state not in {TaskState.LEASED, TaskState.RUNNING}:
        raise ControlError("receipts may only be attached to an active task")
    if receipt.receipt_id in {item.receipt_id for item in snapshot.receipts}:
        raise ControlError(f"duplicate receipt ID: {receipt.receipt_id}")
    if receipt.candidate_id != spec.candidate_id or receipt.source_revision != spec.source_revision:
        raise ControlError("receipt candidate or source revision does not match campaign")
    if receipt.artifact_format not in task.required_formats:
        raise ControlError(f"receipt format {receipt.artifact_format} is not accepted by {task_id}")
    if receipt.decision is not Decision.PASS or not receipt.verified:
        raise ControlError("only verified passing receipts may be attached")
    if not receipt.clean_source or not receipt.real_environment:
        raise ControlError("release receipt must come from clean source and a real environment")
    if task.external and not receipt.external:
        raise ControlError("external task refuses locally produced evidence")
    replacement = replace(record, receipt_ids=record.receipt_ids + (receipt.receipt_id,), updated_ns=now_ns)
    event = _event(snapshot, EventKind.RECEIPT_ATTACHED, task_id=task_id, actor=actor, detail=f"attached {receipt.receipt_id}", payload=receipt.to_dict(), now_ns=now_ns)
    records = tuple(replacement if item.task_id == task_id else item for item in snapshot.records)
    return CampaignSnapshot(snapshot.spec_sha256, snapshot.generation + 1, records, snapshot.receipts + (receipt,), snapshot.events + (event,), snapshot.created_ns, now_ns)


def _finish(
    spec: CampaignSpec,
    snapshot: CampaignSnapshot,
    task_id: str,
    lease_sha256: str,
    *,
    decision: Decision,
    detail: str,
    actor: str,
    now_ns: int,
) -> CampaignSnapshot:
    verify(spec, snapshot)
    task = spec.task(task_id)
    record = snapshot.record(task_id)
    if record.state not in {TaskState.LEASED, TaskState.RUNNING} or record.lease is None:
        raise ControlError("only an active task may finish")
    if record.lease.lease_sha256 != lease_sha256:
        raise ControlError("lease digest mismatch")
    if now_ns > record.lease.expires_ns:
        raise ControlError("expired lease cannot finish a task")
    formats = {snapshot.receipt(item).artifact_format for item in record.receipt_ids}
    missing = set(task.required_formats) - formats
    if decision is Decision.PASS and missing:
        raise ControlError(f"task cannot pass; required receipt formats missing: {sorted(missing)}")
    if decision is Decision.PASS:
        state, kind = TaskState.PASSED, EventKind.PASSED
    elif decision is Decision.BLOCKED:
        state, kind = TaskState.BLOCKED, EventKind.BLOCKED
    elif decision is Decision.FAIL:
        state, kind = TaskState.FAILED, EventKind.FAILED
    else:
        raise ControlError("active task may finish only pass, fail, or blocked")
    attempt = AttemptRecord(record.lease.attempt, record.lease.worker_id, lease_sha256, record.updated_ns, now_ns, decision, detail, record.receipt_ids)
    replacement = TaskRecord(task_id, state, record.attempts + (attempt,), None, record.receipt_ids, detail, now_ns)
    event = _event(snapshot, kind, task_id=task_id, actor=actor, detail=detail, payload=asdict(attempt), now_ns=now_ns)
    result = _replace_record(snapshot, replacement, event)
    return refresh(spec, result, actor=actor, now_ns=now_ns)


def pass_task(spec: CampaignSpec, snapshot: CampaignSnapshot, task_id: str, lease_sha256: str, *, detail: str, actor: str, now_ns: int | None = None) -> CampaignSnapshot:
    return _finish(spec, snapshot, task_id, lease_sha256, decision=Decision.PASS, detail=detail, actor=actor, now_ns=now_ns or utc_ns())


def fail_task(spec: CampaignSpec, snapshot: CampaignSnapshot, task_id: str, lease_sha256: str, *, detail: str, actor: str, retry: bool = False, now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    result = _finish(spec, snapshot, task_id, lease_sha256, decision=Decision.FAIL, detail=detail, actor=actor, now_ns=now_ns)
    task = spec.task(task_id)
    record = result.record(task_id)
    if retry:
        if not task.retry.retry_on_failure:
            raise ControlError(f"task {task_id} policy does not allow failure retry")
        if len(record.attempts) >= task.retry.maximum_attempts:
            raise ControlError(f"task {task_id} exhausted its attempt limit")
        replacement = replace(record, state=TaskState.READY, receipt_ids=(), detail="retry requested", updated_ns=now_ns)
        event = _event(result, EventKind.RETRIED, task_id=task_id, actor=actor, detail="retry after failure", payload=len(record.attempts), now_ns=now_ns)
        result = _replace_record(result, replacement, event)
    return result


def block_task(spec: CampaignSpec, snapshot: CampaignSnapshot, task_id: str, lease_sha256: str, *, detail: str, actor: str, now_ns: int | None = None) -> CampaignSnapshot:
    return _finish(spec, snapshot, task_id, lease_sha256, decision=Decision.BLOCKED, detail=detail, actor=actor, now_ns=now_ns or utc_ns())


def expire_leases(spec: CampaignSpec, snapshot: CampaignSnapshot, *, actor: str = "scheduler", now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    result = snapshot
    for task_id in spec.topological_order():
        record = result.record(task_id)
        if record.lease is None or record.state not in {TaskState.LEASED, TaskState.RUNNING}:
            continue
        if record.lease.expires_ns >= now_ns:
            continue
        task = spec.task(task_id)
        decision = Decision.INCOMPLETE if task.retry.retry_on_expiry and record.lease.attempt < task.retry.maximum_attempts else Decision.FAIL
        attempt = AttemptRecord(record.lease.attempt, record.lease.worker_id, record.lease.lease_sha256, record.updated_ns, now_ns, decision, "lease expired", record.receipt_ids)
        state = TaskState.READY if decision is Decision.INCOMPLETE else TaskState.FAILED
        replacement = TaskRecord(task_id, state, record.attempts + (attempt,), None, (), "lease expired", now_ns)
        event = _event(result, EventKind.LEASE_EXPIRED, task_id=task_id, actor=actor, detail="lease expired", payload=asdict(attempt), now_ns=now_ns)
        result = _replace_record(result, replacement, event)
    return refresh(spec, result, actor=actor, now_ns=now_ns)


def invalidate(spec: CampaignSpec, snapshot: CampaignSnapshot, roots: Sequence[str], *, reason: str, actor: str, now_ns: int | None = None) -> CampaignSnapshot:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    if not reason.strip():
        raise ControlError("invalidation reason is required")
    result = snapshot
    for task_id in reversed(spec.descendants(roots)):
        record = result.record(task_id)
        if record.state in {TaskState.LEASED, TaskState.RUNNING}:
            raise ControlError(f"cannot invalidate active task {task_id}")
        replacement = TaskRecord(task_id, TaskState.INVALIDATED, record.attempts, None, (), reason, now_ns)
        event = _event(result, EventKind.INVALIDATED, task_id=task_id, actor=actor, detail=reason, payload={"roots": list(roots)}, now_ns=now_ns)
        result = _replace_record(result, replacement, event)
    return refresh(spec, result, actor=actor, now_ns=now_ns)


def verify(spec: CampaignSpec, snapshot: CampaignSnapshot) -> None:
    if snapshot.spec_sha256 != spec.spec_sha256:
        raise ControlError("snapshot belongs to a different campaign specification")
    expected = {item.task_id for item in spec.tasks}
    actual = {item.task_id for item in snapshot.records}
    if actual != expected:
        raise ControlError(f"snapshot task set differs: missing={sorted(expected-actual)}, extra={sorted(actual-expected)}")
    receipt_ids = {item.receipt_id for item in snapshot.receipts}
    for record in snapshot.records:
        if set(record.receipt_ids) - receipt_ids:
            raise ControlError(f"task {record.task_id} references unknown receipts")
        task = spec.task(record.task_id)
        if record.lease and record.lease.task_id != record.task_id:
            raise ControlError(f"task {record.task_id} owns a lease for another task")
        if len(record.attempts) > task.retry.maximum_attempts:
            raise ControlError(f"task {record.task_id} exceeds its attempt policy")
    for receipt in snapshot.receipts:
        if receipt.candidate_id != spec.candidate_id or receipt.source_revision != spec.source_revision:
            raise ControlError(f"receipt {receipt.receipt_id} is not bound to the campaign")


def summary(spec: CampaignSpec, snapshot: CampaignSnapshot, *, now_ns: int | None = None) -> dict:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    counts = {state.value: 0 for state in TaskState}
    by_stage: dict[str, dict[str, int]] = {}
    by_gate: dict[str, list[TaskRecord]] = {}
    for record in snapshot.records:
        task = spec.task(record.task_id)
        counts[record.state.value] += 1
        by_stage.setdefault(task.stage, {state.value: 0 for state in TaskState})[record.state.value] += 1
        by_gate.setdefault(task.gate, []).append(record)
    gate_decisions = {}
    for gate, records in sorted(by_gate.items()):
        states = {item.state for item in records}
        if TaskState.FAILED in states:
            decision = Decision.FAIL
        elif TaskState.BLOCKED in states:
            decision = Decision.BLOCKED
        elif states == {TaskState.PASSED}:
            decision = Decision.PASS
        else:
            decision = Decision.INCOMPLETE
        gate_decisions[gate] = decision.value
    all_passed = snapshot.records and all(item.state is TaskState.PASSED for item in snapshot.records)
    any_failed = any(item.state is TaskState.FAILED for item in snapshot.records)
    any_blocked = any(item.state is TaskState.BLOCKED for item in snapshot.records)
    decision = Decision.PASS if all_passed else Decision.FAIL if any_failed else Decision.BLOCKED if any_blocked else Decision.INCOMPLETE
    body = {
        "format": "foamcad.closure-campaign-summary",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "candidate_id": spec.candidate_id,
        "source_revision": spec.source_revision,
        "spec_sha256": spec.spec_sha256,
        "snapshot_sha256": snapshot.snapshot_sha256,
        "generation": snapshot.generation,
        "counts": counts,
        "stages": by_stage,
        "gates": gate_decisions,
        "ready": [item.task_id for item in snapshot.records if item.state is TaskState.READY],
        "active": [item.task_id for item in snapshot.records if item.state in {TaskState.LEASED, TaskState.RUNNING}],
        "decision": decision.value,
        "created_ns": now_ns,
    }
    return body | {"summary_sha256": digest_value(body)}
