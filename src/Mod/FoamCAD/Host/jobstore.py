# SPDX-License-Identifier: LGPL-2.1-or-later
"""Durable job lifecycle store for the FoamCAD Job Manager (§15.7, §3.12).

§15.7 asks the job manager for structured logs, progress, safe cancellation
and crash recovery. All four are the same requirement seen from four angles:
**the record of a job must outlive the process running it**. If the manager's
only copy of "job 7 is running" is a dict in memory, then a power cut is
indistinguishable from a job that never existed, a cancellation issued a
second before the crash is lost, and "crash recovery" degrades to "start
again and hope nothing was half-published".

So the store is files, and the files are the truth:

    jobs/<job_id>/spec.json      immutable, written once, digest-sealed
    jobs/<job_id>/state.json     atomically replaced, current lifecycle state
    jobs/<job_id>/events.ndjson  append-only, hash-chained progress log
    jobs/<job_id>/owner.json     the exclusive lease (O_EXCL created)
    jobs/<job_id>/cancel.json    a cancellation that survives a restart

Three invariants are enforced rather than documented:

  * **State transitions are a checked machine.** ``succeeded -> running`` is
    an error, not a silent overwrite, because a store that accepts it can be
    walked backwards by a stale worker into re-publishing.
  * **One writer per revision** (§3.12: "No two workers may write to the same
    revision concurrently"). A lease names the revision it writes, and a
    second lease naming the same live revision is refused. This is enforced
    at the store, not by convention in the caller, because convention is what
    §3.12 exists to replace.
  * **Leases expire.** A worker that dies holding a lease does not wedge the
    job forever; :meth:`JobStore.recover` finds it, records the interruption
    in the durable log, and either requeues within the attempt budget or
    abandons it. Liveness is judged by the lease clock first and the process
    table second, because a recycled PID is a worse oracle than a clock.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from foamcad.release.model import (
    ReleaseDataError,
    atomic_json,
    canonical_bytes,
    digest_value,
    load_json,
)

from .paths import PathPolicyError, validate_relative
from .protocol import ProtocolError, ResourceLimits, WorkerState


class JobStoreError(RuntimeError):
    """A durable job record is missing, malformed, or the transition is illegal."""


class JobState(str, Enum):
    """The durable lifecycle. Superset of :class:`WorkerState`'s terminals."""

    QUEUED = "queued"
    LEASED = "leased"
    RUNNING = "running"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    RESOURCE_EXCEEDED = "resource_exceeded"
    PROTOCOL_ERROR = "protocol_error"
    INTERRUPTED = "interrupted"
    ABANDONED = "abandoned"

    @property
    def terminal(self) -> bool:
        return self in _TERMINAL

    @property
    def active(self) -> bool:
        return self in {JobState.LEASED, JobState.RUNNING, JobState.CANCELLING}


_TERMINAL = frozenset({
    JobState.SUCCEEDED, JobState.FAILED, JobState.TIMED_OUT, JobState.CANCELLED,
    JobState.RESOURCE_EXCEEDED, JobState.PROTOCOL_ERROR, JobState.ABANDONED,
})

#: The only legal moves. Anything absent is a bug in the caller, and the store
#: says so rather than recording an impossible history.
_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.LEASED, JobState.CANCELLED, JobState.ABANDONED}),
    JobState.LEASED: frozenset({
        JobState.RUNNING, JobState.CANCELLING, JobState.CANCELLED, JobState.FAILED,
        JobState.PROTOCOL_ERROR, JobState.INTERRUPTED,
    }),
    JobState.RUNNING: frozenset({
        JobState.CANCELLING, JobState.SUCCEEDED, JobState.FAILED, JobState.TIMED_OUT,
        JobState.CANCELLED, JobState.RESOURCE_EXCEEDED, JobState.PROTOCOL_ERROR,
        JobState.INTERRUPTED,
    }),
    JobState.CANCELLING: frozenset({
        JobState.CANCELLED, JobState.FAILED, JobState.SUCCEEDED, JobState.TIMED_OUT,
        JobState.RESOURCE_EXCEEDED, JobState.PROTOCOL_ERROR, JobState.INTERRUPTED,
    }),
    JobState.INTERRUPTED: frozenset({JobState.QUEUED, JobState.ABANDONED}),
}
for _state in _TERMINAL:
    _TRANSITIONS[_state] = frozenset()


_STATE_FROM_WORKER = {
    WorkerState.SUCCEEDED: JobState.SUCCEEDED,
    WorkerState.FAILED: JobState.FAILED,
    WorkerState.TIMED_OUT: JobState.TIMED_OUT,
    WorkerState.CANCELLED: JobState.CANCELLED,
    WorkerState.RESOURCE_EXCEEDED: JobState.RESOURCE_EXCEEDED,
    WorkerState.PROTOCOL_ERROR: JobState.PROTOCOL_ERROR,
    WorkerState.RUNNING: JobState.RUNNING,
    WorkerState.QUEUED: JobState.QUEUED,
    WorkerState.STARTING: JobState.LEASED,
    WorkerState.CANCELLING: JobState.CANCELLING,
}


