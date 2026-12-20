# SPDX-License-Identifier: LGPL-2.1-or-later
"""The ten §15.9 queries, bound to their read models.

Thin by design, exactly like `naming/handlers.py`: the models in
`read_models.py` do the reading, the dispatcher in `dispatch.py` does the
governing, and this module is the wiring between them. A handler that grew
logic would be a third place where product state is interpreted, and the third
place is the one that disagrees with the other two.

Query IDs follow the artifact-1 operation-ID convention (`FAMILY.OPERATION`)
even though the family has no matrix rows yet. Naming them anything else would
guarantee a rename on the day the rows land, and every persisted client
reference would break with it.

The ten, in §15.9's order:

    QUERY.DOCUMENT_INVENTORY     document inventory
    QUERY.GEOMETRY_PROPERTIES    geometry properties
    QUERY.CURRENT_SELECTION      current selection
    QUERY.SEMANTIC_REGIONS       semantic regions and memberships
    QUERY.DEPENDENCIES           dependencies and stale state
    QUERY.VALIDATION             validation
    QUERY.CAPABILITIES           capability discovery
    QUERY.REVISION_COMPARISON    revision comparison
    QUERY.PUBLICATION_STATUS     publication status
    QUERY.JOB_STATUS             job status
"""

from __future__ import annotations

from typing import Any

from ..facade.envelope import Actor
from ..semantic.ids import SemanticId
from .dispatch import QueryFacade, QuerySpec
from .envelope import Query, RefusalReason, Refused
from .read_models import ReadModels


def _revision(query: Query, name: str = "revision") -> SemanticId | None:
    """Resolve a revision from `as_of` or from a named parameter.

    `as_of` wins. It is the envelope's own field, so a caller that set both
    meant the one they had to reach further to set; silently preferring the
    parameter would make the envelope field decorative.
    """
    if query.as_of is not None:
        return query.as_of
    raw = query.params.get(name)
    if raw in (None, ""):
        return None
    if isinstance(raw, SemanticId):
        return raw
    try:
        return SemanticId.parse(str(raw))
    except ValueError as exc:
        raise Refused(
            RefusalReason.BAD_REQUEST,
            f"parameter {name!r} is not a semantic ID: {exc}",
            remedy="pass a revision ID in wire form, e.g. 'rev_01J2M6W3JK8N8R4ZVX2E0B7H1A'",
        ) from None


def _required_revision(query: Query, name: str) -> SemanticId:
    revision = _revision(query, name)
    if revision is None:
        raise Refused(
            RefusalReason.BAD_REQUEST,
            f"{query.query_id} requires parameter {name!r}",
            remedy=f"pass params={{{name!r}: '<revision id>'}}",
        )
    if revision.kind.value != "rev":
        raise Refused(
            RefusalReason.BAD_REQUEST,
            f"parameter {name!r} is a {revision.kind.value!r} ID, not a revision",
            remedy="pass a 'rev_...' identifier",
        )
    return revision


# -- handlers ------------------------------------------------------------


def document_inventory(models: ReadModels, query: Query) -> dict:
    return models.document_inventory()


def geometry_properties(models: ReadModels, query: Query) -> dict:
    return models.geometry_properties(
        str(query.params.get("target", "")), query.params.get("density"),
        mass=query.params.get("mass"),
        section_plane=query.params.get("section_plane"),
        section_offset=query.params.get("section_offset"),
    )


def current_selection(models: ReadModels, query: Query) -> dict:
    return models.current_selection()


def semantic_regions(models: ReadModels, query: Query) -> dict:
    return models.semantic_regions(_revision(query))


def dependencies(models: ReadModels, query: Query) -> dict:
    return models.dependencies_and_stale_state()


def validation(models: ReadModels, query: Query) -> dict:
    return models.validation(_revision(query))


def capabilities(models: ReadModels, query: Query) -> dict:
    return models.capability_discovery(str(query.params.get("release_class", "") or ""))


def revision_comparison(models: ReadModels, query: Query) -> dict:
    return models.revision_comparison(
        _required_revision(query, "left"), _required_revision(query, "right")
    )


def publication_status(models: ReadModels, query: Query) -> dict:
    return models.publication_status()


def job_status(models: ReadModels, query: Query) -> dict:
    return models.job_status()


# -- specifications --------------------------------------------------------

