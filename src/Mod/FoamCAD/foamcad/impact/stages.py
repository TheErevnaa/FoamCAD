# SPDX-License-Identifier: LGPL-2.1-or-later
"""§14.5's eleven declarable facets, and the artifact stages they land on.

§14.5 opens with a requirement about *declaration*:

    Every registered parameter and editable property shall declare its impact
    on: authoring recomputation, exact geometry, semantic membership, geometry
    validation, publication, tessellation, mesh generation, solver setup,
    solver execution, result extraction, and report generation.

§3.11 states a separate thing -- the chain a *status* propagates along:

    authoring document -> evaluated geometry -> semantic memberships ->
    validation evidence -> geometry publication -> mesh revision ->
    solver-case revision -> result revision -> report revision

Eleven facets, nine stages. They are not the same list and conflating them is
how a declaration stops meaning anything: `tessellation` and `publication` are
two different things a change can affect, and both are recorded against the one
artifact a downstream consumer receives. This module holds the mapping and
nothing else, so the correspondence is written down once instead of being
re-derived by each caller.

The facet names are deliberately the field names of
`observer.dependency.ImpactDeclaration`. That declaration is the product's
existing vocabulary -- the Observer classifies native and external mutations
with it, and `param.registry.Parameter` already carries one -- and §14.5 is a
requirement to *use* it everywhere, not an invitation to invent a second one
that drifts. `test_impact_graph.TestFacetsMatchTheDeclaration` is the wall that
keeps the two in step.

Pure Python. §14.5 requires parametric studies and agents to reason about impact for
"safe caching, selective reuse, and avoidance of unnecessary geometry or mesh
regeneration", and a client deciding whether to reuse a cached mesh must be
able to ask without opening a document or booting a kernel.
"""

from __future__ import annotations

from enum import Enum

from ..observer.dependency import CHAIN, Artifact, ImpactDeclaration


class ImpactError(ValueError):
    """A change impact could not be declared, resolved, or applied."""


class Facet(str, Enum):
    """The eleven effects §14.5 requires every change to declare.

    Listed in §14.5's own order, which is also roughly causal: a change that
    hits an early facet almost always hits the later ones, and the exceptions
    are exactly the worked examples the section gives.
    """

    AUTHORING_RECOMPUTE = "authoring_recompute"
    EXACT_GEOMETRY = "exact_geometry"
    SEMANTIC_MEMBERSHIP = "semantic_membership"
    GEOMETRY_VALIDATION = "geometry_validation"
    PUBLICATION = "publication"
    TESSELLATION = "tessellation"
    MESH_GENERATION = "mesh_generation"
    SOLVER_SETUP = "solver_setup"
    SOLVER_EXECUTION = "solver_execution"
    RESULT_EXTRACTION = "result_extraction"
    REPORT_GENERATION = "report_generation"


#: §14.5's facets, in §14.5's order. Used wherever a declaration is rendered
#: for a human or a client, so two readings of the same declaration list its
#: facets identically.
FACETS: tuple[Facet, ...] = tuple(Facet)


#: Which §3.11 artifact each §14.5 facet invalidates.
#:
#: Two facets share a stage, and the sharing is not sloppiness:
#:
#:   * `publication` and `tessellation` both land on GEOMETRY_PUBLICATION,
#:     because tessellation is how a publication package carries geometry a
#:     downstream consumer can render (§9). A change that alters only the
#:     tessellation tolerance produces a different package from the same exact
#:     geometry, which is precisely a publication-stage change.
#:   * `solver_execution` and `result_extraction` both land on RESULT_REVISION.
#:     A re-run and a re-extraction produce a new result revision by different
#:     routes; the artifact a report consumes is the same one.
#:
#: This mirrors `ImpactDeclaration.affected_artifacts` exactly rather than
#: paraphrasing it -- see this module's docstring for why a second opinion here
#: would be a defect rather than a design.
FACET_STAGE: dict[Facet, Artifact] = {
    Facet.AUTHORING_RECOMPUTE: Artifact.AUTHORING_DOCUMENT,
    Facet.EXACT_GEOMETRY: Artifact.EVALUATED_GEOMETRY,
    Facet.SEMANTIC_MEMBERSHIP: Artifact.SEMANTIC_MEMBERSHIPS,
    Facet.GEOMETRY_VALIDATION: Artifact.VALIDATION_EVIDENCE,
    Facet.PUBLICATION: Artifact.GEOMETRY_PUBLICATION,
    Facet.TESSELLATION: Artifact.GEOMETRY_PUBLICATION,
    Facet.MESH_GENERATION: Artifact.MESH_REVISION,
    Facet.SOLVER_SETUP: Artifact.SOLVER_CASE_REVISION,
    Facet.SOLVER_EXECUTION: Artifact.RESULT_REVISION,
    Facet.RESULT_EXTRACTION: Artifact.RESULT_REVISION,
    Facet.REPORT_GENERATION: Artifact.REPORT_REVISION,
}


