# SPDX-License-Identifier: LGPL-2.1-or-later
"""OffloadService: snapshot -> supervised worker -> validate -> commit through the Facade.

Threading contract (the ownership definition, see REPORT.md):

* `submit`, `_finish` and everything that touches the FoamCAD document run on
  the *owner thread* (the Qt GUI thread in the app; the calling thread in
  headless tests). Nothing else touches the document.
* The launcher runs on a private background thread per job. It only moves files
  and supervises a process; it never sees a document.
* `cancel` and `wait` are thread-safe and may be called from any thread.
* A worker never writes to the live document. Its only product is a directory;
  the commit step decides whether that directory becomes a revision.

The job lifecycle here (`JobState`) is separate from the command lifecycle
(`facade.envelope.LifecycleState`): the commit is an ordinary `Facade`
execution and its terminal state is recorded as `JobRecord.command_status`.
"""

from __future__ import annotations

import collections
import dataclasses
import hashlib
import json
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from ..cad import offload_tasks as tasks
from ..compute import budget
from ..cad import offload_batch
from ..cad.offload_result import PrecomputedResult, read_healed
from .states import JobOutcome, JobRecord, JobState


@dataclass
class LaunchRequest:
    job_id: str
    staging_dir: str
    expected_outputs: tuple
    wall_seconds: float = 3600.0
    memory_bytes: int = 8 * 1024 ** 3


@dataclass
class LaunchOutcome:
    #: succeeded | failed | cancelled | crashed | timed_out | refused
    status: str
    detail: str = ""
    workspace: str = ""
    returncode: int | None = None
    usage: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)
    #: A crash worth one more attempt (a transient death), as opposed to a resource limit the
    #: same inputs would hit again.
    retryable: bool = True


class Launcher(Protocol):
    """Host-provided process supervision (Host/offload_launcher.py). Never imported by foamcad."""

    def staging_dir(self, job_id: str) -> str: ...

    def run(self, request: LaunchRequest, cancel: threading.Event) -> LaunchOutcome: ...

    def cleanup(self, job_id: str) -> None: ...


Poster = Callable[[Callable[[], None]], None]


#: Memory admitted per staged byte (BREP in memory plus intermediates) on top of a base that follows the core
#: budget (`foamcad.compute.budget.memory_base`: 1.5 GiB per budgeted core, at least 4 GiB). The base is
#: generous because the cap is a runaway guard, not a budget: the ring perforation Boolean needs ~12 GiB
#: (BUG-371), and OCCT returns a null shape, not an error, when an allocation fails near the cap. The ceiling
#: is a share of physical memory (`worker_memory_ceiling`); the launcher reports hitting the cap as a memory
#: limit refusal, never as "Null shape".
MEMORY_PER_STAGED_BYTE = budget.PER_STAGED_BYTE
#: `_stale_reason`'s marker for operands only a face-sampling comparison can judge (BUG-2189 remainder).
_JUDGE = object()


def estimate_memory(staged_bytes: int, ceiling: int, base: int | None = None) -> int:
    base = budget.memory_base() if base is None else base
    return int(min(ceiling, base + MEMORY_PER_STAGED_BYTE * staged_bytes))


class _DocumentGone(tasks.OffloadRefused):
    """A queued job's document was closed or replaced before its turn."""


