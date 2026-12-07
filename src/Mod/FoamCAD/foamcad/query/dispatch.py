# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamCAD query facade (Architecture Contract A.6, Master Plan §15.9).

The read-side twin of `facade/dispatch.py`. Where the Facade owns the one
mutation path, this owns the one *read* path, and for the same reason §3.5
gives for the write side: a GUI panel that built its own view of product state
would be a second implementation of FoamCAD business logic living in the GUI.

The two dispatchers are deliberately the same shape -- a typed request envelope
carrying actor and source, a registry keyed by operation ID, a permission check
before anything runs, and a result object that reports refusal as data rather
than as an exception. A developer who has read one has read both. What differs
is what a read does *not* need: no lifecycle, no transaction, no
reconciliation, no journal entry. §15.2's states exist because a mutation can
be cancelled, rolled back, or sent to review; a query can do none of those, and
modelling it as though it could would imply guarantees that are not there.

**Governance note (open).** §15.9's read models have no rows in the Capability
Assurance Matrix. This dispatcher is written for a world in which they do: when
`registry` contains a row for a query ID, that row decides permission through
the same `is_permitted` the Facade uses, and the spec's declared actor set is
the fallback until then. `capability_gaps()` reports exactly which rows are
missing, so the gap is visible in the product rather than only in a plan
document -- §6.8's rule is that narrative claims are not acceptance criteria,
and a capability that quietly governs itself is a narrative claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from ..capability.modes import ModePolicy, default_policy
from ..capability.registry import CapabilityRegistry, RegistryError
from ..facade.envelope import Actor, Source
from ..semantic.ids import SemanticId
from .envelope import (
    Provenance,
    Query,
    QueryError,
    QueryResult,
    QueryStatus,
    Refusal,
    RefusalReason,
    Refused,
)
from .read_models import MODEL_VERSIONS, PROVIDER_NAMES, ReadModels

#: Actors that may ask anything a human may ask. Reads are not mutations, so
#: the default is permissive -- §15.5's stricter automation standard is about
#: what automation may *do*, and refusing an agent the ability to see the model
#: it is about to be judged on would produce worse proposals, not safer ones.
#: A spec narrows this where a query's answer is genuinely sensitive.
ALL_ACTORS: frozenset[Actor] = frozenset(Actor)


class ReadModel(Protocol):
    """A read model. Called with the bound `ReadModels` and the query."""

    def __call__(self, models: ReadModels, query: Query) -> dict: ...


@dataclass(frozen=True)
class QuerySpec:
    """One registered query, and what it needs to be answerable.

    The requirements are declared rather than checked inside the model, so a
    refusal is uniform: every "no document is bound" refusal has the same
    reason code, the same remedy wording, and the same shape, whichever query
    produced it. A model that checked its own bindings would produce eleven
    slightly different ways of saying the same thing.
    """

    query_id: str
    model: str
    summary: str
    handler: ReadModel
    #: Bindings without which the answer would be a guess.
    requires_document: bool = False
    requires_graph: bool = True
    requires_capabilities: bool = False
    #: Providers (§15.9's out-of-App services) this query cannot answer without.
    requires_providers: frozenset[str] = frozenset()
    #: Who may ask, until the capability matrix carries a row for this query.
    actors: frozenset[Actor] = ALL_ACTORS
    #: Query parameters, `{name: required}`.
    params: tuple[tuple[str, bool], ...] = ()

    def __post_init__(self) -> None:
        if self.model not in MODEL_VERSIONS:
            raise QueryError(
                f"query {self.query_id!r} declares model {self.model!r}, which has "
                f"no entry in MODEL_VERSIONS; §15.9 read models must be versioned"
            )
        unknown = sorted(self.requires_providers - PROVIDER_NAMES)
        if unknown:
            raise QueryError(
                f"query {self.query_id!r} requires unknown provider(s) {unknown}; "
                f"known providers are {sorted(PROVIDER_NAMES)}"
            )

    @property
    def model_version(self) -> int:
        return MODEL_VERSIONS[self.model]

    def to_dict(self) -> dict:
        return {
            "query_id": self.query_id,
            "model": self.model,
            "model_version": self.model_version,
            "summary": self.summary,
            "requires_document": self.requires_document,
            "requires_graph": self.requires_graph,
            "requires_capabilities": self.requires_capabilities,
            "requires_providers": sorted(self.requires_providers),
            "actors": sorted(a.value for a in self.actors),
            "params": [
                {"name": name, "required": required} for name, required in self.params
            ],
        }


