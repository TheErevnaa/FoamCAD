# SPDX-License-Identifier: LGPL-2.1-or-later
"""Command and result envelopes (Architecture Contract A.2-A.4).

Master Plan 15.2 fixes the lifecycle and the required fields. The design rule
behind the shape of these types:

    Every mutating command should include ... parameters with units.

A bare float in a dimensional parameter is how a unit bug reaches geometry, so
`Quantity` makes the unit part of the value and validation rejects the bare
float rather than guessing millimetres.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from ..semantic.ids import SemanticId


class LifecycleState(str, Enum):
    """The 15.2 command lifecycle. Normative and total.

    No state may be skipped. PREVIEW_SKIPPED_BY_POLICY is an explicit state
    rather than an omission: it records *why* preview did not run, so a
    reviewer can tell "we chose not to preview" from "preview never happened".
    """

    REQUESTED = "REQUESTED"
    VALIDATED = "VALIDATED"
    PLANNED = "PLANNED"
    PREVIEWED = "PREVIEWED"
    PREVIEW_SKIPPED_BY_POLICY = "PREVIEW_SKIPPED_BY_POLICY"
    RUNNING = "RUNNING"
    RECOMPUTING = "RECOMPUTING"
    SEMANTIC_RECONCILIATION = "SEMANTIC_RECONCILIATION"
    VALIDATING = "VALIDATING"
    COMMITTED = "COMMITTED"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"
    ROLLED_BACK = "ROLLED_BACK"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


#: Terminal states (Contract A.2 rule 3). REQUIRES_REVIEW is terminal for the
#: command and blocks publication until a human resolves the queue.
TERMINAL_STATES: frozenset[LifecycleState] = frozenset(
    {
        LifecycleState.COMMITTED,
        LifecycleState.REQUIRES_REVIEW,
        LifecycleState.ROLLED_BACK,
        LifecycleState.FAILED,
        LifecycleState.CANCELLED,
    }
)

#: Legal transitions. A command that tries to skip a state is a bug, and the
#: lifecycle is where it gets caught (Contract A.2 rule 1).
_TRANSITIONS: dict[LifecycleState, frozenset[LifecycleState]] = {
    LifecycleState.REQUESTED: frozenset(
        {LifecycleState.VALIDATED, LifecycleState.FAILED, LifecycleState.CANCELLED}
    ),
    LifecycleState.VALIDATED: frozenset(
        {LifecycleState.PLANNED, LifecycleState.FAILED, LifecycleState.CANCELLED}
    ),
    LifecycleState.PLANNED: frozenset(
        {
            LifecycleState.PREVIEWED,
            LifecycleState.PREVIEW_SKIPPED_BY_POLICY,
            LifecycleState.FAILED,
            LifecycleState.CANCELLED,
        }
    ),
    LifecycleState.PREVIEWED: frozenset(
        {LifecycleState.RUNNING, LifecycleState.FAILED, LifecycleState.CANCELLED}
    ),
    LifecycleState.PREVIEW_SKIPPED_BY_POLICY: frozenset(
        {LifecycleState.RUNNING, LifecycleState.FAILED, LifecycleState.CANCELLED}
    ),
    LifecycleState.RUNNING: frozenset(
        {
            LifecycleState.RECOMPUTING,
            LifecycleState.FAILED,
            LifecycleState.ROLLED_BACK,
            LifecycleState.CANCELLED,
        }
    ),
    LifecycleState.RECOMPUTING: frozenset(
        {
            LifecycleState.SEMANTIC_RECONCILIATION,
            LifecycleState.FAILED,
            LifecycleState.ROLLED_BACK,
            LifecycleState.CANCELLED,
        }
    ),
    LifecycleState.SEMANTIC_RECONCILIATION: frozenset(
        {
            LifecycleState.VALIDATING,
            LifecycleState.FAILED,
            LifecycleState.ROLLED_BACK,
            LifecycleState.CANCELLED,
        }
    ),
    LifecycleState.VALIDATING: frozenset(
        {
            LifecycleState.COMMITTED,
            LifecycleState.REQUIRES_REVIEW,
            LifecycleState.ROLLED_BACK,
            LifecycleState.FAILED,
        }
    ),
}


def can_transition(source: LifecycleState, target: LifecycleState) -> bool:
    return target in _TRANSITIONS.get(source, frozenset())


class LifecycleViolation(RuntimeError):
    """A command tried an illegal lifecycle transition."""


class Actor(str, Enum):
    """Who requested the command (15.2)."""

    USER = "user"
    CLI = "cli"
    STUDY = "study"
    AGENT = "agent"
    WORKER = "worker"


class Source(str, Enum):
    """Where the command came from (15.2)."""

    GUI = "gui"
    CLI = "cli"
    API = "api"
    FOAMSTUDY = "foamstudy"
    FOAMAGENT = "foamagent"


class ExecutionMode(str, Enum):
    """15.2 requires a dry-run/preview mode on every mutating command."""

    EXECUTE = "execute"
    DRY_RUN = "dry_run"
    PREVIEW_ONLY = "preview_only"


@dataclass(frozen=True, eq=False)
class Quantity:
    """A dimensional value with its unit (Contract A.3).

    Exists so a unit can never be implied. 5.1 requires exact numeric input and
    units throughout; unit-bare parameters are how that requirement rots.

    ``eq=False`` with an explicit ``__eq__``, because the generated one compares
    ``other.__class__ is self.__class__`` and FoamCAD purges and re-imports
    ``foamcad.*`` at runtime. After such a reload this class object is rebuilt,
    so ``Quantity(25.0, "mm") == Quantity(25.0, "mm")`` is **False** across the
    boundary while both sides still print ``25.0 mm`` -- an inequality no diff
    can show. Anything that asks "did this value change" then answers yes
    forever: idempotency checks, deduplication, and the observer's
    material-edit test all read a repeat as a new edit.

    A Quantity is a value, not an object with identity, so equality is defined
    on the value and the unit. The unit is compared as written and not
    normalised: 5.1 requires units to be explicit, and quietly deciding that
    ``10 mm`` equals ``1 cm`` is a conversion, which belongs where it can be
    seen, not inside an equality test.
    """

    value: float
    unit: str

    def __eq__(self, other: object) -> bool:
        # Duck-typed on the two fields rather than on the class, which is the
        # thing that is not stable here. Guarded so an unrelated object that
        # happens to carry `value` and `unit` still has to be a Quantity by
        # name -- equality stays narrow.
        if type(other).__name__ != "Quantity":
            return NotImplemented
        return (self.value, self.unit) == (
            getattr(other, "value", None), getattr(other, "unit", None))

    def __hash__(self) -> int:
        # Must agree with __eq__, and must not depend on the class object, or a
        # reloaded Quantity would miss in a dict keyed by an earlier one.
        return hash(("foamcad.Quantity", self.value, self.unit))

    def __str__(self) -> str:
        return f"{self.value} {self.unit}"

    def to_dict(self) -> dict:
        return {"value": self.value, "unit": self.unit}

    def __float__(self) -> float:
        """The value in FoamCAD's internal unit: mm for a length, degrees for an angle, mm2 / mm3 for an area /
        a volume, the value itself for a dimensionless unit (BUG-2427).

        GUI option fields of kind length and angle hand their value over as a Quantity in the unit picked in
        the field's combo; readers that write ``float(values[...])`` mean mm or degrees, and before this they
        raised. ``float()`` is written at the call site, so the conversion stays visible; equality is still
        not normalised. A unit with no internal counterpart raises UnitError, as units.to_mm does.
        """
        from ..cad import units  # noqa: PLC0415 -- lazy: cad imports facade

        unit = self.unit.strip()
        for table, dimension in ((units._LENGTH_TO_MM, "length"), (units._ANGLE_TO_DEG, "angle")):
            if unit in table or unit.lower() in table:
                return units._lookup(self, table, dimension)
        if unit in units._SCALAR_UNITS:
            return units._finite(self, float(self.value), "number")
        for power, sign, dimension in ((3, "³", "volume"), (2, "²", "area")):
            for suffix in ("^%d" % power, sign, str(power)):
                base = unit[: -len(suffix)]
                if unit.endswith(suffix) and base in units._LENGTH_TO_MM:
                    return units._finite(self, float(self.value) * units._LENGTH_TO_MM[base] ** power, dimension)
        raise units.UnitError(f"{self} has no value in FoamCAD's internal units: unit {unit!r} is unknown")


@dataclass(frozen=True)
class CancellationToken:
    """Cooperative cancellation (15.2).

    Honoured only at declared checkpoints: cancelling mid-Boolean would leave
    OCCT in an unknown state, which is worse than finishing.
    """

    _flag: list = field(default_factory=lambda: [False])

    def cancel(self) -> None:
        self._flag[0] = True

    @property
    def is_cancelled(self) -> bool:
        return self._flag[0]


@dataclass(frozen=True)
class EntityRef:
    """A reference to something a command touched."""

    kind: str  # "object" | "region" | "revision" | "parameter"
    identifier: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.identifier}"


@dataclass(frozen=True)
class SemanticImpact:
    """What a command did to one semantic region (15.2 results)."""

    sem_id: SemanticId
    effect: str  # "created" | "modified" | "unmapped" | "review_required"
    confidence: float | None = None
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "sem_id": str(self.sem_id),
            "effect": self.effect,
            "confidence": self.confidence,
            "note": self.note,
        }


@dataclass(frozen=True)
class Confirmation:
    """Explicit confirmation for a high-impact command (15.5).

    15.5 requires confirmation for destructive defeaturing, large-tolerance
    healing, overwriting reviewed names, and replacing published geometry.
    """

    granted_by: str
    reason: str


@dataclass(frozen=True)
class Command:
    """A request to mutate the document (Contract A.3).

    Frozen: a command is a request, and a request that mutates itself between
    validation and execution cannot be reasoned about.
    """

    command_id: str  # artifact-1 operation_id
    actor: Actor
    source: Source
    expected_revision: SemanticId
    idempotency_key: str
    params: Mapping[str, Any] = field(default_factory=dict)
    mode: ExecutionMode = ExecutionMode.EXECUTE
    confirmation: Confirmation | None = None
    timeout_s: float = 300.0
    cancellation_token: CancellationToken | None = None

    def __post_init__(self) -> None:
        # Refuse before dispatch: journalling reads mode.value after the
        # commit, so a stray string there failed a committed edit (BUG-143).
        if not isinstance(self.mode, ExecutionMode):
            raise TypeError(f"Command.mode must be an ExecutionMode, not {self.mode!r}")

    def to_dict(self) -> dict:
        return {
            "command_id": self.command_id,
            "actor": self.actor.value,
            "source": self.source.value,
            "expected_revision": str(self.expected_revision),
            "idempotency_key": self.idempotency_key,
            "params": {
                k: (v.to_dict() if isinstance(v, Quantity) else v)
                for k, v in self.params.items()
            },
            "mode": self.mode.value,
            "confirmed_by": self.confirmation.granted_by if self.confirmation else None,
        }


@dataclass(frozen=True)
class OperationArtifact:
    """A preview, deviation report, or other 3.8 evidence."""

    kind: str
    path: str = ""
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RecoveryInfo:
    """How to recover from a failure (15.2)."""

    rolled_back_to: SemanticId | None = None
    guidance: str = ""


@dataclass(frozen=True)
class CommandResult:
    """The outcome of a command (Contract A.4)."""

    status: LifecycleState
    command_id: str
    new_revision: SemanticId | None = None
    created: list[EntityRef] = field(default_factory=list)
    modified: list[EntityRef] = field(default_factory=list)
    deleted: list[EntityRef] = field(default_factory=list)
    semantic_impacts: list[SemanticImpact] = field(default_factory=list)
    findings: list = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    artifacts: list[OperationArtifact] = field(default_factory=list)
    recovery: RecoveryInfo | None = None
    journal_entry: SemanticId | None = None
    history: tuple[LifecycleState, ...] = ()
    message: str = ""
    #: Seconds per phase (SM-03): handler_s (which includes recompute_s and
    #: validity_s when the handler used the CAD recompute helper), reconcile_s,
    #: publication_check_s, commit_s or rollback_s.
    timings: dict = field(default_factory=dict)
    #: BUG-230: the agent ErrorCode of a refusal when the Facade knows it
    #: (INVALID_INPUT for a parameter it or the handler refused,
    #: UNSUPPORTED_OPERATION); "" leaves the classification to the caller.
    error_code: str = ""

    @property
    def succeeded(self) -> bool:
        return self.status is LifecycleState.COMMITTED

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATES

    @property
    def needs_review(self) -> bool:
        return self.status is LifecycleState.REQUIRES_REVIEW

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "command_id": self.command_id,
            "new_revision": str(self.new_revision) if self.new_revision else None,
            "created": [str(e) for e in self.created],
            "modified": [str(e) for e in self.modified],
            "deleted": [str(e) for e in self.deleted],
            "semantic_impacts": [s.to_dict() for s in self.semantic_impacts],
            "warnings": self.warnings,
            "journal_entry": str(self.journal_entry) if self.journal_entry else None,
            "history": [s.value for s in self.history],
            "message": self.message,
            "timings": {k: round(v, 4) for k, v in self.timings.items()},
            "error_code": self.error_code,
        }
