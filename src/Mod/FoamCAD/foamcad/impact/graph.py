# SPDX-License-Identifier: LGPL-2.1-or-later
"""The change-impact graph: propagation, status, and what may be reused.

§14.5's second half is the one with teeth:

    Parametric studies and agents shall use the dependency graph for safe caching,
    selective reuse, and avoidance of unnecessary geometry or mesh
    regeneration.

Two operations, and the difference between them is the whole design:

  * `plan(...)` answers "if I changed this, what would I have to rebuild and
    what could I keep?" without changing anything. That is the caching
    question, and a study asks it thousands of times per sweep.
  * `apply(...)` answers the same question and *records the answer* -- the
    stages it named are now STALE and will stay that way until something says
    otherwise.

A client that can only apply cannot cache. A client that can only plan cannot
be trusted, because nothing stops it from planning and then reusing anyway.
Both exist, and `apply` is built on `plan`, so the two can never disagree.

Status is §3.11's vocabulary, unabridged: CURRENT, STALE, INVALID,
REQUIRES_REVIEW, PUBLISHABLE, PUBLISHED. The rule that makes it worth having
is also §3.11's:

    Stale or invalid artifacts must never be silently treated as current.

So freshness is asked, never assumed: `is_fresh` names the three statuses a
consumer may reuse, and everything else -- including REQUIRES_REVIEW, which is
*not* a failure -- is refused until a human or a gate says otherwise.

This is a declarative layer above `observer.DependencyState`, not a replacement
for it. The Observer maintains a `DependencyState` from what it *saw happen* to
a document; this maintains a graph from what a change *declared it would do*.
`from_dependency_state` is the bridge, so a study that starts from an observed
document does not begin by contradicting the Observer.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..observer.dependency import (
    CHAIN,
    Artifact,
    DependencyState,
    ImpactDeclaration,
)
from ..revision.model import ArtifactStatus
from .declarations import ChangeImpact, ChangeKind, coerce_kind, declared
from .stages import (
    Facet,
    ImpactError,
    downstream_of,
    earliest_stage,
    facets_of,
    stages_of,
    union,
    upstream_of,
)

#: The statuses a downstream consumer may build on. PUBLISHABLE and PUBLISHED
#: are fresher than CURRENT, not weaker: both require the validation gates
#: (Contract B.3), and a PUBLISHED artifact is immutable (§3.7).
#:
#: REQUIRES_REVIEW is deliberately absent. §12.11 makes automatic naming
#: advisory and §20.4 prefers asking to guessing, so a study must not consume a
#: region whose mapping a human has not confirmed -- even though the artifact
#: itself may be perfectly well formed.
FRESH: frozenset[ArtifactStatus] = frozenset(
    {ArtifactStatus.CURRENT, ArtifactStatus.PUBLISHABLE, ArtifactStatus.PUBLISHED}
)

#: The §3.11 prefix a publication rests on (Contract B.3). Publishing on a
#: stale membership is exactly the silent-staleness failure §3.11 forbids.
PUBLICATION_PREFIX: tuple[Artifact, ...] = (
    Artifact.AUTHORING_DOCUMENT,
    Artifact.EVALUATED_GEOMETRY,
    Artifact.SEMANTIC_MEMBERSHIPS,
    Artifact.VALIDATION_EVIDENCE,
)


class Reuse(str, Enum):
    """What a plan says about one stage.

    Three answers, not two. "Rebuild" and "reuse" are the interesting ones;
    `UNAVAILABLE` is the stage that was already stale before this change, and a
    study that confuses it with `REBUILD` will believe the change caused work
    it did not cause -- which is how an impact declaration gets blamed for a
    slow sweep and then quietly widened.
    """

    REUSE = "reuse"
    REBUILD = "rebuild"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class RecomputationPlan:
    """What one change (or one design point) costs and what it spares.

    Immutable and serialisable: a study caches it, an agent reasons about it,
    and a report cites it. None of those may mutate the graph by accident.
    """

    label: str
    facets: tuple[Facet, ...]
    #: The stages the declaration names outright.
    directly_affected: tuple[Artifact, ...]
    #: The earliest named stage and everything after it (§3.11 forward-only).
    invalidated: tuple[Artifact, ...]
    #: Upstream stages that are fresh now and stay fresh: the reuse §14.5 wants.
    reusable: tuple[Artifact, ...]
    #: Upstream stages that were already not fresh. Not this change's doing.
    unavailable: tuple[Artifact, ...]
    #: The status each invalidated stage would be given.
    invalidated_status: ArtifactStatus = ArtifactStatus.STALE

    # -- questions a study actually asks ---------------------------------

    def keeps(self, stage: Artifact) -> bool:
        """True when `stage` survives this change untouched."""
        return stage not in self.invalidated

    def rebuilds(self, stage: Artifact) -> bool:
        return stage in self.invalidated

    def disposition(self, stage: Artifact) -> Reuse:
        if stage in self.invalidated:
            return Reuse.REBUILD
        if stage in self.reusable:
            return Reuse.REUSE
        return Reuse.UNAVAILABLE

    @property
    def is_inert(self) -> bool:
        """True when the change affects no artifact at all."""
        return not self.invalidated

    @property
    def keeps_geometry(self) -> bool:
        """§14.5's "without changing geometry" / "leaves geometry current"."""
        return self.keeps(Artifact.EVALUATED_GEOMETRY)

    @property
    def keeps_semantics(self) -> bool:
        return self.keeps(Artifact.SEMANTIC_MEMBERSHIPS)

    @property
    def keeps_publication(self) -> bool:
        return self.keeps(Artifact.GEOMETRY_PUBLICATION)

    @property
    def keeps_mesh(self) -> bool:
        """§14.5's "leaves geometry and mesh current"."""
        return self.keeps(Artifact.MESH_REVISION)

    @property
    def keeps_results(self) -> bool:
        return self.keeps(Artifact.RESULT_REVISION)

    @property
    def requires_geometry_recompute(self) -> bool:
        """§14.5's "without requiring geometric recomputation", negated."""
        return self.rebuilds(Artifact.EVALUATED_GEOMETRY)

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "facets": [f.value for f in self.facets],
            "directly_affected": [s.value for s in self.directly_affected],
            "invalidated": [s.value for s in self.invalidated],
            "invalidated_status": self.invalidated_status.value,
            "reusable": [s.value for s in self.reusable],
            "unavailable": [s.value for s in self.unavailable],
            "disposition": {
                stage.value: self.disposition(stage).value for stage in CHAIN
            },
            "keeps_geometry": self.keeps_geometry,
            "keeps_mesh": self.keeps_mesh,
            "keeps_results": self.keeps_results,
            "is_inert": self.is_inert,
        }