#: Every §15.9 read model, with the bindings it needs and who may ask.
#:
#: `QUERY.CURRENT_SELECTION` reports a live GUI session's selection. Its
#: matrix row (automation_safe, headless n/a) is the authority on who may ask
#: (dispatch.is_permitted: the matrix wins); the fact that keeps it honest is
#: that only a live GUI session binds the selection provider, so the person
#: and an agent attached to that session are answered (PLAN-024 BUG-2825) and
#: anything headless -- a study, a worker -- is refused NO_PROVIDER. The actor
#: set below is the fallback for a runtime without the matrix row.
# D-B048-8: summaries are shown in the Inspect panel's list, so they carry no specification section marks
SPECS: tuple[QuerySpec, ...] = (
    QuerySpec(
        query_id="QUERY.DOCUMENT_INVENTORY",
        model="document_inventory",
        summary="Everything in the document, with shape measurements and region links",
        handler=document_inventory,
        requires_document=True,
    ),
    QuerySpec(
        query_id="QUERY.GEOMETRY_PROPERTIES",
        model="geometry_properties",
        summary="Measured properties of one object or subelement",
        handler=geometry_properties,
        requires_document=True,
        params=(("target", True), ("density", False), ("mass", False),
                ("section_plane", False), ("section_offset", False)),
    ),
    QuerySpec(
        query_id="QUERY.CURRENT_SELECTION",
        model="current_selection",
        summary="The user's current selection, resolved against document and regions",
        handler=current_selection,
        requires_providers=frozenset({"selection"}),
        actors=frozenset({Actor.USER, Actor.CLI, Actor.AGENT}),
    ),
    QuerySpec(
        query_id="QUERY.SEMANTIC_REGIONS",
        model="semantic_regions",
        summary="Semantic regions and their membership for one revision",
        handler=semantic_regions,
        params=(("revision", False),),
    ),
    QuerySpec(
        query_id="QUERY.DEPENDENCIES",
        model="dependencies_and_stale_state",
        summary="The chain of derived files, its status, and the evidence behind it",
        handler=dependencies,
    ),
    QuerySpec(
        query_id="QUERY.VALIDATION",
        model="validation",
        summary="The publication gates for one revision",
        handler=validation,
        params=(("revision", False),),
    ),
    QuerySpec(
        query_id="QUERY.CAPABILITIES",
        model="capability_discovery",
        summary="What this runtime exposes and on what terms",
        handler=capabilities,
        requires_graph=False,
        requires_capabilities=True,
        params=(("release_class", False),),
    ),
    QuerySpec(
        query_id="QUERY.REVISION_COMPARISON",
        model="revision_comparison",
        summary="Parameter, operation, region, and membership delta between two revisions",
        handler=revision_comparison,
        params=(("left", True), ("right", True)),
    ),
    QuerySpec(
        query_id="QUERY.PUBLICATION_STATUS",
        model="publication_status",
        summary="What has been published, and whether the head could be",
        handler=publication_status,
    ),
    QuerySpec(
        query_id="QUERY.JOB_STATUS",
        model="job_status",
        summary="Unattended job outcomes and the journal behind them",
        handler=job_status,
    ),
)

#: Keyed by ID, for the same reason `cad.HANDLERS` is: a caller that wants one
#: query should not have to scan a tuple to find it.
QUERIES: dict[str, QuerySpec] = {spec.query_id: spec for spec in SPECS}


def register_all(queries: QueryFacade) -> list[str]:
    """Register every §15.9 read model. Returns the query IDs bound.

    Mirrors `cad.register_all` / `naming.register_all` down to the return
    value, so a runtime wires its read side the way it wires its write side:

        facade = Facade(...)
        register_cad(facade)
        queries = query_facade(facade)
        register_queries(queries)
    """
    for spec in SPECS:
        queries.register(spec)
    return sorted(QUERIES)


def query_facade(
    facade: Any,
    *,
    providers: dict | None = None,
    policy: Any = None,
    register: bool = True,
    measurements: Any = None,
    deferred_validity: list | None = None,
) -> QueryFacade:
    """Build a query facade from a wired `Facade`, and register the models.

    The one call a runtime should need. It takes the Facade's collaborators --
    document, graph, regions, capabilities, journal -- and the set of
    operations the Facade actually registered, which is what makes
    `QUERY.CAPABILITIES` able to distinguish "the matrix says this exists" from
    "this runtime can run it".

    It reads private attributes of the Facade to do so. That is deliberate and
    narrow: the alternative is a public accessor on the Facade for each
    collaborator, which would widen the mutation authority's surface for the
    benefit of the read side -- the wrong trade. The Facade already exposes
    `document`, `journal`, and `capabilities()` publicly; only the graph and
    the region table are reached for, and only here.
    """
    from .dispatch import QueryFacade as _QueryFacade  # noqa: PLC0415

    if policy is None:  # D-B090-4: the facade's mode (Standard / Advanced / Developer), not the default Standard
        policy = getattr(facade, "_policy", None)
    capabilities_registry = None
    getter = getattr(facade, "capabilities", None)
    if callable(getter):
        capabilities_registry = getter()

    models = ReadModels(
        document=getattr(facade, "document", None),
        graph=getattr(facade, "_graph", None),
        regions=getattr(facade, "_regions", None),
        capabilities=capabilities_registry,
        journal=getattr(facade, "journal", None),
        providers=providers,
        policy=policy,
        bound_operations=sorted(getattr(facade, "_handlers", {})),
        measurements=measurements,  # BUG-2653: shape measurements the GUI took off its thread
        deferred_validity=deferred_validity,  # BUG-4083: BRepCheck left to the caller's thread
    )
    queries = _QueryFacade(models, capabilities=capabilities_registry, policy=policy)
    if register:
        register_all(queries)
    return queries