#: The reverse view: every facet that can invalidate a given stage.
STAGE_FACETS: dict[Artifact, tuple[Facet, ...]] = {
    stage: tuple(f for f in FACETS if FACET_STAGE[f] is stage) for stage in CHAIN
}


def facets_of(declaration: ImpactDeclaration) -> tuple[Facet, ...]:
    """The facets a declaration asserts, in §14.5 order."""
    return tuple(f for f in FACETS if getattr(declaration, f.value))


def declaration_of(*facets: Facet | str) -> ImpactDeclaration:
    """An `ImpactDeclaration` from a facet list.

    The inverse of `facets_of`, and the constructor a caller reaches for when
    the facets arrive as data -- from a corpus file, a study contract, or an
    agent request -- rather than as keyword arguments.
    """
    flags: dict[str, bool] = {}
    for facet in facets:
        flags[coerce_facet(facet).value] = True
    return ImpactDeclaration(**flags)


def coerce_facet(value: Facet | str) -> Facet:
    try:
        return Facet(value)
    except ValueError:
        raise ImpactError(
            f"unknown impact facet {value!r}; §14.5 declares exactly "
            f"{[f.value for f in FACETS]}"
        ) from None


def stages_of(declaration: ImpactDeclaration) -> tuple[Artifact, ...]:
    """The §3.11 artifacts a declaration names, in chain order.

    Chain order, not declaration order: the caller that matters is deciding
    what to recompute first, and it needs the answer in the order the pipeline
    runs.
    """
    named = declaration.affected_artifacts()
    return tuple(stage for stage in CHAIN if stage in named)


def earliest_stage(declaration: ImpactDeclaration) -> Artifact | None:
    """The first stage in the chain a declaration touches, or None.

    None means the change affects nothing -- a legitimate answer (a comment
    field, an author's note) and the one case where a study may reuse the whole
    pipeline unchanged.
    """
    stages = stages_of(declaration)
    return stages[0] if stages else None


def downstream_of(stage: Artifact) -> tuple[Artifact, ...]:
    """`stage` and everything after it (§3.11 propagates forward only)."""
    return tuple(CHAIN[CHAIN.index(stage) :])


def upstream_of(stage: Artifact) -> tuple[Artifact, ...]:
    """Everything before `stage`. What a change at `stage` cannot have broken."""
    return tuple(CHAIN[: CHAIN.index(stage)])


def union(*declarations: ImpactDeclaration) -> ImpactDeclaration:
    """The combined impact of several changes.

    A design point moves several parameters at once (§14.3 step 2 applies them
    in one transaction), so what the study may reuse afterwards is decided by
    the *union* of their declarations. Taking the union facet-by-facet rather
    than picking the "largest" declaration matters: a mesh-only parameter and a
    report-only parameter moved together invalidate mesh onwards, and neither
    declaration alone says so.
    """
    flags = {
        facet.value: any(getattr(d, facet.value) for d in declarations)
        for facet in FACETS
    }
    return ImpactDeclaration(**flags)


def describe(declaration: ImpactDeclaration) -> dict:
    """A declaration as plain data, for a contract or an artifact payload."""
    return {
        "facets": [f.value for f in facets_of(declaration)],
        "stages": [s.value for s in stages_of(declaration)],
        "earliest_stage": (
            earliest_stage(declaration).value
            if earliest_stage(declaration) is not None
            else None
        ),
    }
