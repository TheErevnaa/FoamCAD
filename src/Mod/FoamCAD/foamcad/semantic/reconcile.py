# SPDX-License-Identifier: LGPL-2.1-or-later
"""Semantic reconciliation (Master Plan 12.13, 12.14, 12.15) — the RG2 engine.

This is the module the whole product rests on. §27 lists topological naming as
risk #1, and §1 makes the promise it protects: downstream must reference a
semantic region ID, never a raw `Face17`. When geometry changes, *something*
has to decide which new face is the old `inlet`. This is that something.

**The objective is not maximum automation.** §12.15 states it plainly:

    The primary safety objective is zero incorrect automatic remaps within the
    certified corpus, not maximum automation.

and §20.4 gives the tie-break:

    Incorrect automatic mapping is more dangerous than asking for review.

That inverts the usual instinct. A remapper that resolves 95% of cases and is
wrong 1% of the time is *worse than useless* here: a wrong remap silently
applies an inlet boundary condition to a wall, and every downstream artifact —
mesh, case, results, report — is confidently wrong. A remapper that resolves
70% and asks about the rest is a good day's work.

So the acceptance rule is deliberately severe, and severest where it matters:

  * **Critical regions** (inlet, outlet, periodic, interface, baffle, fan disk,
    porous jump) auto-accept **only on exact evidence** — an unchanged
    signature, or a lineage the operation itself recorded. Anything inferred
    goes to review. This is what buys pass criterion 1.
  * **Non-critical regions** may auto-accept on a high-confidence unique match.
  * **Any** competing candidate inside the ambiguity margin sends the region to
    review, whatever its score.

§12.15 is explicit that a similarity score alone is never sufficient:

    Automatic acceptance requires ... a unique mapping, compatible lineage or
    parent context, valid adjacency, valid semantic role, a complete boundary
    partition, and no competing candidate within the configured ambiguity
    margin.

`_ACCEPT` encodes that as a conjunction, not a weighted sum. A weighted sum
would let a very high similarity outvote a failed invariant, which is exactly
the trade §12.15 forbids.

Pure Python: signatures are plain data, so the whole ladder is testable on a
bare interpreter and runs in a Worker (§19.5).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from enum import Enum

from .ids import SemanticId
from .region import (
    GeometricSignature,
    PublishIntent,
    RegionStatus,
    RegionTable,
    ReviewState,
    SemanticRegion,
    SurfaceType,
    TopologicalEntityRef,
    signature_hash,
)

#: Intents whose whole-object members name a tool, not the model it shapes;
#: they stay on the consumed object instead of following its consumer.
_PINNED_INTENTS = frozenset({
    PublishIntent.EXCLUDED,
    PublishIntent.CONSTRUCTION_ONLY,
    PublishIntent.INTERMEDIATE_TOOL,
    PublishIntent.SUPPRESSED,
})

# ---------------------------------------------------------------------------
# Calibrated thresholds — RG2's deliverable (artifact 4 §8 records these as
# unset pending this gate).
#
# Calibrated against the §20.3 corpus in Test/rg2_reconciliation_check.py. The
# numbers are not taste: each is the loosest value that still yields zero
# incorrect automatic remaps of critical regions across every corpus case.
# ---------------------------------------------------------------------------

#: A non-critical region auto-accepts at or above this similarity.
ACCEPT_THRESHOLD = 0.95

#: Below this, evidence is too weak even for review — the region is
#: invalidated, because offering a reviewer a 0.3-confidence guess is asking
#: them to rubber-stamp noise.
REVIEW_THRESHOLD = 0.60

#: If the runner-up scores within this of the winner, the match is ambiguous
#: and goes to review regardless of the winner's score. §12.15: "no competing
#: candidate within the configured ambiguity margin".
AMBIGUITY_MARGIN = 0.05

#: A critical region auto-accepts only at this similarity — i.e. exact, within
#: floating-point noise. Nothing inferred is good enough for an inlet.
CRITICAL_ACCEPT_THRESHOLD = 0.999999

#: Signature comparison tolerances. Deliberately tight: two faces that differ
#: by more than this are different faces for reconciliation's purposes, and
#: saying so is safer than stretching to match them.
AREA_REL_TOL = 1e-6
POSITION_TOL_MM = 1e-6

#: How many already-mapped neighbours must contradict a candidate before
#: adjacency vetoes it.
#:
#: Not 1. Losing one neighbour is what ordinary edits *do*: a fillet inserts a
#: face between two faces that used to touch, and a veto at 1 would send every
#: filleted model to review — the reconciler would be conservative in the
#: useless direction, refusing correct answers rather than wrong ones.
#:
#: Losing *every* mapped neighbour is a different claim. A face whose entire
#: mapped neighbourhood landed somewhere else is not that face, whatever it
#: resembles. Below this count adjacency stays silent rather than guessing —
#: §12.15's "an unknown is not a failure", the same rule `_lineage_ok` follows.
ADJACENCY_MIN_WITNESSES = 2


class MappingMethod(str, Enum):
    """The §12.13 ladder, in its normative order.

    Order is the whole point: geometric similarity is rung 6, *below* history,
    lineage, and labels. Lineage beats resemblance, because two faces can look
    identical and mean different things, while a lineage record is a statement
    about what the operation actually did.
    """

    HISTORY = "modelling_history"  # 1
    STACK_LINEAGE = "direct_edit_stack"  # 2
    PARENT_LINEAGE = "parent_feature_lineage"  # 3
    IMPORTED_LABEL = "imported_label"  # 4
    EXACT_EQUIVALENCE = "exact_geometric_equivalence"  # 5
    SIGNATURE = "geometric_signature"  # 6
    RULE = "rule_based_selector"  # 7
    ADJACENCY = "adjacency_to_mapped"  # 8
    USER_REVIEW = "user_review"  # 9
    NONE = "no_evidence"


#: Methods that constitute *exact* evidence — a statement about what happened,
#: not an inference from what things look like. Only these can auto-accept a
#: critical region.
EXACT_METHODS: frozenset[MappingMethod] = frozenset(
    {
        MappingMethod.HISTORY,
        MappingMethod.STACK_LINEAGE,
        MappingMethod.PARENT_LINEAGE,
        MappingMethod.EXACT_EQUIVALENCE,
    }
)


class ConfidenceCategory(str, Enum):
    """§12.15 confidence bands."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class Outcome(str, Enum):
    """What §12.15's policy decided."""

    ACCEPTED = "accepted_automatic"
    REVIEW = "requires_review"
    INVALIDATED = "invalidated"


@dataclass(frozen=True)
class Candidate:
    """One possible new home for an old member."""

    reference: TopologicalEntityRef
    score: float
    method: MappingMethod


@dataclass
class MappingEvidence:
    """Why we believe a mapping (§12.15, Contract C.1 part 5).

    §12.15 enumerates what must be recorded, and this is that list. It exists so
    that an automatic remap can be *audited* — pass criterion 4 is "complete
    mapping evidence for every automatically remapped critical region", and an
    accept with no evidence is indistinguishable from a guess.
    """

    method: MappingMethod = MappingMethod.NONE
    confidence: float = 0.0
    confidence_category: ConfidenceCategory = ConfidenceCategory.NONE
    candidate_count: int = 0
    score_separation: float = 0.0
    ambiguity_margin: float = AMBIGUITY_MARGIN
    unique: bool = False
    lineage_compatible: bool = False
    adjacency_valid: bool = False
    role_compatible: bool = False
    before_signature: str = ""
    after_signature: str = ""
    is_critical: bool = False
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "method": self.method.value,
            "confidence": round(self.confidence, 9),
            "confidence_category": self.confidence_category.value,
            "candidate_count": self.candidate_count,
            "score_separation": round(self.score_separation, 9),
            "ambiguity_margin": self.ambiguity_margin,
            "unique": self.unique,
            "lineage_compatible": self.lineage_compatible,
            "adjacency_valid": self.adjacency_valid,
            "role_compatible": self.role_compatible,
            "before_signature": self.before_signature,
            "after_signature": self.after_signature,
            "is_critical": self.is_critical,
            "reasons": self.reasons,
        }


