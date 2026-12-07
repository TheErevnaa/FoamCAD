# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-pull corpus (Master Plan WP-I1; artifact 5 §4).

Seven operations share this directory, one truth.json schema apart; each case
carries an `operation` key and the check dispatches on it.

**Every golden is closed-form, computed here from the chosen dimensions and
never read back from the operation under test.**

  * `DIRECT.PULL.PLANAR` -- pulling the +Z face of an `l x w x h` box outward by
    `d` makes it `l x w x (h + d)`, so the volume is `l*w*(h+d)`.

  * `DIRECT.PULL.CYLINDRICAL` -- changing a cylindrical face's radius by `d`
    changes only that cylinder's cross-section. A *boss* of radius `r` and
    height `hf` standing on an `l x w x h` block gives
    `l*w*h + pi*(r+d)^2*hf`; a through *bore* of radius `r` gives
    `l*w*h - pi*(r+d)^2*h`. Both hold for negative `d` too, which is why the
    corpus carries a grow and a shrink of each: a tool that reached past the
    face's own axial extent got the grow cases right and the shrink cases
    wrong, so certifying only one direction would have certified the bug.

  * `DIRECT.PULL.EDGE_ROUND` -- rounding an edge of length `L` to radius `r`
    removes the material between the sharp corner and the quarter-cylinder:
    a cross-section of `r^2 - pi*r^2/4`, so `l*w*h - (1 - pi/4)*r^2*L`. The
    cases round the four vertical edges of a box, which never meet each other,
    so their removals simply add: `L = 4*h`.

  * `DIRECT.PULL.SKETCH_REGION` -- extruding a closed region of area `A` by `d`
    is a prism, `A*d`. The region is a `w x h` rectangle, so `A = w*h`.

  * `DIRECT.PULL.CONICAL` -- a drafted pull is a frustum, and the prismatoid
    rule is exact for it: see `author_conical`.

  * `DIRECT.PULL.REVOLVE` -- Pappus's theorem: see `author_revolve`.

  * `DIRECT.PULL.SWEEP` -- a prism on the *perpendicular* height for a straight
    path, Pappus again for a circular one: see `author_sweep`.

Every selection the check makes is a geometric predicate -- the +Z normal, the
cylinder of a stated radius, the edges parallel to Z -- never a guessed index,
so the formulas above are the whole truth.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/pull/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

