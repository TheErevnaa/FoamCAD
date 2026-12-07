# SPDX-License-Identifier: LGPL-2.1-or-later
"""Document Change Observer and dependency graph (Architecture Contract B)."""

from .dependency import (
    CHAIN,
    IMPACT_BC_VALUE,
    IMPACT_DISPLAY_RENAME,
    IMPACT_EXPORT_RENAME,
    IMPACT_FACE_OFFSET,
    IMPACT_MESH_REFINEMENT,
    Artifact,
    DependencyState,
    ImpactDeclaration,
)
from .observer import (
    Change,
    ChangeType,
    DocumentChangeObserver,
    DocumentSnapshot,
    ObjectSnapshot,
    diff,
)

__all__ = [
    "CHAIN",
    "IMPACT_BC_VALUE",
    "IMPACT_DISPLAY_RENAME",
    "IMPACT_EXPORT_RENAME",
    "IMPACT_FACE_OFFSET",
    "IMPACT_MESH_REFINEMENT",
    "Artifact",
    "Change",
    "ChangeType",
    "DependencyState",
    "DocumentChangeObserver",
    "DocumentSnapshot",
    "ImpactDeclaration",
    "ObjectSnapshot",
    "diff",
]