def _file_digest(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class OffloadService:
    """One service per document. At most `max_running` jobs compute at once (1 under the default
    "revision" stale policy, where a second concurrent job would always be rejected after the first
    committed); the rest wait in a bounded priority queue and are snapshotted when they are admitted,
    so a queued job runs against the document as it is then, not as it was when it was asked for."""

    def __init__(self, facade, launcher: Launcher, post: Poster, *, stale_policy: str = "revision",
                 wall_seconds: float = 3600.0, memory_bytes: int | None = None,
                 max_running: int | None = None, max_queued: int = 16, max_attempts: int = 2,
                 retention: int = 200):
        if stale_policy not in ("revision", "inputs"):
            raise ValueError("stale_policy is 'revision' (default, conservative) or 'inputs'")
        self.facade = facade
        self.launcher = launcher
        self._post = post
        self.stale_policy = stale_policy
        self.wall_seconds = wall_seconds
        self.max_running = max_running if max_running is not None else (1 if stale_policy == "revision" else 2)
        # the per-worker ceiling: a share of physical memory, divided by the jobs that may run together
        self.memory_bytes = memory_bytes if memory_bytes is not None else budget.worker_memory_ceiling(self.max_running)
        self.max_queued = max_queued
        self.max_attempts = max(1, max_attempts)
        self.retention = retention
        #: BUG-2462: a worker result the stock handler must repair is recomputed in process only when the operands are
        #: under this face count (the size `auto_wanted` offloads at); larger ones go to the scheduler's worker route.
        self.fallback_inline_faces = tasks.AUTO_MIN_FACES
        self._jobs: dict[str, JobRecord] = {}
        self._commands: dict[str, Any] = {}
        self._retained: collections.OrderedDict = collections.OrderedDict()  # finished job -> command (retry)
        self._cancels: dict[str, threading.Event] = {}
        self._queue: list = []      # (-priority, seq, job_id) while waiting for a slot
        self._running: set = set()  # admitted job ids
        self._batches: dict = {}    # batch job id -> staging record
        self._seq = 0
        self._pumping = False
        self._closing = False       # shutdown() was called: nothing new is admitted
        self._threads: dict = {}    # job id -> its supervision thread (joined by shutdown)
        self._preloaded: dict = {}  # job id -> (payload, PrecomputedResult) read on the supervising thread
        self._lock = threading.Lock()
        self._listeners: list[Callable[[JobRecord], None]] = []
        #: BUG-4560: finished jobs' staging/worker directories are removed here, off the owner thread (a 5 MB BREP
        #: workspace took ~15 s to delete under disk load, inside the commit's owner turn); joined by `shutdown`.
        self._discard_queue: queue.Queue = queue.Queue()
        self._discarder: threading.Thread | None = None
        #: P2 hook: a `foamcad.replica.ReplicaMaster` for this document, set by the host. When present (and
        #: FOAMCAD_EXECUTION is not "inline") each job first brings the replicas in step with a change set.
        #: The operand snapshot below is still staged: it is the fallback, and the one-shot worker reads it.
        self.replica_master = None
        self.replica_errors: list = []

    # -- observation -------------------------------------------------------
    def add_listener(self, callback: Callable[[JobRecord], None]) -> None:
        self._listeners.append(callback)

    def get(self, job_id: str) -> JobRecord:
        return self._jobs[job_id]

    def jobs(self) -> list:
        with self._lock:
            return list(self._jobs.values())

    def active(self) -> list:
        return [j for j in self.jobs() if j.state is not JobState.FINISHED]

    def wait(self, job_id: str, timeout: float | None = None) -> JobRecord:
        """Block the *calling* thread (never the owner thread) until the job is finished."""
        job = self._jobs[job_id]
        job.done.wait(timeout)
        return job

    def _notify(self, job: JobRecord) -> None:
        for callback in list(self._listeners):
            try:
                callback(job)
            except Exception:  # noqa: BLE001 - a UI listener cannot break the job table
                pass

    # -- submit (owner thread) ------------------------------------------------
    def _uid(self) -> str:
        try:
            return str(self.facade.document.Uid)
        except Exception:  # noqa: BLE001
            return ""

    def submit(self, command, priority: int = 0, *, parent: str | None = None,
               step: str | None = None) -> JobRecord:
        """Queue the command for a worker. Raises `tasks.OffloadRefused` when it cannot be offloaded
        (the caller then runs it synchronously). A free slot starts it before this returns."""
        if self._closing:
            raise tasks.OffloadRefused("the application is closing")
        began = time.perf_counter()
        document = self.facade.document
        if document is None:
            raise tasks.OffloadRefused("no document")
        task = tasks.describe(document, command)
        described = time.perf_counter() - began
        if str(command.expected_revision) != str(self.facade.head):
            raise tasks.OffloadRefused(
                f"the document moved on (expected {command.expected_revision}, head {self.facade.head})")
        job_id = "job-" + uuid.uuid4().hex[:12]
        job = JobRecord(job_id, command.command_id, str(command.expected_revision), self._uid(), {},
                        priority=priority, parent=parent, step=step)
        job.timings["submit_describe_s"] = described  # BUG-2593: owner-thread time, split per step
        with self._lock:
            immediate = len(self._running) < self.max_running and not self._queue
            if not immediate and len(self._queue) >= self.max_queued:
                raise tasks.OffloadRefused(f"the offload queue is full ({self.max_queued} jobs waiting)")
            self._jobs[job_id] = job
            self._commands[job_id] = (command, task)
            self._cancels[job_id] = threading.Event()
            if immediate:
                self._running.add(job_id)
            else:
                self._seq += 1
                self._queue.append((-priority, self._seq, job_id))
                self._queue.sort()
        if immediate:
            try:
                self._start(job, strict=True)
            except tasks.OffloadRefused:
                self._forget(job_id)
                raise
        else:
            self._notify(job)
        job.timings["submit_s"] = time.perf_counter() - began
        return job

    def _forget(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)
            self._commands.pop(job_id, None)
            self._cancels.pop(job_id, None)
            self._running.discard(job_id)

    def _pump(self) -> None:
        """Owner thread: admit queued jobs while slots are free."""
        if self._pumping:
            return
        self._pumping = True
        try:
            while True:
                with self._lock:
                    if self._closing or not self._queue or len(self._running) >= self.max_running:
                        return
                    _p, _s, job_id = self._queue.pop(0)
                    job = self._jobs[job_id]
                    self._running.add(job_id)
                self._start(job, strict=False)
        finally:
            self._pumping = False

    def _start(self, job: JobRecord, strict: bool) -> None:
        """Snapshot the operands against the document as it is now and launch the worker.
        `strict` raises `OffloadRefused` to the submitter; a queued job fails instead."""
        started = time.perf_counter()
        command, task = self._commands[job.job_id]
        staging = None
        try:
            document = self.facade.document
            if document is None:
                raise tasks.OffloadRefused("no document")
            if not strict and self._uid() != job.document_uid:
                raise _DocumentGone("the document was closed or replaced while the job waited")
            if not strict:  # queued while others ran: re-base on the document as it is now
                command = dataclasses.replace(command, expected_revision=self.facade.head)
                task = tasks.describe(document, command)
                self._commands[job.job_id] = (command, task)
                job.base_revision = str(command.expected_revision)
            self._sync_replicas(job)
            staging = self.launcher.staging_dir(job.job_id)
            os.makedirs(staging, exist_ok=True)
            per_operand = tasks.write_snapshot(document, task, staging)
        except tasks.OffloadRefused as exc:
            if strict:
                raise
            if isinstance(exc, _DocumentGone):
                self._fail_unstarted(job, str(exc), JobOutcome.DOCUMENT_GONE)
            else:
                self._fail_unstarted(job, f"not offloadable when its turn came: {exc}")
            return
        except ReferenceError:  # the document was deleted under a queued job
            if strict:
                raise tasks.OffloadRefused("the document was closed")
            self._fail_unstarted(job, "the document was closed while the job waited", JobOutcome.DOCUMENT_GONE)
            return
        except OSError as exc:  # out of disk, staging path unusable
            if staging is not None:
                try:
                    self.launcher.cleanup(job.job_id)
                except Exception:  # noqa: BLE001
                    pass
            if strict:
                raise tasks.OffloadRefused(f"cannot stage the operands: {exc}") from exc
            self._fail_unstarted(job, f"cannot stage the operands: {exc}")
            return
        names = [task.base, *task.tools]
        job.declared_inputs = tasks.operand_signature(document, names)
        job.declared_shapes = tasks.operand_shapes(document, names)
        job.document_uid = self._uid()
        job.timings["queue_s"] = time.monotonic() - job.created
        job.timings["snapshot_s"] = time.perf_counter() - started
        job.timings["snapshot_serialise_s"] = sum(per_operand.values())
        staged = 0
        try:
            staged = sum(entry.stat().st_size for entry in os.scandir(staging) if entry.is_file())
        except OSError:
            pass
        job.timings["staged_bytes"] = float(staged)
        launching = time.perf_counter()
        request = LaunchRequest(job.job_id, staging, tasks.OUTPUTS, self.wall_seconds,
                                estimate_memory(staged, self.memory_bytes))
        thread = threading.Thread(target=self._supervise, args=(job, request, self._cancels[job.job_id], task),
                                  daemon=True, name=f"FoamCAD-offload-{job.job_id}")
        self._threads[job.job_id] = thread
        thread.start()
        self._notify(job)
        job.timings["launch_s"] = time.perf_counter() - launching

    def _sync_replicas(self, job: JobRecord) -> None:
        """Owner thread: send the replicas the change sets since their last sync (P2). Never fatal: any failure
        is recorded and the job runs from the operand snapshot, exactly as without replicas."""
        master = self.replica_master
        if master is None or os.environ.get("FOAMCAD_EXECUTION", "") == "inline":
            return
        started = time.perf_counter()
        try:
            results = master.sync()
            job.timings["replica_sync_bytes"] = float(sum(r.payload_bytes for r in results))
            job.timings["replica_resyncs"] = float(sum(1 for r in results if r.kind == "snapshot"))
        except Exception as exc:  # noqa: BLE001 - the snapshot path still works
            job.timings["replica_sync_failed"] = 1.0
            self.replica_errors.append(f"{job.job_id}: replica sync failed, using the operand snapshot: {type(exc).__name__}: {exc}")
        job.timings["replica_sync_s"] = time.perf_counter() - started

    def _fail_unstarted(self, job: JobRecord, detail: str, outcome: JobOutcome = JobOutcome.FAILED) -> None:
        command, _task = self._commands.pop(job.job_id, (None, None))
        self._retain(job.job_id, command)
        self._end(job, outcome, detail)

    # -- background half --------------------------------------------------------
    def _stage_digests(self, job: JobRecord, request: LaunchRequest, task) -> None:
        """sha256 of every staged operand file, off the owner thread. The worker must attest the same digests."""
        started = time.perf_counter()
        try:
            job.staged_digest = {name: _file_digest(os.path.join(request.staging_dir, relative))
                                 for name, relative in task.inputs.items()}
        except OSError:
            job.staged_digest = None
        job.timings["stage_digest_s"] = time.perf_counter() - started

    def _supervise(self, job: JobRecord, request: LaunchRequest, cancel: threading.Event, task=None) -> None:
        began = time.perf_counter()
        history = []
        try:
            with self._lock:
                if job.state is JobState.QUEUED:
                    job.state = JobState.RUNNING
            self._notify(job)
            if task is not None and not cancel.is_set():
                self._stage_digests(job, request, task)
            while True:
                if cancel.is_set():
                    outcome = LaunchOutcome("cancelled", "cancelled before a worker started")
                    break
                job.attempts += 1
                try:
                    outcome = self.launcher.run(request, cancel)
                except Exception as exc:  # noqa: BLE001 - a launcher bug must end the job, not hang it
                    outcome = LaunchOutcome("failed", f"launcher error: {type(exc).__name__}: {exc}")
                if (outcome.status == "crashed" and outcome.retryable and not cancel.is_set()
                        and job.attempts < self.max_attempts):
                    history.append(outcome.detail or "crashed")
                    discard = getattr(self.launcher, "discard_workspace", None)
                    if discard is not None:
                        discard(job.job_id)
                    continue
                break
        except Exception as exc:  # noqa: BLE001
            outcome = LaunchOutcome("failed", f"supervision error: {type(exc).__name__}: {exc}")
        job.timings["worker_total_s"] = time.perf_counter() - began
        if job.cancel_requested_at is not None and "cancel_stop_s" not in job.timings:
            # the worker is gone (terminated by the launcher, or it had already finished): time from the request
            job.timings["cancel_stop_s"] = max(0.0, time.monotonic() - job.cancel_requested_at)
        job.worker = {"status": outcome.status, "returncode": outcome.returncode, "usage": outcome.usage,
                      **({"earlier_attempts": history} if history else {}),
                      **{f"host_{k}": v for k, v in outcome.timings.items()}}
        if outcome.status == "succeeded" and task is not None and not cancel.is_set():
            preloaded = self._preload(job, outcome, task)
            if preloaded is not None:
                self._preloaded[job.job_id] = preloaded
        self._post(lambda: self._finish(job, outcome))

    def _preload(self, job: JobRecord, launch: LaunchOutcome, task):
        """Supervising thread: read the worker's result and healed-operand BREPs here, so the owner thread receives
        loaded shapes (3A: 0.08-0.09 s + 0.07-0.17 s of the pavilion Cut's largest owner slice). (payload, pre) or
        None, in which case the owner reads them as before (and reports any error itself).

        Safe across threads: every shape read here is new (`importBinary` of a file in the job's own workspace),
        no document object is touched, and until the post below hands them over this thread is their only holder;
        afterwards only the owner reads them (the post is the hand-over). Nothing is written to a shared memo here:
        the healed operand's volume is remembered when the owner takes it (`healed_operand`)."""
        started = time.perf_counter()
        try:
            with open(os.path.join(launch.workspace, tasks.RESULT_FILE), encoding="utf-8") as handle:
                payload = json.load(handle)
            if not payload.get("ok"):
                return None
            pre = PrecomputedResult(launch.workspace, task, payload)
            if not pre.usable()[0]:
                return None
            pre.load()
            healed = {name: read_healed(launch.workspace, name, entry)
                      for name, entry in (payload.get("healed") or {}).items() if entry}
        except Exception:  # noqa: BLE001 - the owner repeats the read and reports what fails
            return None
        if healed:
            read = pre.healed_operand

            def healed_operand(name):
                if name not in healed:
                    return read(name)
                shape, entry = healed.pop(name)
                if entry.get("volume_mm3") is not None:  # owner thread: the commit's signature reads the memo
                    from ..cad import shape_memo  # noqa: PLC0415

                    shape_memo.remember_volume(shape, float(entry["volume_mm3"]))
                return shape, entry

            pre.healed_operand = healed_operand
        job.timings["preload_s"] = time.perf_counter() - started
        return payload, pre

    # -- cancel (any thread) ------------------------------------------------------
    def cancel(self, job_id: str, reason: str = "", outcome: JobOutcome | None = None) -> JobRecord:
        """Request cancellation. Before commit the result is discarded and nothing is applied; a job
        already finished (committed or not) is returned unchanged -- undo is a separate action.

        Acknowledge, stop and discard are timed separately: `cancel_ack_s` (the request is recorded and the
        listeners told), `cancel_stop_s` (request until the worker is gone), `cancel_discard_s` (removing its
        directories). `reason` / `outcome` say why (application or document closing) and how the job ends."""
        asked = time.monotonic()
        job = self._jobs[job_id]
        if job.children:
            return self._cancel_batch(job, reason, outcome)
        with self._lock:
            if job.state is JobState.FINISHED:
                return job
            queued = any(entry[2] == job_id for entry in self._queue)
            if queued:
                self._queue = [entry for entry in self._queue if entry[2] != job_id]
            if job.cancel_requested_at is None:
                job.cancel_requested_at = asked
                job.cancel_reason, job.cancel_outcome = reason, outcome
            job.state = JobState.CANCELLING
        self._cancels[job_id].set()
        if queued:  # no worker exists: finish it on the owner thread
            job.timings["cancel_stop_s"] = 0.0
            self._post(lambda: self._cancel_queued(job))
        self._notify(job)
        job.timings.setdefault("cancel_ack_s", time.monotonic() - asked)
        return job

    @staticmethod
    def _cancelled_outcome(job: JobRecord) -> tuple:
        if job.cancel_outcome is JobOutcome.DOCUMENT_GONE:
            return JobOutcome.DOCUMENT_GONE, "the document was closed while computing; nothing was applied"
        suffix = f" ({job.cancel_reason})" if job.cancel_reason else ""
        return JobOutcome.CANCELLED, f"cancelled{suffix}; nothing was applied"

    def _cancel_queued(self, job: JobRecord) -> None:
        if job.state is JobState.FINISHED:  # shutdown() already ended it
            return
        command, _task = self._commands.pop(job.job_id, (None, None))
        self._retain(job.job_id, command)
        outcome, detail = self._cancelled_outcome(job)
        self._end(job, outcome, detail.replace("cancelled", "cancelled while queued", 1)
                  if outcome is JobOutcome.CANCELLED else detail)

    def cancel_all(self, reason: str, outcome: JobOutcome | None = None) -> list:
        """Ask every unfinished top-level job to cancel (any thread). A batch cancels its own children."""
        with self._lock:
            ids = [j.job_id for j in self._jobs.values() if j.state is not JobState.FINISHED and not j.parent]
        asked = []
        for job_id in ids:
            if job_id in self._jobs:
                asked.append(self.cancel(job_id, reason, outcome))
        return asked

    def shutdown(self, timeout: float = 30.0, reason: str = "application closing") -> dict:
        """Owner thread, at application quit: cancel everything, wait for the supervised workers to go away and
        end every job here, because the posted completions never run once the event loop is gone.

        Nothing is committed and nothing new is admitted. A worker that has not gone away within `timeout` is
        listed in `unfinished` and left to its supervisor; it is never force-killed from here."""
        started = time.monotonic()
        self._closing = True
        asked = self.cancel_all(reason)
        deadline = started + max(0.0, timeout)
        for thread in list(self._threads.values()):
            thread.join(max(0.0, deadline - time.monotonic()))
        unfinished = []
        for job in [j for j in self.jobs() if j.state is not JobState.FINISHED]:
            thread = self._threads.get(job.job_id)
            if thread is not None and thread.is_alive():
                unfinished.append(job.job_id)
                continue
            if job.cancel_requested_at is None:
                job.cancel_requested_at = time.monotonic()
                job.cancel_reason = reason
            self._commands.pop(job.job_id, None)
            self._end(job, *self._cancelled_outcome(job))
        cancelled = [j for j in asked if j.outcome in (JobOutcome.CANCELLED, JobOutcome.DOCUMENT_GONE)]
        discarded = self.flush_discards(max(0.0, deadline - time.monotonic()))  # BUG-4560: directories gone too
        report = {"jobs": len(asked), "cancelled": len(cancelled), "unfinished": unfinished,
                  "discarded": discarded, "seconds": round(time.monotonic() - started, 4)}
        for key in ("ack", "stop", "discard"):
            values = [j.timings.get(f"cancel_{key}_s", 0.0) for j in asked]
            report[f"{key}_s"] = round(max(values), 4) if values else 0.0
        return report

    def retry(self, job_id: str) -> JobRecord:
        """Run a finished, uncommitted job's command again against the document as it is now
        (new job id, `retry_of` set). Raises ValueError for a job that applied its result or is still running."""
        job = self._jobs[job_id]
        if job.state is not JobState.FINISHED or job.outcome in (JobOutcome.COMMITTED, JobOutcome.FELL_BACK):
            detail = job.state.value + ("/" + job.outcome.value if job.outcome else "")
            raise ValueError(f"job {job_id} is {detail}; only an unapplied finished job can be retried")
        command = self._retained.get(job_id)
        if command is None:
            raise ValueError(f"job {job_id}: the command is no longer retained")
        again = dataclasses.replace(command, expected_revision=self.facade.head, idempotency_key=uuid.uuid4().hex)
        new = self.submit(again, priority=job.priority)
        new.retry_of = job_id
        return new

    def status(self) -> dict:
        """What is queued and running, readable from any thread without touching the document."""
        with self._lock:
            return {"max_running": self.max_running, "max_queued": self.max_queued,
                    "running": sorted(self._running), "queued": [entry[2] for entry in self._queue],
                    "jobs": [j.to_dict() for j in list(self._jobs.values())[-50:]]}

    # -- commit (owner thread) -------------------------------------------------------
    def _retain(self, job_id: str, command) -> None:
        if command is None:
            return
        self._retained[job_id] = command
        while len(self._retained) > self.retention:
            self._retained.popitem(last=False)

    def _end(self, job: JobRecord, outcome: JobOutcome, detail: str = "", cleanup: bool = True) -> JobRecord:
        job.outcome, job.state, job.detail = outcome, JobState.FINISHED, detail
        job.timings["total_s"] = time.monotonic() - job.created
        cancelled = job.cancel_requested_at is not None
        if cancelled:
            job.timings["cancel_latency_s"] = time.monotonic() - job.cancel_requested_at
            job.timings.setdefault("cancel_ack_s", 0.0)
            job.timings.setdefault("cancel_stop_s", 0.0)  # no worker was left to stop
        if cleanup:
            discarding = time.perf_counter()
            self._cleanup(job.job_id)
            if cancelled:
                job.timings["cancel_discard_s"] = time.perf_counter() - discarding
        elif cancelled:
            job.timings["cancel_discard_s"] = 0.0
        self._threads.pop(job.job_id, None)
        with self._lock:
            self._running.discard(job.job_id)
            finished = [k for k, v in self._jobs.items() if v.state is JobState.FINISHED]
            for key in finished[:max(0, len(finished) - self.retention)]:
                self._jobs.pop(key, None)
                self._cancels.pop(key, None)
        job.done.set()
        self._notify(job)
        self._pump()
        if job.parent:
            self._child_done(job)
        return job

    def _stale_reason(self, job: JobRecord, task, judged: dict | None = None) -> tuple | None:
        """Why the worker's result is stale (None: it is not). BUG-2189 remainder: an operand whose TShape was rebuilt
        can only be judged by sampling every face (1.6-1.9 s on the pavilion), which must not run in this (owner) turn:
        such names come back as `(_JUDGE, [(name, before, after, signature)])` for `_judge_content` to compare on a
        thread; `judged` holds its verdicts, keyed by name, valid only while the operand's signature is unchanged."""
        try:
            document = self.facade.document
            if document is None or self._uid() != job.document_uid:
                return JobOutcome.DOCUMENT_GONE, "the document was closed or replaced while computing"
            if self.stale_policy == "revision" and str(self.facade.head) != job.base_revision:
                return (JobOutcome.STALE_REVISION, f"the document changed while computing "
                        f"(revision {job.base_revision} -> {self.facade.head})")
            now = tasks.operand_signature(document, [task.base, *task.tools])
        except ReferenceError:
            return JobOutcome.DOCUMENT_GONE, "the document was closed while computing"
        changed = sorted(name for name, value in now.items() if value != job.declared_inputs.get(name))
        if changed:
            # BUG-2189: a re-assigned operand has a new hashCode; stale only when its geometry or placement changed.
            try:
                current = tasks.operand_shapes(document, changed)
            except ReferenceError:
                return JobOutcome.DOCUMENT_GONE, "the document was closed while computing"
            judged, unsure, still = judged or {}, [], []
            for name in changed:
                before, after = job.declared_shapes.get(name), current.get(name)
                if name in judged and judged[name][0] == now[name]:
                    same = judged[name][1]                      # compared off-thread, and not edited since
                elif tasks.quick_same(before, after) is not None:
                    same = tasks.same_content(before, after)    # O(1): a missing shape or the same wrapping
                else:
                    unsure.append((name, before, after, now[name]))
                    continue
                if not same:
                    still.append(name)
            if unsure and not still:                            # one operand already changed: stale, no need to look
                return _JUDGE, unsure
            changed = still
        if changed:
            return JobOutcome.STALE_INPUT, f"operand(s) changed while computing: {', '.join(changed)}"
        return None

    def _attestation_problem(self, job: JobRecord, task, payload: dict) -> str:
        """Why a worker's result cannot be trusted to answer *this* staged task ("" = it can)."""
        if payload.get("operation") != task.type_id:
            return f"it is a {payload.get('operation')!r} result for a {task.type_id!r} task"
        if bool(payload.get("refine")) != bool(task.refine):
            return "it was computed with a different refine setting"
        if "merge_gap_mm" in payload and abs(float(payload["merge_gap_mm"]) - task.merge_gap_mm) > 1e-12:
            return "it was computed with a different merge gap"
        attested = payload.get("input_sha256")
        if not isinstance(attested, dict):
            return "it does not attest the operands it was computed from"
        if job.staged_digest is None:
            return "the staged operands could not be verified"
        if attested != job.staged_digest:
            names = sorted(str(k) for k in set(attested) | set(job.staged_digest)
                           if attested.get(k) != job.staged_digest.get(k))
            return f"its operand digests differ from the staged ones ({', '.join(names)})"
        return ""

    def _judge_content(self, job: JobRecord, launch: LaunchOutcome, unsure: list, judged: dict | None) -> None:
        """BUG-2189 remainder: compare rebuilt operands on a thread, then finish again on the owner thread with the
        verdicts. The shapes are the job's own handles (immutable TShapes), so nothing reads the document there; each
        Part call is a short GIL hold (one list of faces/edges, one valueAt), so the owner's turns keep running."""
        verdicts = dict(judged or {})

        def compare():
            for name, before, after, signature in unsure:
                verdicts[name] = (signature, tasks.same_content(before, after))
            self._post(lambda: self._finish(job, launch, verdicts))

        job.timings["content_judged_off_thread"] = job.timings.get("content_judged_off_thread", 0.0) + 1.0
        thread = threading.Thread(target=compare, name=f"offload-judge-{job.job_id}", daemon=True)
        self._threads[job.job_id] = thread
        thread.start()

    def _finish(self, job: JobRecord, launch: LaunchOutcome, judged: dict | None = None) -> None:
        preloaded = self._preloaded.pop(job.job_id, None)
        if job.state is JobState.FINISHED:  # shutdown() or a document close ended it; a late post is harmless
            self._commands.pop(job.job_id, None)
            return
        command, task = self._commands.pop(job.job_id)
        self._retain(job.job_id, command)
        if self._cancels[job.job_id].is_set() or launch.status == "cancelled":
            self._end(job, *self._cancelled_outcome(job))
            return
        if launch.status == "crashed":
            self._end(job, JobOutcome.CRASHED,
                      launch.detail or "the worker process died; the previous revision is kept")
            return
        if launch.status == "timed_out":
            self._end(job, JobOutcome.TIMED_OUT, launch.detail)
            return
        if launch.status != "succeeded":
            self._end(job, JobOutcome.FAILED, launch.detail or launch.status)
            return
        started = time.perf_counter()
        try:
            if preloaded is not None:
                payload = preloaded[0]
            else:
                with open(os.path.join(launch.workspace, tasks.RESULT_FILE), encoding="utf-8") as handle:
                    payload = json.load(handle)
        except (OSError, ValueError) as exc:
            self._end(job, JobOutcome.FAILED, f"unreadable worker result: {exc}")
            return
        job.timings["collect_s"] = time.perf_counter() - started
        job.worker["compute"] = payload.get("timings", {})
        # BUG-370 / BUG-2346: a no-solid or failed-blend result passes on to `usable()` below, which ends the job with
        # the worker's text; it is no longer recomputed in-process on the owner thread.
        if not payload.get("ok") and payload.get("error_kind") == "direct_refused":
            # BUG-2181: the pull's own refusal (distance too large, pull consumes the solid...); nothing applied
            self._end(job, JobOutcome.COMMAND_REFUSED, f"{command.command_id}: {payload.get('error')}")
            return
        if not payload.get("ok") and payload.get("error_kind") not in ("no_solids", "blend_failed"):
            self._end(job, JobOutcome.FAILED, payload.get("error") or "the worker reported no result")
            return
        if payload.get("ok"):
            problem = self._attestation_problem(job, task, payload)
            if problem:
                self._end(job, JobOutcome.FAILED, "the worker's result failed attestation (operand/task "
                                                  f"signature): {problem}; nothing was applied")
                return
        stale = self._stale_reason(job, task, judged)
        if stale is not None and stale[0] is _JUDGE:
            self._commands[job.job_id] = (command, task)      # finished again, from the top, with the verdicts
            if preloaded is not None:
                self._preloaded[job.job_id] = preloaded
            self._judge_content(job, launch, stale[1], judged)
            return
        if stale is not None:
            self._end(job, *stale)
            return
        if job.parent:
            self._child_computed(job, launch, task, payload)
            return
        if self.stale_policy == "inputs" and str(self.facade.head) != job.base_revision:
            # Concurrent computation, serialised commits: every declared operand still matches what
            # the worker computed on, so the result is committed against the current head.
            command = dataclasses.replace(command, expected_revision=self.facade.head)
            job.timings["rebased_commit"] = 1.0
        pre = preloaded[1] if preloaded is not None else PrecomputedResult(launch.workspace, task, payload)
        usable, why = pre.usable()
        if not usable and not payload.get("ok"):
            # BUG-370 / BUG-2346: the operation's own refusal (no solids, a blend OCCT refused) is what the stock
            # handler would say too; it ends with the worker's text and nothing is recomputed
            self._end(job, JobOutcome.COMMAND_REFUSED, f"{command.command_id}: the worker's result is not usable: "
                                                       f"{why}; nothing was applied")
            return
        if not usable:
            self._fall_back(job, command, why)
            return
        started = time.perf_counter()
        try:
            if pre.shape is None:   # read on the supervising thread when it could be (`_preload`)
                pre.load()
            job.timings["load_s"] = time.perf_counter() - started
            started = time.perf_counter()
            result = self.facade.execute_precomputed(command, pre)
        except Exception as exc:  # noqa: BLE001
            self._end(job, JobOutcome.COMMAND_REFUSED, f"{type(exc).__name__}: {exc}")
            return
        job.timings["commit_s"] = time.perf_counter() - started
        job.timings.update({f"pre_{k}": v for k, v in pre.timings.items()})
        job.command_status = result.status.value
        job.result = result
        if result.status.value in ("COMMITTED", "REQUIRES_REVIEW"):
            self._end(job, JobOutcome.COMMITTED, result.message)
        else:
            self._end(job, JobOutcome.COMMAND_REFUSED, result.message)

    def _fall_back(self, job: JobRecord, command, why: str) -> None:
        """BUG-2462: the worker's copy failed a check the stock handler repairs (invalid, inside-out, slivers, refine
        overrun, a broken invariant). An operation that succeeds in process is not refused for that, and the repair
        is not a long Boolean on the GUI thread either (BUG-2185/2346): operands under `fallback_inline_faces` run the
        stock handler here; larger ones are handed to the scheduler's worker route (the whole command, repair paths
        included, on a pool worker); with no worker route they are refused and nothing is applied."""
        head = f"{command.command_id}: the worker's result was not used ({why})"
        if not tasks.auto_wanted(self.facade.document, command, min_faces=self.fallback_inline_faces):
            try:
                result = self.facade.execute(command)
            except Exception as exc:  # noqa: BLE001
                self._end(job, JobOutcome.COMMAND_REFUSED, f"{head}; the stock handler failed: {type(exc).__name__}: {exc}")
                return
            self._fell_back(job, result, f"{head}; recomputed in process with the stock handler "
                                         f"(operands under {self.fallback_inline_faces} faces)")
            return
        if getattr(self.facade, "scheduler", None) is None:
            self._end(job, JobOutcome.COMMAND_REFUSED, f"{head}; the operands are too large to repair on this thread and "
                                                       "no worker route is attached; nothing was applied")
            return
        job.timings["fallback_routed"] = 1.0
        rerun = dataclasses.replace(command, expected_revision=self.facade.head)
        self.facade.submit(rerun, then=lambda result: self._fell_back(
            job, result, f"{head}; recomputed with the stock handler on a worker"))

    def _fell_back(self, job: JobRecord, result, detail: str) -> None:
        job.command_status = result.status.value
        job.result = result
        if result.status.value in ("COMMITTED", "REQUIRES_REVIEW"):
            self._end(job, JobOutcome.FELL_BACK, detail)
        else:
            self._end(job, JobOutcome.COMMAND_REFUSED, f"{detail}: {result.message}")

    # -- staged batches ----------------------------------------------------------
    def _cleanup(self, job_id: str) -> None:
        """Owner thread: hand the job's directories to the discard thread (BUG-4560); never deletes here."""
        with self._lock:   # with the idle check in `_discard_loop`: a handed-over id always has a thread
            self._discard_queue.put(job_id)
            if self._discarder is None:
                self._discarder = threading.Thread(target=self._discard_loop, daemon=True,
                                                   name="FoamCAD-offload-discard")
                self._discarder.start()

    def _discard_loop(self) -> None:
        while True:
            try:
                job_id = self._discard_queue.get(timeout=5.0)
            except queue.Empty:
                with self._lock:   # idle: end; `_cleanup` starts a new one when work arrives
                    if self._discard_queue.empty():
                        self._discarder = None
                        return
                continue
            try:
                self.launcher.cleanup(job_id)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._discard_queue.task_done()

    def flush_discards(self, timeout: float = 30.0) -> bool:
        """Wait (any thread but the discard thread) until every handed-over directory is removed; True if done."""
        deadline = time.monotonic() + max(0.0, timeout)
        while self._discard_queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def submit_batch(self, command, priority: int = 0) -> JobRecord:
        """Offload the independent Boolean steps of a CAD.BATCH, then commit the whole batch once.

        Each such step is an ordinary child job (queue, admission, retry, cancel all apply). When every
        child has finished the batch runs on the owner thread as one command -- one revision, one undo
        step, whole-batch rollback -- installing each computed child's shape in place of computing it.
        A child that failed or crashed ends the batch with its reason (BUG-2346); a step that never qualified
        for a worker runs inside the batch command as before.
        Raises `OffloadRefused` when no step qualifies."""
        if self._closing:
            raise tasks.OffloadRefused("the application is closing")
        document = self.facade.document
        if document is None:
            raise tasks.OffloadRefused("no document")
        children = offload_batch.plan_batch(document, command, self.facade)
        if str(command.expected_revision) != str(self.facade.head):
            raise tasks.OffloadRefused(
                f"the document moved on (expected {command.expected_revision}, head {self.facade.head})")
        job_id = "job-" + uuid.uuid4().hex[:12]
        batch = JobRecord(job_id, command.command_id, str(command.expected_revision), self._uid(), {},
                          priority=priority)
        batch.state = JobState.RUNNING
        record = {"command": command, "pending": set(), "staged": offload_batch.StagedSet(),
                  "submitting": True, "cancelled": False, "notes": [], "child_ids": []}
        with self._lock:
            self._jobs[job_id] = batch
            self._batches[job_id] = record
            self._cancels[job_id] = threading.Event()
        for child in children:
            try:
                job = self.submit(child.command, priority, parent=job_id, step=child.step_id)
            except tasks.OffloadRefused as exc:
                record["notes"].append(f"step {child.step_id!r} runs in the batch: {exc}")
                continue
            record["pending"].add(job.job_id)
            record["child_ids"].append(job.job_id)
            batch.children.append(job.job_id)
        if not batch.children:
            with self._lock:
                self._jobs.pop(job_id, None)
                self._batches.pop(job_id, None)
                self._cancels.pop(job_id, None)
            raise tasks.OffloadRefused("; ".join(record["notes"]) or "no step of this batch can be offloaded")
        record["submitting"] = False
        self._notify(batch)
        self._maybe_commit_batch(job_id)
        return batch

    def _cancel_batch(self, batch: JobRecord, reason: str = "", outcome: JobOutcome | None = None) -> JobRecord:
        asked = time.monotonic()
        record = self._batches.get(batch.job_id)
        if record is None or batch.state is JobState.FINISHED:
            return batch
        record["cancelled"] = True
        if batch.cancel_requested_at is None:
            batch.cancel_requested_at = asked
            batch.cancel_reason, batch.cancel_outcome = reason, outcome
        batch.state = JobState.CANCELLING
        self._cancels[batch.job_id].set()
        for child_id in list(record["pending"]):
            self.cancel(child_id, reason, outcome)
        self._notify(batch)
        batch.timings.setdefault("cancel_ack_s", time.monotonic() - asked)
        return batch

    def _child_computed(self, job: JobRecord, launch: LaunchOutcome, task, payload: dict) -> None:
        record = self._batches.get(job.parent)
        if record is None:  # the batch is gone: nothing will install this result
            self._end(job, JobOutcome.CANCELLED, "its batch ended; nothing was applied")
            return
        record["staged"][job.step] = PrecomputedResult(launch.workspace, task, payload)
        record["staged"].inputs[job.step] = dict(job.declared_inputs)
        self._end(job, JobOutcome.COMPUTED, "computed; installed when its batch commits", cleanup=False)

    def _child_done(self, child: JobRecord) -> None:
        record = self._batches.get(child.parent)
        if record is None:
            return
        record["pending"].discard(child.job_id)
        if child.outcome not in (JobOutcome.COMPUTED, JobOutcome.CANCELLED):
            # BUG-2346: a step whose worker failed is not recomputed in the batch on the owner thread
            record.setdefault("failed", []).append(f"step {child.step!r}: {child.outcome.value}"
                                                   + (f" ({child.detail})" if child.detail else ""))
        self._maybe_commit_batch(child.parent)

    def _maybe_commit_batch(self, batch_id: str) -> None:
        record = self._batches.get(batch_id)
        batch = self._jobs.get(batch_id)
        if record is None or batch is None or record["pending"] or record["submitting"]:
            return
        self._batches.pop(batch_id, None)
        try:
            self._commit_batch(batch, record, record["command"], record["staged"])
        finally:
            for child_id in record["child_ids"]:
                self._cleanup(child_id)

    def _commit_batch(self, batch: JobRecord, record: dict, command, staged) -> None:
        if record["cancelled"]:
            self._end(batch, *self._cancelled_outcome(batch))
            return
        try:
            if self.facade.document is None or self._uid() != batch.document_uid:
                self._end(batch, JobOutcome.DOCUMENT_GONE, "the document was closed or replaced while computing")
                return
            if self.stale_policy == "revision" and str(self.facade.head) != batch.base_revision:
                self._end(batch, JobOutcome.STALE_REVISION, f"the document changed while computing "
                          f"(revision {batch.base_revision} -> {self.facade.head})")
                return
        except ReferenceError:
            self._end(batch, JobOutcome.DOCUMENT_GONE, "the document was closed while computing")
            return
        if record.get("failed") or not staged:
            # BUG-2346: nothing is computed on the owner thread in place of a worker that failed
            self._end(batch, JobOutcome.COMMAND_REFUSED, "; ".join(record.get("failed") or ())
                      or "no step was computed in a worker; nothing was applied")
            return
        if str(self.facade.head) != batch.base_revision:
            command = dataclasses.replace(command, expected_revision=self.facade.head)
            batch.timings["rebased_commit"] = 1.0
        started = time.perf_counter()
        try:
            result = self.facade.execute_precomputed(command, staged)
        except Exception as exc:  # noqa: BLE001
            self._end(batch, JobOutcome.COMMAND_REFUSED, f"{type(exc).__name__}: {exc}")
            return
        batch.timings["commit_s"] = time.perf_counter() - started
        batch.command_status = result.status.value
        batch.result = result
        batch.worker["staged_steps"] = sorted(staged)
        batch.worker["installed_steps"] = sorted(step for step, pre in staged.items()
                                                 if getattr(pre, "installed", None))
        if record["notes"]:
            batch.worker["in_process_steps"] = list(record["notes"])
        if result.status.value in ("COMMITTED", "REQUIRES_REVIEW"):
            self._end(batch, JobOutcome.COMMITTED, result.message)
        else:
            self._end(batch, JobOutcome.COMMAND_REFUSED, result.message)
