# SPDX-License-Identifier: LGPL-2.1-or-later
"""Advisory automatic grouping of faces into candidate regions (§12.11, §3.10).

§12.11 constrains automatic naming in one sentence -- "Automatic naming is
advisory. The UI must show the reason and confidence." -- and `suggest.py`
takes that sentence as its type signature. This module is the same sentence
applied one level up: `suggest.py` proposes *what a face should be called*,
this proposes *which faces are one thing*. The constraint does not weaken by
moving up a level, so nothing here creates, renames, or joins a region. It
returns `CandidateGroup`s, and a human decides.

That is why there is no `group()` function that returns lists of references.
A caller holding a bare list of faces cannot show a reason or a confidence, and
§3.10 -- nothing uncertified may present itself as certified -- is broken by
exactly that shape of return value: a grouping presented without its evidence
reads as a fact about the model rather than a guess about it.

**Stated signals and inferred signals are different kinds of claim.** A shared
imported label, layer, component or creating feature is the *model* grouping
the faces; FoamCAD is repeating what it was told (§8.3 preserved those names
for this). Coplanarity or an equal area is FoamCAD noticing a coincidence. The
two are given different confidence bands, and only the inferred ones can be
demoted -- see `CONFIDENCE RULE` below.

**A candidate group carries no proposed name.** `suggest.py` is the one place
that proposes names, per entity, with a reason and a confidence of its own.
Minting a second, differently derived name here would put two advisory names
for the same faces in front of a user with no way to compare them. A candidate
is identified by `key`, which states the evidence rather than an answer.

**A candidate group is proposed as unreviewed and never as accepted.** §12.15's
review states include ACCEPTED_AUTOMATIC and REVIEWED_OK; neither is reachable
from here. `proposed_review_state` is the state a group would land in *if* a
human accepted it, and it is UNREVIEWED because nobody has looked yet.
Recording an acceptance nobody performed is the counterfeit `SEM.REVIEW.RESOLVE`
already refuses.

CONFIDENCE RULE (advisory bands; not §12.15's remap thresholds)
---------------------------------------------------------------
Every confidence this module can produce is one of four literals, chosen by a
two-step rule with no arithmetic in it:

  1. Base band, by signal:
       stated signal (imported label, component, layer, feature origin)
                                          -> GROUP_STRONG    0.85
       coplanar                           -> GROUP_LIKELY    0.60
       same surface family and area       -> GROUP_PLAUSIBLE 0.35

  2. Demotion, one band, at most once: an *inferred* candidate whose members'
     outward normals do not all agree within the angle tolerance drops one
     band. Faces pointing different ways are as likely to be two boundaries as
     one -- an inlet and an outlet on a duct share a surface type, an area, and
     nothing else that matters -- so a signal that cannot tell them apart must
     say so in the number. GROUP_WEAK is the floor.

     Stated candidates are never demoted. A wall region legitimately wraps a
     body, so disagreeing normals are expected there rather than suspicious;
     demoting would express doubt about a fact we were told, which is a
     different claim from doubt about an inference we made.

The bands are literals rather than arithmetic for `suggest.py`'s reason: a
confidence that renders as 0.7999999999999999 is one a user stops reading.

Pure Python: no kernel, no FoamCAD, no region table. The grouping is a function
of a list of `EntityInfo` and is unit-testable without a document.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Sequence

from .reconcile import ConfidenceCategory
from .region import ReviewState, SurfaceType
from .rules import (
    DirectionMode,
    EntityInfo,
    directions_agree,
    natural_key,
)
from .suggest import categorise

#: Grouping confidence bands. Deliberately the same four literals `suggest.py`
#: uses: one vocabulary in front of the user, and a group at 0.35 means the
#: same strength of claim as a name at 0.35. They are NOT §12.15's thresholds
#: for accepting an unattended remap -- nothing here is ever applied
#: unattended, so these express "how hard should the UI push this".
GROUP_STRONG = 0.85  # the model itself groups them: one label, one layer
GROUP_LIKELY = 0.60  # one geometric fact that admits essentially one reading
GROUP_PLAUSIBLE = 0.35  # a geometric coincidence that admits several readings
GROUP_WEAK = 0.15  # better than proposing nothing, and not much better

#: The bands in order, strongest first. `demote` walks this list; GROUP_WEAK is
#: the floor because a proposal we would rate lower than weak is one we should
#: not be making.
BANDS: tuple[float, ...] = (GROUP_STRONG, GROUP_LIKELY, GROUP_PLAUSIBLE, GROUP_WEAK)

#: A group of one face is not a grouping; it is the state the face is already
#: in. Proposing singletons would fill a review queue with the identity
#: partition and teach users to dismiss the whole feature unread.
MIN_GROUP_SIZE = 2


def demote(confidence: float) -> float:
    """The next band down, floored at GROUP_WEAK (see CONFIDENCE RULE)."""
    for index, band in enumerate(BANDS):
        if confidence >= band:
            return BANDS[min(index + 1, len(BANDS) - 1)]
    return GROUP_WEAK


class GroupingSignal(str, Enum):
    """What made a candidate group, strongest evidence first.

    Order is the tie-break for equal confidences, so it has to be total and
    stable (§20.5): two signals landing on one band must not swap places
    between runs.
    """

    IMPORTED_LABEL = "imported_label"
    COMPONENT = "component"
    LAYER = "layer"
    FEATURE_ORIGIN = "feature_origin"
    COPLANAR = "coplanar"
    SURFACE_FAMILY = "surface_family"


#: The model told us. §8.3 preserved import labels and layers precisely so that
#: this class of signal would exist.
STATED_SIGNALS: frozenset[GroupingSignal] = frozenset(
    {
        GroupingSignal.IMPORTED_LABEL,
        GroupingSignal.COMPONENT,
        GroupingSignal.LAYER,
        GroupingSignal.FEATURE_ORIGIN,
    }
)

#: FoamCAD noticed a coincidence. Only these can be demoted.
INFERRED_SIGNALS: frozenset[GroupingSignal] = frozenset(
    {GroupingSignal.COPLANAR, GroupingSignal.SURFACE_FAMILY}
)

#: Step 1 of the confidence rule, as a table rather than a chain of `if`s, so
#: that the rule can be read off the code and compared with the docstring.
BASE_CONFIDENCE: dict[GroupingSignal, float] = {
    GroupingSignal.IMPORTED_LABEL: GROUP_STRONG,
    GroupingSignal.COMPONENT: GROUP_STRONG,
    GroupingSignal.LAYER: GROUP_STRONG,
    GroupingSignal.FEATURE_ORIGIN: GROUP_STRONG,
    GroupingSignal.COPLANAR: GROUP_LIKELY,
    GroupingSignal.SURFACE_FAMILY: GROUP_PLAUSIBLE,
}

#: §12.11's own order, used to break confidence ties deterministically (§20.5).
_SIGNAL_ORDER: dict[GroupingSignal, int] = {
    signal: index for index, signal in enumerate(GroupingSignal)
}


@dataclass(frozen=True)
class CandidateGroup:
    """One proposed region, with its justification (§12.11, §3.10).

    `advisory` and `committed` are fields rather than comments because they
    have to survive serialization: a proposal that crossed a process boundary
    and arrived looking like a decision is the failure §12.11's sentence
    guards against, and a GUI or an agent reading this record must be able to
    see that nothing was created.

    `normals_agree` and `demoted` are both recorded because they are different
    facts. The first is geometry -- do these faces point the same way -- and
    the second is what the confidence rule did about it. A reader who sees only
    the confidence cannot tell a stated group that happens to wrap a body from
    an inferred group that was marked down.
    """

    key: str
    members: tuple[str, ...]
    signal: GroupingSignal
    reason: str
    confidence: float
    normals_agree: bool = True
    demoted: bool = False
    proposed_review_state: ReviewState = ReviewState.UNREVIEWED
    advisory: bool = True
    committed: bool = False

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(
                f"group confidence must be in [0, 1], got {self.confidence}"
            )
        if len(self.members) < MIN_GROUP_SIZE:
            raise ValueError(
                f"a candidate group needs at least {MIN_GROUP_SIZE} members; "
                f"{self.key!r} has {len(self.members)}. A group of one is the "
                f"state the face is already in."
            )
        if self.committed:
            raise ValueError(
                "SEM.AUTO_GROUP proposes and does not commit (§12.11); a "
                "committed CandidateGroup is a contradiction"
            )
        if self.proposed_review_state is not ReviewState.UNREVIEWED:
            raise ValueError(
                f"a proposed group lands unreviewed, not "
                f"{self.proposed_review_state.value!r}. Nobody has looked at "
                f"it yet, and recording an acceptance nobody performed is the "
                f"counterfeit §12.15 refuses."
            )

    @property
    def confidence_category(self) -> ConfidenceCategory:
        return categorise(self.confidence)

    @property
    def size(self) -> int:
        return len(self.members)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "members": list(self.members),
            "size": self.size,
            "signal": self.signal.value,
            "reason": self.reason,
            "confidence": round(self.confidence, 4),
            "confidence_category": self.confidence_category.value,
            "normals_agree": self.normals_agree,
            "demoted": self.demoted,
            "proposed_review_state": self.proposed_review_state.value,
            "advisory": self.advisory,
            "committed": self.committed,
        }


@dataclass(frozen=True)
class GroupingContext:
    """What the grouper knows beyond the entities themselves.

    `assigned` is the §11.1 guard, and it is a *context* input rather than a
    filter a caller is trusted to apply afterwards: a face a user already named
    must never appear in a proposal, because a user accepting a plausible-
    looking group would silently re-home geometry they had already decided
    about. Filtering after the fact puts that rule in every caller, and the one
    that forgot would be the one that lost a name.
    """

    assigned: frozenset[str] = frozenset()
    angle_tol_deg: float = 5.0  # generous: this is a heuristic, not a gate
    area_rel_tol: float = 1e-9
    plane_decimals: int = 6


class RegionGrouper:
    """The §12.11 grouping engine. Proposes; never commits.

    Stateless between calls. Every signal is a separate method returning zero
    or more candidates, for `NamingAdvisor`'s reasons: a signal can be tested
    on its own, and a signal producing bad candidates can be disabled without
    unpicking a chain of `elif`s.
    """

    #: Generators in `GroupingSignal` order. Order does not decide ranking --
    #: confidence does -- but it makes ties deterministic (§20.5).
    SIGNALS: tuple[str, ...] = (
        "_by_imported_label",
        "_by_component",
        "_by_layer",
        "_by_feature_origin",
        "_by_coplanarity",
        "_by_surface_family",
    )

    def propose(
        self,
        entities: Iterable[EntityInfo],
        context: GroupingContext | None = None,
    ) -> tuple[CandidateGroup, ...]:
        """Every candidate group for these entities, strongest first.

        Returns all of them rather than a partition. The signals overlap on
        purpose -- the same six faces may be one imported label and three
        coplanar pairs -- and §12.11's whole point is that the user compares
        the evidence. Collapsing them into one answer here would make the
        choice on their behalf and then hide that it had been made.
        """
        context = context or GroupingContext()
        considered = self.considered(entities, context)

        out: list[CandidateGroup] = []
        for name in self.SIGNALS:
            out.extend(getattr(self, name)(considered, context))

        return tuple(
            sorted(
                out,
                key=lambda g: (-g.confidence, _SIGNAL_ORDER[g.signal], g.key),
            )
        )

    @staticmethod
    def considered(
        entities: Iterable[EntityInfo], context: GroupingContext | None = None
    ) -> tuple[EntityInfo, ...]:
        """The entities a proposal may draw on: faces that nobody named yet.

        Public because a caller reporting "n faces evaluated, m considered"
        needs the same number the proposal used, and recomputing it would let
        the two drift.
        """
        context = context or GroupingContext()
        return tuple(
            sorted(
                (e for e in entities if e.reference not in context.assigned),
                key=lambda e: natural_key(e.reference),
            )
        )

    # -- stated signals ---------------------------------------------------

    def _by_imported_label(self, entities, context) -> list[CandidateGroup]:
        """§8.3: the imported geometry already said these faces belong together."""
        return self._from_attribute(
            entities,
            context,
            attribute="imported_label",
            signal=GroupingSignal.IMPORTED_LABEL,
            phrase="carry the imported label",
        )

    def _by_component(self, entities, context) -> list[CandidateGroup]:
        """§12.11's source component, read as a grouping rather than a name."""
        return self._from_attribute(
            entities,
            context,
            attribute="component",
            signal=GroupingSignal.COMPONENT,
            phrase="belong to component",
        )

    def _by_layer(self, entities, context) -> list[CandidateGroup]:
        return self._from_attribute(
            entities,
            context,
            attribute="layer",
            signal=GroupingSignal.LAYER,
            phrase="are on layer",
        )

    def _by_feature_origin(self, entities, context) -> list[CandidateGroup]:
        """§12.13 rung 3 read forwards: one feature made all of these faces."""
        return self._from_attribute(
            entities,
            context,
            attribute="created_by",
            signal=GroupingSignal.FEATURE_ORIGIN,
            phrase="were created by feature",
        )

    # -- inferred signals -------------------------------------------------

    def _by_coplanarity(self, entities, context) -> list[CandidateGroup]:
        """Planar faces lying in one plane (§12.8's `coplanar_with`, in bulk).

        Only planes. OCCT reports a reference direction for a cylinder too, and
        a "coplanar" group that had quietly collected a bore's wall alongside
        the flat it opens onto would be wrong in a way the reason text hides.
        """
        buckets: dict[tuple, list[EntityInfo]] = {}
        for entity in entities:
            if entity.surface_type is not SurfaceType.PLANE or entity.normal is None:
                continue
            key = _plane_key(entity, context.plane_decimals)
            if key is None:
                continue
            buckets.setdefault(key, []).append(entity)

        out = []
        for key, members in sorted(buckets.items()):
            label = "plane:" + ",".join(_format_number(v) for v in key)
            out.append(
                self._make(
                    members,
                    context,
                    signal=GroupingSignal.COPLANAR,
                    key=f"coplanar:{label}",
                    reason=(
                        f"these {len(members)} planar faces lie in one plane "
                        f"({label}), which is usually one patch"
                    ),
                )
            )
        return [group for group in out if group is not None]

    def _by_surface_family(self, entities, context) -> list[CandidateGroup]:
        """Same analytic surface type and the same size.

        The weakest signal in the module and the one most likely to be wrong:
        on any box the opposite faces pair up, and one of those pairs is very
        often an inlet and an outlet. The demotion rule exists for this case,
        and the reason text says so rather than letting a 0.15 speak for
        itself.
        """
        by_type: dict[SurfaceType, list[EntityInfo]] = {}
        for entity in entities:
            by_type.setdefault(entity.surface_type, []).append(entity)

        out = []
        for surface_type, members in sorted(by_type.items(), key=lambda kv: kv[0].value):
            for bucket in _area_buckets(members, context.area_rel_tol):
                area = _format_number(bucket[0].area)
                out.append(
                    self._make(
                        bucket,
                        context,
                        signal=GroupingSignal.SURFACE_FAMILY,
                        key=f"surface_family:{surface_type.value}:{area}",
                        reason=(
                            f"these {len(bucket)} faces are all {surface_type.value} "
                            f"and all measure {area}; equal size is a coincidence "
                            f"as often as it is a shared role, so check the "
                            f"members before accepting"
                        ),
                    )
                )
        return [group for group in out if group is not None]

    # -- helpers ----------------------------------------------------------

    def _from_attribute(
        self, entities, context, *, attribute, signal, phrase
    ) -> list[CandidateGroup]:
        """Group on one non-empty provenance string.

        Empty is not a value. Five faces that all know nothing about their
        layer share no layer; grouping them would turn missing data into
        evidence, which is what `EntityInfo`'s "absent is None or empty, never
        a sentinel" rule exists to stop.
        """
        buckets: dict[str, list[EntityInfo]] = {}
        for entity in entities:
            value = str(getattr(entity, attribute, "") or "")
            if not value:
                continue
            buckets.setdefault(value, []).append(entity)

        out = []
        for value, members in sorted(buckets.items()):
            out.append(
                self._make(
                    members,
                    context,
                    signal=signal,
                    key=f"{signal.value}:{value}",
                    reason=(
                        f"these {len(members)} faces {phrase} {value!r}, so the "
                        f"model already groups them"
                    ),
                )
            )
        return [group for group in out if group is not None]

    def _make(
        self, members: Sequence[EntityInfo], context, *, signal, key, reason
    ) -> CandidateGroup | None:
        """Apply the confidence rule and build the candidate, or drop it.

        Returns None for a group below `MIN_GROUP_SIZE` rather than raising:
        every generator produces singletons routinely (a box has six distinct
        planes and therefore six coplanar singletons), and that is a normal
        outcome, not an error.
        """
        if len(members) < MIN_GROUP_SIZE:
            return None

        agree = _normals_agree(members, context.angle_tol_deg)
        base = BASE_CONFIDENCE[signal]
        demoted = (not agree) and signal in INFERRED_SIGNALS
        confidence = demote(base) if demoted else base
        if demoted:
            reason += (
                "; confidence reduced one band because the members' outward "
                "normals disagree, so they may be two boundaries rather than one"
            )
        return CandidateGroup(
            key=key,
            members=tuple(m.reference for m in members),
            signal=signal,
            reason=reason,
            confidence=confidence,
            normals_agree=agree,
            demoted=demoted,
        )


