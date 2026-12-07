# SPDX-License-Identifier: LGPL-2.1-or-later
"""Geometry import, repair, and defeaturing (Master Plan 8, 9, 10, FC5).

The Prepare workspace's engine. Its organising rule is FC5's exit criterion:

    Repairs do not silently exceed tolerance policy.

`policy.Tolerance` is the budget and `policy.OperationRecord` is the receipt.
Every repair passes through both, so 9.3's record and 3.8's "no silent geometry
modification" are properties of the module rather than habits of its authors.
"""

from .diagnose import Diagnosis, analyze, interference_findings, openings, scale_sanity, thresholds
from .handlers import HANDLERS, register_all
from .policy import (
    DEFAULT_TOLERANCE_MM,
    KERNEL_TOLERANCE_MM,
    OperationRecord,
    RepairPolicy,
    Tolerance,
    ToleranceViolation,
    TopologyDelta,
    tolerance_from_params,
)

__all__ = [
    "DEFAULT_TOLERANCE_MM",
    "HANDLERS",
    "KERNEL_TOLERANCE_MM",
    "Diagnosis",
    "OperationRecord",
    "RepairPolicy",
    "Tolerance",
    "ToleranceViolation",
    "TopologyDelta",
    "analyze",
    "interference_findings",
    "openings",
    "register_all",
    "scale_sanity",
    "thresholds",
    "tolerance_from_params",
]
