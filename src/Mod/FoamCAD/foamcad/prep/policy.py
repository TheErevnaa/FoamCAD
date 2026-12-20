# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tolerance policy and healing governance (Master Plan 9.3, 3.8).

FC5's exit criterion is not "repairs work". It is:

    Repairs do not silently exceed tolerance policy.

Every word there is load-bearing. A repair may exceed a tolerance -- sometimes
that is the only way to close a gap -- but it may not do so *silently*. 3.8 says
the same thing from the other side: healing, defeaturing, and simplification
must produce a preview, a transaction, an operation record, before/after
measurements, deviation information, warnings, and a reversible step.

The failure this prevents is specific and nasty: a heal that moves a wall by
0.3 mm "to close a gap" produces a model that looks fine, meshes fine, solves
fine, and is wrong. Nothing downstream can detect it, because the geometry is
valid -- it is just not the geometry the engineer designed. 27 names it: "silent
healing changes intent -> invalid engineering model."

So a tolerance is not a knob with a default. It is a *declared budget*, and
`OperationRecord` is the receipt.

Pure Python: no FoamCAD import, so the policy and its arithmetic are testable
on a bare interpreter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class RepairPolicy(str, Enum):
    """How much a repair is permitted to move geometry (9.3).

    Named for what they permit, not for how aggressive they sound: a user
    choosing "aggressive" is not consenting to anything in particular, whereas
    a user choosing a tolerance in millimetres is.
    """

    #: Fix only what cannot change the shape: orientation, duplicate removal.
    #: Deviation must be zero.
    STRUCTURAL_ONLY = "structural_only"

    #: Close gaps within the kernel's own resolution. Safe by construction.
    KERNEL_TOLERANCE = "kernel_tolerance"

    #: Close gaps up to a declared engineering tolerance.
    DECLARED_TOLERANCE = "declared_tolerance"

    #: Whatever it takes. Requires explicit confirmation (15.5) and always
    #: lands in review: the user is accepting unbounded geometric change.
    UNBOUNDED = "unbounded"


#: OCCT's practical confusion tolerance. Below this, two points are the same
#: point as far as the kernel is concerned, so closing such a gap changes
#: nothing an engineer could have intended differently.
KERNEL_TOLERANCE_MM = 1e-7

#: Default engineering budget. Deliberately small: 0.01 mm is below any
#: manufacturing tolerance a CFD model cares about, so the default cannot
#: quietly move a wall. A user who needs more must say so.
DEFAULT_TOLERANCE_MM = 0.01

#: Policy -> the maximum deviation it permits, in mm. None means unbounded.
_BUDGET: dict[RepairPolicy, float | None] = {
    RepairPolicy.STRUCTURAL_ONLY: 0.0,
    RepairPolicy.KERNEL_TOLERANCE: KERNEL_TOLERANCE_MM,
    RepairPolicy.DECLARED_TOLERANCE: DEFAULT_TOLERANCE_MM,
    RepairPolicy.UNBOUNDED: None,
}


class ToleranceViolation(RuntimeError):
    """A repair would exceed its declared budget.

    Raised, not warned. FC5's exit criterion permits exceeding a tolerance only
    non-silently, and the Facade turns this into a rollback -- so the user is
    told and the geometry is untouched, rather than told and the geometry
    changed anyway.
    """


@dataclass(frozen=True)
class Tolerance:
    """A declared repair budget (9.3: working and maximum tolerance)."""

    policy: RepairPolicy = RepairPolicy.DECLARED_TOLERANCE
    working_mm: float = DEFAULT_TOLERANCE_MM
    maximum_mm: float | None = None

    def __post_init__(self) -> None:
        if self.working_mm < 0:
            raise ValueError(f"working tolerance must be >= 0, got {self.working_mm}")
        # A working tolerance above the declared maximum is a contradiction the
        # user must resolve: sewing at 0.5 mm under a 0.1 mm ceiling would
        # either be refused afterwards or silently exceed the ceiling (TI-E-012).
        if self.maximum_mm is not None and self.working_mm > self.maximum_mm + 1e-12:
            raise ValueError(
                f"working tolerance {self.working_mm:g} mm exceeds the declared "
                f"maximum of {self.maximum_mm:g} mm. Lower the working tolerance "
                f"or raise the maximum deliberately."
            )

        budget = _BUDGET[self.policy]
        if budget is not None and self.working_mm > budget + 1e-12:
            if self.policy is not RepairPolicy.DECLARED_TOLERANCE:
                raise ValueError(
                    f"policy {self.policy.value} permits at most {budget} mm, but "
                    f"a working tolerance of {self.working_mm} mm was requested. "
                    f"Use DECLARED_TOLERANCE with an explicit maximum, or "
                    f"UNBOUNDED with confirmation."
                )

    @property
    def ceiling_mm(self) -> float | None:
        """The deviation this repair may not exceed.

        `maximum_mm` when declared; otherwise the policy's own budget. None
        means unbounded, which only UNBOUNDED reaches.
        """
        if self.policy is RepairPolicy.UNBOUNDED:
            return None
        if self.maximum_mm is not None:
            return self.maximum_mm
        return _BUDGET[self.policy]

    @property
    def requires_confirmation(self) -> bool:
        """15.5: large-tolerance healing requires explicit confirmation."""
        return self.policy is RepairPolicy.UNBOUNDED

    def check(self, deviation_mm: float, *, what: str = "repair") -> None:
        """Enforce the budget. Raises rather than warning.

        This is the whole of FC5's exit criterion 2, in one place, so no repair
        can forget it by writing its own comparison.
        """
        ceiling = self.ceiling_mm
        if ceiling is None:
            return
        if deviation_mm > ceiling + 1e-12:
            raise ToleranceViolation(
                f"{what} would move geometry by {deviation_mm:.6g} mm, which "
                f"exceeds the {self.policy.value} budget of {ceiling:.6g} mm. "
                f"The geometry is unchanged. Raise the tolerance deliberately "
                f"if that deviation is acceptable -- 9.3 requires the decision "
                f"to be explicit, because a silent shape change produces a "
                f"model that is valid and wrong."
            )

    def to_dict(self) -> dict:
        return {
            "policy": self.policy.value,
            "working_mm": self.working_mm,
            "maximum_mm": self.maximum_mm,
            "ceiling_mm": self.ceiling_mm,
        }