def state_from_worker(state: WorkerState) -> JobState:
    try:
        return _STATE_FROM_WORKER[state]
    except KeyError as exc:  # pragma: no cover - enum is closed
        raise JobStoreError(f"unmapped worker state {state!r}") from exc


def _job_id(value: object) -> str:
    text = str(value)
    if not text or len(text) > 96:
        raise JobStoreError(f"job id must be 1..96 characters, got {text!r}")
    if not text[0].isalnum():
        raise JobStoreError(f"job id must start alphanumerically: {text!r}")
    if any(character not in "-_." and not character.isalnum() for character in text):
        raise JobStoreError(f"job id has unsafe characters: {text!r}")
    # The job id becomes a directory name, so it goes through the same policy
    # as any other untrusted path segment. The path policy's verdict is
    # re-raised as a store error so a caller has one exception to catch.
    try:
        validate_relative(text, field_name="job id")
    except PathPolicyError as exc:
        raise JobStoreError(str(exc)) from exc
    return text


@dataclass(frozen=True)
class JobSpec:
    """The immutable description of what a job is asked to do."""

    job_id: str
    operation: str
    revision_id: str
    parent_revision_id: str
    command: tuple[str, ...]
    limits: ResourceLimits
    inputs: tuple[Mapping[str, Any], ...] = ()
    expected_outputs: tuple[str, ...] = ()
    extension_lock_sha256: str = ""
    maximum_attempts: int = 3
    #: Scheduling weight. Higher runs first; ties break on submission order, so
    #: the queue stays deterministic and a low-priority job that was submitted
    #: first is never starved by an equal-priority job submitted later. §15.7
    #: asks for a job *manager*, and a manager that can only run jobs in
    #: arrival order cannot let an operator put an interactive rebuild ahead of
    #: an overnight batch.
    priority: int = 0
    actor: str = "worker"
    environment: Mapping[str, str] = field(default_factory=dict)
    created_ns: int = field(default_factory=time.time_ns)

    def __post_init__(self) -> None:
        object.__setattr__(self, "job_id", _job_id(self.job_id))
        if not self.operation.strip():
            raise JobStoreError("job operation must not be empty")
        if not self.revision_id.strip() or not self.parent_revision_id.strip():
            raise JobStoreError("job revision identifiers are required")
        if self.revision_id == self.parent_revision_id:
            raise JobStoreError(
                "a worker writes a child revision; §3.12 forbids writing the parent"
            )
        if not self.command:
            raise JobStoreError("job command must be a non-empty argv array")
        if not 1 <= self.maximum_attempts <= 10:
            raise JobStoreError("job maximum attempts must be within 1..10")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise JobStoreError("job priority must be an integer")
        if not -100 <= self.priority <= 100:
            raise JobStoreError("job priority must be within -100..100")
        if not isinstance(self.limits, ResourceLimits):
            raise JobStoreError("job limits must be ResourceLimits")
        try:
            for item in self.expected_outputs:
                validate_relative(item, field_name="expected output")
            for item in self.inputs:
                validate_relative(item.get("path", ""), field_name="input path")
        except PathPolicyError as exc:
            raise JobStoreError(str(exc)) from exc
        object.__setattr__(self, "environment", {
            str(key): str(value) for key, value in dict(self.environment).items()
        })

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.worker-job-spec",
            "version": 1,
            "job_id": self.job_id,
            "operation": self.operation,
            "revision_id": self.revision_id,
            "parent_revision_id": self.parent_revision_id,
            "command": list(self.command),
            "limits": self.limits.to_dict(),
            "inputs": [dict(item) for item in self.inputs],
            "expected_outputs": list(self.expected_outputs),
            "extension_lock_sha256": self.extension_lock_sha256,
            "maximum_attempts": self.maximum_attempts,
            "priority": self.priority,
            "actor": self.actor,
            "environment": dict(sorted(self.environment.items())),
            "created_ns": self.created_ns,
        }

    @property
    def spec_sha256(self) -> str:
        return digest_value(self.to_dict())

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "JobSpec":
        try:
            return cls(
                job_id=str(value["job_id"]),
                operation=str(value["operation"]),
                revision_id=str(value["revision_id"]),
                parent_revision_id=str(value["parent_revision_id"]),
                command=tuple(value["command"]),
                limits=ResourceLimits(**value.get("limits", {})),
                inputs=tuple(dict(item) for item in value.get("inputs", ())),
                expected_outputs=tuple(value.get("expected_outputs", ())),
                extension_lock_sha256=str(value.get("extension_lock_sha256", "")),
                maximum_attempts=int(value.get("maximum_attempts", 3)),
                priority=int(value.get("priority", 0)),
                actor=str(value.get("actor", "worker")),
                environment=dict(value.get("environment", {})),
                created_ns=int(value.get("created_ns", time.time_ns())),
            )
        except (KeyError, TypeError, ValueError, ProtocolError) as exc:
            raise JobStoreError(f"invalid job spec: {exc}") from exc


