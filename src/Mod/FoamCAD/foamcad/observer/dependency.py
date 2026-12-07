# SPDX-License-Identifier: LGPL-2.1-or-later
"""Dependency graph and stale-state propagation (Architecture Contract B.3-B.4).

Master Plan 3.11 defines the chain and the rule:

    Stale or invalid artifacts must never be silently treated as current.

27 names the risk this addresses: "Dependency impact is missed -> stale mesh,
solver result, or report is treated as current". A stale answer that looks
fresh is worse than an error, because nobody investigates it.

The design bias throughout is conservative: unknown impact invalidates
everything downstream. 3.14 permits a "conservative broad invalidation
fallback", and being needlessly slow is recoverable in a way that publishing a
stale mesh is not.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..revision.model import ArtifactStatus


class Artifact(str, Enum):
    """The 3.11 propagation chain, in order.

    Invalidation flows forward only: changing the authoring document
    invalidates everything after it; changing a solver value does not
    invalidate the geometry.
    """

    AUTHORING_DOCUMENT = "authoring_document"
    EVALUATED_GEOMETRY = "evaluated_geometry"
    SEMANTIC_MEMBERSHIPS = "semantic_memberships"
    VALIDATION_EVIDENCE = "validation_evidence"
    GEOMETRY_PUBLICATION = "geometry_publication"
    MESH_REVISION = "mesh_revision"
    SOLVER_CASE_REVISION = "solver_case_revision"
    RESULT_REVISION = "result_revision"
    REPORT_REVISION = "report_revision"


#: The chain as an ordered tuple. Index order *is* the dependency order, which
#: is why downstream invalidation is a slice rather than a graph walk.
CHAIN: tuple[Artifact, ...] = (
    Artifact.AUTHORING_DOCUMENT,
    Artifact.EVALUATED_GEOMETRY,
    Artifact.SEMANTIC_MEMBERSHIPS,
    Artifact.VALIDATION_EVIDENCE,
    Artifact.GEOMETRY_PUBLICATION,
    Artifact.MESH_REVISION,
    Artifact.SOLVER_CASE_REVISION,
    Artifact.RESULT_REVISION,
    Artifact.REPORT_REVISION,
)


@dataclass(frozen=True)
class ImpactDeclaration:
    """What a change affects (14.5, Contract B.4).

    Every registered parameter and editable property declares this. It is data,
    not code, so studies and agents can reason about it for safe caching
    (14.5) without executing anything.
    """

    authoring_recompute: bool = False
    exact_geometry: bool = False
    semantic_membership: bool = False
    geometry_validation: bool = False
    publication: bool = False
    tessellation: bool = False
    mesh_generation: bool = False
    solver_setup: bool = False
    solver_execution: bool = False
    result_extraction: bool = False
    report_generation: bool = False

    def affected_artifacts(self) -> set[Artifact]:
        mapping = {
            Artifact.AUTHORING_DOCUMENT: self.authoring_recompute,
            Artifact.EVALUATED_GEOMETRY: self.exact_geometry,
            Artifact.SEMANTIC_MEMBERSHIPS: self.semantic_membership,
            Artifact.VALIDATION_EVIDENCE: self.geometry_validation,
            Artifact.GEOMETRY_PUBLICATION: self.publication or self.tessellation,
            Artifact.MESH_REVISION: self.mesh_generation,
            Artifact.SOLVER_CASE_REVISION: self.solver_setup,
            Artifact.RESULT_REVISION: self.solver_execution or self.result_extraction,
            Artifact.REPORT_REVISION: self.report_generation,
        }
        return {artifact for artifact, hit in mapping.items() if hit}

    @classmethod
    def everything(cls) -> "ImpactDeclaration":
        """The conservative default for an unknown change (3.14, Contract B.4).

        Used when the Observer cannot classify what happened. Invalidating too
        much costs time; invalidating too little costs correctness.
        """
        return cls(**{f: True for f in cls.__dataclass_fields__})

    @classmethod
    def nothing(cls) -> "ImpactDeclaration":
        return cls()


# The 14.5 worked examples. These double as the specification and the test
# fixtures -- if the table in 14.5 changes, these must change with it.

#: A display-name change updates UI and reports without changing geometry.
IMPACT_DISPLAY_RENAME = ImpactDeclaration(report_generation=True)

#: An export-name change updates publication and downstream naming without
#: requiring geometric recomputation.
IMPACT_EXPORT_RENAME = ImpactDeclaration(
    publication=True,
    mesh_generation=True,
    solver_setup=True,
    report_generation=True,
)

#: A face offset invalidates geometry, semantics, mesh, solver, results, reports.
IMPACT_FACE_OFFSET = ImpactDeclaration(
    authoring_recompute=True,
    exact_geometry=True,
    semantic_membership=True,
    geometry_validation=True,
    publication=True,
    tessellation=True,
    mesh_generation=True,
    solver_setup=True,
    solver_execution=True,
    result_extraction=True,
    report_generation=True,
)

#: A mesh refinement change leaves FoamCAD geometry current but invalidates
#: mesh and downstream results.
IMPACT_MESH_REFINEMENT = ImpactDeclaration(
    mesh_generation=True,
    solver_setup=True,
    solver_execution=True,
    result_extraction=True,
    report_generation=True,
)

#: A solver boundary-value change leaves geometry and mesh current while
#: invalidating solver results and dependent reports.
IMPACT_BC_VALUE = ImpactDeclaration(
    solver_setup=True,
    solver_execution=True,
    result_extraction=True,
    report_generation=True,
)


class DependencyState:
    """Artifact status for one revision (3.11).

    Tracks CURRENT/STALE/INVALID/... per artifact and propagates invalidation
    forward down the chain.
    """

    def __init__(self) -> None:
        self._status: dict[Artifact, ArtifactStatus] = {
            artifact: ArtifactStatus.STALE for artifact in CHAIN
        }

    def status(self, artifact: Artifact) -> ArtifactStatus:
        return self._status[artifact]

    def set(self, artifact: Artifact, status: ArtifactStatus) -> None:
        self._status[artifact] = status

    def mark_current(self, artifact: Artifact) -> None:
        self._status[artifact] = ArtifactStatus.CURRENT

    def is_current(self, artifact: Artifact) -> bool:
        return self._status[artifact] is ArtifactStatus.CURRENT

    def invalidate_from(
        self, artifact: Artifact, *, status: ArtifactStatus = ArtifactStatus.STALE
    ) -> list[Artifact]:
        """Invalidate `artifact` and everything downstream of it (3.11).

        Forward-only: the chain is ordered, so "downstream" is a slice. A
        published artifact is never silently downgraded -- it is marked STALE
        like the rest, because a publication is immutable (3.7) and what goes
        stale is the *claim* that it reflects the current document.
        """
        index = CHAIN.index(artifact)
        affected = list(CHAIN[index:])
        for downstream in affected:
            self._status[downstream] = status
        return affected

    def apply(self, impact: ImpactDeclaration) -> list[Artifact]:
        """Apply an impact declaration, invalidating from the earliest hit.

        Invalidating from the *earliest* affected artifact rather than only the
        named ones is deliberate: if geometry changed, everything after it is
        suspect whether or not the declaration remembered to say so.
        """
        affected = impact.affected_artifacts()
        if not affected:
            return []
        earliest = min(affected, key=CHAIN.index)
        return self.invalidate_from(earliest)

    @property
    def is_publishable(self) -> bool:
        """Contract B.3: only PUBLISHABLE may become PUBLISHED.

        Requires the whole authoring-to-validation prefix to be current. A
        publication built on a stale membership is exactly the silent-staleness
        failure 3.11 forbids.
        """
        prefix = (
            Artifact.AUTHORING_DOCUMENT,
            Artifact.EVALUATED_GEOMETRY,
            Artifact.SEMANTIC_MEMBERSHIPS,
            Artifact.VALIDATION_EVIDENCE,
        )
        return all(self.is_current(a) for a in prefix)

    def stale_artifacts(self) -> list[Artifact]:
        return [a for a in CHAIN if self._status[a] is not ArtifactStatus.CURRENT]

    def to_dict(self) -> dict[str, str]:
        return {a.value: self._status[a].value for a in CHAIN}