@dataclass
class TopologyDelta:
    """What a repair did to the shape's topology (9.3)."""

    faces_before: int = 0
    faces_after: int = 0
    edges_before: int = 0
    edges_after: int = 0
    solids_before: int = 0
    solids_after: int = 0

    @property
    def faces_changed(self) -> int:
        return self.faces_after - self.faces_before

    @property
    def changed(self) -> bool:
        return (
            self.faces_before != self.faces_after
            or self.edges_before != self.edges_after
            or self.solids_before != self.solids_after
        )

    def describe(self) -> str:
        """D-B050-3: the counts that changed, "edges 24 -> 12" (a face count that stayed is not named)."""
        pairs = (("faces", self.faces_before, self.faces_after), ("edges", self.edges_before, self.edges_after),
                 ("solids", self.solids_before, self.solids_after))
        return ", ".join(f"{name} {before} -> {after}" for name, before, after in pairs if before != after)

    def to_dict(self) -> dict:
        return {
            "faces": [self.faces_before, self.faces_after],
            "edges": [self.edges_before, self.edges_after],
            "solids": [self.solids_before, self.solids_after],
            "topology_changed": self.changed,
        }


@dataclass
class OperationRecord:
    """The receipt for one repair or defeaturing operation (9.3).

    9.3 enumerates exactly what must be recorded, and this type is that list.
    It is not a log line: 9.3 makes it a precondition of publishing, and 3.8
    makes it a precondition of the edit being legitimate at all.
    """

    operation: str
    input_revision: str
    entities: list[str] = field(default_factory=list)
    tolerance: Tolerance = field(default_factory=Tolerance)
    changed_entity_count: int = 0
    max_deviation_mm: float = 0.0
    topology: TopologyDelta = field(default_factory=TopologyDelta)
    created: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    semantic_impacts: list[str] = field(default_factory=list)
    validation: str = "not_run"
    warnings: list[str] = field(default_factory=list)
    volume_before_mm3: float | None = None
    volume_after_mm3: float | None = None

    @property
    def volume_delta_mm3(self) -> float | None:
        """3.8: before/after measurements.

        Volume is the bluntest possible check on "did this change the model
        more than it claimed", and it is free.
        """
        if self.volume_before_mm3 is None or self.volume_after_mm3 is None:
            return None
        return self.volume_after_mm3 - self.volume_before_mm3

    @property
    def within_budget(self) -> bool:
        ceiling = self.tolerance.ceiling_mm
        return ceiling is None or self.max_deviation_mm <= ceiling + 1e-12

    def to_dict(self) -> dict:
        return {
            "operation": self.operation,
            "input_revision": self.input_revision,
            "entities": self.entities,
            "tolerance": self.tolerance.to_dict(),
            "changed_entity_count": self.changed_entity_count,
            "max_deviation_mm": self.max_deviation_mm,
            "topology": self.topology.to_dict(),
            "created": self.created,
            "deleted": self.deleted,
            "semantic_impacts": self.semantic_impacts,
            "validation": self.validation,
            "warnings": self.warnings,
            "volume_before_mm3": self.volume_before_mm3,
            "volume_after_mm3": self.volume_after_mm3,
            "volume_delta_mm3": self.volume_delta_mm3,
            "within_budget": self.within_budget,
        }


def tolerance_from_params(params, *, default: RepairPolicy = RepairPolicy.DECLARED_TOLERANCE) -> Tolerance:
    """Build a Tolerance from Facade command params.

    `tolerance` arrives as a Quantity, so the unit is explicit (Contract A.3).
    Importing `to_mm` lazily keeps this module free of the units import cycle.
    """
    from ..cad.units import to_mm  # noqa: PLC0415

    policy = RepairPolicy(str(params.get("policy") or default.value))  # None: absent (BUG-264)
    working = params.get("tolerance")
    maximum = params.get("max_deviation")

    return Tolerance(
        policy=policy,
        working_mm=to_mm(working) if working is not None else _default_working(policy),
        maximum_mm=to_mm(maximum) if maximum is not None else None,
    )


def _default_working(policy: RepairPolicy) -> float:
    budget = _BUDGET[policy]
    return DEFAULT_TOLERANCE_MM if budget is None else budget
