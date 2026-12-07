# SPDX-License-Identifier: LGPL-2.1-or-later
"""Production-qualification control plane for FoamCAD.

The geometry and semantic layers answer whether an operation worked.  This
package answers the deliberately different release question: whether the
evidence is complete, bound to one source, repeatable, independently
reviewable, and sufficient for an authority to promote a candidate.

Everything here is pure Python.  It can run in Standard, Full, and Worker
profiles and must never import FoamCAD or GUI modules.
"""

from .model import (
    Decision,
    EvidenceRef,
    Finding,
    GateStatus,
    Provenance,
    Requirement,
    Severity,
)
from .recovery import RecoveryError
from .recovery_store import CheckpointCatalog, CheckpointRecord, RecoveryStore

__all__ = [
    "CheckpointCatalog",
    "CheckpointRecord",
    "Decision",
    "EvidenceRef",
    "Finding",
    "GateStatus",
    "Provenance",
    "RecoveryError",
    "RecoveryStore",
    "Requirement",
    "Severity",
]
