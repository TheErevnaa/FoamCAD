# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-4/CF-6/CF-8 (wave D2): pure arithmetic and tables for the solver-prep tools.

No FoamCAD here, so each rule is testable on a bare interpreter. Everything is *intent* for a
downstream mesher/solver (Plan II.0: FoamCAD is not a mesher): sizes are hints, interpretations
are the closed set of `semantic.region.THIN_SURFACE_INTERPRETATIONS`, nothing is meshed.
"""

from __future__ import annotations

from .domain import parse_axis

# ------------------------------------------------------------ refinement presets

#: Preset -> multiples of the selection's characteristic length L (its largest bounding-box
#: extent). `flow` presets need a flow direction (the wake follows it). `level` is the mesher's
#: intent level, recorded and never acted on.
REFINEMENT_PRESETS: dict[str, dict] = {
    "body_of_influence": {"margin": 0.15, "upstream": 0.0, "downstream": 0.0, "level": 3, "flow": False,
                          "note": "a box 0.15 L around the body: the zone the body disturbs"},
    "near_wall": {"margin": 0.05, "upstream": 0.0, "downstream": 0.0, "level": 4, "flow": False,
                  "note": "a tight box 0.05 L around the body for near-wall resolution"},
    "wake": {"margin": 0.1, "upstream": 0.25, "downstream": 3.0, "level": 2, "flow": True,
             "note": "0.1 L around the body, 0.25 L ahead and a 3 L wake behind it"},
    "far_wake": {"margin": 0.25, "upstream": 0.5, "downstream": 8.0, "level": 1, "flow": True,
                 "note": "0.25 L around the body, 0.5 L ahead and an 8 L wake behind it"},
}
REFINEMENT_PRESET_NAMES = tuple(REFINEMENT_PRESETS)


def preset_values(name: str, length_mm: float) -> dict:
    """The preset's margin / upstream / downstream in mm for characteristic length `length_mm`."""
    key = str(name).strip().lower().replace(" ", "_").replace("-", "_")
    if key not in REFINEMENT_PRESETS:
        raise ValueError("unknown refinement preset %r; use one of %s"
                         % (name, ", ".join(REFINEMENT_PRESET_NAMES)))
    if not length_mm > 0.0:
        raise ValueError("a refinement preset needs a positive characteristic length, got %r" % (length_mm,))
    row = REFINEMENT_PRESETS[key]
    return {
        "preset": key, "level": row["level"], "needs_flow": row["flow"], "note": row["note"],
        "margin_mm": row["margin"] * length_mm,
        "upstream_mm": row["upstream"] * length_mm,
        "downstream_mm": row["downstream"] * length_mm,
        "length_mm": length_mm,
    }


# ------------------------------------------------------------ thin surfaces (baffle / fan / jump)

BAFFLE_SIDES = ("two", "one")


def baffle_treatment(sides: str = "two", thickness_mm: float = 0.0) -> tuple[str, str]:
    """``(downstream_interpretation, note)`` of a baffle.

    two-sided -> `baffle_pair` (two coincident patches, flow sees both sides); one-sided ->
    `internal_wall`; a thickness above zero makes it a CHT baffle, `thickened_solid`, which the
    mesher inflates into a solid zone of that thickness (two-sided only: a one-sided wall has no
    second face to carry the conduction).
    """
    key = str(sides).strip().lower()
    if key not in BAFFLE_SIDES:
        raise ValueError("baffle sides must be one of %s, got %r" % (", ".join(BAFFLE_SIDES), sides))
    thickness = float(thickness_mm or 0.0)
    if thickness < 0.0:
        raise ValueError("baffle thickness must not be negative, got %r mm" % thickness)
    if thickness > 0.0:
        if key == "one":
            raise ValueError("a one-sided baffle cannot have a thickness; use two sides for a CHT baffle")
        return "thickened_solid", "CHT baffle: thickness %.6g mm, to be inflated by the mesher" % thickness
    if key == "one":
        return "internal_wall", "one internal wall patch"
    return "baffle_pair", "two coincident patches, the flow sees both sides"


FAN_DIRECTIONS = ("normal", "reverse")


def fan_note(direction: str, pressure_rise_pa, pressure_drop_pa=None) -> str:
    """The human-readable intent text of a fan / porous-jump surface (never a solver setting)."""
    if direction not in FAN_DIRECTIONS:
        raise ValueError("fan direction must be one of %s, got %r" % (", ".join(FAN_DIRECTIONS), direction))
    parts = ["fan flow %s the face normal" % ("along" if direction == "normal" else "against")]  # M7 D-B031-5
    if pressure_rise_pa is not None:
        parts.append("intent: pressure rise %.6g Pa" % float(pressure_rise_pa))
    if pressure_drop_pa is not None:
        parts.append("intent: pressure drop %.6g Pa" % float(pressure_drop_pa))
    return "; ".join(parts)


# ------------------------------------------------------------ enclosure face tagging

TAG_ROLES = ("ground", "symmetry", "inlet", "outlet", "farfield")
SIDES = ("-x", "+x", "-y", "+y", "-z", "+z")