@dataclass
class RegionOutcome:
    """What happened to one region across the edit."""

    sem_id: SemanticId
    display_name: str
    outcome: Outcome
    status: RegionStatus
    members_before: int = 0
    members_after: int = 0
    evidence: list[MappingEvidence] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def is_critical(self) -> bool:
        return any(e.is_critical for e in self.evidence)

    @property
    def split(self) -> bool:
        """§12.14: one face became several."""
        return self.members_after > self.members_before > 0

    @property
    def merged(self) -> bool:
        """§12.14: several faces became one."""
        return 0 < self.members_after < self.members_before

    def to_dict(self) -> dict:
        return {
            "sem_id": str(self.sem_id),
            "display_name": self.display_name,
            "outcome": self.outcome.value,
            "status": self.status.value,
            "members_before": self.members_before,
            "members_after": self.members_after,
            "split": self.split,
            "merged": self.merged,
            "evidence": [e.to_dict() for e in self.evidence],
            "notes": self.notes,
        }


@dataclass
class ReconciliationReport:
    """The result of reconciling one revision against its parent."""

    from_revision: SemanticId
    to_revision: SemanticId
    outcomes: list[RegionOutcome] = field(default_factory=list)

    @property
    def accepted(self) -> list[RegionOutcome]:
        return [o for o in self.outcomes if o.outcome is Outcome.ACCEPTED]

    @property
    def review(self) -> list[RegionOutcome]:
        return [o for o in self.outcomes if o.outcome is Outcome.REVIEW]

    @property
    def invalidated(self) -> list[RegionOutcome]:
        return [o for o in self.outcomes if o.outcome is Outcome.INVALIDATED]

    @property
    def blocks_publication(self) -> bool:
        """§12.15: low/missing/conflicting invalidates and blocks publication."""
        return bool(self.invalidated or self.review)

    def summary(self) -> dict[str, int]:
        return {
            "accepted": len(self.accepted),
            "requires_review": len(self.review),
            "invalidated": len(self.invalidated),
        }

    def to_dict(self) -> dict:
        return {
            "from_revision": str(self.from_revision),
            "to_revision": str(self.to_revision),
            "summary": self.summary(),
            "blocks_publication": self.blocks_publication,
            "thresholds": {
                "accept": ACCEPT_THRESHOLD,
                "critical_accept": CRITICAL_ACCEPT_THRESHOLD,
                "review": REVIEW_THRESHOLD,
                "ambiguity_margin": AMBIGUITY_MARGIN,
            },
            "outcomes": [o.to_dict() for o in self.outcomes],
        }


# ---------------------------------------------------------------- scoring


def _signature_key(sig: GeometricSignature) -> str:
    """A compact, comparable rendering, for the evidence chain."""
    radius = "-" if sig.radius is None else f"{sig.radius:.6f}"
    return (
        f"{sig.surface_type.value}|{sig.area:.6f}|"
        f"{sig.centroid[0]:.6f},{sig.centroid[1]:.6f},{sig.centroid[2]:.6f}|{radius}"
    )


def _exactly_equal(a: GeometricSignature, b: GeometricSignature) -> bool:
    """Rung 5: exact geometric equivalence.

    Exact means exact. A face that moved by 1 micron is not the same face; it
    is a face that moved, and pretending otherwise is how a wrong remap starts.
    """
    return _signature_kind(a, b) and _distance(a.centroid, b.centroid) <= POSITION_TOL_MM


def _signature_kind(a: GeometricSignature, b: GeometricSignature) -> bool:
    """The same surface, area and radius, wherever the two lie."""
    if a.surface_type != b.surface_type:
        return False
    if a.area <= 0 or abs(a.area - b.area) / max(a.area, 1e-12) > AREA_REL_TOL:
        return False
    if (a.radius is None) != (b.radius is None):
        return False
    if a.radius is not None and abs(a.radius - b.radius) > POSITION_TOL_MM:
        return False
    return True


def _same_normal(a: GeometricSignature, b: GeometricSignature) -> bool:
    """Both normals known and pointing the same way (rung 5 tie-break only)."""
    na, nb = getattr(a, "normal", None), getattr(b, "normal", None)
    if not na or not nb:
        return False
    la, lb = math.sqrt(sum(x * x for x in na)), math.sqrt(sum(x * x for x in nb))
    if la < 1e-12 or lb < 1e-12:
        return False
    return sum(x * y for x, y in zip(na, nb)) / (la * lb) > 1.0 - 1e-6


def _on_surface(a: GeometricSignature, b: GeometricSignature) -> bool:
    """Whether the two may be parts of one face: the same kind, radius and side, and for planes the same plane."""
    if a.surface_type != b.surface_type or (a.radius is None) != (b.radius is None) or (
            a.radius is not None and abs(a.radius - b.radius) > POSITION_TOL_MM):
        return False
    if a.surface_type is not SurfaceType.PLANE:
        return True
    return _same_normal(a, b) and abs(sum(
        n * (p - q) for n, p, q in zip(b.normal, a.centroid, b.centroid))) <= POSITION_TOL_MM


def _are_parts(parts: list, whole: GeometricSignature) -> bool:
    """Whether `parts`, two or more, make up `whole`: its area is their sum and its centre is theirs."""
    area = sum(p.area for p in parts)
    if len(parts) < 2 or area <= 0 or abs(area - whole.area) > AREA_REL_TOL * area:
        return False
    return _distance([sum(p.area * p.centroid[i] for p in parts) / area for i in range(3)],
                     whole.centroid) <= POSITION_TOL_MM


def _distance(a, b) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def similarity(a: GeometricSignature, b: GeometricSignature) -> float:
    """Rung 6: a geometric-signature score in [0, 1].

    A different surface type scores 0 outright rather than blending: a plane is
    not a slightly-different cylinder, and letting area agreement pull that
    score up would be nonsense.
    """
    if a.surface_type != b.surface_type:
        return 0.0

    scores = []

    denominator = max(a.area, b.area, 1e-12)
    scores.append(1.0 - min(abs(a.area - b.area) / denominator, 1.0))

    # Normalise centroid distance by a length derived from the faces, so the
    # score means the same thing on a 1 mm feature and a 1 m one.
    #
    # The scale uses BOTH areas. Deriving it from `a` alone made similarity
    # asymmetric -- similarity(a, b) != similarity(b, a) -- so the score
    # depended on which face happened to be called "before". That is arbitrary,
    # and an arbitrary input to a mapping decision is a coin flip wearing a
    # number.
    scale = max(math.sqrt(max(a.area, b.area, 1e-12)), 1e-6)
    scores.append(1.0 / (1.0 + _distance(a.centroid, b.centroid) / scale))

    if a.normal is not None and b.normal is not None:
        dot = sum(x * y for x, y in zip(a.normal, b.normal))
        scores.append(max(0.0, min(1.0, (dot + 1.0) / 2.0)))

    if a.radius is not None and b.radius is not None:
        denominator = max(a.radius, b.radius, 1e-12)
        scores.append(1.0 - min(abs(a.radius - b.radius) / denominator, 1.0))

    return sum(scores) / len(scores)