def _normals_agree(members: Sequence[EntityInfo], angle_tol_deg: float) -> bool:
    """Do every member's outward normals point the same way?

    Measured against the first member rather than pairwise: agreement with a
    common reference is transitive within the tolerance in the way pairwise
    agreement is not, so the answer does not depend on which pair was compared
    first (§20.5).

    A member with no normal makes the answer False. "We could not tell" and
    "they agree" are different answers, and only one of them should raise a
    group's confidence.
    """
    normals = [m.normal for m in members]
    if any(normal is None for normal in normals):
        return False
    reference = normals[0]
    return all(
        directions_agree(normal, reference, DirectionMode.SAME, angle_tol_deg)
        for normal in normals[1:]
    )


def _plane_key(entity: EntityInfo, decimals: int) -> tuple | None:
    """A canonical (direction, offset) key for the plane a face lies in.

    The direction is sign-normalized, so a face and its back-to-back twin land
    in the same plane rather than in two -- which is the truth about a
    zero-thickness baffle, and is also why the demotion rule then marks the
    pair down for disagreeing normals.

    A rounded key rather than a distance test: bucketing is a grouping problem,
    and "is a within tolerance of b" is not transitive, so a tolerance-based
    pass would place faces differently depending on which it examined first.
    The cost is a grid rather than a metric -- two faces straddling a rounding
    boundary land in different buckets. That is the conservative direction
    (§20.4): it proposes two smaller groups instead of one wrong one.
    """
    normal = entity.normal
    if normal is None:
        return None
    magnitude = sum(component * component for component in normal) ** 0.5
    if magnitude < 1e-12:
        return None
    unit = [component / magnitude for component in normal]
    # Sign-normalize on the first component that is not (within rounding) zero.
    for component in unit:
        if round(component, decimals) != 0.0:
            if component < 0.0:
                unit = [-value for value in unit]
            break
    offset = sum(c * u for c, u in zip(entity.centroid, unit))
    return (
        round(unit[0], decimals),
        round(unit[1], decimals),
        round(unit[2], decimals),
        round(offset, decimals),
    )


