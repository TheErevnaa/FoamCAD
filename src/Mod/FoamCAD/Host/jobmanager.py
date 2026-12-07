# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamCAD Job Manager (§15.7).

§15.7 lists seven obligations for unattended and batch work. This module is
where they are assembled from the parts that own each one, and the assembly
order matters more than any individual part:

    resource limits ......... Host.limits, applied before the first instruction
    structured logs ......... Host.jobstore, hash-chained and on disk
    progress ................ Host.jobstore events, written as they happen
    safe cancellation ....... Host.supervisor.DurableCancellation over the store
    crash recovery .......... Host.jobstore.recover, lease- and PID-based
    temp-dir isolation ...... Host.paths, a private workspace per job
    atomic commit or discard  Host.publication, one rename or none

and, threaded through all of them, §15.7's closing rule -- *no two workers may
write to the same revision concurrently* -- which the store enforces at lease
time rather than trusting the caller to schedule politely.

The shape of :meth:`JobManager.run_job` is the §3.12 contract read literally.
A job produces files in a private staging directory that is not the
publication store; nothing it wrote is visible to a reader until the manager
has validated the tree and renamed it in. Every failure path -- rejected
governance, refused containment, timeout, cancellation, crash, missing
output, failed validation -- lands on ``discard``, and ``discard`` provably
cannot touch the parent revision because it only ever deletes inside the
staging root.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from foamcad.capability.modes import BuildProfile, Extension, OperatingMode
from foamcad.release.model import digest_value

from .diagnostics import BundleReceipt, write_bundle
from .governance import ExtensionLock, GovernanceDecision, MutationLedger, evaluate
from .jobstore import (
    JobRecord,
    JobSpec,
    JobState,
    JobStore,
    JobStoreError,
    OwnerIdentity,
    next_queued,
    runnable_queue,
    state_from_worker,
)
from .limits import ResourceUsage
from .paths import ApprovedRoots, PathPolicyError, validate_relative
from .protocol import InputArtifact, WorkerRequest, WorkerResult, WorkerState
from .publication import PublicationReceipt, PublicationStore
from .supervisor import DurableCancellation, WorkerSupervisor


class JobManagerError(RuntimeError):
    """The manager cannot admit or run a job."""


#: Everything a worker publishes must be written here, inside its private
#: workspace. Keeping publication candidates in one subtree is what lets the
#: whole tree be renamed into the store in a single operation -- and what
#: keeps staged inputs and scratch files out of the published revision.
PUBLICATION_SUBDIRECTORY = "out"


@dataclass(frozen=True)
class JobOutcome:
    """Everything one attempt produced."""

    record: JobRecord
    result: WorkerResult | None
    receipt: PublicationReceipt | None
    governance: GovernanceDecision | None
    usage: ResourceUsage
    detail: str = ""
    bundle: BundleReceipt | None = None

    @property
    def published(self) -> bool:
        return bool(self.receipt and self.receipt.published)

    @property
    def ok(self) -> bool:
        return self.record.state is JobState.SUCCEEDED and self.published

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.worker-job-outcome", "version": 1,
            "record": self.record.to_dict(),
            "result": self.result.to_dict() if self.result else None,
            "receipt": self.receipt.to_dict() if self.receipt else None,
            "governance": self.governance.to_dict() if self.governance else None,
            "usage": self.usage.to_dict(),
            "published": self.published,
            "ok": self.ok,
            "detail": self.detail,
            "bundle": self.bundle.to_dict() if self.bundle else None,
        }


class _Heartbeat:
    """Renews the lease while a job runs, so a live job is never reclaimed."""

    def __init__(self, store: JobStore, job_id: str, interval: float):
        self._store = store
        self._job_id = job_id
        self._interval = max(0.2, interval)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._store.heartbeat(self._job_id)
            except JobStoreError:
                return

    def __enter__(self) -> "_Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *_exception: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


