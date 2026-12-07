# SPDX-License-Identifier: LGPL-2.1-or-later
"""Design-variable declaration (Master Plan §18.5, §14.5, §2.3, FC8/Gate G).

§18.5's first line is "FoamStudy selects design point", and §2.3 makes
FoamStudy the owner of "design variables across products, DOE, parameter
sweeps, optimization, design-point scheduling". FoamCAD does not own any of
that. What FoamCAD owns is the *geometry parameter* a design variable lands
on, and therefore the answer to one question asked before any geometry is
touched: **is this point even admissible?**

This module is that answer. A `DesignSpace` is built from the document
`PARAM.STUDY_CONTRACT` already publishes -- not from a live registry -- because
§14.5 requires FoamStudy and FoamAgent to "reason about it for safe caching
without executing anything". A space that needed a document could not be asked
before a study starts, which is exactly when the question matters.

**Screening is a filter, not the gate.** `DesignSpace.screen` refuses points
that are certainly invalid: out of range, wrong type, a value assigned to a
formula-driven parameter, a variable the contract never declared. It does not
and cannot decide that a point is *valid* -- that verdict belongs to
`PARAM.REGENERATE`, which re-checks against the real registry and then finds
out whether OCCT can build it. The division is deliberate: cheap arithmetic
here keeps hopeless points from ever reaching a kernel, and the authority
stays with the operation that owns it. Duplicating the registry's rules would
create a second copy that drifts; deriving them from the published contract
means the copy is regenerated from the authority every time.

Pure. No FoamCAD, no document, no clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class StudyError(ValueError):
    """A design space or a design point is not usable as declared."""


class VariableKind(str, Enum):
    """The parameter types §14.2 defines, mirrored from the study contract.

    Mirrored rather than imported: this class reads a JSON document that a
    build may have produced from an older FoamCAD, and an enum that refused
    to parse an unrecognised type would make the contract un-versionable.
    Unknown types land in `UNKNOWN` and are screened out with a reason.
    """

    CONTINUOUS = "continuous"
    INTEGER = "integer"
    DISCRETE = "discrete"
    BOOLEAN = "boolean"
    CATEGORICAL = "categorical"
    UNKNOWN = "unknown"

    @classmethod
    def parse(cls, raw: object) -> "VariableKind":
        try:
            return cls(str(raw))
        except ValueError:
            return cls.UNKNOWN


@dataclass(frozen=True)
class DesignVariable:
    """One geometry parameter a study is allowed to move (§14.2, §18.5).

    Every field is read from the study contract. The three that decide how a
    point is *handled* rather than whether it is admissible:

      * `driven` -- a formula owns this value, so a design point may not set
        it. Setting it would produce a point whose requested value is not the
        value the geometry was built with.
      * `may_change_topology` -- §12.15 refuses inferred mapping evidence for
        a critical region under a topology change, so a point that moves one
        of these is expected to need review and the schedule says so up front.
      * `may_invalidate_names` -- FC8 exit criterion 2 is checked against
        this: "critical boundary names remain valid or block the failed design
        point".
    """

    export_name: str
    kind: VariableKind = VariableKind.CONTINUOUS
    param_id: str = ""
    display_name: str = ""
    unit: str = ""
    dimension: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple = ()
    driven: bool = False
    may_change_topology: bool = False
    may_invalidate_names: bool = False
    requires_remeshing: bool = True
    impact: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.export_name:
            raise StudyError("a design variable needs the export name it drives")

    @classmethod
    def from_contract(cls, entry: dict) -> "DesignVariable":
        """Read one parameter out of a `PARAM.STUDY_CONTRACT` document."""
        if not isinstance(entry, dict):
            raise StudyError(
                f"a study-contract parameter is an object, got "
                f"{type(entry).__name__}"
            )
        name = str(entry.get("export_name", ""))
        if not name:
            raise StudyError(
                "a study-contract parameter carries no export_name; a study "
                "cannot address a parameter it cannot name"
            )
        minimum = entry.get("minimum")
        maximum = entry.get("maximum")
        return cls(
            export_name=name,
            kind=VariableKind.parse(entry.get("type", "continuous")),
            param_id=str(entry.get("param_id", "")),
            display_name=str(entry.get("display_name", name)),
            unit=str(entry.get("unit", "")),
            dimension=str(entry.get("dimension", "")),
            minimum=None if minimum is None else float(minimum),
            maximum=None if maximum is None else float(maximum),
            choices=tuple(entry.get("choices", ()) or ()),
            driven=bool(entry.get("formula")),
            may_change_topology=bool(entry.get("may_change_topology", False)),
            may_invalidate_names=bool(entry.get("may_invalidate_names", False)),
            requires_remeshing=bool(entry.get("requires_remeshing", True)),
            impact=tuple(str(a) for a in entry.get("impact", ()) or ()),
        )

    # -- screening -----------------------------------------------------

    def refuse(self, value: object) -> str:
        """Why this variable cannot take `value`, or "" if it can.

        A string rather than an exception because a design point failing four
        rules should be reported once with all four, not four times as each is
        fixed -- the same rule `ParameterRegistry.violations` follows.
        """
        if self.driven:
            return (
                f"{self.export_name!r} is driven by a formula; a design point "
                f"that set it would run geometry built from a different value "
                f"than the one it requested"
            )
        if self.kind is VariableKind.UNKNOWN:
            return (
                f"{self.export_name!r} has a parameter type this build does "
                f"not recognise; it cannot be screened, so it is refused "
                f"rather than guessed"
            )
        if self.kind is VariableKind.BOOLEAN:
            if not isinstance(value, bool):
                return f"{self.export_name!r} is boolean; {value!r} is not True or False"
            return ""
        if self.kind is VariableKind.CATEGORICAL:
            if value not in self.choices:
                return (
                    f"{self.export_name!r} is categorical; {value!r} is not one "
                    f"of {list(self.choices)}"
                )
            return ""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"{self.export_name!r} is numeric; {value!r} is not a number"
        if self.kind is VariableKind.INTEGER and float(value) != int(value):
            return (
                f"{self.export_name!r} is an integer parameter; {value!r} is "
                f"not whole. Rounding it would run a design point nobody asked for."
            )
        if self.kind is VariableKind.DISCRETE:
            allowed = [float(c) for c in self.choices]
            if float(value) not in allowed:
                return (
                    f"{self.export_name!r} is discrete; {value} is not one of "
                    f"{list(self.choices)}"
                )
        if self.minimum is not None and float(value) < self.minimum:
            return (
                f"{self.export_name!r} = {value} is below its minimum "
                f"{self.minimum}"
            )
        if self.maximum is not None and float(value) > self.maximum:
            return (
                f"{self.export_name!r} = {value} is above its maximum "
                f"{self.maximum}"
            )
        return ""

    def to_dict(self) -> dict:
        return {
            "export_name": self.export_name,
            "param_id": self.param_id,
            "display_name": self.display_name,
            "type": self.kind.value,
            "unit": self.unit,
            "dimension": self.dimension,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "choices": list(self.choices),
            "driven": self.driven,
            "may_change_topology": self.may_change_topology,
            "may_invalidate_names": self.may_invalidate_names,
            "requires_remeshing": self.requires_remeshing,
            "impact": list(self.impact),
        }


@dataclass
class DesignSpace:
    """The variables a study may move, and the names it must not break.

    `critical_regions` is FC8 exit criterion 2 made addressable. A study
    declares which published regions are load-bearing -- an inlet, an
    interface side -- and the runner blocks any design point whose
    reconciliation did not carry one of them across on exact evidence. The
    declaration is by stable ID or export name, and the ID is the one that
    means anything: §12.18's whole point is that a display rename must not
    break a downstream reference, and a study keyed on export names breaks the
    day someone renames one.
    """

    variables: dict = field(default_factory=dict)
    critical_regions: tuple[str, ...] = ()
    #: Where the contract came from, carried into every result (Gate G).
    provenance: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.variables)

    def __iter__(self):
        return iter(sorted(self.variables.values(), key=lambda v: v.export_name))

    def __contains__(self, name: object) -> bool:
        return str(name) in self.variables

    @classmethod
    def from_contract(
        cls,
        contract: dict,
        *,
        variables: "list | tuple | None" = None,
        critical_regions: "list | tuple" = (),
    ) -> "DesignSpace":
        """Build a space from a `PARAM.STUDY_CONTRACT` document.

        `variables` names the subset the study intends to move; omitted, every
        non-driven parameter in the contract is available. Naming a parameter
        the contract does not carry is an error, not a warning: a study that
        silently dropped a variable would run a smaller DOE than the one it
        was asked for and report it as complete.
        """
        if not isinstance(contract, dict):
            raise StudyError(
                f"a study contract is an object, got {type(contract).__name__}"
            )
        if contract.get("contract") not in (None, "foamstudy-parameters"):
            raise StudyError(
                f"{contract.get('contract')!r} is not a foamstudy-parameters "
                f"contract; this space cannot be built from it"
            )
        declared = {}
        for entry in contract.get("parameters", ()):
            variable = DesignVariable.from_contract(entry)
            declared[variable.export_name] = variable

        if variables is None:
            chosen = {n: v for n, v in declared.items() if not v.driven}
        else:
            chosen = {}
            missing = []
            for name in variables:
                key = str(name)
                if key not in declared:
                    missing.append(key)
                else:
                    chosen[key] = declared[key]
            if missing:
                raise StudyError(
                    f"the study asks to move {sorted(missing)}, which this "
                    f"contract does not declare. Known parameters: "
                    f"{sorted(declared)}"
                )

        return cls(
            variables=chosen,
            critical_regions=tuple(str(r) for r in critical_regions),
            provenance={
                "contract": contract.get("contract", "foamstudy-parameters"),
                "schema_version": contract.get("schema_version", ""),
                "document": contract.get("document", ""),
                "revision": contract.get("revision", ""),
                "evaluation_order": list(contract.get("evaluation_order", ())),
                "declared_parameters": sorted(declared),
                "driven_parameters": sorted(
                    n for n, v in declared.items() if v.driven
                ),
            },
        )

    def declare(self, variable: DesignVariable) -> None:
        """Add a variable to the space."""
        if variable.export_name in self.variables:
            raise StudyError(
                f"{variable.export_name!r} is already declared; two design "
                f"variables answering to one name make a point's meaning "
                f"depend on dict order"
            )
        self.variables[variable.export_name] = variable

    def get(self, name: str) -> DesignVariable:
        try:
            return self.variables[str(name)]
        except KeyError:
            raise StudyError(
                f"no design variable {name!r}; declared: {sorted(self.variables)}"
            ) from None

    @property
    def topology_movers(self) -> tuple[str, ...]:
        """Variables whose movement may change topology (§14.2, §12.15)."""
        return tuple(
            v.export_name for v in self if v.may_change_topology
        )

    @property
    def name_riskers(self) -> tuple[str, ...]:
        """Variables declared as possibly invalidating names (FC8 criterion 2)."""
        return tuple(v.export_name for v in self if v.may_invalidate_names)

    def screen(self, values: dict) -> list[str]:
        """Every reason this point is certainly inadmissible. Empty means "run it".

        All the reasons, not the first. And "certainly inadmissible" is the
        exact claim: an empty list is not a promise that the geometry will
        build -- that is `PARAM.REGENERATE`'s verdict and no arithmetic can
        anticipate it.
        """
        refusals: list[str] = []
        for name in sorted(values):
            if name not in self.variables:
                refusals.append(
                    f"{name!r} is not a declared design variable; this study "
                    f"may move {sorted(self.variables)}"
                )
                continue
            reason = self.variables[name].refuse(values[name])
            if reason:
                refusals.append(reason)
        return refusals

    def to_dict(self) -> dict:
        return {
            "variables": [v.to_dict() for v in self],
            "critical_regions": list(self.critical_regions),
            "topology_movers": list(self.topology_movers),
            "name_riskers": list(self.name_riskers),
            "provenance": dict(self.provenance),
        }
