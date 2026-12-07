# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamCAD Facade (Architecture Contract A).

3.5: the only mutation authority for FoamCAD-owned automation.
"""

from .dispatch import Facade, Handler, HandlerContext, HandlerError, LifecycleTrace
from .envelope import (
    TERMINAL_STATES,
    Actor,
    CancellationToken,
    Command,
    CommandResult,
    Confirmation,
    EntityRef,
    ExecutionMode,
    LifecycleState,
    LifecycleViolation,
    OperationArtifact,
    Quantity,
    RecoveryInfo,
    SemanticImpact,
    Source,
    can_transition,
)

__all__ = [
    "TERMINAL_STATES",
    "Actor",
    "CancellationToken",
    "Command",
    "CommandResult",
    "Confirmation",
    "EntityRef",
    "ExecutionMode",
    "Facade",
    "Handler",
    "HandlerContext",
    "HandlerError",
    "LifecycleState",
    "LifecycleTrace",
    "LifecycleViolation",
    "OperationArtifact",
    "Quantity",
    "RecoveryInfo",
    "SemanticImpact",
    "Source",
    "can_transition",
]
