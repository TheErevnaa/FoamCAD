# SPDX-License-Identifier: LGPL-2.1-or-later
"""Host-side process isolation; deliberately outside the foamcad App layer.

``foamcad`` may not import :mod:`subprocess` (§21.1, enforced by
``Test/test_security.py``), so everything that creates a process lives here.
The split is not cosmetic: it means the entire App layer can be audited for
"does this run anything?" by grepping for a single import, and the answer is
always no.

Public surface, in the order a job passes through it:

    JobSpec / JobStore     durable lifecycle, leases, hash-chained events
    JobManager             the §15.7 job manager itself
    WorkerSupervisor       one contained process, bounded logs, wall clock
    ResourceGuard          Windows Job Objects / POSIX rlimits
    ApprovedRoots          §21.1 path validation and staging containment
    PublicationStore       §3.12 atomic publish-or-discard
    ExtensionLock          §21.4 locked manifest for certified jobs

:mod:`Host.worker_entry` is deliberately *not* re-exported: it is a script
that runs a job on import, and importing it from library code would run one.
"""

from .governance import (
    ExtensionLock,
    GovernanceDecision,
    GovernanceError,
    LockedExtension,
    MutationLedger,
    MutationRecord,
    evaluate as evaluate_governance,
    lock_from,
)
from .jobmanager import (
    BackgroundJob,
    JobManager,
    JobManagerError,
    JobOutcome,
    PUBLICATION_SUBDIRECTORY,
)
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
from .limits import (
    LimitError,
    NullGuard,
    PosixRlimitGuard,
    ResourceGuard,
    ResourceUsage,
    clamp_rlimit,
    create_guard,
    rlimit_plan,
)
from .paths import (
    ApprovedRoots,
    PathPolicyError,
    approved_from,
    assert_tree_is_link_free,
    validate_relative,
    validate_segment,
)
from .protocol import (
    InputArtifact,
    OutputArtifact,
    ProtocolError,
    ResourceLimits,
    WorkerEvent,
    WorkerRequest,
    WorkerResult,
    WorkerState,
)
from .publication import PublicationError, PublicationReceipt, PublicationStore
from .supervisor import (
    Cancellation,
    DurableCancellation,
    SupervisorError,
    WorkerSupervisor,
)

__all__ = [
    "ApprovedRoots",
    "BackgroundJob",
    "Cancellation",
    "DurableCancellation",
    "ExtensionLock",
    "GovernanceDecision",
    "GovernanceError",
    "InputArtifact",
    "JobManager",
    "JobManagerError",
    "JobOutcome",
    "JobRecord",
    "JobSpec",
    "JobState",
    "JobStore",
    "JobStoreError",
    "LimitError",
    "LockedExtension",
    "MutationLedger",
    "MutationRecord",
    "NullGuard",
    "OutputArtifact",
    "OwnerIdentity",
    "PUBLICATION_SUBDIRECTORY",
    "PathPolicyError",
    "PosixRlimitGuard",
    "ProtocolError",
    "PublicationError",
    "PublicationReceipt",
    "PublicationStore",
    "ResourceGuard",
    "ResourceLimits",
    "ResourceUsage",
    "SupervisorError",
    "WorkerEvent",
    "WorkerRequest",
    "WorkerResult",
    "WorkerState",
    "WorkerSupervisor",
    "approved_from",
    "assert_tree_is_link_free",
    "clamp_rlimit",
    "create_guard",
    "evaluate_governance",
    "lock_from",
    "next_queued",
    "rlimit_plan",
    "runnable_queue",
    "state_from_worker",
    "validate_relative",
    "validate_segment",
]
