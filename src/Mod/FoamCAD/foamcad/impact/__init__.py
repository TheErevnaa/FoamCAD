# SPDX-License-Identifier: LGPL-2.1-or-later
"""Change-impact graph and selective recomputation (Master Plan 14.5).

14.5 requires that "every registered parameter and editable property shall
declare its impact on" eleven downstream facets, from authoring recomputation
through to report generation. This package is that declaration, made data.

Three layers:

    stages         the 3.11 propagation chain, and the mapping from a 14.5
                   facet to the artifact stage it first invalidates
    declarations   what each kind of change actually touches, including the
                   five worked examples 14.5 states normatively
    graph          artifact status, invalidation, and the reuse decision --
                   what may be kept when something changes

The point is selective recomputation. 14.5 closes by saying parametric studies and
agents "shall use the dependency graph for safe caching, selective reuse,
and avoidance of unnecessary geometry or mesh regeneration", so the graph has
to answer *what may be reused*, not merely what broke. Reuse that is wrong is
worse than no reuse at all -- it publishes a stale mesh under a fresh
geometry's name -- so `Reuse` is conservative by construction and an unknown
stage is never reported reusable.

Pure Python: no kernel, no GUI. It runs in the Worker profile (19.5) and in a
bare interpreter, because a caching decision must be answerable without
opening a document.
"""

from __future__ import annotations

from ..observer.dependency import CHAIN, Artifact, ArtifactStatus, ImpactDeclaration
from .declarations import (
    ChangeImpact,
    ChangeKind,
    catalogue_dict,
    coerce_kind,
    declared,
    impact_of,
    worked_examples,
)
from .graph import AppliedChange, ChangeImpactGraph, RecomputationPlan, Reuse
from .stages import (
    FACET_STAGE,
    Facet,
    ImpactError,
    coerce_facet,
    declaration_of,
    describe,
    downstream_of,
    earliest_stage,
    facets_of,
    stages_of,
    union,
    upstream_of,
)

__all__ = [
    "CHAIN",
    "FACET_STAGE",
    "AppliedChange",
    "Artifact",
    "ArtifactStatus",
    "ChangeImpact",
    "ChangeImpactGraph",
    "ChangeKind",
    "Facet",
    "ImpactDeclaration",
    "ImpactError",
    "RecomputationPlan",
    "Reuse",
    "catalogue_dict",
    "coerce_facet",
    "coerce_kind",
    "declaration_of",
    "declared",
    "describe",
    "downstream_of",
    "earliest_stage",
    "facets_of",
    "impact_of",
    "stages_of",
    "union",
    "upstream_of",
    "worked_examples",
]