def _categorise(confidence: float) -> ConfidenceCategory:
    if confidence >= ACCEPT_THRESHOLD:
        return ConfidenceCategory.HIGH
    if confidence >= REVIEW_THRESHOLD:
        return ConfidenceCategory.MEDIUM
    if confidence > 0:
        return ConfidenceCategory.LOW
    return ConfidenceCategory.NONE


# ---------------------------------------------------------------- the gate


def _accept(evidence: MappingEvidence) -> tuple[bool, list[str]]:
    """§12.15's acceptance gate. A conjunction, never a weighted sum.

    Returns (accept, reasons_to_refuse). Every invariant must hold; a very high
    similarity cannot outvote a failed one, which is the trade §12.15 forbids.
    """
    refusals: list[str] = []

    if not evidence.unique:
        refusals.append(
            f"{evidence.candidate_count} candidates matched; §12.15 requires a "
            f"unique mapping"
        )

    if evidence.candidate_count > 1 and evidence.score_separation < evidence.ambiguity_margin:
        refusals.append(
            f"the runner-up is within {evidence.score_separation:.4f} of the "
            f"winner (margin {evidence.ambiguity_margin}); §20.4 makes a coin "
            f"flip worse than asking"
        )

    if not evidence.lineage_compatible:
        refusals.append("the candidate's parent body or lineage is incompatible")

    if not evidence.role_compatible:
        refusals.append("the candidate's semantic role is incompatible")

    if not evidence.adjacency_valid:
        refusals.append("adjacency to already-mapped entities is inconsistent")

    if evidence.is_critical:
        # This single branch is what buys RG2 pass criterion 1. A critical
        # region is one whose misassignment silently corrupts a simulation, so
        # nothing *inferred* is good enough: the evidence must be a statement
        # about what the operation did, or an exact geometric match.
        if evidence.method not in EXACT_METHODS:
            refusals.append(
                f"critical region: evidence is {evidence.method.value}, which is "
                f"inferred rather than exact. §12.15 requires stricter "
                f"invariants for inlets, outlets, interfaces, baffles, fan "
                f"disks, periodic pairs, and porous jumps."
            )
        if evidence.confidence < CRITICAL_ACCEPT_THRESHOLD:
            refusals.append(
                f"critical region: confidence {evidence.confidence:.6f} < "
                f"{CRITICAL_ACCEPT_THRESHOLD}"
            )
    elif evidence.confidence < ACCEPT_THRESHOLD:
        refusals.append(
            f"confidence {evidence.confidence:.4f} < {ACCEPT_THRESHOLD}"
        )

    return (not refusals), refusals


# ------------------------------------------------------------ reconciler