class QueryFacade:
    """The single read authority for FoamCAD clients (§15.9, Contract A.6).

    Holds no mutable state beyond its registry, which is why it is safe to
    build one per request, per panel, or per worker. It never touches the
    Facade: a query facade that could reach `execute` would be one refactor
    away from a query with a side effect.
    """

    def __init__(
        self,
        models: ReadModels,
        *,
        capabilities: CapabilityRegistry | None = None,
        policy: ModePolicy | None = None,
    ):
        self._models = models
        self._capabilities = capabilities
        self._policy = policy or default_policy()
        self._specs: dict[str, QuerySpec] = {}

    # -- registry --------------------------------------------------------

    def register(self, spec: QuerySpec) -> None:
        """Bind one query.

        Unlike `Facade.register`, this does not refuse an operation missing
        from the capability matrix -- if it did, no query could be registered
        at all, because §15.9's read models have no rows yet (see the module
        docstring). What it does instead is refuse a *duplicate*, which is the
        failure that can actually happen here: two registrations for one ID
        would make the answer depend on import order.
        """
        if spec.query_id in self._specs:
            raise QueryError(
                f"query {spec.query_id!r} is already registered; a second "
                f"registration would make the answer depend on import order"
            )
        self._specs[spec.query_id] = spec

    def __contains__(self, query_id: object) -> bool:
        return query_id in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def __iter__(self):
        return iter(sorted(self._specs.values(), key=lambda s: s.query_id))

    @property
    def models(self) -> ReadModels:
        return self._models

    def query_ids(self) -> list[str]:
        return sorted(self._specs)

    def spec(self, query_id: str) -> QuerySpec:
        try:
            return self._specs[query_id]
        except KeyError:
            raise QueryError(f"unknown query {query_id!r}") from None

    # -- the one read path -----------------------------------------------

    def execute(self, query: Query) -> QueryResult:
        """Answer one query, or refuse it legibly.

        Never raises for anything a caller can encounter in normal use. A
        client rendering a panel must be able to write one call site and branch
        on `status`; forcing it to wrap every read in a try/except is how a
        missing document becomes a traceback in a user's face.
        """
        spec = self._specs.get(query.query_id)
        if spec is None:
            return self._refuse(
                query,
                RefusalReason.UNKNOWN_QUERY,
                f"no such query: {query.query_id!r}",
                remedy=f"one of: {', '.join(self.query_ids()) or '(none registered)'}",
            )

        permitted, reason = self.is_permitted(spec, actor=query.actor)
        if not permitted:
            return self._refuse(query, RefusalReason.NOT_PERMITTED, reason, spec=spec)

        missing = self._missing_binding(spec)
        if missing is not None:
            return self._refuse(query, missing.reason, missing.message, remedy=missing.remedy, spec=spec)

        # IF-10: an unknown key (a typo) is refused, not silently ignored.
        unknown = sorted(set(query.params) - {name for name, _ in spec.params})
        if unknown:
            return self._refuse(
                query,
                RefusalReason.BAD_REQUEST,
                f"{query.query_id} does not accept parameter(s) {unknown}",
                remedy=f"accepted: {sorted(name for name, _ in spec.params)}",
                spec=spec,
            )
        for name, required in spec.params:
            if required and query.params.get(name) in (None, ""):
                return self._refuse(
                    query,
                    RefusalReason.BAD_REQUEST,
                    f"{query.query_id} requires parameter {name!r}",
                    remedy=f"pass params={{{name!r}: ...}}",
                    spec=spec,
                )

        try:
            payload = spec.handler(self._models, query)
        except Refused as refusal:
            return QueryResult(
                status=QueryStatus.REFUSED,
                query_id=query.query_id,
                model=spec.model,
                model_version=spec.model_version,
                provenance=self._provenance(),
                refusal=refusal.refusal,
                message=refusal.refusal.message,
            )
        except Exception as exc:  # noqa: BLE001 - reported, never propagated
            return QueryResult(
                status=QueryStatus.FAILED,
                query_id=query.query_id,
                model=spec.model,
                model_version=spec.model_version,
                provenance=self._provenance(),
                message=f"{type(exc).__name__}: {exc}",
            )

        provenance = _provenance_from(payload) or self._provenance()
        warnings = []
        if not self._has_matrix_row(query.query_id):
            # Visible, once, on the answer that is governed by a spec rather
            # than by the matrix. §3.10's rule is that uncertified behaviour
            # must not be presented as certified, and silence here would
            # present exactly that.
            warnings.append(
                f"{query.query_id} has no Capability Assurance Matrix row; "
                f"permission came from the query spec (§6.8 gap)"
            )

        return QueryResult(
            status=QueryStatus.ANSWERED,
            query_id=query.query_id,
            model=spec.model,
            model_version=spec.model_version,
            payload=payload,
            provenance=provenance,
            warnings=warnings,
            message="answered",
        )

    # -- convenience ------------------------------------------------------

    def ask(
        self,
        query_id: str,
        *,
        actor: Actor = Actor.USER,
        source: Source = Source.API,
        as_of: SemanticId | None = None,
        request_id: str = "",
        **params: Any,
    ) -> QueryResult:
        """`execute` for callers that are not building a Query by hand.

        The GUI and the CLI both read several models to paint one panel, and
        making each of those five lines long would push them toward reaching
        into `ReadModels` directly -- which is the traversal §15.9 removes.
        """
        return self.execute(
            Query(
                query_id=query_id,
                actor=actor,
                source=source,
                params=params,
                as_of=as_of,
                request_id=request_id,
            )
        )

    def catalog(self, *, actor: Actor = Actor.USER) -> dict:
        """Every registered query, with what it needs and whether it can run.

        §15.6: clients discover availability rather than hardcoding it. The
        read side needs this as much as the command side does -- a panel that
        assumed `QUERY.CURRENT_SELECTION` works everywhere would be broken in
        every headless profile, and would find out at run time.
        """
        rows = []
        for spec in self:
            permitted, reason = self.is_permitted(spec, actor=actor)
            missing = self._missing_binding(spec)
            row = spec.to_dict()
            row.update(
                {
                    "permitted": permitted,
                    "permission_reason": reason,
                    "available": permitted and missing is None,
                    "unavailable_reason": missing.message if missing else "",
                    "matrix_row": self._has_matrix_row(spec.query_id),
                }
            )
            rows.append(row)

        return {
            "model": "query_catalog",
            "envelope_actor": actor.value,
            "queries": rows,
            "counts": {
                "queries": len(rows),
                "available": sum(1 for r in rows if r["available"]),
                "permitted": sum(1 for r in rows if r["permitted"]),
                "matrix_rows": sum(1 for r in rows if r["matrix_row"]),
            },
            "read_models": self._models.catalog(),
            "capability_gaps": self.capability_gaps(),
        }

    def capability_gaps(self) -> list[str]:
        """Query IDs with no Capability Assurance Matrix row (§6.8).

        Reported rather than papered over. Artifact 1 is the authority for what
        FoamCAD claims to certify, and a query family governed only by its own
        source code is a claim with no evidence behind it.
        """
        return [s.query_id for s in self if not self._has_matrix_row(s.query_id)]

    # -- permission -------------------------------------------------------

    def is_permitted(self, spec: QuerySpec, *, actor: Actor) -> tuple[bool, str]:
        """Decide whether `actor` may ask `spec` (§15.5, §15.6).

        The matrix wins where it has an opinion. That ordering is the point:
        when QUERY.* rows land, permission moves to the CSV without a line
        changing here, and until then the spec's declared actor set is the
        honest second-best rather than an unconditional yes.
        """
        if self._capabilities is not None and spec.query_id in self._capabilities:
            try:
                return self._capabilities.is_permitted(spec.query_id, actor=actor.value)
            except RegistryError as exc:  # pragma: no cover - defensive
                return False, str(exc)

        if actor not in spec.actors:
            return False, (
                f"{spec.query_id} may be asked by "
                f"{', '.join(sorted(a.value for a in spec.actors))}; "
                f"{actor.value} may not"
            )
        return True, f"{spec.query_id} is a read model; reads do not mutate (§15.9)"

    def _has_matrix_row(self, query_id: str) -> bool:
        return self._capabilities is not None and query_id in self._capabilities

    def _missing_binding(self, spec: QuerySpec) -> Refusal | None:
        """The first binding this query needs and does not have, or None."""
        if spec.requires_document and not self._models.has_document:
            return Refusal(
                reason=RefusalReason.NO_DOCUMENT,
                message=f"{spec.query_id} needs a document and none is bound",
                remedy="open a document, or construct the Facade with document=...",
            )
        if spec.requires_graph and self._models.revision is None:
            return Refusal(
                reason=RefusalReason.NO_DOCUMENT,
                message=f"{spec.query_id} needs a revision graph and none is bound",
                remedy="construct the query facade from a Facade that owns a graph",
            )
        if spec.requires_capabilities and self._capabilities is None:
            return Refusal(
                reason=RefusalReason.NO_PROVIDER,
                message=f"{spec.query_id} needs the capability matrix and none is bound",
                remedy="construct with capabilities=CapabilityRegistry.from_csv()",
            )
        for name in sorted(spec.requires_providers):
            if not self._models.has_provider(name):
                return Refusal(
                    reason=RefusalReason.NO_PROVIDER,
                    message=(
                        f"{spec.query_id} needs the {name!r} service and none is bound"
                    ),
                    remedy=(
                        f"construct the read models with providers={{{name!r}: ...}}; "
                        f"the {name} service lives outside the App layer (Contract 7)"
                    ),
                )
        return None

    # -- helpers -----------------------------------------------------------

    def _provenance(self) -> Provenance:
        return self._models._provenance()  # noqa: SLF001 - same package, one owner

    def _refuse(
        self,
        query: Query,
        reason: RefusalReason,
        message: str,
        *,
        remedy: str = "",
        spec: QuerySpec | None = None,
    ) -> QueryResult:
        return QueryResult(
            status=QueryStatus.REFUSED,
            query_id=query.query_id,
            model=spec.model if spec else "",
            model_version=spec.model_version if spec else 0,
            provenance=self._provenance(),
            refusal=Refusal(reason=reason, message=message, remedy=remedy),
            message=message,
        )


def _provenance_from(payload: dict) -> Provenance | None:
    """Lift the provenance a read model already embedded in its payload.

    The model knows which revision it read -- `semantic_regions` may have been
    asked for a historical one -- and the envelope must agree with the payload
    rather than restating the head. A disagreement between the two would be a
    result that is self-contradictory about the most important fact it carries.
    """
    if not isinstance(payload, dict):
        return None
    raw = payload.get("provenance")
    if not isinstance(raw, dict):
        return None
    return Provenance(
        document=str(raw.get("document", "")),
        revision=str(raw.get("revision", "")),
        parent_revision=raw.get("parent_revision"),
        head_revision=str(raw.get("head_revision", "")),
        is_head=bool(raw.get("is_head", True)),
    )
