# SPDX-License-Identifier: LGPL-2.1-or-later
"""Runtime capability registry (Master Plan 15.6, 3.10).

Loads the Capability Assurance Matrix -- the machine-readable CSV that is the
authority for release certification (6.8) -- and exposes it to the GUI, CLI,
API, studies, and agents.

The rule this module enforces is 3.10:

    Inherited availability must not be presented as FoamCAD certification.

An operation being visible in a FoamCAD toolbar earns `release_class=inherited`
and nothing more. The GUI asks this registry what to enable, and the answer
comes from evidence recorded in the matrix rather than from hardcoded lists that
drift away from reality.

6.8 is explicit that narrative claims are not acceptance criteria, which is why
the CSV -- not this code -- is the source of truth. This module only reads it.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path


class ReleaseClass(str, Enum):
    """Programme class (Master Plan 2.5)."""

    V1 = "V1"
    POST_V1 = "post_v1"
    RESEARCH = "research"
    INHERITED = "inherited"
    EXCLUDED = "excluded"


class AutomationSafety(str, Enum):
    """Unattended-execution state (artifact 1 section 5)."""

    AUTOMATION_SAFE = "automation_safe"
    REVIEW_REQUIRED = "review_required"
    HUMAN_REVIEW_REQUIRED = "human_review_required"
    #: The operation IS a human decision (12.15: review resolution). Automation
    #: may never invoke it -- an agent resolving its own review queue is the
    #: circumvention 20.4 exists to prevent -- but unlike human_review_required
    #: its *result* does not enter review: the invocation is the review.
    HUMAN_DECISION = "human_decision"
    NOT_CERTIFIED = "not_certified"


class Availability(str, Enum):
    """Availability of one execution surface."""

    REQUIRED = "required"
    TARGET = "target"
    RESEARCH = "research"
    GUI_ONLY = "gui_only"
    INHERITED = "inherited"
    HIDDEN = "hidden"
    NOT_COMMITTED = "not_committed"
    NA = "n/a"


#: Availability values meaning "a user can invoke this today".
_USABLE = frozenset({Availability.REQUIRED, Availability.INHERITED})


class RegistryError(RuntimeError):
    """The matrix could not be loaded or is structurally invalid."""


def _enum_or_raise(enum_cls, value: str, *, op: str, column: str):
    try:
        return enum_cls(value)
    except ValueError:
        allowed = ", ".join(e.value for e in enum_cls)
        raise RegistryError(
            f"row {op!r}: column {column!r} has value {value!r}, "
            f"which is not one of: {allowed}"
        ) from None


@dataclass(frozen=True)
class Capability:
    """One row of the Capability Assurance Matrix (6.8)."""

    operation_id: str
    capability_family: str
    workstream: str
    release_class: ReleaseClass
    geometry_class: frozenset[str]
    source: frozenset[str]
    gui: Availability
    facade: Availability
    headless: Availability
    preview: str
    parameterized: str
    undo_rollback: str
    semantic_impact: frozenset[str]
    automation_safety: AutomationSafety
    certification_corpus: str
    known_limitations: str
    fallback: str

    # -- questions the GUI and automation actually ask -------------------

    @property
    def is_certified(self) -> bool:
        """3.10: certified means covered by supported workflows, tests, and docs.

        Inherited availability is explicitly not certification, and a
        research-class row is not certified either.
        """
        return self.release_class in (ReleaseClass.V1, ReleaseClass.POST_V1)

    @property
    def is_available_in_gui(self) -> bool:
        return self.gui in _USABLE

    @property
    def is_research_surface(self) -> bool:
        """Whether this row is offered as a *research* surface (§21.5).

        `research` availability is not `required`: the shipping GUI must not
        advertise the operation (`is_available_in_gui` stays False, so the
        toolbar entry stays disabled), and automation may never touch it. But
        it is not `hidden` either -- a gate whose prototype cannot be invoked
        by the human running the gate produces no evidence, and §21.5 requires
        each gate to produce evidence against pass criteria by its decision
        date.

        Kept separate from `is_available_in_gui` deliberately. Folding
        `research` into `_USABLE` would make an uncertified row answer "yes" to
        every availability query in the codebase, which is exactly the "visible
        but uncertified" risk §3.10 forbids.
        """
        return self.gui is Availability.RESEARCH or self.facade is Availability.RESEARCH

    @property
    def is_available_headless(self) -> bool:
        """Note `target` is a commitment, not an availability.

        Artifact 1: "`target` means committed but not yet achieved -- it is a
        gate blocker, not a pass." Treating it as available is precisely how a
        Worker build would ship a promise it cannot keep.
        """
        return self.headless in _USABLE

    @property
    def is_automation_safe(self) -> bool:
        return self.automation_safety is AutomationSafety.AUTOMATION_SAFE

    @property
    def requires_human_review(self) -> bool:
        return self.automation_safety in (
            AutomationSafety.HUMAN_REVIEW_REQUIRED,
            AutomationSafety.NOT_CERTIFIED,
        )

    @property
    def may_propose(self) -> bool:
        """MCP plan P7 (D4): automation may dry-run this op and propose it; a
        FoamCAD user's confirmation runs it. A human decision (review
        resolution) is never proposed."""
        return self.automation_safety is AutomationSafety.HUMAN_REVIEW_REQUIRED

    @property
    def has_facade_command(self) -> bool:
        return self.facade is Availability.REQUIRED

    @property
    def is_semantically_inert(self) -> bool:
        return self.semantic_impact == frozenset({"none"})

    def supports_geometry(self, geometry_class: str) -> bool:
        return "any" in self.geometry_class or geometry_class in self.geometry_class

    def supports_source(self, source: str) -> bool:
        return "any" in self.source or source in self.source

    def disclosure(self) -> str:
        """One line of honest UI disclosure (3.10, 19.4).

        27 names the risk this addresses: "Capability is visible but
        uncertified -> user assumes unsupported automation or semantic safety".
        """
        if self.release_class is ReleaseClass.INHERITED:
            return (
                "Inherited from FoamCAD. Not FoamCAD-certified: changes are observed "
                "and revalidated, but this operation has no FoamCAD test coverage."
            )
        if self.release_class is ReleaseClass.EXCLUDED:
            return "Not part of the FoamCAD certified programme. Available in Full builds."
        if self.release_class is ReleaseClass.RESEARCH:
            return (
                "Research capability behind a feasibility gate. Not committed to any "
                "release. Manual review required."
            )
        if self.release_class is ReleaseClass.POST_V1:
            return "Committed to the product programme, scheduled after V1."
        return "V1-committed and certified for its declared geometry classes."


def _split(value: str) -> frozenset[str]:
    return frozenset(p.strip() for p in value.split(";") if p.strip())


def validate_matrix(path: Path | str | None = None) -> list[str]:
    """Every problem in the matrix file, one string each (empty list: it loads cleanly).

    The pre-commit gate for BUG-410: ``Test/test_capability_matrix_gate.py`` runs it on the shipped
    matrix, so an invalid enum fails the unit suite before it reaches a session.
    """
    registry = CapabilityRegistry.from_csv(path)
    return [f"{op}: {why}" for op, why in registry.rejected.items()]


def default_matrix_path() -> Path:
    """Locate the shipped matrix.

    The CSV lives at `Mod/FoamCAD/Resources/`, inside the source tree. It has
    to: the runtime reads it (15.6), CI validates it, and CMake installs it, so
    it is a build input as much as a governance document. Companion artifact 1
    describes it; this file is the machine-readable authority (6.8).

    This module is `FoamCAD/foamcad/capability/registry.py`, so Resources/ is
    two levels up -- the same in a checkout, a build tree, and an install.
    """
    here = Path(__file__).resolve()
    shipped = here.parents[2] / "Resources" / "capability-assurance-matrix.csv"
    if shipped.exists():
        return shipped

    raise RegistryError(
        f"cannot locate capability-assurance-matrix.csv at {shipped}. Without it "
        "the registry cannot distinguish certified from inherited capability, "
        "and 3.10 forbids guessing."
    )


class CapabilityRegistry:
    """The loaded matrix (15.6).

    Exposed through the Facade query side as `capabilities()` so that clients
    never hardcode availability.
    """

    def __init__(self, capabilities: dict[str, Capability], rejected: dict[str, str] | None = None):
        self._by_id = capabilities
        #: operation_id -> why its matrix row was refused at load (BUG-410); those ops are
        #: unavailable and uncertified, the rest of the matrix is unaffected.
        self.rejected = dict(rejected or {})

    # -- construction ---------------------------------------------------

    @classmethod
    def from_csv(cls, path: Path | str | None = None, *, strict: bool = False) -> "CapabilityRegistry":
        """Load the matrix. A row with an invalid value is left out and named in `.rejected`
        (BUG-410: one bad row used to make every operation uncertified); ``strict=True`` raises."""
        path = Path(path) if path else default_matrix_path()
        if not path.exists():
            raise RegistryError(f"capability matrix not found: {path}")

        capabilities: dict[str, Capability] = {}
        rejected: dict[str, str] = {}
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            required = {
                "operation_id",
                "release_class",
                "gui",
                "facade",
                "headless",
                "automation_safety",
                "certification_corpus",
            }
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise RegistryError(
                    f"{path} is missing required columns: {sorted(missing)}"
                )

            for row in reader:
                op = row["operation_id"].strip()
                if not op:
                    continue
                if op in capabilities:
                    raise RegistryError(f"duplicate operation_id in matrix: {op!r}")

                try:
                    capabilities[op] = Capability(
                        operation_id=op,
                        capability_family=row["capability_family"].strip(),
                        workstream=row["workstream"].strip(),
                        release_class=_enum_or_raise(
                            ReleaseClass, row["release_class"].strip(), op=op, column="release_class"
                        ),
                        geometry_class=_split(row["geometry_class"]),
                        source=_split(row["source"]),
                        gui=_enum_or_raise(Availability, row["gui"].strip(), op=op, column="gui"),
                        facade=_enum_or_raise(
                            Availability, row["facade"].strip(), op=op, column="facade"
                        ),
                        headless=_enum_or_raise(
                            Availability, row["headless"].strip(), op=op, column="headless"
                        ),
                        preview=row["preview"].strip(),
                        parameterized=row["parameterized"].strip(),
                        undo_rollback=row["undo_rollback"].strip(),
                        semantic_impact=_split(row["semantic_impact"]),
                        automation_safety=_enum_or_raise(
                            AutomationSafety,
                            row["automation_safety"].strip(),
                            op=op,
                            column="automation_safety",
                        ),
                        certification_corpus=row["certification_corpus"].strip(),
                        known_limitations=row["known_limitations"].strip(),
                        fallback=row["fallback"].strip(),
                    )
                except RegistryError as exc:
                    if strict:
                        raise
                    rejected[op] = str(exc)

        if not capabilities:
            raise RegistryError(f"{path} contains no capability rows"
                                + (f" (all rows invalid: {next(iter(rejected.values()))})" if rejected else ""))
        return cls(capabilities, rejected)

    # -- queries --------------------------------------------------------

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, operation_id: object) -> bool:
        return operation_id in self._by_id

    def __iter__(self):
        return iter(self._by_id.values())

    def get(self, operation_id: str) -> Capability:
        try:
            return self._by_id[operation_id]
        except KeyError:
            if operation_id in self.rejected:
                raise RegistryError(
                    f"operation {operation_id!r} is unavailable: its capability-matrix row is "
                    f"invalid ({self.rejected[operation_id]})"
                ) from None
            raise RegistryError(
                f"unknown operation {operation_id!r}; not in the capability matrix"
            ) from None

    def family(self, name: str) -> list[Capability]:
        return [c for c in self if c.capability_family == name]

    def families(self) -> list[str]:
        return sorted({c.capability_family for c in self})

    def by_release_class(self, release_class: ReleaseClass) -> list[Capability]:
        return [c for c in self if c.release_class is release_class]

    def certified(self) -> list[Capability]:
        return [c for c in self if c.is_certified]

    def automation_safe(self) -> list[Capability]:
        return [c for c in self if c.is_automation_safe]

    def headless_capable(self) -> list[Capability]:
        return [c for c in self if c.is_available_headless]

    def gate_blockers(self) -> list[Capability]:
        """V1 rows still carrying an unmet commitment.

        Artifact 2 section 5 rule 1: no capability may be marked certified
        while a V1 row in its family still declares `headless=target` at a gate
        requiring headless parity. This is that query.
        """
        return [
            c
            for c in self
            if c.release_class is ReleaseClass.V1
            and Availability.TARGET in (c.headless, c.gui, c.facade)
        ]

    def is_permitted(self, operation_id: str, *, actor: str) -> tuple[bool, str]:
        """Decide whether `actor` may invoke `operation_id` (15.5, 15.6).

        Returns (permitted, reason). Automation is held to a stricter standard
        than a human at a GUI, because 15.5 requires that production automation
        not expose unrestricted operations and 20.4 prefers review over a wrong
        automatic result.
        """
        capability = self.get(operation_id)

        if actor in ("user", "gui"):
            if not capability.is_available_in_gui:
                # §21.5: a research gate has to be able to produce evidence.
                # A human may drive a research prototype -- that is what a gate
                # review is -- and the disclosure says plainly what they are
                # driving. The result still enters review, because
                # `requires_human_review` is decided by automation_safety and a
                # research row is `not_certified`.
                if capability.is_research_surface:
                    return True, capability.disclosure()
                return False, f"{operation_id} is not available in the GUI"
            return True, capability.disclosure()

        # study / agent / worker / cli
        if not capability.has_facade_command:
            return (
                False,
                f"{operation_id} has no Facade command; automation must not "
                f"manipulate FoamCAD internals directly (3.5)",
            )
        if capability.automation_safety is AutomationSafety.HUMAN_DECISION:
            return (
                False,
                f"{operation_id} is a human decision (12.15); automation "
                f"resolving its own review queue would make the queue "
                f"decoration (20.4)",
            )
        if capability.requires_human_review:
            return (
                False,
                f"{operation_id} is {capability.automation_safety.value}; "
                f"a human decision is required before it can complete",
            )
        if not capability.is_automation_safe:
            # Say what actually happens, which is less than this used to promise.
            #
            # It read "the result enters the review queue before publication".
            # It does not. `dispatch` decides REQUIRES_REVIEW from
            # `requires_human_review`, which covers `human_review_required` and
            # `not_certified` only -- so for the 41 V1 rows marked
            # `review_required` the result COMMITS, and nothing is queued.
            #
            # The promise was not empty, but it was mis-stated. What genuinely
            # gates publication is §12.16: a region left `pending_review` or
            # `invalidated` raises SEMANTIC.UNRESOLVED_REVIEW, which is
            # BLOCKING. So an operation that leaves semantics unresolved is
            # stopped at the publication boundary -- but an operation that
            # touches no semantics, which most of these are, is not stopped
            # anywhere.
            #
            # Telling an automation author their result will be reviewed when it
            # will not is the §3.10 failure pointed at the actor least able to
            # notice it: an agent cannot read the queue and see it empty.
            return (
                True,
                f"{operation_id} is review_required: an automation actor may run "
                f"it, but its result is not certified automation-safe. It "
                f"commits; it does not enter a review queue by itself. Any "
                f"semantic region it leaves unresolved blocks publication "
                f"(§12.16, SEMANTIC.UNRESOLVED_REVIEW)",
            )
        return True, capability.disclosure()

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for capability in self:
            key = capability.release_class.value
            counts[key] = counts.get(key, 0) + 1
        return dict(sorted(counts.items()))


@lru_cache(maxsize=1)
def registry() -> CapabilityRegistry:
    """The process-wide registry. Cached: the matrix ships with the build and
    does not change at runtime."""
    return CapabilityRegistry.from_csv()