_TOL = 1e-09


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _yaml(case_id, operation, description, body, golden, unit="mm^3"):
    return (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/direct/pull/authoring/author_cases.py\n"
        "#\n"
        "# The golden below is closed-form arithmetic on the chosen dimensions,\n"
        f"# NOT read from {operation}.\n"
        f"case_id: {case_id}\n"
        f"operation: {operation}\n"
        "geometry_class: analytic_solid\n"
        "source: native\n"
        f'description: "{description}"\n'
        "input:\n"
        "  units: mm\n"
        + body
        + "tolerance_basis:\n"
        f"  derived_tol_rel: {_TOL}\n"
        "expect:\n"
        "  status: COMMITTED\n"
        "  solids: 1\n"
        "  valid: true\n"
        f"  volume: {{ value: {golden}, unit: {unit}, tol_rel: {_TOL} }}\n"
        "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )


# ---------------------------------------------------------------- PULL.PLANAR

# (name, l, w, h, pull_distance, description)
PLANAR = [
    ("pull_top_40x30x20_by5", 40, 30, 20, 5, "grow a block by pulling its top face +5 mm"),
    ("pull_top_50x50x10_by20", 50, 50, 10, 20, "double-and-more a thin plate's thickness"),
]


def author_planar(index, log):
    for name, l, w, h, d, description in PLANAR:
        v0 = float(l * w * h)
        area = float(l * w)
        golden = v0 + area * d
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  face_selection: plus_z\n"
            + f"  distance: {d}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.PLANAR", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.PLANAR",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "face_selection": "plus_z",
            "distance": d,
            "analytic": {"volume_before_mm3": v0, "face_area_mm2": area,
                         "volume_mm3": golden, "rule": "l*w*(h+d)"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "planar pull; closed-form volume"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.PLANAR", "volume_mm3": golden})
        log(f"  {name:<34} l*w*(h+d) -> {golden}")


# ----------------------------------------------------------- PULL.CYLINDRICAL

# (name, kind, l, w, h, radius, feature_height, distance, description)
#   kind "boss" -- a cylinder fused on the block's top face
#   kind "bore" -- a through hole; its feature height is the block height
CYLINDRICAL = [
    ("pullcyl_boss_60x50x12_r9h14_grow3", "boss", 60, 50, 12, 9, 14, 3,
     "grow a boss from R9 to R12 without welding a sleeve below it"),
    ("pullcyl_boss_44x38x9_r7h11_shrink2", "boss", 44, 38, 9, 7, 11, -2,
     "shrink a boss from R7 to R5 without gouging the block it stands on"),
    ("pullcyl_bore_70x45x18_r7_grow3", "bore", 70, 45, 18, 7, 18, 3,
     "grow a through bore from R7 to R10 over its full depth"),
    ("pullcyl_bore_52x36x15_r8_shrink2p5", "bore", 52, 36, 15, 8, 15, -2.5,
     "shrink a through bore from R8 to R5.5 with no ring protruding"),
]


def author_cylindrical(index, log):
    for name, kind, l, w, h, r, hf, d, description in CYLINDRICAL:
        block = float(l * w * h)
        feature = math.pi * (r + d) ** 2 * hf
        if kind == "boss":
            golden = block + feature
            rule = "l*w*h + pi*(r+d)^2*hf"
            before = block + math.pi * r ** 2 * hf
        else:
            golden = block - feature
            rule = "l*w*h - pi*(r+d)^2*h"
            before = block - math.pi * r ** 2 * hf
        body = (
            "  base: { type: box, length: %g, width: %g, height: %g }\n" % (l, w, h)
            + "  feature: { kind: %s, radius: %g, height: %g }\n" % (kind, r, hf)
            + "  face_selection: cylinder_of_radius\n"
            + f"  distance: {d}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.CYLINDRICAL", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.CYLINDRICAL",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "feature": {"kind": kind, "radius": r, "height": hf},
            "face_selection": "cylinder_of_radius",
            "distance": d,
            "analytic": {"volume_before_mm3": before, "block_volume_mm3": block,
                         "feature_volume_mm3": feature, "volume_mm3": golden,
                         "rule": rule},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "radius change; closed-form volume"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.CYLINDRICAL", "volume_mm3": golden})
        log(f"  {name:<34} {rule} -> {golden}")


# -------------------------------------------------------------- PULL.EDGE_ROUND

# (name, l, w, h, radius, description)
EDGE_ROUND = [
    ("pulledge_44x26x16_r5", 44, 26, 16, 5,
     "round the four vertical edges of a block to R5"),
    ("pulledge_36x28x22_r4", 36, 28, 22, 4,
     "round the four vertical edges of a taller block to R4"),
]


def author_edge_round(index, log):
    for name, l, w, h, r, description in EDGE_ROUND:
        block = float(l * w * h)
        length_total = float(4 * h)          # four vertical edges, each h long
        removed = (1.0 - math.pi / 4.0) * r ** 2 * length_total
        golden = block - removed
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  edge_selection: parallel_to_z\n"
            + f"  radius: {r}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.EDGE_ROUND", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.EDGE_ROUND",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "edge_selection": "parallel_to_z",
            "expect_edges": 4,
            "radius": r,
            "analytic": {"volume_before_mm3": block, "edge_length_total_mm": length_total,
                         "removed_volume_mm3": removed, "volume_mm3": golden,
                         "rule": "l*w*h - (1 - pi/4)*r^2*L"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "four non-intersecting rounds; closed-form volume"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.EDGE_ROUND", "volume_mm3": golden})
        log(f"  {name:<34} l*w*h - (1-pi/4)*r^2*L -> {golden}")


# ------------------------------------------------------------ PULL.SKETCH_REGION

# (name, region_width, region_height, distance, description)
SKETCH_REGION = [
    ("pullregion_26x17_by9", 26, 17, 9, "pull a 26 x 17 sketch region into a 9 mm prism"),
    ("pullregion_34x12_by6", 34, 12, 6, "pull a slender 34 x 12 region into a 6 mm prism"),
]


def author_sketch_region(index, log):
    for name, rw, rh, d, description in SKETCH_REGION:
        area = float(rw * rh)
        golden = area * d
        body = (
            "  region: { type: rectangle, plane: XY, width: %d, height: %d }\n" % (rw, rh)
            + f"  distance: {d}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.SKETCH_REGION", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.SKETCH_REGION",
            "region": {"type": "rectangle", "plane": "XY", "width": rw, "height": rh},
            "distance": d,
            "analytic": {"region_area_mm2": area, "volume_mm3": golden, "rule": "area*d"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "prism from a closed region; closed-form volume"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.SKETCH_REGION", "volume_mm3": golden})
        log(f"  {name:<34} area*d -> {golden}")


# ---------------------------------------------------------------- PULL.CONICAL

# (name, l, w, h, distance, taper_deg, description)
#   distance > 0 adds a frustum on the +Z face; < 0 cuts a tapered pocket into it
CONICAL = [
    ("pullconical_grow_40x30x20_by6_t10", 40, 30, 20, 6, 10,
     "raise a block's top face 6 mm with a 10 deg draft"),
    ("pullconical_grow_52x36x14_by9_t15", 52, 36, 14, 9, 15,
     "raise a plate's top face 9 mm with a steeper 15 deg draft"),
    ("pullconical_pocket_44x34x22_by8_t12", 44, 34, 22, -8, 12,
     "sink a 12 deg draughted pocket 8 mm into a block"),
]


def author_conical(index, log):
    """A tapered pull is a frustum, and a frustum has an exact volume.

    Pulling a planar face by `d` while drafting it by `taper` insets the
    boundary by `t = |d| * tan(taper)` over the pull. For a `l x w` rectangle
    the cross-section at fraction `u` of the pull is `(l - 2tu)(w - 2tu)`, so

        V_frustum = |d| * INT_0^1 (l - 2tu)(w - 2tu) du
                  = |d| * (l*w - t*(l+w) + (4/3)*t^2)

    exactly -- the integrand is quadratic, so there is nothing to approximate.
    A positive distance adds that to the block, a negative one removes it.
    """
    for name, l, w, h, d, taper, description in CONICAL:
        block = float(l * w * h)
        inset = abs(d) * math.tan(math.radians(taper))
        frustum = abs(d) * (l * w - inset * (l + w) + (4.0 / 3.0) * inset ** 2)
        golden = block + frustum if d > 0 else block - frustum
        rule = (
            "l*w*h + |d|*(l*w - t*(l+w) + (4/3)*t^2), t = |d|*tan(taper)"
            if d > 0 else
            "l*w*h - |d|*(l*w - t*(l+w) + (4/3)*t^2), t = |d|*tan(taper)"
        )
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  face_selection: plus_z\n"
            + f"  distance: {d}\n"
            + f"  taper_deg: {taper}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.CONICAL", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.CONICAL",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "face_selection": "plus_z",
            "distance": d,
            "taper_deg": taper,
            "analytic": {"volume_before_mm3": block, "inset_mm": inset,
                         "frustum_volume_mm3": frustum, "volume_mm3": golden,
                         "rule": rule},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "prismatoid rule, exact for a linearly "
                                        "tapered rectangular section"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.CONICAL", "volume_mm3": golden})
        log(f"  {name:<40} {rule} -> {golden}")


# --------------------------------------------------------------- PULL.REVOLVE

# (name, a, l, w, h, angle_deg, description)
#
# The block sits at (a, -w, 0) and spans `l x w x h`, so its +Y face lies in the
# XZ plane -- the plane the Z axis lies in. That is the whole geometric setup:
# the face can be revolved about Z, it does not straddle Z (a > 0), and the
# swept wedge lies at y >= 0 while the block lies at y <= 0, so for any angle up
# to 180 deg the two meet on the face and nowhere else. The union is therefore
# the sum, with no overlap to subtract.
REVOLVE = [
    ("pullrevolve_z_a10_15x25x12_90deg", 10, 15, 25, 12, 90,
     "revolve a block's inner face a quarter turn about Z"),
    ("pullrevolve_z_a8_20x18x10_180deg", 8, 20, 18, 10, 180,
     "revolve a block's inner face a half turn about Z"),
    ("pullrevolve_z_a14_12x22x16_120deg", 14, 12, 22, 16, 120,
     "revolve a narrow inner face a third of a turn about Z"),
]


def author_revolve(index, log):
    """Pappus's theorem, which is exact and not an approximation.

    A plane region of area `A` whose centroid is `Rc` from an axis in its own
    plane sweeps `theta * Rc * A` when revolved through `theta`, provided it
    does not cross the axis. The face here is the `l x h` rectangle at y = 0
    spanning x in [a, a+l], so `A = l*h` and `Rc = a + l/2`, and `a > 0` keeps
    it clear of the axis.

    The equivalent annulus form is a useful cross-check on the arithmetic: at
    360 deg, `2*pi*(a + l/2)*l*h == pi*h*((a+l)^2 - a^2)`.
    """
    for name, a, l, w, h, angle, description in REVOLVE:
        block = float(l * w * h)
        area = float(l * h)
        radius = a + l / 2.0
        swept = math.radians(angle) * radius * area
        golden = block + swept
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d, "
            "position: [%d, %d, 0] }\n" % (l, w, h, a, -w)
            + "  face_selection: y0_plane\n"
            + "  axis: Z\n"
            + f"  angle_deg: {angle}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.REVOLVE", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.REVOLVE",
            "base": {"type": "box", "length": l, "width": w, "height": h,
                     "position": [a, -w, 0]},
            "face_selection": "y0_plane",
            "axis": "Z",
            "angle_deg": angle,
            "analytic": {"volume_before_mm3": block, "profile_area_mm2": area,
                         "centroid_radius_mm": radius, "swept_volume_mm3": swept,
                         "volume_mm3": golden,
                         "rule": "l*w*h + radians(angle)*(a + l/2)*(l*h)  [Pappus]"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "Pappus; the block and the swept wedge "
                                        "meet only on the revolved face"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.REVOLVE", "volume_mm3": golden})
        log(f"  {name:<40} l*w*h + theta*Rc*A -> {golden}")


# ----------------------------------------------------------------- PULL.SWEEP

# (name, l, w, h, path spec, frenet, description)
#
# The path always starts at the +Z face's own centroid, so the profile rides the
# spine rather than being carried alongside it -- which is what makes both
# closed forms below exact.
SWEEP = [
    ("pullsweep_line_38x26x14_by12", 38, 26, 14,
     {"kind": "line", "vector": [0, 0, 12]}, False,
     "sweep a block's top face 12 mm straight up"),
    ("pullsweep_line_oblique_34x22x16_by5x10", 34, 22, 16,
     {"kind": "line", "vector": [5, 0, 10]}, False,
     "sweep a block's top face along an oblique straight path"),
    ("pullsweep_arc_30x20x12_r28_60deg", 30, 20, 12,
     {"kind": "arc", "radius": 28, "angle_deg": 60, "plane": "XZ"}, True,
     "sweep a block's top face 60 deg round an R28 arc"),
]


def author_sweep(index, log):
    """Two closed forms, both exact, neither of them `area * path length`.

      * **Straight path.** Sweeping a planar region along a straight vector `v`
        gives a prism whose volume is the base area times the *perpendicular*
        height, `A * |v . n|` -- not `A * |v|`. For a +Z face and `v = (vx, 0,
        vz)` that is `A * |vz|`, and the oblique case exists precisely to
        assert that: a slanted prism of the same slant length has a smaller
        volume, and an implementation that used `|v|` would pass the
        perpendicular case and fail this one.

      * **Circular path.** A profile carried normal to a circular spine sweeps
        a partial solid of revolution about that circle's axis, so Pappus gives
        `theta * Rc * A` exactly. The spine starts at the profile's centroid,
        so `Rc` is the arc radius. The profile must clear the axis, which is
        `radius > l/2`; every case here satisfies it with room to spare.
    """
    for name, l, w, h, path, frenet, description in SWEEP:
        block = float(l * w * h)
        area = float(l * w)
        if path["kind"] == "line":
            swept = area * abs(float(path["vector"][2]))
            rule = "l*w*h + (l*w)*|v.n|   [prism on the perpendicular height]"
            spec = "  path: { kind: line, vector: [%g, %g, %g] }\n" % tuple(path["vector"])
        else:
            radius = float(path["radius"])
            if radius <= l / 2.0:
                raise ValueError(f"{name}: arc radius {radius} does not clear the profile")
            swept = math.radians(float(path["angle_deg"])) * radius * area
            rule = "l*w*h + radians(angle)*radius*(l*w)   [Pappus]"
            spec = (
                "  path: { kind: arc, radius: %g, angle_deg: %g, plane: XZ }\n"
                % (radius, float(path["angle_deg"]))
            )
        golden = block + swept
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  face_selection: plus_z\n"
            + spec
            + f"  frenet: {'true' if frenet else 'false'}\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.pull.{name}", "DIRECT.PULL.SWEEP", description, body, golden))
        truth = {
            "case_id": f"direct.pull.{name}",
            "operation": "DIRECT.PULL.SWEEP",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "face_selection": "plus_z",
            "path": dict(path),
            "frenet": frenet,
            "analytic": {"volume_before_mm3": block, "profile_area_mm2": area,
                         "swept_volume_mm3": swept, "volume_mm3": golden,
                         "rule": rule},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "the path starts at the profile's own "
                                        "centroid, so the swept solid abuts the "
                                        "block on exactly the swept face"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.PULL.SWEEP", "volume_mm3": golden})
        log(f"  {name:<40} {rule} -> {golden}")


_AUTHORS = (
    ("DIRECT.PULL.PLANAR", author_planar, PLANAR),
    ("DIRECT.PULL.CYLINDRICAL", author_cylindrical, CYLINDRICAL),
    ("DIRECT.PULL.EDGE_ROUND", author_edge_round, EDGE_ROUND),
    ("DIRECT.PULL.SKETCH_REGION", author_sketch_region, SKETCH_REGION),
    # Post-V1 rows. Appended rather than interleaved so the entries the V1 rows
    # already own keep their positions in INDEX.json -- regeneration has to be
    # byte-identical, and that includes not reshuffling what was already there.
    ("DIRECT.PULL.CONICAL", author_conical, CONICAL),
    ("DIRECT.PULL.REVOLVE", author_revolve, REVOLVE),
    ("DIRECT.PULL.SWEEP", author_sweep, SWEEP),
)


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/direct/pull")
    print("=" * 72)

    for operation, author, cases in _AUTHORS:
        print(f"\n{operation} ({len(cases)} cases)")
        author(index, print)

    names = [entry["case"] for entry in index]
    if len(set(names)) != len(names):
        failures.append("duplicate case names")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for name in names:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")
            else:
                written += 1

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
    else:
        print(f"AUTHORED {len(names)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
