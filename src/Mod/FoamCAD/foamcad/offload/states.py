# SPDX-License-Identifier: LGPL-2.1-or-later
"""Job scheduling state -- deliberately NOT `facade.envelope.LifecycleState`.

A job is a unit of *scheduling* (queued, running, being cancelled, finished).
The command lifecycle (REQUESTED ... COMMITTED / REQUIRES_REVIEW / ROLLED_BACK)
is the normative record of one Facade command and includes reconciliation and
validation. A worker finishing a computation skips none of that: the result
enters the command lifecycle at the commit step, as an ordinary
`Facade.execute`, and the command's final `LifecycleState` is stored on the
job as `command_status` -- a field of the job, never a state of it.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum


class JobState(str, Enum):
    QUEUED = "queued"          # waiting for a free slot (the snapshot is taken when it is admitted)
    RUNNING = "running"        # a worker process owns the task
    CANCELLING = "cancelling"  # cancel requested, worker being terminated
    FINISHED = "finished"      # terminal; see JobOutcome


class JobOutcome(str, Enum):
    COMMITTED = "committed"              # applied through the Facade (one undo step)
    CANCELLED = "cancelled"              # nothing applied
    FAILED = "failed"                    # worker or validation said no; nothing applied
    CRASHED = "crashed"                  # worker process died; previous revision kept
    TIMED_OUT = "timed_out"              # wall limit; nothing applied
    STALE_REVISION = "stale_revision"    # the document moved on; result discarded
    STALE_INPUT = "stale_input"          # a declared operand changed; result discarded
    DOCUMENT_GONE = "document_gone"      # closed / replaced while computing
    COMMAND_REFUSED = "command_refused"  # Facade rejected or rolled back the commit
    FELL_BACK = "fell_back"              # result needed in-process repair; ran synchronously
    COMPUTED = "computed"                # a batch child's result is ready; its batch commits it


@dataclass
class JobRecord:
    job_id: str
    command_id: str
    base_revision: str
    document_uid: str
    declared_inputs: dict
    state: JobState = JobState.QUEUED
    outcome: JobOutcome | None = None
    detail: str = ""
    #: LifecycleState value of the command that applied the result, if one ran.
    command_status: str | None = None
    #: Seconds per stage (snapshot_s, queue_s, worker_s, collect_s, commit_s ...).
    timings: dict = field(default_factory=dict)
    worker: dict = field(default_factory=dict)
    created: float = field(default_factory=time.monotonic)
    #: The facade CommandResult of the commit (None until one ran); not serialised.
    result: object = field(default=None, repr=False)
    cancel_requested_at: float | None = None
    #: Why a cancel was asked for ("application closing", "document closed") and the outcome it ends with
    #: (None = CANCELLED); set by `OffloadService.cancel`, read when the job ends.
    cancel_reason: str = ""
    cancel_outcome: JobOutcome | None = None
    #: sha256 of each staged operand file, taken before the worker starts; the worker's result must attest the
    #: same digests before it is committed (None = could not be taken, so nothing is committed).
    staged_digest: dict | None = field(default=None, repr=False)
    #: The operand shapes the signature was taken from (BUG-2189: a changed hashCode with identical content is
    #: a benign re-assignment, not a stale input).
    declared_shapes: dict = field(default_factory=dict, repr=False)
    #: Higher runs first when jobs queue; ties run in submission order.
    priority: int = 0
    #: Worker launches so far (a crashed worker is retried, see OffloadService.max_attempts).
    attempts: int = 0
    #: Job this one re-runs (OffloadService.retry), if any.
    retry_of: str | None = None
    #: A CAD.BATCH job lists its worker-computed children; a child names its batch and step.
    children: list = field(default_factory=list)
    parent: str | None = None
    step: str | None = None
    done: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id, "command_id": self.command_id, "state": self.state.value,
            "outcome": self.outcome.value if self.outcome else None, "detail": self.detail,
            "command_status": self.command_status, "base_revision": self.base_revision,
            "timings": {k: round(v, 4) for k, v in self.timings.items()},
            "worker": dict(self.worker),
            "priority": self.priority, "attempts": self.attempts, "retry_of": self.retry_of,
            "children": list(self.children), "parent": self.parent, "step": self.step,
        }