class BackgroundJob:
    """A handle on one attempt running on another thread.

    §15.7 wants progress and safe cancellation. Both are only observable while
    a job is *still running*, and a manager whose only entry point blocks until
    the job is over can offer neither to the caller that started it. This is
    the smallest thing that fixes that: one thread, one outcome, and both
    cancellation and progress read through the durable store rather than
    through this object -- so a caller that loses the handle, or a second
    process entirely, sees exactly the same answers.

    The thread is a daemon because it holds no un-recoverable state: everything
    it has done is already in the job store, and a manager killed mid-job is
    precisely the case :meth:`JobManager.recover` exists for.
    """

    def __init__(self, manager: "JobManager", job_id: str, kwargs: Mapping[str, Any]):
        self.manager = manager
        self.job_id = job_id
        self._kwargs = dict(kwargs)
        self._outcome: JobOutcome | None = None
        self._error: BaseException | None = None
        self._done = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name=f"foamcad-job-{job_id}", daemon=True
        )

    def _run(self) -> None:
        try:
            self._outcome = self.manager.run_job(self.job_id, **self._kwargs)
        except BaseException as exc:  # noqa: BLE001 - re-raised in wait()
            self._error = exc
        finally:
            self._done.set()

    def start(self) -> "BackgroundJob":
        self._thread.start()
        return self

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def record(self) -> JobRecord:
        """The durable record, re-read. Never a cached copy."""
        return self.manager.store.read(self.job_id)

    @property
    def progress(self) -> float:
        return self.record.progress_fraction

    def cancel(self, *, actor: str = "operator", reason: str = "") -> dict:
        return self.manager.cancel(self.job_id, actor=actor, reason=reason)

    def wait(self, timeout: float | None = None) -> JobOutcome:
        if not self._done.wait(timeout):
            raise TimeoutError(f"job {self.job_id!r} is still running")
        if self._error is not None:
            raise self._error
        assert self._outcome is not None
        return self._outcome