def _area_buckets(
    members: Sequence[EntityInfo], relative_tolerance: float
) -> list[list[EntityInfo]]:
    """Split faces into equal-area buckets, deterministically.

    Single linkage over the list sorted by (area, reference): a new bucket
    starts where the gap to the previous face exceeds the tolerance. The sort
    key is total, so the result does not depend on the input order (§20.5),
    which a pairwise "is a equal to b" pass would.

    Single linkage can chain -- a close to b, b close to c, a far from c. At a
    relative tolerance of 1e-9 that needs a billion faces in an arithmetic
    progression; the alternative, a fixed grid, splits two genuinely equal
    areas that happen to straddle a boundary, which is the failure real
    geometry actually produces.
    """
    ordered = sorted(members, key=lambda e: (e.area, natural_key(e.reference)))
    buckets: list[list[EntityInfo]] = []
    for entity in ordered:
        if buckets:
            previous = buckets[-1][-1].area
            slack = relative_tolerance * max(abs(previous), abs(entity.area), 1.0)
            if abs(entity.area - previous) <= slack:
                buckets[-1].append(entity)
                continue
        buckets.append([entity])
    return buckets


def _format_number(value: float) -> str:
    """A short, stable rendering for a key and a reason line.

    Keys appear in an artifact a corpus compares, so `1e-16` versus `0.0` for
    the same plane would be a spurious difference; and a reason line reading
    "all measure 2399.9999999999995" is one a user stops trusting.
    """
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def high_confidence(
    groups: Iterable[CandidateGroup], *, minimum_confidence: float = GROUP_LIKELY
) -> tuple[CandidateGroup, ...]:
    """The candidates a UI should put in front of a user first (§12.11).

    Not "the candidates a caller may apply". There is no such set: every
    candidate needs a human, and a helper named for applicability would invite
    a caller to skip one. The default is GROUP_LIKELY because a plausible group
    is worth showing and a weak one is worth showing *after* it.
    """
    return tuple(g for g in groups if g.confidence >= minimum_confidence)