class Reconciler:
    """Reconcile semantic regions across a geometry change (§12.13-12.15).

    `lineage` is the operation's own record of what it did — `{old_ref: [new
    refs]}`. When an operation can say "I split Face3 into Face7 and Face8",
    that is rung 1/2 evidence and beats anything geometric. Most operations
    cannot say it yet; those fall to rungs 5-6.
    """

    def __init__(
        self,
        *,
        lineage: dict[str, list[str]] | None = None,
        imported_labels: dict[str, str] | None = None,
        rule_matches: dict[str, list[str]] | None = None,
        consumers: dict[str, list[str]] | None = None,
        before: dict[str, GeometricSignature] | None = None,
        held: frozenset[str] = frozenset(),
    ):
        self._lineage = lineage or {}
        #: BUG-018: `{after ref: before ref}` for every face that came through
        #: the edit unchanged -- same body, same signature -- built from the
        #: document's signatures before the command ran. Rung 6 must not offer
        #: one of these for a *different* member: that face is still the face
        #: it was, and the member it is offered for went away.
        self._unchanged: dict[str, str] = {}
        self._before = before or {}
        #: Bodies whose faces all came through under their own names.
        self._same_bodies: set[str] = set()
        #: F-11-27: bodies in error. Their shape is not theirs, so `after` leaves them out and what names them
        #: stays as it is until they compute again.
        self._held = held
        self._now: dict[str, GeometricSignature] = {}
        self._bodies: set[str] = set()  #: with faces now
        self._instead: dict[str, list[str]] = {}  #: `_became` of the bodies that are gone
        #: `{object name: [top-level object names]}`: which surviving objects
        #: now contain an object that an operation consumed. A Pull or a
        #: Boolean replaces a solid with a feature built on it; the dependency
        #: graph says so, and that is what a volume region follows.
        self._consumers = consumers or {}
        self._labels = imported_labels or {}
        #: Rung 7, injected exactly as `lineage` is: `{sem_id: [after refs]}`,
        #: the region's saved selection rule already evaluated against the new
        #: geometry. The caller re-runs the rule because evaluating it needs
        #: `FaceInfo` from the kernel, and the semantic layer stays pure
        #: (Contract 7). The reconciler's job is to weigh the answer, not to
        #: compute it — the same division that keeps rungs 1-2 injected.
        self._rule_matches = rule_matches or {}
        #: What each (region, target revision) claimed BEFORE reconciliation
        #: first ran on it.
        #:
        #: Reconciliation writes the child's membership, so a second run over
        #: the same revision pair would otherwise read its own output as the
        #: input and reach a different verdict -- typically
        #: `exact_geometric_equivalence` the second time where the first run
        #: had to reason from adjacency. 20.5 requires "deterministic mapping
        #: for repeated processing of the same revision", so the original
        #: claim is snapshotted once and reused.
        self._sources: dict[tuple, tuple] = {}
        #: Rung 8's working memory: `{(body, before face hash): {after refs}}` for
        #: faces already mapped this run. Populated as regions are reconciled
        #: in sorted order, so what a later region sees is a deterministic
        #: function of the input (pass criterion 3).
        self._images: dict[tuple[str, str], set[str]] = {}

    def reconcile(
        self,
        table: RegionTable,
        *,
        from_revision: SemanticId,
        to_revision: SemanticId,
        after: dict[str, GeometricSignature],
    ) -> ReconciliationReport:
        """Map every region's membership from one revision to the next.

        `after` maps the new revision's references to their signatures. Regions
        are processed in stable ID order so the result is deterministic (pass
        criterion 3) — dict iteration order must never leak into a mapping
        decision.
        """
        report = ReconciliationReport(from_revision=from_revision, to_revision=to_revision)
        claimed: set[str] = set()
        was = {(sig.parent_body, _signature_key(sig)): ref for ref, sig in self._before.items()}
        self._unchanged = {
            ref: was[(sig.parent_body, _signature_key(sig))]
            for ref, sig in after.items()
            if (sig.parent_body, _signature_key(sig)) in was
        }
        self._same_bodies = {sig.parent_body for sig in self._before.values()} - {
            sig.parent_body for one, other in ((self._before, after), (after, self._before))
            for ref, sig in one.items() if ref not in other or _signature_key(other[ref]) != _signature_key(sig)}
        # Rung 8 remembers only within one run. A Reconciler reused for a
        # second reconcile must not see the first one's mappings, or the same
        # inputs would produce different evidence the second time — pass
        # criterion 3 fails silently, which is the worst way for it to fail.
        self._images = {}
        self._now, self._bodies, self._instead = after, {sig.parent_body for sig in after.values()}, {}
        self._seed_images(table, from_revision, after)
        prior_review = {sid: r.review_state for sid, r in table.regions.items()}

        for sem_id in sorted(table.regions, key=str):
            region = table.regions[sem_id]
            key = (sem_id, from_revision)
            if key not in table.memberships:
                continue

            outcome = self._reconcile_region(
                table, region, from_revision, to_revision, after, claimed
            )
            report.outcomes.append(outcome)

        self._apply_remainder_rules(table, report, from_revision, to_revision, after, prior_review)
        return report

    def _apply_remainder_rules(self, table, report, from_revision, to_revision, after, prior_review) -> None:
        """BUG-2296: re-derive rule-based regions ("every face of these objects nobody else claims").

        Runs once every other region has its final membership. A rule region is accepted -- and its
        review state put back -- only when the faces the rule selects are exactly as many as the
        region held before, so the partition kept its size; any other outcome keeps the ladder's
        answer (review or unmapped), because a changed face count is a changed partition.
        """
        outcomes = {o.sem_id: o for o in report.outcomes}
        for sem_id in sorted(table.regions, key=str):
            region = table.regions[sem_id]
            if not region.remainder_of:
                continue
            outcome = outcomes.get(sem_id)
            # BUG-2326: a rule region that holds nothing (made before any face was free, or by a build that
            # did not derive members at creation) is filled from the rule; one given members in this very
            # command is left as it is.
            empty = outcome is None or outcome.members_before <= 0
            if empty:
                current = table.memberships.get((sem_id, to_revision))
                if current is not None and current.members:
                    continue
            # the rule follows a body into the one result built on it (a Fill)
            objects = set(region.remainder_of).union(
                *(c for o in region.remainder_of if len(c := self._became(o)) == 1))
            held: set[str] = set()
            for other_id, other in table.regions.items():
                if other_id == region.sem_id:
                    continue
                key = (other_id, to_revision)
                if key in table.memberships:
                    held.update(f"{r.object_name}.{r.subelement}" for r in table.memberships[key].members if r.subelement)
            was = table.memberships.get((region.sem_id, from_revision))
            template = was.members[0] if was is not None and was.members else TopologicalEntityRef("", "", "")
            remainder = sorted(
                (reference for reference in after
                 if _ref(reference, template).object_name in objects
                 and _ref(reference, template).subelement.startswith("Face")
                 and (lambda r: f"{r.object_name}.{r.subelement}")(_ref(reference, template)) not in held),
                key=str)
            if empty:
                if not remainder:
                    continue
                if outcome is None:
                    outcome = RegionOutcome(sem_id, region.display_name, Outcome.ACCEPTED, RegionStatus.CURRENT)
                    report.outcomes.append(outcome)
            elif len(remainder) != outcome.members_before + (len(was.lost) if was is not None else 0):
                # F-11-19: the same faces, less those another region names now (the sides of a contact pair)
                current = table.memberships.get((sem_id, to_revision))
                freed = {f"{r.object_name}.{r.subelement}" for r in current.members} - held if current is not None else set()
                if (outcome.outcome is not Outcome.ACCEPTED or not freed or current.lost  # faces that are gone: F-11-28
                        or freed != {(lambda r: f"{r.object_name}.{r.subelement}")(_ref(x, template)) for x in remainder}):
                    continue
            target = table.membership(region.sem_id, to_revision)
            for stale in list(target.members):
                target.remove(stale)
            for reference in remainder:
                target.add(_ref(reference, template), after.get(reference))
            region.review_state = (was.review_before if was is not None and was.lost else None) or prior_review.get(
                outcome.sem_id, region.review_state)
            target.forget_lost()
            target.status = RegionStatus.CURRENT
            outcome.outcome = Outcome.ACCEPTED
            outcome.status = RegionStatus.CURRENT
            outcome.members_after = target.member_count
            outcome.notes.append(
                ("rule-based membership filled: %d face(s) of %s that no other region claims (the region was empty)"
                 if empty else
                 "rule-based membership re-derived: %d face(s) of %s that no other region claims "
                 "(face count unchanged), accepted without review" if len(remainder) >= outcome.members_before else
                 "rule-based membership re-derived: %d face(s) of %s; the others belong to another region now")
                % (len(remainder), ", ".join(sorted(objects))))
            if region.review_state is ReviewState.INVALIDATED:   # it had lost its faces; the rule found new ones
                region.review_state = ReviewState.UNREVIEWED

    def _seed_images(
        self,
        table: RegionTable,
        from_revision: SemanticId,
        after: dict[str, GeometricSignature],
    ) -> None:
        """Learn where the confidently-matched faces went, before mapping.

        Rung 8 asks "where did my neighbours land?", so it needs the answer for
        the whole model, not for the part of it that happens to sort first.
        Regions are visited in stable ID order, and stable IDs are ULIDs — they
        sort by creation time. Without this pass a region would be able to use
        adjacency only against regions created *before* it, so whether a face
        could be rescued would depend on the order someone happened to name
        things in months earlier. That is deterministic, which is not the same
        as defensible.

        Read-only: it matches, but claims nothing and writes no membership. Its
        only product is `_images`. Rungs 7-8 are disabled here because they are
        the rungs that consume `_images` — letting them run while it is still
        being built is the order-dependence this pass exists to remove.
        """
        claimed: set[str] = set()
        for sem_id in sorted(table.regions, key=str):
            if (sem_id, from_revision) not in table.memberships:
                continue
            region = table.regions[sem_id]
            before = table.membership(sem_id, from_revision)
            for member in sorted(before.members, key=str):
                signature = before.signatures.get(str(member))
                evidence, matches = self._match(
                    member, signature, region, after, claimed, lower_rungs=False
                )
                accept, _ = _accept(evidence)
                if accept and matches:
                    for reference in matches:
                        claimed.add(str(reference))
                    self._record_image(signature, matches)

    def _reconcile_region(
        self,
        table: RegionTable,
        region: SemanticRegion,
        from_revision: SemanticId,
        to_revision: SemanticId,
        after: dict[str, GeometricSignature],
        claimed: set[str],
    ) -> RegionOutcome:
        # Asked before `membership()` below, which is get-or-create and would
        # otherwise make the answer yes by asking the question.
        touched = table.has_membership(region.sem_id, to_revision)
        before = table.membership(region.sem_id, from_revision)
        target = table.membership(region.sem_id, to_revision)

        # What gets remapped is what the region claims NOW, on the child --
        # not what its parent claimed.
        #
        # The Facade seeds a child revision with its parent's members so a
        # handler can read them, and a handler may then edit that membership:
        # SEM.SURFACE.ADD_MEMBER adds faces, MERGE absorbs a source region's
        # faces, SPLIT moves some out. Re-deriving from the parent discarded
        # every one of those edits. MERGE was the worst case, because it also
        # deleted the source region: the absorbed faces ended up belonging to
        # nothing at all, and SEM.FIND_UNASSIGNED reported them missing while
        # the command reported success.
        #
        # Reading the child instead is not a weaker check. When no handler
        # touched membership the child is exactly the parent's seed, so the
        # geometry remapping below behaves as it always did; when a handler did
        # touch it, the deliberate edit is what gets carried across the
        # geometry change, which is the only reading under which both the edit
        # and the remap can be true at once.
        # `touched` (read above) distinguishes the two cases that both present
        # as "the child has no members": a handler deliberately emptied the
        # region, or the child was simply never seeded.
        key = (region.sem_id, to_revision)
        if key in self._sources:
            # A repeat over the same revision pair reuses the original claim,
            # never the membership this method wrote last time (20.5).
            source_members, source_signatures, source_lost = self._sources[key]
            source_members = list(source_members)
            source_signatures = dict(source_signatures)
        elif touched:
            source_members = list(target.members)
            source_signatures = dict(target.signatures)
            source_lost = list(target.lost)
        else:
            # Never seeded: remap the parent's claim, which is what this method
            # has always done and what the geometry ladder expects.
            source_members = list(before.members)
            source_signatures = dict(before.signatures)
            source_lost = list(before.lost)
            target.review_before = before.review_before
        self._sources.setdefault(
            key, (tuple(source_members), dict(source_signatures), tuple(source_lost))
        )

        # Reconciliation *defines* the child's membership; it does not add to
        # it. Without clearing, stale references would survive alongside the
        # new ones: after a Boolean turned Face17 into Face22 the region would
        # claim both, and Face17 no longer exists -- publication would carry a
        # face token that resolves to nothing.
        for stale in list(target.members):
            target.remove(stale)

        outcome = RegionOutcome(
            sem_id=region.sem_id,
            display_name=region.display_name,
            outcome=Outcome.ACCEPTED,
            status=RegionStatus.CURRENT,
            members_before=before.member_count,
        )

        mapped: list[TopologicalEntityRef] = []
        worst = Outcome.ACCEPTED
        lost: list[GeometricSignature] = []
        for signature in source_lost:
            back = self._returned(signature, after, claimed)
            if back is None:
                lost.append(signature)
            else:
                mapped.append(_ref(back, _NOWHERE))
                claimed.add(back)
        newly_lost = len(lost)
        joined = self._joined(source_signatures, after, claimed)

        for member in sorted(source_members, key=str):
            signature = self._with_origins(str(member), source_signatures.get(str(member)))
            if str(member) in joined:  # §12.14: the faces of this region that are one face now
                reference = joined[str(member)]
                evidence = MappingEvidence(
                    method=MappingMethod.EXACT_EQUIVALENCE, confidence=1.0, confidence_category=ConfidenceCategory.HIGH,
                    candidate_count=1, score_separation=1.0, unique=True, lineage_compatible=True, adjacency_valid=True,
                    role_compatible=True, is_critical=region.is_critical, before_signature=_signature_key(signature),
                    after_signature=_signature_key(after[reference]))
                matches = [_ref(reference, member)]
            else:
                evidence, matches = self._match(member, signature, region, after, claimed)
            outcome.evidence.append(evidence)

            accept, refusals = _accept(evidence)
            evidence.reasons = refusals

            if accept and matches:
                for reference in matches:
                    mapped.append(reference)
                    claimed.add(str(reference))
                # Only an accepted mapping becomes a witness for rung 8. A
                # member sitting in review is precisely the one we are not sure
                # about, and letting it vouch for its neighbours would build
                # inference on unconfirmed inference — one reviewer's mistake
                # would then propagate outwards through the neighbourhood
                # instead of staying put. Pass criterion 1 is worth the
                # smaller witness pool.
                self._record_image(signature, matches)
            elif evidence.confidence >= REVIEW_THRESHOLD and matches:
                worst = Outcome.REVIEW
                for reference in matches:
                    mapped.append(reference)
                    claimed.add(str(reference))
            else:
                worst = Outcome.INVALIDATED
                if signature is not None:
                    lost.append(signature)
        newly_lost = len(lost) > newly_lost

        # F-11-28: what is gone stays known, and the region is out of date until it is back or a person decides
        if newly_lost and not source_lost and target.review_before is None:
            target.review_before = region.review_state
        target.lost = lost
        if source_lost and not lost and target.review_before is not None and worst is Outcome.ACCEPTED:
            region.review_state, target.review_before = target.review_before, None
        if lost:
            target.status = RegionStatus.STALE
        elif target.status is RegionStatus.STALE and worst is Outcome.ACCEPTED and region.review_state not in (
                ReviewState.PENDING_REVIEW, ReviewState.INVALIDATED):
            target.status = RegionStatus.CURRENT

        # §12.14: a face that disappears leaves the region unmapped.
        if not mapped:
            if source_members or source_lost:   # F-11-24: the region itself says so, until its geometry is assigned again
                target.status = RegionStatus.UNMAPPED
                region.review_state = ReviewState.INVALIDATED
            outcome.outcome = Outcome.INVALIDATED
            outcome.status = RegionStatus.UNMAPPED
            outcome.notes.append(
                "no member could be mapped: the geometry this region named is "
                "gone. §12.16 blocks publication for a required boundary."
            )
            return outcome

        for reference in mapped:
            source = source_signatures if reference.object_name in self._held else after
            target.add(reference, source.get(str(reference)))
        if target.status is RegionStatus.UNMAPPED:
            target.status = RegionStatus.CURRENT

        outcome.members_after = target.member_count
        outcome.outcome = worst
        outcome.status = (
            RegionStatus.CURRENT
            if worst is Outcome.ACCEPTED
            else RegionStatus.PARTIALLY_UNMAPPED
        )

        if worst is not Outcome.ACCEPTED:
            region.review_state = ReviewState.PENDING_REVIEW

        # §12.14: a split keeps the stable ID, and warns if it may introduce a
        # new boundary meaning.
        if outcome.split:
            outcome.notes.append(
                f"§12.14: one face became {outcome.members_after}. The region "
                f"keeps its stable ID and all children join it, but a split can "
                f"introduce a new boundary meaning — check whether these faces "
                f"still belong together."
            )
            if region.is_critical:
                outcome.outcome = Outcome.REVIEW
                outcome.notes.append(
                    "the region is critical, so the split goes to review rather "
                    "than being accepted automatically (§12.15)."
                )
                region.review_state = ReviewState.PENDING_REVIEW

        if outcome.merged:
            outcome.notes.append(
                f"§12.14: {outcome.members_before} faces became "
                f"{outcome.members_after}. Identity survives because every "
                f"source belonged to this region."
            )

        return outcome

    def _with_origins(self, key, signature):
        """A signature of a file saved before it told what its face comes from learns it from the face itself."""
        now = self._before.get(key)
        if signature is None or signature.origins or now is None or not _exactly_equal(signature, now):
            return signature
        return replace(signature, origins=now.origins, alone=now.alone)

    def _match(
        self,
        member: TopologicalEntityRef,
        signature: GeometricSignature | None,
        region: SemanticRegion,
        after: dict[str, GeometricSignature],
        claimed: set[str],
        lower_rungs: bool = True,
    ) -> tuple[MappingEvidence, list[TopologicalEntityRef]]:
        """Walk the §12.13 ladder for one member. First rung to answer wins.

        `lower_rungs=False` stops at rung 6, for `_seed_images` — see there.
        """
        evidence = MappingEvidence(
            is_critical=region.is_critical,
            before_signature=_signature_key(signature) if signature else "",
        )

        if member.object_name in self._held:
            evidence.method = MappingMethod.HISTORY
            evidence.confidence = 1.0
            evidence.confidence_category = ConfidenceCategory.HIGH
            evidence.candidate_count = 1
            evidence.score_separation = 1.0
            evidence.unique = evidence.lineage_compatible = True
            evidence.adjacency_valid = evidence.role_compatible = True
            evidence.after_signature = evidence.before_signature
            return evidence, [member]

        # -- a whole object is not a subelement ---------------------------
        #
        # A volume region names a *solid*, so its member has no subelement --
        # `TopologicalEntityRef("Rotor", "", "doc")`. The ladder below is built
        # for faces: it matches geometric signatures, and no signature is ever
        # stored for a whole object. So a volume region fell to "the member has
        # no stored signature" and was invalidated by the next geometry
        # mutation. Every volume region, every time: FC6's fluid volumes and
        # FC7's volume regions could not survive an edit at all.
        #
        # It needs no ladder. §12.18's warning is about subelements -- `Face17`
        # is a fact about one revision -- and an object's *Name* is the stable
        # handle FoamCAD itself guarantees, which is why the whole adapter
        # resolves by Name and never by Label (§16.3). So the honest rule is:
        # the reference survives if the object does. That is a statement about
        # what exists, not an inference from what it looks like, which is why
        # this reports HISTORY rather than a similarity score.
        if not member.subelement:
            still_there = any(
                reference.startswith(f"{member.document_name}#{member.object_name}.")
                or reference.startswith(f"{member.object_name}.")
                for reference in after
            )
            if still_there:
                evidence.method = MappingMethod.HISTORY
                evidence.confidence = 1.0
                evidence.confidence_category = ConfidenceCategory.HIGH
                evidence.candidate_count = 1
                evidence.score_separation = 1.0
                evidence.unique = True
                evidence.lineage_compatible = True
                evidence.adjacency_valid = True
                evidence.role_compatible = True
                evidence.after_signature = str(member)
                return evidence, [member]

            images = sorted(set(self._became(member.object_name)))
            if images and region.intent in _PINNED_INTENTS:
                # An exclusion names the tool itself, which is still in the
                # document as an operand. Moving it onto the consumer would
                # exclude the model the tool was used to shape.
                images = [member.object_name]
            if images:
                # The object is still in the document, as an operand of the
                # feature(s) that replaced it. One consumer is a fact read off
                # the dependency graph; several (the solid feeds two results)
                # is a choice a person must confirm.
                evidence.method = MappingMethod.HISTORY
                evidence.candidate_count = len(images)
                evidence.unique = len(images) == 1
                evidence.lineage_compatible = True
                evidence.adjacency_valid = True
                evidence.role_compatible = True
                evidence.score_separation = 1.0 if evidence.unique else 0.0
                evidence.confidence = 1.0 if evidence.unique else REVIEW_THRESHOLD
                evidence.confidence_category = (
                    ConfidenceCategory.HIGH if evidence.unique else ConfidenceCategory.MEDIUM
                )
                refs = [TopologicalEntityRef(name, "", member.document_name) for name in images]
                evidence.after_signature = ", ".join(str(r) for r in refs)
                return evidence, refs

            evidence.method = MappingMethod.NONE
            evidence.reasons = [
                f"the object {member.object_name!r} is no longer in the "
                f"document, so the volume this region named does not exist"
            ]
            return evidence, []

        # -- rungs 1-2: the operation told us what it did -----------------
        recorded = self._lineage.get(str(member)) or self._lineage.get(member.subelement)
        if recorded:
            # A bare "FaceN" stays on the member's object; "doc#Obj.FaceN"
            # names a face of another object (a Pull's new result, ISSUE-26).
            refs = [_ref(r, member) for r in recorded]
            evidence.method = MappingMethod.STACK_LINEAGE
            evidence.confidence = 1.0
            evidence.confidence_category = ConfidenceCategory.HIGH
            evidence.candidate_count = 1
            evidence.score_separation = 1.0
            evidence.unique = True
            evidence.lineage_compatible = True
            # Not computed, and deliberately: adjacency is rung 8, and this is
            # rung 2. Letting an inference from what the neighbours look like
            # veto the operation's own record of what it did would invert the
            # ladder that §12.13 exists to impose.
            evidence.adjacency_valid = True
            evidence.role_compatible = True
            evidence.after_signature = ", ".join(recorded)
            return evidence, refs

        if signature is None:
            evidence.method = MappingMethod.NONE
            evidence.reasons = [
                "the member has no stored signature, so there is nothing to "
                "match against. It predates signature capture."
            ]
            return evidence, []

        # -- rung 5a: the face is still there, unchanged -------------------
        #
        # TI-E-013. `claimed` keeps two regions from being *remapped* onto the
        # same new face. It must not decide ownership of a face that did not
        # move: when two published regions both name Face1 (a user error that
        # SEM.DETECT_OVERLAP and SEM.VALIDATE exist to report), the region
        # reconciled second found Face1 claimed and lost it -- or was moved
        # onto a look-alike face and sent to pending_review -- on the next
        # unrelated command. The overlap vanished from every check and a face
        # nobody named appeared assigned. An unchanged face under its own name
        # is identity, not inference, so it maps to itself and the partition
        # gates see the overlap the user actually created.
        # F-11-25: so it is with a face of another body in the same place. The
        # normal, or the rest of the body, tells the two faces on the joint of
        # a compound apart, which an edit may have renumbered.
        own = str(member)
        if (own in after and _exactly_equal(signature, after[own])
                and (own in claimed or signature.parent_body in self._same_bodies
                     or _same_normal(signature, after[own]))):
            evidence.method = MappingMethod.EXACT_EQUIVALENCE
            evidence.confidence = 1.0
            evidence.confidence_category = ConfidenceCategory.HIGH
            evidence.candidate_count = 1
            evidence.score_separation = 1.0
            evidence.unique = True
            evidence.lineage_compatible = self._lineage_ok(signature, after[own])
            evidence.adjacency_valid, _, _ = self._adjacency(signature, after[own], after)
            evidence.role_compatible = True
            evidence.after_signature = _signature_key(after[own])
            return evidence, [member]

        # -- rung 5: exact geometric equivalence ---------------------------
        exact = [
            reference
            for reference, candidate in sorted(after.items())
            if reference not in claimed and _exactly_equal(signature, candidate)
        ]
        # F-11-25: the body decides. A face of another body in the same place
        # -- a copy, a hidden variant, the source of a Pull to a new body
        # (ISSUE-26) or of an assembly occurrence (BUG-3462) -- is not this
        # face, and it does not put this one in doubt. BUG-018: when only the
        # other body has it -- the fluid's side of a CHT interface, left behind
        # when the wall's face went -- the member is unmapped.
        exact = [r for r in exact if self._lineage_ok(signature, after[r])]
        if len(exact) > 1:
            # ISSUE-26: the two faces on the joint of a multi-solid compound
            # coincide (same type, area, centroid) and face opposite ways, one
            # per solid. The stored normal says which side was named; only a
            # tie that survives it -- a truly symmetric part -- goes to review.
            aligned = [r for r in exact if _same_normal(signature, after[r])]
            if len(aligned) == 1:
                exact = aligned
        if len(exact) == 1:
            evidence.method = MappingMethod.EXACT_EQUIVALENCE
            evidence.confidence = 1.0
            evidence.confidence_category = ConfidenceCategory.HIGH
            evidence.candidate_count = 1
            evidence.score_separation = 1.0
            evidence.unique = True
            evidence.lineage_compatible = self._lineage_ok(signature, after[exact[0]])
            evidence.adjacency_valid, _, _ = self._adjacency(
                signature, after[exact[0]], after
            )
            evidence.role_compatible = True
            evidence.after_signature = _signature_key(after[exact[0]])
            return evidence, [_ref(exact[0], member)]

        if len(exact) > 1:
            # Genuinely identical faces — a symmetric part. §12.15 requires
            # uniqueness, so this is review, not a coin flip.
            evidence.method = MappingMethod.EXACT_EQUIVALENCE
            evidence.confidence = 1.0
            evidence.confidence_category = ConfidenceCategory.HIGH
            evidence.candidate_count = len(exact)
            evidence.score_separation = 0.0
            evidence.unique = False
            evidence.lineage_compatible = True
            evidence.adjacency_valid, _, _ = self._adjacency(
                signature, after[exact[0]], after
            )
            evidence.role_compatible = True
            evidence.after_signature = ", ".join(exact)
            return evidence, [_ref(exact[0], member)]

        # -- the element names: what the faces come from (F-11-28) ----------
        family = None
        beside = [r for r, c in after.items() if self._lineage_ok(signature, c)] if signature.origins else []
        named = {r: after[r] for r in beside if after[r].origins}
        if named:
            family = self._family(signature, named)
            if not family:  # one that does not say what it comes from may be it: the rungs below decide
                family = [r for r in beside if r not in named]
            free = [r for r in family if r not in claimed and self._unchanged.get(r, own) == own]
            if not free:
                evidence.method = MappingMethod.NONE
                evidence.reasons = ["the face is not in the model now: no face comes from what it came from"]
                return evidence, []
            if signature.alone and free[0] in named:
                # One face is it, whatever its size and place now. Several are its pieces, or one of another kind:
                # a person says what the name means.
                one = len(family) == 1 and after[free[0]].surface_type == signature.surface_type
                evidence.method = MappingMethod.HISTORY
                evidence.confidence = 1.0
                evidence.confidence_category = ConfidenceCategory.HIGH
                evidence.candidate_count = len(family)
                evidence.score_separation = 1.0 if one else 0.0
                evidence.unique = one
                evidence.lineage_compatible = evidence.adjacency_valid = evidence.role_compatible = True
                evidence.after_signature = ", ".join(_signature_key(after[r]) for r in free)
                return evidence, [_ref(r, member) for r in free]

        if family is None:  # no names: the faces that this one is cut into (a split body)
            pieces = [r for r, c in sorted(after.items())
                      if r not in claimed and self._lineage_ok(signature, c) and _on_surface(c, signature)]
            if _are_parts([after[r] for r in pieces], signature):
                evidence.method = MappingMethod.SIGNATURE
                evidence.confidence = 1.0
                evidence.confidence_category = ConfidenceCategory.HIGH
                evidence.candidate_count = len(pieces)
                evidence.lineage_compatible = evidence.adjacency_valid = evidence.role_compatible = True
                evidence.after_signature = ", ".join(_signature_key(after[r]) for r in pieces)
                return evidence, [_ref(r, member) for r in pieces]

        # -- rung 6: geometric signature ------------------------------------
        # BUG-018 residual: a face that came through unchanged is still some
        # other face. The removed r15 bore stub scored 0.77 against an outer
        # r20 stub that had not moved, and was proposed as its successor.
        own = str(member)
        scored = sorted(
            (
                (similarity(signature, candidate), reference)
                for reference, candidate in after.items()
                if reference not in claimed
                and self._unchanged.get(reference, own) == own
                and (family is None or reference in family)
            ),
            key=lambda pair: (-pair[0], pair[1]),
        )
        # BUG-018: likewise here. A conjugate face -- the fluid's side of a
        # CHT interface -- ties the wall face on score, and the name then
        # broke the tie, so each side took the other body's face. A compatible
        # candidate is ranked alone; failing one, the best score is still
        # reported below, but it proposes no member.
        compatible = [pair for pair in scored if self._lineage_ok(signature, after[pair[1]])]
        if compatible and compatible[0][0] >= REVIEW_THRESHOLD:
            scored = compatible
        if not scored:
            evidence.method = MappingMethod.NONE
            evidence.reasons = ["no unclaimed candidate faces remain"]
            return evidence, []

        best_score, best_ref = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0.0

        evidence.method = MappingMethod.SIGNATURE
        evidence.confidence = best_score
        evidence.confidence_category = _categorise(best_score)
        evidence.candidate_count = sum(1 for s, _ in scored if s >= REVIEW_THRESHOLD)
        evidence.score_separation = best_score - runner_up
        evidence.unique = evidence.candidate_count <= 1
        evidence.lineage_compatible = self._lineage_ok(signature, after[best_ref])
        evidence.adjacency_valid, _, _ = self._adjacency(signature, after[best_ref], after)
        evidence.role_compatible = True
        evidence.after_signature = _signature_key(after[best_ref])

        if best_score >= REVIEW_THRESHOLD:
            if not evidence.lineage_compatible:
                return evidence, []
            if family is None and (region.is_critical or not evidence.unique):
                # BUG-5127: a cut took a part out of the face and left several. The person who is asked sees them all.
                left = [r for r in pieces if self._unchanged.get(r, own) == own]
                if best_ref in left and len(left) > 1 and sum(after[r].area for r in left) < signature.area:
                    evidence.unique, evidence.candidate_count = False, len(left)
                    evidence.after_signature = ", ".join(_signature_key(after[r]) for r in left)
                    return evidence, [_ref(r, member) for r in left]
            return evidence, [_ref(best_ref, member)]

        # Rung 6 could not see it. Resemblance has run out, but a rule the user
        # wrote or a neighbourhood we have already mapped may still know.
        weak = evidence
        if not lower_rungs:
            return weak, []
        others = claimed if family is None else claimed.union(r for r in after if r not in family)
        for rung in (self._rule, self._adjacent_to_mapped):
            found, refs = rung(member, signature, region, after, others)
            if found is not None:
                return found, refs
        return weak, []

    # -- rungs 7-8: the lower ladder --------------------------------------
    #
    # Both are inferences, and both sit below geometric similarity because they
    # answer a weaker question. A rule says "faces like this belong to that
    # region", not "this face is that face". Adjacency says "its neighbours went
    # here", which is a claim about the neighbourhood. Neither is in
    # EXACT_METHODS, so neither can auto-accept a critical region: they exist to
    # rescue ordinary regions that would otherwise be invalidated, and to give a
    # reviewer something better than "no evidence".

    def _rule(
        self,
        member: TopologicalEntityRef,
        signature: GeometricSignature | None,
        region: SemanticRegion,
        after: dict[str, GeometricSignature],
        claimed: set[str],
    ) -> tuple[MappingEvidence | None, list[TopologicalEntityRef]]:
        """Rung 7: the region's saved selection rule, replayed (§6.1, §12.8).

        §6.1 requires a saved selection to become a dynamic rule that can be
        reinvoked after geometry changes; this is that reinvocation used as
        evidence. The rule was evaluated by the caller against the new geometry
        -- see `rule_matches`.

        A rule that selects several unclaimed faces has not identified this
        member, so uniqueness is left to fail in `_accept` rather than picking
        the nearest one: §12.15 wants a unique mapping, and a rule matching six
        faces is a statement about six faces.
        """
        matches = [
            reference
            for reference in self._rule_matches.get(str(region.sem_id), [])
            if reference in after and reference not in claimed
        ]
        if not matches:
            return None, []

        evidence = MappingEvidence(
            is_critical=region.is_critical,
            before_signature=_signature_key(signature) if signature else "",
            method=MappingMethod.RULE,
            # The rule matched: that much is certain. The uncertainty is whether
            # the rule still means what its author meant, and that is what rung
            # 7 -- below similarity -- already encodes. Overstating it here and
            # discounting it there would be the same doubt counted twice.
            confidence=1.0,
            confidence_category=ConfidenceCategory.HIGH,
            candidate_count=len(matches),
            score_separation=1.0 if len(matches) == 1 else 0.0,
            unique=len(matches) == 1,
            lineage_compatible=self._lineage_ok(signature, after[matches[0]])
            if signature
            else True,
            role_compatible=True,
            after_signature=", ".join(matches),
        )
        evidence.adjacency_valid = (
            self._adjacency(signature, after[matches[0]], after)[0]
            if signature
            else True
        )
        return evidence, [_ref(matches[0], member)]

    def _adjacent_to_mapped(
        self,
        member: TopologicalEntityRef,
        signature: GeometricSignature | None,
        region: SemanticRegion,
        after: dict[str, GeometricSignature],
        claimed: set[str],
    ) -> tuple[MappingEvidence | None, list[TopologicalEntityRef]]:
        """Rung 8: the face whose neighbourhood came out where ours did.

        The last rung before asking a human. It only speaks when the
        neighbourhood is unambiguous: the best candidate must be corroborated
        by at least `ADJACENCY_MIN_WITNESSES` mapped neighbours and must beat
        the runner-up outright. A tie here is exactly the coin flip §20.4 calls
        worse than asking, so it stays silent and lets the member go to review.
        """
        if signature is None or not signature.neighbor_hashes:
            return None, []

        scored = sorted(
            (
                (self._adjacency(signature, candidate, after)[2], reference)
                for reference, candidate in after.items()
                if reference not in claimed
                # F-11-28: a hole's neighbours are also beside every wall, and a face that did not change is itself
                and candidate.surface_type == signature.surface_type
                and self._unchanged.get(reference, str(member)) == str(member)
            ),
            key=lambda pair: (-pair[0], pair[1]),
        )
        if not scored:
            return None, []

        best, best_ref = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0
        if best < ADJACENCY_MIN_WITNESSES or best == runner_up:
            return None, []

        evidence = MappingEvidence(
            is_critical=region.is_critical,
            before_signature=_signature_key(signature),
            method=MappingMethod.ADJACENCY,
            # Corroborating neighbours out of the neighbours we could check.
            # Unlike rung 7 this is a real proportion, so report it as one.
            confidence=best / max(len(signature.neighbor_hashes), 1),
            candidate_count=sum(1 for count, _ in scored if count >= ADJACENCY_MIN_WITNESSES),
            score_separation=1.0,
            unique=True,
            lineage_compatible=self._lineage_ok(signature, after[best_ref]),
            adjacency_valid=True,
            role_compatible=True,
            after_signature=_signature_key(after[best_ref]),
        )
        evidence.confidence_category = _categorise(evidence.confidence)
        evidence.unique = evidence.candidate_count <= 1
        return evidence, [_ref(best_ref, member)]

    @staticmethod
    def _family(signature, faces) -> list[str]:
        """Those of `faces` that come from what the face of `signature` came from (cad.face_origins)."""
        own = {o for o in signature.origins if not o.startswith("^")}
        found = sorted(r for r, face in faces.items() if own.intersection(face.origins))
        if found:
            return found
        own = {o.lstrip("^") for o in signature.origins}
        return sorted(r for r, face in faces.items() if own.intersection(o.lstrip("^") for o in face.origins))

    def _returned(self, signature, after, claimed) -> str | None:
        """The face that is the lost one of `signature` again: at its place as it was, or by what it comes from."""
        there = {r: c for r, c in sorted(after.items()) if self._lineage_ok(signature, c)}
        exact = [r for r, c in there.items() if r not in claimed and _exactly_equal(signature, c)]
        if len(exact) > 1:
            exact = [r for r in exact if _same_normal(signature, after[r])]
        if len(exact) == 1:
            return exact[0]
        family = self._family(signature, there) if signature.alone else []
        if len(family) == 1 and family[0] not in claimed and after[family[0]].surface_type == signature.surface_type:
            return family[0]
        return None

    def _joined(self, members, after, claimed) -> dict[str, str]:
        """{member: the face now} for faces of one region that a merge made one: its area is their sum, and its
        centre is theirs. `members` are their signatures."""
        groups: dict = {}
        for key, sig in members.items():
            if sig is not None and key not in after:
                groups.setdefault((sig.surface_type, sig.radius and round(sig.radius, 6)), []).append((key, sig))
        found = {}
        for reference, now in after.items():
            parts = [(key, sig) for key, sig in groups.get((now.surface_type, now.radius and round(now.radius, 6)), ())
                     if self._lineage_ok(sig, now) and _on_surface(sig, now)]
            if reference not in claimed and _are_parts([sig for _key, sig in parts], now):
                found.update((key, reference) for key, _sig in parts)
        return found

    def _became(self, body) -> list[str]:
        """The bodies that `body` is now: those built on it; when it is gone (its feature suppressed or deleted, the
        body split), the ones that came in its place, which have faces that come from what its own came from."""
        if body in self._consumers or body in self._held or body in self._bodies:
            return self._consumers.get(body, [])
        if body not in self._instead:
            old = {s.parent_body for s in self._before.values()}
            own = {o for s in self._before.values() if s.parent_body == body for o in s.origins if not o.startswith("^")}
            self._instead[body] = sorted({s.parent_body for s in self._now.values()
                                          if s.parent_body not in old and own.intersection(s.origins)})
        return self._instead[body]

    def _lineage_ok(self, before: GeometricSignature, after: GeometricSignature) -> bool:
        """§12.15: compatible lineage or parent context.

        A face cannot migrate between parent bodies and remain the same face.
        When either side does not record a parent, this cannot be checked and
        does not veto — an unknown is not a failure, and treating it as one
        would send every legitimate mapping to review.
        """
        if not before.parent_body or not after.parent_body:
            return True
        # A feature built on the body (a Pull, a Boolean) is that body now;
        # the dependency graph says so, which is lineage, not resemblance.
        return (before.parent_body == after.parent_body
                or after.parent_body in self._became(before.parent_body))

    def _adjacency(
        self,
        before: GeometricSignature,
        candidate: GeometricSignature,
        after: dict[str, GeometricSignature],
    ) -> tuple[bool, int, int]:
        """Rung 8: is this candidate consistent with where its neighbours went?

        Returns `(valid, witnesses, corroborations)`.

        The check runs *through the mapping*, never by comparing stored hashes
        across revisions. That distinction is the whole design: a face hash
        changes when the body is translated, so hash-to-hash comparison would
        veto every moved model. Asking "my neighbour was mapped to face X — is
        X next to this candidate?" is invariant to that, because both sides are
        read in their own revision.

        A witness is a neighbour of `before` that has already been mapped this
        run. It corroborates when at least one of its images is adjacent to
        `candidate`. With fewer than `ADJACENCY_MIN_WITNESSES` witnesses there
        is not enough evidence to veto anything, and silence is the honest
        answer -- see that constant for why the bar is not 1.
        """
        witnesses = 0
        corroborations = 0

        for neighbour in before.neighbor_hashes:
            images = self._images.get((before.parent_body, neighbour))
            if not images:
                continue  # never mapped: an unknown, not a contradiction
            witnesses += 1
            if any(
                image in after and signature_hash(after[image]) in candidate.neighbor_hashes
                for image in images
            ):
                corroborations += 1

        if witnesses < ADJACENCY_MIN_WITNESSES:
            return True, witnesses, corroborations
        return corroborations > 0, witnesses, corroborations

    def _record_image(self, signature: GeometricSignature | None, references) -> None:
        """Remember what a mapped face became, for later regions' rung 8."""
        if signature is None:
            return
        # F-21-4: with its body; the same face of another body is no neighbour.
        key = (signature.parent_body, signature_hash(signature))
        self._images.setdefault(key, set()).update(str(r) for r in references)


#: The template of a reference that names its object itself.
_NOWHERE = TopologicalEntityRef("", "", "")


def _ref(reference: str, template: TopologicalEntityRef) -> TopologicalEntityRef:
    """Rebuild a TopologicalEntityRef from a stored key."""
    if "#" in reference:
        document, rest = reference.split("#", 1)
    else:
        document, rest = template.document_name, reference
    if "." in rest:
        obj, sub = rest.rsplit(".", 1)
    else:
        obj, sub = template.object_name, rest
    return TopologicalEntityRef(obj, sub, document)