@dataclass
class AppliedChange:
    """One entry in the graph's history.

    A study that reused a mesh has to be able to say *why* it was entitled to,
    months later and to somebody who did not run it (§21.1 is the same argument
    for the journal). The plan alone is not enough -- what matters is the plan
    that was applied, in order, against the state at the time.
    """

    label: str
    #: None where the caller supplied a raw `ImpactDeclaration` rather than a
    #: catalogue kind. Recorded as absent rather than as `UNKNOWN`: an explicit
    #: declaration is the opposite of unclassified, and labelling it UNKNOWN
    #: would make an audit of "which changes were never classified" wrong.
    kind: ChangeKind | None
    subject: str
    plan: RecomputationPlan

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "kind": self.kind.value if self.kind is not None else None,
            "subject": self.subject,
            "plan": self.plan.to_dict(),
        }


class ChangeImpactGraph:
    """§3.11's chain with a status per stage, driven by §14.5 declarations.

    Fresh graphs start STALE, matching `observer.DependencyState`: nothing has
    been computed, so nothing may be reused. Starting CURRENT would be a graph
    that lies before it has been told anything, and the lie would be in the
    safe-caching direction.
    """

    def __init__(self, *, initial: ArtifactStatus = ArtifactStatus.STALE):
        self._status: dict[Artifact, ArtifactStatus] = {s: initial for s in CHAIN}
        self._history: list[AppliedChange] = []

    # -- construction ----------------------------------------------------

    @classmethod
    def current(cls) -> "ChangeImpactGraph":
        """A graph in which every stage is CURRENT.

        The fixture for "everything has been computed and nothing has changed
        since", which is the state a study is in at the start of a sweep and
        the only state in which a reuse question has an interesting answer.
        """
        return cls(initial=ArtifactStatus.CURRENT)

    @classmethod
    def from_dependency_state(cls, state: DependencyState) -> "ChangeImpactGraph":
        """Adopt what the Observer actually saw (Contract B.3).

        The Observer's state is authoritative about the document; this class is
        authoritative about what a *declared* change would do to it. A study
        that begins from an observed document must begin from the Observer's
        answer, or its first reuse decision contradicts the thing that watched
        the document change.
        """
        graph = cls()
        for stage in CHAIN:
            graph._status[stage] = state.status(stage)
        return graph

    # -- status ----------------------------------------------------------

    def status(self, stage: Artifact) -> ArtifactStatus:
        return self._status[stage]

    def is_fresh(self, stage: Artifact) -> bool:
        """Whether a consumer may build on `stage` (§3.11's core rule)."""
        return self._status[stage] in FRESH

    def is_current(self, stage: Artifact) -> bool:
        return self._status[stage] is ArtifactStatus.CURRENT

    def set_status(self, stage: Artifact, status: ArtifactStatus) -> None:
        """Set a stage's status, enforcing the one transition that is gated.

        Contract B.3: only PUBLISHABLE may become PUBLISHED. Everything else is
        the caller's call -- an artifact can fail validation from any state,
        and a recompute can make a stale artifact current again.
        """
        if status is ArtifactStatus.PUBLISHED and self._status[stage] is not (
            ArtifactStatus.PUBLISHABLE
        ):
            raise ImpactError(
                f"cannot mark {stage.value} PUBLISHED: it is "
                f"{self._status[stage].value}, not PUBLISHABLE. Contract B.3 "
                f"admits exactly one route to PUBLISHED, so that a stale "
                f"artifact cannot be published by relabelling it (§3.11)."
            )
        self._status[stage] = status

    def mark_current(self, stage: Artifact) -> None:
        """Record that `stage` has been (re)computed."""
        self.set_status(stage, ArtifactStatus.CURRENT)

    def mark_all_current(self) -> None:
        for stage in CHAIN:
            self._status[stage] = ArtifactStatus.CURRENT

    def mark_publishable(self, stage: Artifact) -> None:
        """§13's gates passed for this stage.

        Requires CURRENT: a publishable claim about a stale artifact is the
        exact silent-staleness §3.11 forbids, and it is cheaper to refuse it
        here than to discover it in a published package.
        """
        if not self.is_current(stage):
            raise ImpactError(
                f"cannot mark {stage.value} PUBLISHABLE: it is "
                f"{self._status[stage].value}. Only a CURRENT artifact can "
                f"pass a gate (§13.1)."
            )
        self._status[stage] = ArtifactStatus.PUBLISHABLE

    def mark_published(self, stage: Artifact) -> None:
        self.set_status(stage, ArtifactStatus.PUBLISHED)

    def mark_requires_review(self, stage: Artifact) -> None:
        """A human must look (§12.11, §20.4). Not a failure, not reusable."""
        self._status[stage] = ArtifactStatus.REQUIRES_REVIEW

    def mark_invalid(self, stage: Artifact) -> None:
        """The artifact is wrong, not merely old. Propagates like any change."""
        self.invalidate_from(stage, status=ArtifactStatus.INVALID)

    @property
    def is_publishable(self) -> bool:
        """Contract B.3: the authoring-to-validation prefix must be fresh."""
        return all(self.is_fresh(stage) for stage in PUBLICATION_PREFIX)

    def stale_stages(self) -> tuple[Artifact, ...]:
        return tuple(s for s in CHAIN if not self.is_fresh(s))

    def fresh_stages(self) -> tuple[Artifact, ...]:
        return tuple(s for s in CHAIN if self.is_fresh(s))

    # -- propagation ------------------------------------------------------

    def invalidate_from(
        self, stage: Artifact, *, status: ArtifactStatus = ArtifactStatus.STALE
    ) -> tuple[Artifact, ...]:
        """Invalidate `stage` and everything downstream (§3.11).

        Forward only. Changing a solver value cannot invalidate the geometry,
        and a graph that let it would make every sweep rebuild the model.

        A PUBLISHED stage goes STALE with the rest. The package is immutable
        (§3.7) and still exists; what went stale is the *claim* that it
        reflects the current document, and that claim is what a consumer reads.
        """
        affected = downstream_of(stage)
        for downstream in affected:
            self._status[downstream] = status
        return affected

    def plan(
        self,
        change: ChangeKind | str | ImpactDeclaration | ChangeImpact,
        *,
        label: str = "",
        status: ArtifactStatus = ArtifactStatus.STALE,
    ) -> RecomputationPlan:
        """What this change would invalidate, and what would survive it.

        Pure: nothing here mutates the graph. §14.5's caching question is asked
        far more often than it is acted on, and an answer with a side effect
        cannot be asked speculatively.

        Invalidation starts at the *earliest* named stage rather than only the
        named ones. §3.14 sanctions the conservative direction, and the reason
        is concrete: if a declaration says a change affects geometry and mesh
        but forgets semantic membership, the membership is still a statement
        about faces that moved. Trusting the gaps in a declaration is trusting
        an author to have been exhaustive under time pressure.
        """
        declaration, resolved_label = _as_declaration(change, label)
        earliest = earliest_stage(declaration)

        if earliest is None:
            return RecomputationPlan(
                label=resolved_label,
                facets=(),
                directly_affected=(),
                invalidated=(),
                reusable=tuple(s for s in CHAIN if self.is_fresh(s)),
                unavailable=tuple(s for s in CHAIN if not self.is_fresh(s)),
                invalidated_status=status,
            )

        invalidated = downstream_of(earliest)
        upstream = upstream_of(earliest)
        return RecomputationPlan(
            label=resolved_label,
            facets=facets_of(declaration),
            directly_affected=stages_of(declaration),
            invalidated=invalidated,
            reusable=tuple(s for s in upstream if self.is_fresh(s)),
            unavailable=tuple(s for s in upstream if not self.is_fresh(s)),
            invalidated_status=status,
        )

    def apply(
        self,
        change: ChangeKind | str | ImpactDeclaration | ChangeImpact,
        *,
        subject: str = "",
        label: str = "",
        status: ArtifactStatus = ArtifactStatus.STALE,
    ) -> RecomputationPlan:
        """Plan the change and record it. Returns the plan that was applied."""
        plan = self.plan(change, label=label, status=status)
        for stage in plan.invalidated:
            self._status[stage] = status
        self._history.append(
            AppliedChange(
                label=plan.label,
                kind=_kind_of(change),
                subject=subject,
                plan=plan,
            )
        )
        return plan

    def plan_many(
        self,
        changes,
        *,
        label: str = "",
        status: ArtifactStatus = ArtifactStatus.STALE,
    ) -> RecomputationPlan:
        """One plan for several simultaneous changes (§14.3's one transaction).

        A design point is applied atomically, so its impact is the union of its
        parameters' declarations -- see `stages.union` for why taking the union
        rather than the widest single declaration is load-bearing.
        """
        declarations = [_as_declaration(c, "")[0] for c in changes]
        if not declarations:
            return self.plan(ImpactDeclaration(), label=label or "no change")
        return self.plan(union(*declarations), label=label or "design point", status=status)

    # -- history and serialisation ----------------------------------------

    @property
    def history(self) -> tuple[AppliedChange, ...]:
        return tuple(self._history)

    def to_dependency_state(self) -> DependencyState:
        """Hand the graph back to the Observer's own type."""
        state = DependencyState()
        for stage in CHAIN:
            state.set(stage, self._status[stage])
        return state

    def to_dict(self) -> dict:
        return {
            "chain": [s.value for s in CHAIN],
            "status": {s.value: self._status[s].value for s in CHAIN},
            "fresh": [s.value for s in self.fresh_stages()],
            "stale": [s.value for s in self.stale_stages()],
            "publishable": self.is_publishable,
            "history": [entry.to_dict() for entry in self._history],
        }


def _as_declaration(
    change: ChangeKind | str | ImpactDeclaration | ChangeImpact, label: str
) -> tuple[ImpactDeclaration, str]:
    """Accept any of the four ways a caller can name a change.

    A handler has a `ChangeKind`, a corpus file has its string, the Observer
    has an `ImpactDeclaration`, and the catalogue has a `ChangeImpact`. Making
    each caller convert would put four conversions in the product and one of
    them would be wrong.
    """
    if isinstance(change, ChangeImpact):
        return change.impact, label or change.kind.value
    if isinstance(change, ImpactDeclaration):
        return change, label or "declared impact"
    entry = declared(change)
    return entry.impact, label or entry.kind.value


def _kind_of(change) -> ChangeKind | None:
    if isinstance(change, ChangeImpact):
        return change.kind
    if isinstance(change, ImpactDeclaration):
        return None
    return coerce_kind(change)