@dataclass(frozen=True)
class OwnerIdentity:
    """Who holds a lease. ``token`` is what makes a recycled PID harmless."""

    worker_id: str
    pid: int
    host: str = field(default_factory=socket.gethostname)
    token: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class JobRecord:
    """The durable state of one job, as read back from disk."""

    spec: JobSpec
    state: JobState
    attempt: int
    detail: str
    owner: Mapping[str, Any] | None
    lease_expires_ns: int
    updated_ns: int
    result: Mapping[str, Any] | None = None
    publication: Mapping[str, Any] | None = None
    progress: Mapping[str, Any] | None = None

    @property
    def job_id(self) -> str:
        return self.spec.job_id

    @property
    def progress_fraction(self) -> float:
        """How far along the job says it is, in ``0.0..1.0``. Zero if silent."""
        if not self.progress:
            return 0.0
        return float(self.progress.get("fraction", 0.0))

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "state": self.state.value,
            "attempt": self.attempt,
            "detail": self.detail,
            "owner": dict(self.owner) if self.owner else None,
            "lease_expires_ns": self.lease_expires_ns,
            "updated_ns": self.updated_ns,
            "spec_sha256": self.spec.spec_sha256,
            "priority": self.spec.priority,
            "result": dict(self.result) if self.result else None,
            "publication": dict(self.publication) if self.publication else None,
            "progress": dict(self.progress) if self.progress else None,
        }


#: BUG-4447: on Windows a reader that opens a job file while ``os.replace`` (MoveFileEx) swaps it gets a sharing
#: violation (PermissionError, errno 13), and the replace itself fails (WinError 5) while a reader holds the old
#: file open, since Python opens without FILE_SHARE_DELETE. Both sides retry that error only, for at most this long.
SHARING_RETRY_SECONDS = 2.0


def _when_unshared(action, step=0.005):
    """`action()`, again while Windows reports a sharing violation and the window lasts; then the last error."""
    deadline = time.monotonic() + SHARING_RETRY_SECONDS
    while True:
        try:
            return action()
        except (PermissionError, ReleaseDataError) as exc:
            # load_json wraps the OSError; only a wrapped PermissionError is a sharing violation.
            shared = exc if isinstance(exc, PermissionError) else exc.__cause__
            if not isinstance(shared, PermissionError) or time.monotonic() >= deadline:
                raise
            time.sleep(step)


def _load(path: Path) -> Any:
    return _when_unshared(lambda: load_json(path))


def _store(path: Path, value: Any) -> None:
    _when_unshared(lambda: atomic_json(path, value))