def side_name(side: str) -> str:
    key = str(side).strip().lower()
    if key not in SIDES:
        raise ValueError("%r is not a box side; use one of %s" % (side, ", ".join(SIDES)))
    return key


def parse_face_tags(tags) -> dict[str, str]:
    """Validate `tag_faces` ({side: role}) and normalise it. Each side takes one role."""
    if not isinstance(tags, dict):
        raise ValueError("tag_faces must be a mapping like {'-z': 'ground', '-y': 'symmetry'}")
    parsed: dict[str, str] = {}
    for side, role in tags.items():
        key = side_name(side)
        value = str(role).strip().lower()
        if value not in TAG_ROLES:
            raise ValueError("tag_faces role %r for side %s is not one of %s"
                             % (role, key, ", ".join(TAG_ROLES)))
        parsed[key] = value
    return parsed


def enclosure_tags(flow_axis: str = "+x", *, ground: str | None = None, symmetry: str | None = None,
                   flow_ends: bool = True, rest: str | None = "farfield") -> dict[str, str]:
    """The `tag_faces` mapping the panel builds: ground floor, symmetry plane, inlet/outlet, rest.

    `ground` and `symmetry` name the side (e.g. '-z'); the flow ends are the faces the flow axis
    enters and leaves through. Roles are geometric (where flow enters), never boundary conditions.
    """
    tags: dict[str, str] = {}
    if ground:
        tags[side_name(ground)] = "ground"
    if symmetry:
        side = side_name(symmetry)
        if side in tags:
            raise ValueError("side %s cannot be both ground and symmetry" % side)
        tags[side] = "symmetry"
    if flow_ends:
        index, sign = parse_axis(flow_axis)
        axis = "xyz"[index]
        entry, leave = ("-" if sign > 0 else "+") + axis, ("+" if sign > 0 else "-") + axis
        for side, role in ((entry, "inlet"), (leave, "outlet")):
            if side in tags:
                raise ValueError("side %s is the flow %s face and also %s; pick another side"
                                 % (side, role, tags[side]))
            tags[side] = role
    if rest:
        for side in SIDES:
            tags.setdefault(side, rest)
    return parse_face_tags(tags)


# ------------------------------------------------------------ size hints from proximity

def proximity_hint_mm(gap_mm: float, cells_across: int = 3) -> float:
    """Target cell size that puts `cells_across` cells across a gap of `gap_mm`."""
    cells = int(cells_across)
    if cells < 1:
        raise ValueError("cells across the gap must be at least 1, got %r" % (cells_across,))
    if not gap_mm > 0.0:
        raise ValueError("a gap must be positive to size cells across it, got %r mm" % (gap_mm,))
    return gap_mm / cells


def merge_hint(existing_mm: float | None, new_mm: float) -> float:
    """Several hints on one region: the finest wins (a coarse hint never undoes a fine one)."""
    return new_mm if existing_mm is None else min(existing_mm, new_mm)


SIZE_TAG = "size_hint_mm:"
CURVATURE_TAG = "curvature_points:"


def tag_value(tags, prefix: str):
    """The number after `prefix` in a region's tags, or None."""
    for tag in tags:
        if str(tag).startswith(prefix):
            try:
                return float(str(tag)[len(prefix):])
            except ValueError:
                return None
    return None


def with_tag(tags, prefix: str, value: float) -> frozenset:
    """`tags` with the one `prefix` tag replaced by `prefix<value>`."""
    kept = {t for t in tags if not str(t).startswith(prefix)}
    kept.add("%s%.9g" % (prefix, value))
    return frozenset(kept)


# ------------------------------------------------------------ share-topology tolerance

def estimate_tolerance(pair_gaps_mm, diagonal_mm: float) -> tuple[float, str]:
    """``(tolerance_mm, basis)`` for sharing topology between touching bodies.

    Gaps up to 1e-3 of the model diagonal are the sort a CAD assembly carries at its joints; the
    estimate is 1.1 x the largest such gap so every joint closes, and 1e-6 of the diagonal (a pure
    numerical glue) when the bodies already touch. A larger gap is a real gap, not a tolerance.
    """
    if not diagonal_mm > 0.0:
        raise ValueError("the model diagonal must be positive, got %r" % (diagonal_mm,))
    ceiling = 1e-3 * diagonal_mm
    joint = [g for g in pair_gaps_mm if 0.0 < g <= ceiling]
    if joint:
        return 1.1 * max(joint), "1.1 x the largest joint gap (%.6g mm), at most 1e-3 of the diagonal" % max(joint)
    return 1e-6 * diagonal_mm, "no joint gap found: 1e-6 of the model diagonal"


OVERLAP_OWNERS = ("refuse", "first", "last")


def overlap_owner_index(owner: str, i: int, j: int) -> tuple[int, int]:
    """``(keeper, cut)`` body indexes for an overlap of bodies i < j: `first` listed keeps it."""
    if owner == "first":
        return i, j
    if owner == "last":
        return j, i
    raise ValueError("overlap_owner must be one of %s, got %r" % (", ".join(OVERLAP_OWNERS), owner))
