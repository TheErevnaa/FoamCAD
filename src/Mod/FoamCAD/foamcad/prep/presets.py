# SPDX-License-Identifier: LGPL-2.1-or-later
"""Auto-Prep presets (CF-1, III.4(4)): what each CFD intent defeatures.

Pure data and arithmetic, importable without FoamCAD, so the panel, the
handler and the unit tests all read one table.

A preset does not decide what the geometry *is*; it decides which of the
existing bounded repairs run and how big a feature has to be before it counts
as detail. Sizes are fractions of the model's bounding diagonal because "small"
means different things for a 4 m car and a 40 mm valve; the panel shows the
resulting millimetre values and lets the user change them.

What a preset deliberately does NOT do (III.4(4)): share topology across
bodies, close openings, or infer inlets and outlets. Those stay explicit tools.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Working tolerance for heal and sew, mm (policy.DEFAULT_TOLERANCE_MM).
DEFAULT_TOLERANCE_MM = 0.01

#: Heal and sew may grow to this many times the working tolerance, never more.
REPAIR_CEILING_FACTOR = 10.0


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    description: str
    #: Holes up to this fraction of the bounding diagonal (diameter) are filled.
    hole_fraction: float
    #: Leave through passages in place (a bore that can carry flow).
    keep_through: bool
    #: Rounds up to this fraction of the diagonal are removed; 0 keeps all rounds.
    fillet_fraction: float
    #: Sliver faces are always removed; this scales their area threshold
    #: (1.0 = the PREP.REMOVE_SMALL default for the body).
    small_scale: float = 1.0


PRESETS: dict[str, Preset] = {
    "external_aero": Preset(
        "external_aero", "External aero",
        "Flow around the outside: small holes and small rounds are detail, "
        "through-holes included.",
        hole_fraction=0.02, keep_through=False, fillet_fraction=0.005),
    "internal_flow": Preset(
        "internal_flow", "Internal flow",
        "Flow inside the part: through passages and rounds are kept; only small "
        "blind pockets and slivers go.",
        hole_fraction=0.01, keep_through=True, fillet_fraction=0.0),
    "cht": Preset(
        "cht", "Conjugate heat transfer",
        "Fluid and solid together: nothing that carries flow or heat is removed; "
        "only slivers and the smallest blind holes go.",
        hole_fraction=0.005, keep_through=True, fillet_fraction=0.0),
}

DEFAULT_PRESET = "external_aero"

#: Stages in run order. `check` and `report` bracket the geometry stages.
STAGES = ("check", "heal", "sew", "duplicates", "holes", "rounds", "small_faces", "report")

#: Stages that change geometry and so get a review.
GEOMETRY_STAGES = ("heal", "sew", "duplicates", "holes", "rounds", "small_faces")


def preset(key: str) -> Preset:
    try:
        return PRESETS[key]
    except KeyError:
        raise ValueError(
            "unknown Auto-Prep preset %r; use one of %s" % (key, ", ".join(PRESETS))
        ) from None


def resolve(key: str, diagonal_mm: float, *, tolerance_mm: float = DEFAULT_TOLERANCE_MM,
            max_hole_mm: float | None = None, max_fillet_mm: float | None = None,
            max_deviation_mm: float | None = None, min_face_area_mm2: float | None = None,
            holes: bool | None = None, rounds: bool | None = None,
            small_faces: bool | None = None) -> dict:
    """The numbers one run will use: preset defaults, then explicit overrides.

    `max_deviation_mm` defaults to the largest single removal the sizes can
    legitimately make (a plug of radius r moves the wall r) plus the working
    tolerance, so a default run can never exceed what its own thresholds imply.
    """
    chosen = preset(key)
    hole = chosen.hole_fraction * diagonal_mm if max_hole_mm is None else max_hole_mm
    fillet = chosen.fillet_fraction * diagonal_mm if max_fillet_mm is None else max_fillet_mm
    do_holes = hole > 0 if holes is None else bool(holes)
    do_rounds = fillet > 0 if rounds is None else bool(rounds)
    reach = max(hole / 2.0 if do_holes else 0.0, fillet if do_rounds else 0.0)
    deviation = round(reach + tolerance_mm, 6) if max_deviation_mm is None else max_deviation_mm
    deviation = max(deviation, tolerance_mm)
    repair_ceiling = max(tolerance_mm, min(deviation, REPAIR_CEILING_FACTOR * tolerance_mm))
    return {
        "preset": chosen.key,
        "tolerance_mm": tolerance_mm,
        "max_deviation_mm": deviation,
        "repair_ceiling_mm": repair_ceiling,
        "max_hole_diameter_mm": hole,
        "max_fillet_radius_mm": fillet,
        "keep_through": chosen.keep_through,
        "min_face_area_mm2": min_face_area_mm2,
        "holes": do_holes,
        "rounds": do_rounds,
        "small_faces": True if small_faces is None else bool(small_faces),
    }


def is_ready(unresolved: list[dict], protected_intact: bool = True) -> tuple[bool, list[str]]:
    """The honest "ready" verdict: no blocking or warning diagnostic remains.

    Returns (ready, reasons). Informational findings (several solids) do not
    block; every blocking error or warning does, and is named, because a prep
    summary that says "ready" over an open shell or an overlap is the false
    pass this exists to prevent.
    """
    reasons = ["%s: %s" % (item["id"], item.get("explanation", "")) for item in unresolved]
    if not protected_intact:
        reasons.append("PROTECTED: a protected face was modified")
    return not reasons, reasons
