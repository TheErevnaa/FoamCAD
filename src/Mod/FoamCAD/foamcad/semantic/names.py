# SPDX-License-Identifier: LGPL-2.1-or-later
"""Three-part naming model and exporter profiles.

Master Plan 12.2 gives every published entity three names:

    stable semantic ID  surfreg_01J2M6W3JK8N8R4ZVX2E0B7H1A   never changes
    display name        "Main Supply Air Inlet"              human-facing
    export name         "inlet_main"                         downstream-facing

Renaming either name must not change the ID (12.2). That single rule is what
lets a user rename a boundary at any time without breaking a mesh mapping.

12.3 constrains export names per exporter profile. `suggest_export_name` is
pure: same display name always yields the same suggestion, with no counters or
clocks. Collision resolution lives in `disambiguate`, deliberately outside the
normalizer -- a normalizer that silently appended _01 on collision would make
suggestions depend on call order, and manifest diffs would churn.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

MAX_DISAMBIGUATION_ATTEMPTS = 1000


@dataclass(frozen=True)
class ExporterProfile:
    """Naming rules for one downstream consumer (12.3)."""

    name: str
    pattern: re.Pattern[str]
    max_length: int
    case_convention: str
    reserved: frozenset[str]
    reserved_case_sensitive: bool = True
    description: str = ""

    def is_reserved(self, name: str) -> bool:
        if self.reserved_case_sensitive:
            return name in self.reserved
        return name.casefold() in {r.casefold() for r in self.reserved}


# Master Plan 12.3: begin with a letter; letters, digits, underscores only; no
# spaces; no unsafe punctuation; lower_snake_case; unique in namespace; avoid
# exporter-specific reserved names.
FOAM_PROFILE = ExporterProfile(
    name="openfoam",
    pattern=re.compile(r"^[A-Za-z][A-Za-z0-9_]*$"),
    max_length=64,
    case_convention="lower_snake_case",
    # OpenFOAM dictionary keywords that would collide in system/ or
    # constant/polyMesh/boundary if used as a patch name.
    reserved=frozenset(
        {
            "internalField",
            "boundaryField",
            "dimensions",
            "defaultFaces",
            "none",
            "all",
            "region0",
            "value",
            "type",
        }
    ),
    reserved_case_sensitive=False,
    description="OpenFOAM patch and zone names",
)

PROFILES: dict[str, ExporterProfile] = {FOAM_PROFILE.name: FOAM_PROFILE}


@dataclass(frozen=True)
class NameViolation:
    """One reason a name is unacceptable. Maps to a 13.4 validation finding."""

    code: str
    message: str
    suggestion: str | None = None


def _strip_accents(text: str) -> str:
    """Fold accented characters to ASCII: 'Düse' -> 'Duse'.

    NFKD splits a character into base + combining mark; dropping the marks
    leaves the base letter. Characters with no ASCII base (CJK, etc.) drop out
    entirely and are caught by the empty-result guard in normalize().
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize(display_name: str, profile: ExporterProfile = FOAM_PROFILE) -> str:
    """Derive a deterministic export name from a display name (12.3).

    Pure function. No counters, no clocks, no uniqueness handling -- see
    `disambiguate` for that.

        "Main Supply Air Inlet"  -> "main_supply_air_inlet"
        "Rotor/Stator Interface" -> "rotor_stator_interface"
        "  2nd Outlet  "         -> "x2nd_outlet"

    Raises ValueError when nothing usable survives normalization, rather than
    inventing a name the user never chose.
    """
    text = _strip_accents(display_name)
    text = text.replace("&", " and ")
    # Any run of non-alphanumerics becomes a single separator.
    text = re.sub(r"[^A-Za-z0-9]+", "_", text)
    text = text.strip("_")

    if profile.case_convention == "lower_snake_case":
        # Split camelCase/PascalCase before lowering, so "inletMain" keeps its
        # word boundary as "inlet_main" instead of collapsing to "inletmain".
        text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
        text = text.lower()

    text = re.sub(r"_+", "_", text).strip("_")

    if not text:
        raise ValueError(
            f"display name {display_name!r} contains no characters usable in an "
            f"export name for profile {profile.name!r}; provide an explicit export name"
        )

    # Profile requires a leading letter; prefix rather than delete the digit,
    # because "2nd Outlet" -> "nd_outlet" would silently lose meaning.
    if not text[0].isalpha():
        text = "x" + text

    if len(text) > profile.max_length:
        text = text[: profile.max_length].rstrip("_")

    if profile.is_reserved(text):
        text = f"{text}_region"
        if len(text) > profile.max_length:
            text = text[: profile.max_length].rstrip("_")

    return text


def suggest_export_name(
    display_name: str, profile: ExporterProfile = FOAM_PROFILE
) -> str:
    """Public alias for `normalize`, matching Contract C.3 naming."""
    return normalize(display_name, profile)


