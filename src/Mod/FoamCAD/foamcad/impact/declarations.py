# SPDX-License-Identifier: LGPL-2.1-or-later
"""The change-kind catalogue: what each kind of change is declared to affect.

§14.5 requires a declaration per parameter and per editable property. Written
one parameter at a time that would be a hundred hand-maintained flag sets, and
the wrong one would be invisible -- an under-declared parameter produces a
study that reuses a mesh it should have rebuilt, and the mesh is *valid*, so
nothing downstream complains.

So the declarations are made once per *kind* of change and named. A parameter
declares "I am a face offset" rather than eleven booleans; the eleven booleans
live here, next to the reason, and there is one place to correct if §14.5's
table changes.

The five worked examples §14.5 gives are imported from
`observer.dependency` rather than restated. They are already the product's
statement of that table (`IMPACT_FACE_OFFSET` and friends), the Observer
classifies real mutations against them, and a second copy here would be a
second thing to keep in step -- which is the failure mode this whole module
exists to prevent.

Three ownership groups, because §14.5's examples deliberately span them:

    foamcad   authoring changes: names, dimensions, direct edits, enclosures
    mesh      meshing changes: refinement, base size, layers
    solver    solver changes: boundary values, models, schemes, extraction

FoamCAD declares impact for the downstream meshing and solver change kinds
because it owns the chain (§3.11) they propagate along, not because it
performs them. A mesh refinement change has to be expressible here or a
parametric study cannot ask the question §14.5 requires it to ask.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..observer.dependency import (
    IMPACT_BC_VALUE,
    IMPACT_DISPLAY_RENAME,
    IMPACT_EXPORT_RENAME,
    IMPACT_FACE_OFFSET,
    IMPACT_MESH_REFINEMENT,
    Artifact,
    ImpactDeclaration,
)
from .stages import Facet, ImpactError, describe, facets_of, stages_of


class ChangeKind(str, Enum):
    """A named kind of change, with a declared impact.

    Every registered parameter and editable property resolves to exactly one of
    these (§14.5's "shall declare"). `UNKNOWN` is the honest answer for a
    change nobody classified, and is deliberately the most expensive one.
    """

    # -- naming and metadata: the §14.5 examples that keep geometry -------
    DISPLAY_NAME = "display_name"
    EXPORT_NAME = "export_name"
    DESCRIPTION = "description"
    VISUAL_ONLY = "visual_only"

    # -- authoring geometry ----------------------------------------------
    SKETCH_DIMENSION = "sketch_dimension"
    FEATURE_DIMENSION = "feature_dimension"
    PATTERN_COUNT = "pattern_count"
    FILLET_RADIUS = "fillet_radius"
    BODY_PLACEMENT = "body_placement"
    SUPPRESSION = "suppression"
    IMPORTED_SOURCE = "imported_source"

    # -- §14.4 direct parameters on imported geometry ---------------------
    FACE_OFFSET = "face_offset"
    FACE_MOVE = "face_move"
    BODY_SCALE = "body_scale"

    # -- CFD domain construction (§10) ------------------------------------
    ENCLOSURE_DIMENSION = "enclosure_dimension"
    REFINEMENT_REGION_GEOMETRY = "refinement_region_geometry"

    # -- publication (§9) --------------------------------------------------
    TESSELLATION_TOLERANCE = "tessellation_tolerance"
    EXPORT_FORMAT = "export_format"

    # -- meshing ----------------------------------------------------------
    MESH_REFINEMENT = "mesh_refinement"
    MESH_BASE_SIZE = "mesh_base_size"
    MESH_BOUNDARY_LAYERS = "mesh_boundary_layers"

    # -- solver ----------------------------------------------------------
    BOUNDARY_VALUE = "boundary_value"
    TURBULENCE_MODEL = "turbulence_model"
    SOLVER_SCHEME = "solver_scheme"
    CONVERGENCE_CRITERION = "convergence_criterion"
    RESULT_FIELD_SELECTION = "result_field_selection"

    # -- reporting ---------------------------------------------------------
    REPORT_TEMPLATE = "report_template"

    # -- the fallback ------------------------------------------------------
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ChangeImpact:
    """One catalogue entry: a change kind, what it affects, and why.

    `rationale` is not decoration. A declaration that narrows invalidation is a
    claim that something downstream may be *reused*, and the next person to
    read it needs to be able to check the claim rather than trust it.
    """

    kind: ChangeKind
    impact: ImpactDeclaration
    owner: str
    rationale: str
    #: True where §14.5's own text is the source, so the worked examples are
    #: identifiable in the catalogue rather than only in a test.
    worked_example: bool = False

    def facets(self) -> tuple[Facet, ...]:
        return facets_of(self.impact)

    def stages(self) -> tuple[Artifact, ...]:
        return stages_of(self.impact)

    def to_dict(self) -> dict:
        payload = {
            "kind": self.kind.value,
            "owner": self.owner,
            "rationale": self.rationale,
            "worked_example": self.worked_example,
        }
        payload.update(describe(self.impact))
        return payload


def _entry(
    kind: ChangeKind,
    impact: ImpactDeclaration,
    owner: str,
    rationale: str,
    *,
    worked_example: bool = False,
) -> ChangeImpact:
    return ChangeImpact(
        kind=kind,
        impact=impact,
        owner=owner,
        rationale=rationale,
        worked_example=worked_example,
    )


#: Every geometric authoring change: the whole chain, from the recompute down.
#: Identical to §14.5's face-offset example because the reasoning is identical
#: -- once exact geometry moves, every artifact derived from it is a claim
#: about a shape that no longer exists.
_GEOMETRIC = IMPACT_FACE_OFFSET


CATALOGUE: dict[ChangeKind, ChangeImpact] = {
    entry.kind: entry
    for entry in (
        # -- §14.5 worked example 1 --------------------------------------
        _entry(
            ChangeKind.DISPLAY_NAME,
            IMPACT_DISPLAY_RENAME,
            "foamcad",
            "§14.5: a display-name change updates UI and reports without "
            "changing geometry. The display name is what a human reads "
            "(§12.4); nothing exported carries it, so no package, mesh, or "
            "case is different because of it. The report is, and that is the "
            "whole of it.",
            worked_example=True,
        ),
        # -- §14.5 worked example 2 --------------------------------------
        _entry(
            ChangeKind.EXPORT_NAME,
            IMPACT_EXPORT_RENAME,
            "foamcad",
            "§14.5: an export-name change updates publication and downstream "
            "naming without requiring geometric recomputation. The exact "
            "shape is untouched -- what changes is the name a boundary is "
            "written under, so the package, the mesh's patch names, and the "
            "solver case that references them are all restated. Geometry, "
            "semantics, and validation evidence stand.",
            worked_example=True,
        ),
        _entry(
            ChangeKind.DESCRIPTION,
            ImpactDeclaration(report_generation=True),
            "foamcad",
            "A description is documentation. It reaches a report and stops "
            "there.",
        ),
        _entry(
            ChangeKind.VISUAL_ONLY,
            ImpactDeclaration(),
            "foamcad",
            "Colour, transparency, visibility. §3.11's chain begins at the "
            "authoring document's *content*; a view property is not content, "
            "and declaring otherwise would make every appearance tweak "
            "rebuild a mesh.",
        ),
        # -- authoring geometry -------------------------------------------
        _entry(
            ChangeKind.SKETCH_DIMENSION,
            _GEOMETRIC,
            "foamcad",
            "§14.1's first parameter source. A driven sketch dimension moves "
            "faces on recompute; everything derived from those faces is a "
            "statement about the old ones.",
        ),
        _entry(
            ChangeKind.FEATURE_DIMENSION,
            _GEOMETRIC,
            "foamcad",
            "Pad length, pocket depth, revolve angle, hole depth (§14.1). "
            "Geometric, and the fact that the face *count* usually survives "
            "does not make the geometry reusable.",
        ),
        _entry(
            ChangeKind.PATTERN_COUNT,
            _GEOMETRIC,
            "foamcad",
            "A pattern count changes how many bodies exist, so it changes "
            "topology as well as geometry (§14.2 `may_change_topology`). "
            "Semantic membership is not merely restated, it may be "
            "unmappable, which is a review rather than a recompute (§12.15).",
        ),
        _entry(
            ChangeKind.FILLET_RADIUS,
            _GEOMETRIC,
            "foamcad",
            "A fillet can merge or split faces at the extremes of its range, "
            "so it is declared topology-capable even though most values only "
            "move a surface.",
        ),
        _entry(
            ChangeKind.BODY_PLACEMENT,
            _GEOMETRIC,
            "foamcad",
            "A placement moves exact geometry in space. The shape is "
            "congruent and the mesh is not: cell positions, boundary "
            "locations, and every result field are stated in document "
            "coordinates.",
        ),
        _entry(
            ChangeKind.SUPPRESSION,
            _GEOMETRIC,
            "foamcad",
            "§3.11 lists suppression as a detected change class for the same "
            "reason: a suppressed feature is geometry that is no longer "
            "there.",
        ),
        _entry(
            ChangeKind.IMPORTED_SOURCE,
            _GEOMETRIC,
            "foamcad",
            "§3.11's imported-source replacement. The most invalidating "
            "change there is -- the model is a different model, and only the "
            "names survive, if they can be remapped at all.",
        ),
        # -- §14.4 direct parameters, and §14.5 worked example 3 ----------
        _entry(
            ChangeKind.FACE_OFFSET,
            IMPACT_FACE_OFFSET,
            "foamcad",
            "§14.5: a face offset invalidates geometry, semantics, mesh, "
            "solver case, results, and reports. §14.4's controlled direct "
            "parameter on imported geometry; ADR-RG1-001 makes it a Direct "
            "Edit Stack node's `Distance`.",
            worked_example=True,
        ),
        _entry(
            ChangeKind.FACE_MOVE,
            IMPACT_FACE_OFFSET,
            "foamcad",
            "§14.4's move face and move hole/boss. A face offset with a "
            "direction; the impact is the offset's.",
        ),
        _entry(
            ChangeKind.BODY_SCALE,
            IMPACT_FACE_OFFSET,
            "foamcad",
            "§14.4's scale body. Every face moves at once.",
        ),
        # -- CFD domain ----------------------------------------------------
        _entry(
            ChangeKind.ENCLOSURE_DIMENSION,
            _GEOMETRIC,
            "foamcad",
            "§14.1's enclosure dimensions. The fluid domain *is* geometry "
            "(§10), so resizing it is a geometric change with the usual "
            "consequences -- and it moves far-field boundaries, which is "
            "exactly where a stale mesh looks most plausible.",
        ),
        _entry(
            ChangeKind.REFINEMENT_REGION_GEOMETRY,
            _GEOMETRIC,
            "foamcad",
            "A refinement volume is a solid FoamCAD publishes (§13.3). "
            "Changing its shape is a geometry change here and a meshing "
            "change downstream; both follow from the one declaration.",
        ),
        # -- publication ---------------------------------------------------
        _entry(
            ChangeKind.TESSELLATION_TOLERANCE,
            ImpactDeclaration(
                publication=True,
                tessellation=True,
                mesh_generation=True,
                solver_setup=True,
                solver_execution=True,
                result_extraction=True,
                report_generation=True,
            ),
            "foamcad",
            "Exact geometry is unchanged -- that is the point of an exact "
            "kernel (§9). What changes is the faceting the package carries, "
            "so the publication and everything meshed from it is restated "
            "while the authoring document, semantics, and validation evidence "
            "stand.",
        ),
        _entry(
            ChangeKind.EXPORT_FORMAT,
            ImpactDeclaration(
                publication=True,
                tessellation=True,
                mesh_generation=True,
                solver_setup=True,
                report_generation=True,
            ),
            "foamcad",
            "A different package format is a different package. Nothing "
            "upstream of publication moves, and results already computed are "
            "not wrong -- but the case that would be rebuilt from the new "
            "package is a different case, so setup is restated.",
        ),
        # -- meshing, and §14.5 worked example 4 --------------------------
        _entry(
            ChangeKind.MESH_REFINEMENT,
            IMPACT_MESH_REFINEMENT,
            "mesh",
            "§14.5: a mesh refinement change leaves FoamCAD geometry "
            "current but invalidates mesh and downstream results. FoamCAD "
            "publishes the geometry the mesher consumes; the mesher's own "
            "settings cannot reach back up the chain.",
            worked_example=True,
        ),
        _entry(
            ChangeKind.MESH_BASE_SIZE,
            IMPACT_MESH_REFINEMENT,
            "mesh",
            "A base cell size is a refinement setting by another name.",
        ),
        _entry(
            ChangeKind.MESH_BOUNDARY_LAYERS,
            IMPACT_MESH_REFINEMENT,
            "mesh",
            "Layer counts change the near-wall mesh, which changes wall "
            "quantities -- the results most often reported.",
        ),
        # -- solver, and §14.5 worked example 5 --------------------------
        _entry(
            ChangeKind.BOUNDARY_VALUE,
            IMPACT_BC_VALUE,
            "solver",
            "§14.5: a solver boundary-value change leaves geometry and mesh "
            "current while invalidating solver results and dependent reports. "
            "The value is written into the case; the mesh it is written "
            "against is untouched, which is what makes a parametric sweep of "
            "inlet velocity cheap.",
            worked_example=True,
        ),
        _entry(
            ChangeKind.TURBULENCE_MODEL,
            IMPACT_BC_VALUE,
            "solver",
            "A model change rewrites the case and re-runs it. The mesh may be "
            "inadequate for the new model -- that is a validation finding "
            "(§13.3), not an invalidation, and the mesher raises it.",
        ),
        _entry(
            ChangeKind.SOLVER_SCHEME,
            IMPACT_BC_VALUE,
            "solver",
            "Discretisation schemes change the answer, not the geometry.",
        ),
        _entry(
            ChangeKind.CONVERGENCE_CRITERION,
            ImpactDeclaration(
                solver_setup=True,
                solver_execution=True,
                result_extraction=True,
                report_generation=True,
            ),
            "solver",
            "A tightened criterion means the existing run did not meet it. "
            "Reusing its results would be reporting a converged answer that "
            "was never demonstrated.",
        ),
        _entry(
            ChangeKind.RESULT_FIELD_SELECTION,
            ImpactDeclaration(result_extraction=True, report_generation=True),
            "solver",
            "Extracting a different field from the same run. The run stands; "
            "nothing is re-solved.",
        ),
        # -- reporting -------------------------------------------------------
        _entry(
            ChangeKind.REPORT_TEMPLATE,
            ImpactDeclaration(report_generation=True),
            "foamcad",
            "The last link in §3.11's chain, and the only artifact a template "
            "can reach.",
        ),
        # -- the fallback ----------------------------------------------------
        _entry(
            ChangeKind.UNKNOWN,
            ImpactDeclaration.everything(),
            "foamcad",
            "§3.14's conservative broad invalidation, and Contract B.4's rule "
            "for an unclassified change: invalidating too much costs time, "
            "invalidating too little costs correctness. A parameter whose "
            "author did not say what it affects is assumed to affect "
            "everything.",
        ),
    )
}


def coerce_kind(value: ChangeKind | str) -> ChangeKind:
    """A change kind from a name, or a legible refusal.

    Refusing rather than falling back to UNKNOWN: a misspelled change kind is
    an author who believes they declared something, and silently substituting
    the conservative default would hide the typo behind behaviour that merely
    looks slow.
    """
    if isinstance(value, ChangeKind):
        return value
    try:
        return ChangeKind(str(value))
    except ValueError:
        raise ImpactError(
            f"unknown change kind {value!r}; the catalogue declares "
            f"{sorted(k.value for k in CATALOGUE)}"
        ) from None


def declared(kind: ChangeKind | str) -> ChangeImpact:
    """The catalogue entry for a change kind."""
    resolved = coerce_kind(kind)
    try:
        return CATALOGUE[resolved]
    except KeyError:  # pragma: no cover - CATALOGUE covers the enum; test asserts it
        raise ImpactError(
            f"change kind {resolved.value!r} has no declaration in the "
            f"catalogue. §14.5 requires every change to declare its impact."
        ) from None


def impact_of(kind: ChangeKind | str) -> ImpactDeclaration:
    """Just the declaration, for callers that do not need the rationale."""
    return declared(kind).impact


def worked_examples() -> dict[ChangeKind, ChangeImpact]:
    """The five entries §14.5 states in its own text."""
    return {k: v for k, v in CATALOGUE.items() if v.worked_example}


def catalogue_dict() -> dict:
    """The catalogue as plain data, for a contract or an agent's context."""
    return {kind.value: CATALOGUE[kind].to_dict() for kind in sorted(CATALOGUE, key=str)}