class JobManager:
    """Durable, contained, single-writer execution of worker jobs."""

    def __init__(
        self,
        *,
        store: JobStore,
        supervisor: WorkerSupervisor,
        publications: PublicationStore,
        approved: ApprovedRoots | None = None,
        worker_id: str = "foamcad-worker",
        profile: BuildProfile = BuildProfile.WORKER,
        mode: OperatingMode = OperatingMode.STANDARD,
        extension_lock: ExtensionLock | None = None,
        certified_unattended: bool = False,
        heartbeat_seconds: float = 5.0,
    ):
        self.store = store
        self.supervisor = supervisor
        self.publications = publications
        self.approved = approved or supervisor.approved
        self.worker_id = worker_id
        self.profile = profile
        self.mode = mode
        self.extension_lock = extension_lock
        self.certified_unattended = certified_unattended
        self.heartbeat_seconds = heartbeat_seconds

    # -- queue ----------------------------------------------------------

    def submit(self, spec: JobSpec) -> JobRecord:
        for relative in spec.expected_outputs:
            safe = validate_relative(relative, field_name="expected output")
            if not safe.startswith(f"{PUBLICATION_SUBDIRECTORY}/"):
                raise JobManagerError(
                    f"expected output {relative!r} must be written under "
                    f"{PUBLICATION_SUBDIRECTORY}/ so the published tree can be "
                    f"renamed in atomically (§3.12)"
                )
        return self.store.submit(spec)

    def cancel(self, job_id: str, *, actor: str = "operator", reason: str = "") -> dict:
        return self.store.request_cancellation(job_id, actor=actor, reason=reason)

    def recover(self) -> tuple[dict, ...]:
        return self.store.recover()

    def queue(self) -> tuple[JobRecord, ...]:
        """The runnable queue in the order this manager would run it (§15.7)."""
        return runnable_queue(self.store)

    def run_next(self, **kwargs: Any) -> JobOutcome | None:
        record = next_queued(self.store)
        if record is None:
            return None
        return self.run_job(record.job_id, **kwargs)

    def run_in_background(self, job_id: str, **kwargs: Any) -> BackgroundJob:
        """Start one attempt on its own thread and return a handle to it."""
        return BackgroundJob(self, job_id, kwargs).start()

    def drain(self, *, limit: int = 32, **kwargs: Any) -> tuple[JobOutcome, ...]:
        outcomes = []
        for _ in range(max(0, limit)):
            outcome = self.run_next(**kwargs)
            if outcome is None:
                break
            outcomes.append(outcome)
        return tuple(outcomes)

    # -- execution ------------------------------------------------------

    def workspace_for(self, job_id: str) -> Path:
        return self.supervisor.workspace_root / job_id

    def staging_for(self, job_id: str) -> Path:
        return self.workspace_for(job_id) / PUBLICATION_SUBDIRECTORY

    def _request(self, spec: JobSpec) -> WorkerRequest:
        inputs = tuple(
            InputArtifact(str(item["path"]), str(item["sha256"]), int(item["size"]))
            for item in spec.inputs
        )
        return WorkerRequest(
            request_id=f"req-{spec.spec_sha256[:24]}",
            job_id=spec.job_id,
            command=tuple(spec.command),
            workspace=spec.job_id,
            inputs=inputs,
            expected_outputs=tuple(spec.expected_outputs),
            limits=spec.limits,
            environment={"FOAMCAD_JOB_ID": spec.job_id, **dict(spec.environment)},
        )

    def run_job(
        self,
        job_id: str,
        *,
        source_root: Path | None = None,
        observed_extensions: Sequence[Extension] = (),
        ledger: MutationLedger | None = None,
        validator: Callable[[Sequence[Mapping[str, Any]]], Sequence[str]] | None = None,
        advance_head: bool = True,
        on_event: Callable[[Any], None] | None = None,
    ) -> JobOutcome:
        """Run one attempt of ``job_id`` and either publish it or discard it."""
        owner = OwnerIdentity(worker_id=self.worker_id, pid=os.getpid())
        record = self.store.claim(job_id, owner)
        spec = record.spec
        usage = ResourceUsage()

        governance = evaluate(
            profile=self.profile, mode=self.mode, observed=observed_extensions,
            lock=self.extension_lock, certified_unattended=self.certified_unattended,
            ledger=ledger,
        )
        self.store.append_event(job_id, "governance", {
            "allowed": governance.allowed,
            "findings": list(governance.findings),
            "externally_modified": governance.externally_modified,
            "locked_manifest_sha256": governance.provenance.get("locked_manifest_sha256", ""),
        })
        if self.extension_lock is not None and spec.extension_lock_sha256:
            if spec.extension_lock_sha256 != self.extension_lock.lock_sha256:
                governance = GovernanceDecision(
                    allowed=False,
                    findings=governance.findings + (
                        f"job {job_id} was submitted against extension lock "
                        f"{spec.extension_lock_sha256[:16]} but this manager holds "
                        f"{self.extension_lock.lock_sha256[:16]} (§21.4)",
                    ),
                    externally_modified=governance.externally_modified,
                    requires_full_certification=governance.requires_full_certification,
                    certification_reason=governance.certification_reason,
                    provenance=governance.provenance,
                )
        if not governance.allowed:
            detail = "; ".join(governance.findings)
            receipt = self.publications.discard(
                self.staging_for(job_id), job_id=job_id, revision_id=spec.revision_id,
                parent_revision_id=spec.parent_revision_id,
                reason=f"extension governance refused the job: {detail}",
            )
            final = self.store.transition(
                job_id, JobState.PROTOCOL_ERROR, detail=detail,
                publication=receipt.to_dict(),
            )
            bundle = self._write_bundle(
                job_id, record=final, result=None, receipt=receipt,
                governance=governance, capture={},
                reason=f"extension governance refused the job: {detail}",
            )
            return JobOutcome(final, None, receipt, governance, usage, detail, bundle)

        # A cancellation can land between ``claim`` and here -- that window is
        # small but it is exactly the window an operator cancelling a job they
        # just submitted lands in. The store has already moved the job to
        # CANCELLING, and forcing RUNNING on top of it is an illegal move: it
        # used to raise out of run_job with the lease still held and the
        # staging tree still on disk, which is the opposite of §15.7's "safe
        # cancellation". Honour it here instead, on the ordinary discard path.
        record = self.store.begin_execution(job_id)
        if record.state is not JobState.RUNNING:
            receipt = self.publications.discard(
                self.staging_for(job_id), job_id=job_id, revision_id=spec.revision_id,
                parent_revision_id=spec.parent_revision_id,
                reason="cancelled before the worker was started",
            )
            final = self.store.transition(
                job_id, JobState.CANCELLED,
                detail="cancelled before the worker was started",
                publication=receipt.to_dict(),
            )
            self._cleanup_workspace(job_id)
            return JobOutcome(
                final, None, receipt, governance, usage,
                "cancelled before the worker was started", None,
            )
        cancellation = DurableCancellation(lambda: self.store.cancellation_requested(job_id))
        capture: dict = {}

        def relay(event) -> None:
            self.store.append_event(job_id, f"worker.{event.event}", dict(event.payload))
            # §15.7 lists progress as its own obligation. A worker signals it
            # with a ``progress`` event carrying a fraction; the manager turns
            # that into the durable "how far along" field a reader can poll
            # without parsing the event chain. A malformed or out-of-range
            # fraction is dropped, never fatal: a worker that miscounts its own
            # progress has not failed its job.
            if event.event == "progress":
                try:
                    self.store.report_progress(
                        job_id,
                        fraction=float(event.payload.get("fraction", 0.0)),
                        message=str(event.payload.get("message", "")),
                    )
                except (JobStoreError, TypeError, ValueError):
                    pass
            if on_event is not None:
                on_event(event)

        with _Heartbeat(self.store, job_id, self.heartbeat_seconds):
            result = self.supervisor.run(
                self._request(spec),
                source_root=Path(source_root or self.supervisor.workspace_root),
                cancellation=cancellation,
                on_event=relay,
                capture=capture,
            )
        usage = self.supervisor.last_usage
        self.store.append_event(job_id, "worker.captured", {
            "stdout_bytes": capture.get("stdout_total_bytes", 0),
            "stderr_bytes": capture.get("stderr_total_bytes", 0),
            "stdout_truncated": result.stdout_truncated,
            "stderr_truncated": result.stderr_truncated,
            "usage": capture.get("usage", {}),
            "containment": capture.get("containment", {}),
            "admission": capture.get("admission", {}),
        })

        staging = self.staging_for(job_id)
        if result.ok:
            declared = {
                item.path[len(PUBLICATION_SUBDIRECTORY) + 1:]: item.sha256
                for item in result.outputs
                if item.path.startswith(f"{PUBLICATION_SUBDIRECTORY}/")
            }
            provenance = dict(governance.provenance) | {
                "job_id": job_id,
                "operation": spec.operation,
                "actor": spec.actor,
                "worker_id": self.worker_id,
                "spec_sha256": spec.spec_sha256,
                "stdout_sha256": result.stdout_sha256,
                "stderr_sha256": result.stderr_sha256,
                "resource_usage": usage.to_dict(),
                "containment": capture.get("containment", {}),
            }
            try:
                receipt = self.publications.publish(
                    staging, job_id=job_id, revision_id=spec.revision_id,
                    parent_revision_id=spec.parent_revision_id,
                    declared_digests=declared, provenance=provenance,
                    validator=validator, advance_head=advance_head,
                )
            except Exception as exc:  # noqa: BLE001 - a publication fault is a job failure
                receipt = self.publications.discard(
                    staging, job_id=job_id, revision_id=spec.revision_id,
                    parent_revision_id=spec.parent_revision_id,
                    reason=f"publication failed: {exc}",
                )
            state = JobState.SUCCEEDED if receipt.published else JobState.FAILED
            detail = "" if receipt.published else "; ".join(receipt.findings)
        else:
            receipt = self.publications.discard(
                staging, job_id=job_id, revision_id=spec.revision_id,
                parent_revision_id=spec.parent_revision_id,
                reason=result.detail or f"worker state {result.state.value}",
            )
            state = state_from_worker(result.state)
            detail = result.detail

        final = self.store.transition(
            job_id, state, detail=detail,
            result=result.to_dict(), publication=receipt.to_dict(),
        )
        # Before the workspace dies (§15.7 temp-dir isolation), keep the
        # evidence that explains the failure. The event chain records that the
        # job failed; the bundle records what the worker said while failing.
        bundle = None
        if final.state is not JobState.SUCCEEDED:
            bundle = self._write_bundle(
                job_id, record=final, result=result, receipt=receipt,
                governance=governance, capture=capture,
                reason=detail or f"job ended in {final.state.value}",
            )
        self._cleanup_workspace(job_id)
        return JobOutcome(final, result, receipt, governance, usage, detail, bundle)

    def _write_bundle(
        self,
        job_id: str,
        *,
        record: JobRecord,
        result: WorkerResult | None,
        receipt: PublicationReceipt | None,
        governance: GovernanceDecision | None,
        capture: Mapping[str, Any],
        reason: str,
    ) -> BundleReceipt | None:
        """Best-effort diagnostic bundle. A bundle fault never fails a job."""
        try:
            return write_bundle(
                self.store.root, job_id,
                record=record.to_dict(),
                result=result.to_dict() if result else None,
                receipt=receipt.to_dict() if receipt else None,
                governance=governance.to_dict() if governance else None,
                capture=capture,
                events=self.store.events(job_id),
                events_verified=self.store.verify_events(job_id),
                reason=reason,
            )
        except Exception:  # noqa: BLE001 - diagnostics are never load-bearing
            return None

    def _cleanup_workspace(self, job_id: str) -> None:
        """§15.7 temporary-directory isolation: the scratch dies with the job.

        ``ignore_errors=True`` is not good enough on Windows. The supervisor
        drops write permission on staged inputs so a worker cannot rewrite the
        bytes its provenance digest describes, and ``DeleteFile`` refuses a
        file with ``FILE_ATTRIBUTE_READONLY`` set -- so a swallowed error would
        silently leave every job's input behind and the "temporary" directory
        would grow without bound. The retry handler restores write permission
        and tries once more, which is the only thing that actually removes it.
        """
        import shutil  # noqa: PLC0415 - only needed on the cleanup path
        import stat  # noqa: PLC0415

        workspace = self.workspace_for(job_id)
        if not workspace.exists():
            return
        if not self.approved.contains(workspace):
            raise JobManagerError(f"refusing to clean outside approved roots: {workspace}")
        # Refusing to delete the root itself is the same class of guard as the
        # approved-roots check: a job id that resolved to the workspace root
        # would take every other job's scratch with it.
        if workspace.resolve() == self.supervisor.workspace_root.resolve():
            raise JobManagerError("refusing to remove the workspace root itself")

        def _retry(function, path, _error) -> None:
            try:
                os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
                function(path)
            except OSError:
                # Cleanup is best effort by design: a workspace that cannot be
                # removed must not turn a recorded job outcome into a crash.
                pass

        # ``onexc`` replaced ``onerror`` in 3.12; support both without warnings.
        if sys.version_info >= (3, 12):
            shutil.rmtree(workspace, onexc=lambda fn, path, exc: _retry(fn, path, exc))
        else:  # pragma: no cover - older interpreters
            shutil.rmtree(workspace, onerror=_retry)

    # -- reporting ------------------------------------------------------

    def status(self) -> dict:
        body = {
            "format": "foamcad.worker-job-manager-status", "version": 1,
            "worker_id": self.worker_id,
            "profile": self.profile.value,
            "mode": self.mode.value,
            "certified_unattended": self.certified_unattended,
            "extension_lock_sha256": (
                self.extension_lock.lock_sha256 if self.extension_lock else ""
            ),
            "store": self.store.summary(),
            "resource_admission": (
                self.supervisor.resource_scheduler.diagnostics()
                if hasattr(self.supervisor, "resource_scheduler") else {}),
            "approved_roots": self.approved.to_dict(),
            "head": self.publications.head(),
            "revisions": list(self.publications.revision_ids()),
            "created_ns": time.time_ns(),
        }
        return body | {"status_sha256": digest_value(body)}