def validate_export_name(
    export_name: str,
    profile: ExporterProfile = FOAM_PROFILE,
    *,
    existing: Iterable[str] = (),
) -> list[NameViolation]:
    """Check an export name against a profile. Empty list means acceptable.

    `existing` is the namespace to check uniqueness against (12.3: "unique
    within the relevant namespace"). It should contain the OTHER names in the
    namespace, not this one.
    """
    violations: list[NameViolation] = []

    if not export_name:
        return [NameViolation("empty", "export name is empty")]

    if not profile.pattern.match(export_name):
        if not export_name[0].isalpha():
            violations.append(
                NameViolation(
                    "must_start_with_letter",
                    f"{export_name!r} must begin with a letter",
                    suggestion="x" + export_name,
                )
            )
        illegal = sorted(set(re.findall(r"[^A-Za-z0-9_]", export_name)))
        if illegal:
            violations.append(
                NameViolation(
                    "illegal_characters",
                    f"{export_name!r} contains characters not allowed by profile "
                    f"{profile.name!r}: {illegal}",
                    suggestion=normalize(export_name, profile),
                )
            )

    if len(export_name) > profile.max_length:
        violations.append(
            NameViolation(
                "too_long",
                f"{export_name!r} is {len(export_name)} characters; profile "
                f"{profile.name!r} allows {profile.max_length}",
                suggestion=export_name[: profile.max_length].rstrip("_"),
            )
        )

    if profile.is_reserved(export_name):
        violations.append(
            NameViolation(
                "reserved",
                f"{export_name!r} is reserved by profile {profile.name!r}",
                suggestion=f"{export_name}_region",
            )
        )

    if profile.case_convention == "lower_snake_case" and export_name != export_name.lower():
        violations.append(
            NameViolation(
                "case_convention",
                f"{export_name!r} is not lower_snake_case",
                suggestion=export_name.lower(),
            )
        )

    existing_set = set(existing)
    if export_name in existing_set:
        violations.append(
            NameViolation(
                "duplicate",
                f"{export_name!r} is already used in this namespace",
                suggestion=disambiguate(export_name, existing_set, profile),
            )
        )

    return violations


def disambiguate(
    export_name: str,
    existing: Iterable[str],
    profile: ExporterProfile = FOAM_PROFILE,
) -> str:
    """Resolve a collision by explicit numeric suffixing (12.12).

    Deliberately separate from `normalize` so that suggestion stays pure and
    order-independent. Follows the 12.3 pattern `inlet_cooling_01`.
    """
    existing_set = set(existing)
    if export_name not in existing_set:
        return export_name

    # Reserve room for the suffix rather than overflowing max_length.
    for index in range(1, MAX_DISAMBIGUATION_ATTEMPTS):
        suffix = f"_{index:02}"
        stem = export_name[: profile.max_length - len(suffix)].rstrip("_")
        candidate = f"{stem}{suffix}"
        if candidate not in existing_set:
            return candidate

    raise ValueError(
        f"cannot disambiguate {export_name!r}: "
        f"{MAX_DISAMBIGUATION_ATTEMPTS} candidates all taken"
    )


#: BUG-2328: a count of in-place NameTriple (and param Binding) field writes, folded into
#: `ParameterRegistry.parameters_stamp`, so `p.names.export_name = ...` moves that stamp. Construction is not a
#: write: a new object reaches a registry only through a Parameter field or the parameters dict, which count.
WRITES = [0]
#: BUG-2328: the objects those writes went to, since the facade's last snapshot (`dispatch._freeze` empties it),
#: so a snapshot recopies only the parameters holding one. Capped: past DIRTY_LIMIT, WRITES runs ahead of it and
#: the snapshot treats every parameter as written.
DIRTY: list = []
DIRTY_LIMIT = 4096


def wrote(obj) -> None:
    """Count an in-place write to `obj` (a NameTriple or a parameter Binding)."""
    WRITES[0] += 1
    if len(DIRTY) < DIRTY_LIMIT:
        DIRTY.append(obj)


@dataclass
class NameTriple:
    """The 12.2 three-part name.

    The ID is not stored here -- it lives on the SemanticRegion that owns this
    triple. This type only guarantees that renaming is possible without any
    identity being reachable to change.
    """

    display_name: str
    export_name: str
    profile_name: str = FOAM_PROFILE.name
    _locked: bool = field(default=False, repr=False)

    def __setattr__(self, name, value) -> None:
        if name in self.__dict__:
            wrote(self)
        object.__setattr__(self, name, value)

    @classmethod
    def from_display(
        cls, display_name: str, profile: ExporterProfile = FOAM_PROFILE
    ) -> "NameTriple":
        return cls(
            display_name=display_name,
            export_name=normalize(display_name, profile),
            profile_name=profile.name,
        )

    @property
    def profile(self) -> ExporterProfile:
        return PROFILES[self.profile_name]

    def rename_display(self, new_name: str) -> None:
        """Rename the human-facing label.

        12.5 / 17.4: this must never affect the export name or the ID, so a
        downstream mapping cannot break from a cosmetic edit.
        """
        self.display_name = new_name

    def rename_export(self, new_name: str, *, existing: Iterable[str] = ()) -> None:
        """Rename the downstream identifier.

        12.3 requires warning before changing an export name already consumed
        by a mesher or solver. That warning is raised by the Facade command,
        which can see downstream usage; this type only enforces validity.
        """
        violations = validate_export_name(new_name, self.profile, existing=existing)
        if violations:
            detail = "; ".join(v.message for v in violations)
            raise ValueError(f"invalid export name {new_name!r}: {detail}")
        self.export_name = new_name