def _process_alive(pid: int) -> bool:
    """Best-effort liveness. Never signals; a false 'alive' only delays recovery."""
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes  # noqa: PLC0415

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # PROCESS_QUERY_LIMITED_INFORMATION: read-only, no rights to harm.
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_uint32(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - fall back to the lease clock
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True


class JobStore:
    """A crash-durable job store rooted at one directory."""

    def __init__(self, root: Path, *, lease_seconds: float = 300.0):
        self.root = Path(root).resolve()
        self.jobs_root = self.root / "jobs"
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        if lease_seconds < 1.0:
            raise JobStoreError("lease_seconds must be at least one second")
        self.lease_seconds = float(lease_seconds)
        # Every mutation below is read-modify-write on ``state.json``, which two
        # threads of one manager can interleave into a lost update: both read
        # ``running``, both decide the move is legal, and the second write wins
        # while the first job believes it published. The O_EXCL lease makes
        # *processes* exclusive; this makes *threads* exclusive, and both are
        # needed because the manager runs a heartbeat thread alongside the
        # thread driving the job. Reentrant because ``transition`` appends an
        # event and ``request_cancellation`` transitions.
        self._lock = threading.RLock()

    # -- layout ---------------------------------------------------------

    def _folder(self, job_id: str) -> Path:
        folder = self.jobs_root / _job_id(job_id)
        resolved = folder.resolve()
        try:
            resolved.relative_to(self.jobs_root)
        except ValueError as exc:  # pragma: no cover - _job_id already guards
            raise JobStoreError(f"job folder escapes the store: {job_id}") from exc
        return folder

    def exists(self, job_id: str) -> bool:
        return (self._folder(job_id) / "spec.json").is_file()

    # -- submission -----------------------------------------------------

    def submit(self, spec: JobSpec) -> JobRecord:
        """Write the immutable spec and queue the job. Idempotent by digest."""
        with self._lock:
            folder = self._folder(spec.job_id)
            spec_path = folder / "spec.json"
            if spec_path.is_file():
                existing = JobSpec.from_dict(_load(spec_path)["spec"])
                if existing.spec_sha256 != spec.spec_sha256:
                    raise JobStoreError(
                        f"job {spec.job_id} already exists with different bytes; "
                        f"a job spec is immutable"
                    )
                return self.read(spec.job_id)
            folder.mkdir(parents=True, exist_ok=True)
            _store(spec_path, {
                "format": "foamcad.worker-job-spec-envelope",
                "version": 1,
                "spec": spec.to_dict(),
                "spec_sha256": spec.spec_sha256,
            })
            self._write_state(spec.job_id, {
                "state": JobState.QUEUED.value,
                "attempt": 0,
                "detail": "",
                "owner": None,
                "lease_expires_ns": 0,
                "updated_ns": time.time_ns(),
                "result": None,
                "publication": None,
                "progress": None,
            })
            self.append_event(spec.job_id, "submitted", {
                "operation": spec.operation,
                "revision_id": spec.revision_id,
                "parent_revision_id": spec.parent_revision_id,
                "spec_sha256": spec.spec_sha256,
                "priority": spec.priority,
            })
            return self.read(spec.job_id)

    # -- reading --------------------------------------------------------

    def read_spec(self, job_id: str) -> JobSpec:
        path = self._folder(job_id) / "spec.json"
        if not path.is_file():
            raise JobStoreError(f"job {job_id} is not in the store")
        envelope = _load(path)
        spec = JobSpec.from_dict(envelope["spec"])
        if spec.spec_sha256 != envelope.get("spec_sha256"):
            raise JobStoreError(f"job {job_id} spec digest mismatch; the record is corrupt")
        return spec

    def read(self, job_id: str) -> JobRecord:
        spec = self.read_spec(job_id)
        state_path = self._folder(job_id) / "state.json"
        if not state_path.is_file():
            raise JobStoreError(f"job {job_id} has no durable state")
        body = _load(state_path)
        claimed = body.pop("state_sha256", None)
        if claimed is not None and claimed != digest_value(body):
            raise JobStoreError(f"job {job_id} state digest mismatch; the record is corrupt")
        try:
            state = JobState(body["state"])
        except (KeyError, ValueError) as exc:
            raise JobStoreError(f"job {job_id} has an unknown state") from exc
        return JobRecord(
            spec=spec,
            state=state,
            attempt=int(body.get("attempt", 0)),
            detail=str(body.get("detail", "")),
            owner=body.get("owner"),
            lease_expires_ns=int(body.get("lease_expires_ns", 0)),
            updated_ns=int(body.get("updated_ns", 0)),
            result=body.get("result"),
            publication=body.get("publication"),
            progress=body.get("progress"),
        )

    def job_ids(self) -> tuple[str, ...]:
        if not self.jobs_root.is_dir():
            return ()
        return tuple(sorted(
            item.name for item in self.jobs_root.iterdir()
            if item.is_dir() and (item / "spec.json").is_file()
        ))

    def list_jobs(
        self,
        *,
        state: JobState | None = None,
        states: Iterable[JobState] | None = None,
        limit: int | None = None,
    ) -> tuple[JobRecord, ...]:
        """Read every readable job record, optionally filtered and bounded.

        ``limit`` bounds the *result*, not the scan: an operator listing a
        store with ten thousand jobs wants a page, and a console that renders
        the whole store because the store grew is a console that stops being
        usable exactly when something has gone wrong.
        """
        wanted: frozenset[JobState] | None = None
        if state is not None or states is not None:
            wanted = frozenset(
                ({state} if state is not None else set())
                | (set(states) if states is not None else set())
            )
        if limit is not None and limit < 0:
            raise JobStoreError("list limit cannot be negative")
        records = []
        for job_id in self.job_ids():
            if limit is not None and len(records) >= limit:
                break
            try:
                record = self.read(job_id)
            except JobStoreError:
                continue
            if wanted is None or record.state in wanted:
                records.append(record)
        return tuple(records)

    # -- state ----------------------------------------------------------

    def _write_state(self, job_id: str, body: dict) -> None:
        body = dict(body)
        body["state_sha256"] = digest_value(body)
        _store(self._folder(job_id) / "state.json", body)

    def transition(
        self,
        job_id: str,
        state: JobState,
        *,
        detail: str = "",
        result: Mapping[str, Any] | None = None,
        publication: Mapping[str, Any] | None = None,
        release_lease: bool | None = None,
    ) -> JobRecord:
        """Move a job to ``state``, refusing an illegal move."""
        with self._lock:
            record = self.read(job_id)
            if state is record.state:
                return record
            allowed = _TRANSITIONS.get(record.state, frozenset())
            if state not in allowed:
                raise JobStoreError(
                    f"illegal transition for {job_id}: {record.state.value} -> {state.value} "
                    f"(allowed: {sorted(item.value for item in allowed)})"
                )
            if release_lease is None:
                release_lease = state.terminal or state in {JobState.QUEUED, JobState.INTERRUPTED}
            # A requeued attempt starts from nothing: carrying the previous
            # attempt's progress forward would report a job as half-done before
            # its replacement worker has read the spec.
            if state is JobState.QUEUED:
                progress = None
            elif state is JobState.SUCCEEDED:
                progress = {"fraction": 1.0, "message": "complete", "updated_ns": time.time_ns()}
            else:
                progress = dict(record.progress) if record.progress else None
            body = {
                "state": state.value,
                "attempt": record.attempt,
                "detail": detail or record.detail if state is not JobState.QUEUED else "",
                "owner": None if release_lease else (dict(record.owner) if record.owner else None),
                "lease_expires_ns": 0 if release_lease else record.lease_expires_ns,
                "updated_ns": time.time_ns(),
                "result": dict(result) if result is not None else (
                    dict(record.result) if record.result else None
                ),
                "publication": dict(publication) if publication is not None else (
                    dict(record.publication) if record.publication else None
                ),
                "progress": progress,
            }
            self._write_state(job_id, body)
            if release_lease:
                (self._folder(job_id) / "owner.json").unlink(missing_ok=True)
            self.append_event(job_id, "state", {
                "from": record.state.value, "to": state.value, "detail": detail,
            })
            return self.read(job_id)

    def begin_execution(self, job_id: str) -> JobRecord:
        """Move a leased job to running unless cancellation already won.

        The cancellation marker and state transition must be inspected under
        the same lock.  Keeping those as separate manager calls leaves a race
        where an operator can move the lease to ``cancelling`` after the flag
        check but before ``leased -> running``; the latter then raises instead
        of producing the requested cancelled outcome.
        """
        with self._lock:
            record = self.read(job_id)
            if self.cancellation_requested(job_id) or record.state is JobState.CANCELLING:
                return record
            try:
                return self.transition(job_id, JobState.RUNNING, release_lease=False)
            except JobStoreError:
                # Another process has its own JobStore lock.  Its durable
                # cancellation can therefore win between our read and the
                # transition; re-read that legitimate result instead of
                # surfacing the losing transition as a manager failure.
                record = self.read(job_id)
                if (
                    self.cancellation_requested(job_id)
                    and record.state is JobState.CANCELLING
                ):
                    return record
                raise

    # -- progress -------------------------------------------------------

    def report_progress(
        self,
        job_id: str,
        *,
        fraction: float,
        message: str = "",
    ) -> JobRecord:
        """Record how far a running job has got (§15.7 "Progress").

        Progress lands in ``state.json`` and deliberately *not* in the event
        chain. A worker that reports every percent would otherwise append a
        hundred hash-chained lines per job, and :meth:`append_event` re-reads
        the whole chain to find its tail -- so a chatty worker would make its
        own log quadratic. The chain records milestones; this records the
        current answer to "how far along is it?", which is the only progress
        question an operator or a UI actually asks.

        Progress never moves backwards: a stale relay arriving late cannot make
        a job look less finished than a reader has already been told it is.
        """
        with self._lock:
            record = self.read(job_id)
            if not record.state.active:
                raise JobStoreError(
                    f"job {job_id} is {record.state.value}; only an active job has progress"
                )
            try:
                value = float(fraction)
            except (TypeError, ValueError) as exc:
                raise JobStoreError("progress fraction must be a number") from exc
            if not 0.0 <= value <= 1.0:
                raise JobStoreError("progress fraction must be within 0.0..1.0")
            previous = record.progress_fraction
            body = {
                "state": record.state.value,
                "attempt": record.attempt,
                "detail": record.detail,
                "owner": dict(record.owner) if record.owner else None,
                "lease_expires_ns": record.lease_expires_ns,
                "updated_ns": time.time_ns(),
                "result": dict(record.result) if record.result else None,
                "publication": dict(record.publication) if record.publication else None,
                "progress": {
                    "fraction": max(previous, value),
                    "message": str(message)[:1024],
                    "updated_ns": time.time_ns(),
                },
            }
            self._write_state(job_id, body)
            return self.read(job_id)

    # -- leasing --------------------------------------------------------

    def _live_revision_owners(self, exclude: str) -> dict[str, str]:
        owners: dict[str, str] = {}
        for record in self.list_jobs():
            if record.job_id == exclude or not record.state.active:
                continue
            if record.lease_expires_ns and record.lease_expires_ns < time.time_ns():
                continue
            owners[record.spec.revision_id] = record.job_id
        return owners

    def claim(
        self,
        job_id: str,
        owner: OwnerIdentity,
        *,
        lease_seconds: float | None = None,
    ) -> JobRecord:
        """Take the exclusive lease on a queued job (§3.12 single writer)."""
        with self._lock:
            return self._claim_locked(job_id, owner, lease_seconds=lease_seconds)

    def _claim_locked(
        self,
        job_id: str,
        owner: OwnerIdentity,
        *,
        lease_seconds: float | None = None,
    ) -> JobRecord:
        record = self.read(job_id)
        if record.state is not JobState.QUEUED:
            raise JobStoreError(
                f"job {job_id} is {record.state.value}; only a queued job can be claimed"
            )
        if record.attempt >= record.spec.maximum_attempts:
            raise JobStoreError(f"job {job_id} exhausted its attempt budget")
        conflicting = self._live_revision_owners(exclude=job_id).get(record.spec.revision_id)
        if conflicting:
            raise JobStoreError(
                f"revision {record.spec.revision_id} is already being written by job "
                f"{conflicting}; §3.12 forbids two concurrent writers"
            )
        lease_path = self._folder(job_id) / "owner.json"
        seconds = float(lease_seconds or self.lease_seconds)
        expires = time.time_ns() + int(seconds * 1_000_000_000)
        payload = {
            "format": "foamcad.worker-lease", "version": 1,
            "job_id": job_id, "owner": owner.to_dict(),
            "issued_ns": time.time_ns(), "expires_ns": expires,
            "revision_id": record.spec.revision_id,
        }
        try:
            handle = os.open(str(lease_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            raise JobStoreError(f"job {job_id} is already leased") from exc
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        body = {
            "state": JobState.LEASED.value,
            "attempt": record.attempt + 1,
            "detail": "",
            "owner": owner.to_dict(),
            "lease_expires_ns": expires,
            "updated_ns": time.time_ns(),
            "result": None,
            "publication": None,
            "progress": None,
        }
        self._write_state(job_id, body)
        self.append_event(job_id, "leased", {
            "worker_id": owner.worker_id, "pid": owner.pid, "attempt": record.attempt + 1,
            "expires_ns": expires,
        })
        return self.read(job_id)

    def heartbeat(self, job_id: str, *, lease_seconds: float | None = None) -> JobRecord:
        """Extend a live lease. A worker that stops calling this is recoverable."""
        with self._lock:
            record = self.read(job_id)
            if not record.state.active:
                raise JobStoreError(f"job {job_id} is {record.state.value}; nothing to renew")
            seconds = float(lease_seconds or self.lease_seconds)
            body = {
                "state": record.state.value,
                "attempt": record.attempt,
                "detail": record.detail,
                "owner": dict(record.owner) if record.owner else None,
                "lease_expires_ns": time.time_ns() + int(seconds * 1_000_000_000),
                "updated_ns": time.time_ns(),
                "result": dict(record.result) if record.result else None,
                "publication": dict(record.publication) if record.publication else None,
                "progress": dict(record.progress) if record.progress else None,
            }
            self._write_state(job_id, body)
            return self.read(job_id)

    # -- cancellation ---------------------------------------------------

    def request_cancellation(self, job_id: str, *, actor: str, reason: str = "") -> dict:
        """Record a cancellation that survives a manager restart (§15.7)."""
        with self._lock:
            return self._request_cancellation_locked(job_id, actor=actor, reason=reason)

    def _request_cancellation_locked(self, job_id: str, *, actor: str, reason: str) -> dict:
        record = self.read(job_id)
        path = self._folder(job_id) / "cancel.json"
        if path.is_file():
            return _load(path)
        payload = {
            "format": "foamcad.worker-cancellation", "version": 1,
            "job_id": job_id, "actor": actor, "reason": reason,
            "requested_ns": time.time_ns(),
            "state_when_requested": record.state.value,
        }
        _store(path, payload)
        self.append_event(job_id, "cancel.requested", {"actor": actor, "reason": reason})
        if record.state is JobState.QUEUED:
            self.transition(job_id, JobState.CANCELLED, detail="cancelled before start")
        elif record.state in {JobState.LEASED, JobState.RUNNING}:
            self.transition(
                job_id, JobState.CANCELLING, detail="cancellation requested",
                release_lease=False,
            )
        return payload

    def cancellation_requested(self, job_id: str) -> bool:
        return (self._folder(job_id) / "cancel.json").is_file()

    # -- events ---------------------------------------------------------

    def append_event(self, job_id: str, event: str, payload: Mapping[str, Any]) -> dict:
        """Append one hash-chained line to the durable progress log."""
        with self._lock:
            folder = self._folder(job_id)
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "events.ndjson"
            previous = "0" * 64
            sequence = 0
            if path.is_file():
                with path.open("r", encoding="utf-8") as stream:
                    for line in stream:
                        if line.strip():
                            sequence += 1
                            previous = json.loads(line)["sha256"]
            body = {
                "sequence": sequence + 1,
                "event": str(event),
                "created_ns": time.time_ns(),
                "payload": json.loads(canonical_bytes(payload).decode("utf-8")),
                "previous_sha256": previous,
            }
            body["sha256"] = digest_value(body)
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            self._seal_event_head(job_id, count=body["sequence"], tip=body["sha256"])
            return body

    def _seal_event_head(self, job_id: str, *, count: int, tip: str) -> None:
        """Record how long the chain is, outside the chain.

        A hash chain proves that entry *n* follows entry *n-1*. It cannot prove
        that entry *n* was the last one written, because a prefix of a valid
        chain is itself a valid chain -- so deleting the tail of
        ``events.ndjson``, or emptying it entirely, leaves something that
        verifies perfectly. That is precisely the edit an actor with something
        to hide would make, and it was invisible.

        The fix is one more sealed file naming the expected length and tip.
        Removing entries now contradicts it, and removing the head file too is
        not a quiet edit: :meth:`integrity_check` reports a chain with no seal.
        """
        body = {
            "format": "foamcad.worker-event-head", "version": 1,
            "job_id": job_id, "count": int(count), "tip_sha256": str(tip),
        }
        _store(self._folder(job_id) / "events-head.json", body | {
            "head_sha256": digest_value(body),
        })

    def event_head(self, job_id: str) -> dict | None:
        """The sealed chain length and tip, or ``None`` if there is no seal."""
        path = self._folder(job_id) / "events-head.json"
        if not path.is_file():
            return None
        try:
            body = _load(path)
        except Exception:  # noqa: BLE001 - an unreadable seal is a missing one
            return None
        claimed = body.get("head_sha256", "")
        sealed = {key: value for key, value in body.items() if key != "head_sha256"}
        if claimed != digest_value(sealed):
            raise JobStoreError(f"job {job_id} event head seal is corrupt")
        return body

    def events(self, job_id: str) -> tuple[dict, ...]:
        path = self._folder(job_id) / "events.ndjson"
        if not path.is_file():
            return ()
        result = []
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    result.append(json.loads(line))
        return tuple(result)

    def verify_events(self, job_id: str) -> bool:
        """Re-walk the hash chain. False means the log was edited or truncated.

        Two independent checks, because they catch different edits: the chain
        catches a changed or reordered entry, and the sealed head catches
        entries removed from the end -- which the chain alone cannot see.
        """
        previous = "0" * 64
        count = 0
        for index, entry in enumerate(self.events(job_id), start=1):
            body = {key: value for key, value in entry.items() if key != "sha256"}
            if body.get("sequence") != index or body.get("previous_sha256") != previous:
                return False
            if digest_value(body) != entry.get("sha256"):
                return False
            previous = entry["sha256"]
            count = index
        try:
            head = self.event_head(job_id)
        except JobStoreError:
            return False
        if head is None:
            # No seal: a store written before the seal existed. The chain is
            # all the evidence there is, and it verified.
            return True
        return int(head["count"]) == count and str(head["tip_sha256"]) == previous

    # -- crash recovery -------------------------------------------------

    def recover(self, *, now_ns: int | None = None, this_host: str | None = None) -> tuple[dict, ...]:
        """Reclaim jobs whose owner died. §15.7's "crash recovery", concretely.

        A job is reclaimed when its lease has expired, or when its owner is on
        this host and that PID is gone. Cross-host owners are judged only by
        the clock -- this process cannot see another machine's process table,
        and guessing would let two managers run the same job.
        """
        now_ns = now_ns or time.time_ns()
        this_host = this_host or socket.gethostname()
        actions = []
        for record in self.list_jobs():
            if not record.state.active:
                continue
            owner = dict(record.owner or {})
            expired = bool(record.lease_expires_ns) and record.lease_expires_ns < now_ns
            local = owner.get("host") == this_host
            dead = local and not _process_alive(int(owner.get("pid", 0)))
            if not (expired or dead):
                continue
            reason = "lease expired" if expired else "owner process is gone"
            self.append_event(record.job_id, "interrupted", {
                "reason": reason, "owner": owner, "attempt": record.attempt,
            })
            self.transition(
                record.job_id, JobState.INTERRUPTED,
                detail=f"recovered: {reason}",
            )
            if record.attempt < record.spec.maximum_attempts:
                self.transition(record.job_id, JobState.QUEUED, detail="requeued after interruption")
                outcome = "requeued"
            else:
                self.transition(
                    record.job_id, JobState.ABANDONED,
                    detail=f"attempt budget of {record.spec.maximum_attempts} exhausted",
                )
                outcome = "abandoned"
            actions.append({
                "job_id": record.job_id, "reason": reason, "outcome": outcome,
                "attempt": record.attempt,
            })
        return tuple(actions)

    # -- integrity ------------------------------------------------------

    def integrity_check(self) -> tuple[bool, tuple[dict, ...]]:
        """Sweep every record and report what does not hold together.

        The per-job seals already refuse a corrupt record *when it is read*,
        which is the right behaviour for a manager about to act on one. It is
        the wrong behaviour for an operator asking "is this store sound?",
        because the first bad record aborts the answer and the remaining
        thousand are never examined. This walks all of them and returns
        findings, in the spirit of SQLite's ``PRAGMA integrity_check`` --
        which is what the retired SQLite ledger offered and the file store
        did not.

        Checked per job: the spec envelope digest, the state digest and its
        state name, the hash chain, and two cross-file conditions the
        individual seals cannot see -- a lease file left behind by a job that
        is no longer active, and a job directory with no spec at all.
        """
        findings: list[dict] = []

        def note(job_id: str, finding: str) -> None:
            findings.append({"job_id": job_id, "finding": finding})

        for folder in sorted(
            (item for item in self.jobs_root.iterdir() if item.is_dir()),
            key=lambda item: item.name,
        ):
            job_id = folder.name
            if not (folder / "spec.json").is_file():
                note(job_id, "job directory has no spec.json")
                continue
            try:
                self.read_spec(job_id)
            except JobStoreError as exc:
                note(job_id, f"spec is unreadable or unsealed: {exc}")
                continue
            try:
                record = self.read(job_id)
            except JobStoreError as exc:
                note(job_id, f"state is unreadable or unsealed: {exc}")
                continue
            if not self.verify_events(job_id):
                note(job_id, "event chain does not verify")
            elif (folder / "events.ndjson").is_file() and self.event_head(job_id) is None:
                note(
                    job_id,
                    "event chain has no length seal; entries may have been removed "
                    "from the end without the chain noticing",
                )
            lease = folder / "owner.json"
            if lease.is_file() and not record.state.active:
                note(
                    job_id,
                    f"a lease file remains for a {record.state.value} job; "
                    f"the writer that held it did not release it",
                )
            if record.state.active and not record.owner:
                note(job_id, f"job is {record.state.value} but records no owner")
        return not findings, tuple(findings)

    # -- reporting ------------------------------------------------------

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for record in self.list_jobs():
            counts[record.state.value] = counts.get(record.state.value, 0) + 1
        return {
            "format": "foamcad.worker-job-store-summary",
            "version": 1,
            "root": self.root.as_posix(),
            "jobs": len(self.job_ids()),
            "states": dict(sorted(counts.items())),
            "created_ns": time.time_ns(),
        }


def _schedule_key(record: JobRecord) -> tuple:
    """Highest priority first, then oldest first, then job id for determinism."""
    return (-record.spec.priority, record.spec.created_ns, record.job_id)


def runnable_queue(
    store: JobStore, *, exclude_revisions: Iterable[str] = ()
) -> tuple[JobRecord, ...]:
    """Every queued job that could start now, in the order it would start.

    Two things make a queued job unrunnable and both are §3.12 rather than
    politeness: another live job already writes its revision, or the caller
    has named that revision as busy for a reason this store cannot see (a GUI
    holding the document open, say). Exposing the whole ordered queue -- not
    just its head -- is what lets an operator answer "why is my job not
    running?" without reading the store by hand.
    """
    blocked = set(exclude_revisions) | set(store._live_revision_owners(exclude=""))  # noqa: SLF001
    queued = [
        item for item in store.list_jobs(state=JobState.QUEUED)
        if item.spec.revision_id not in blocked
        and item.attempt < item.spec.maximum_attempts
    ]
    return tuple(sorted(queued, key=_schedule_key))


def next_queued(store: JobStore, *, exclude_revisions: Iterable[str] = ()) -> JobRecord | None:
    """The queued job that should run next (§15.7 scheduling, §3.12 exclusion).

    Priority first, then submission order. Ties on both are broken by job id
    so two managers looking at the same store choose the same job and the
    loser fails on the O_EXCL lease rather than on a coin flip.
    """
    queue = runnable_queue(store, exclude_revisions=exclude_revisions)
    return queue[0] if queue else None
