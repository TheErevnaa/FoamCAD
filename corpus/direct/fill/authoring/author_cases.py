# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-fill corpus (Master Plan WP-I1; artifact 5 §4).

The four DIRECT.FILL rows all answer the same question -- *does removing a
feature put the model back exactly as it was before the feature existed?* -- so
every golden here is the volume of the plain shape, known before any feature is
cut into or fused onto it. Nothing is measured from the operation under test.

  * `DIRECT.FILL.HOLE` -- a cylindrical feature is made on an `l x w x h` block
    and then filled, so the golden is `l*w*h` whichever way the feature went.
    Three kinds are carried, because they fail differently: removing a
    *through* bore's wall leaves an open loop in the top face and another in
    the bottom; a *blind* hole additionally leaves a flat disc at its bottom
    that has no neighbour to sew to; and a *fused boss* leaves a gap whose
    neighbours already close it, which is a third heal path (KNOWN_ISSUES
    ISSUE-1). All three are one `feature` dict discriminated by `kind`.

  * `DIRECT.FILL.ROUND` -- the four vertical edges of an `l x w x h` block are
    rounded to radius `r` and then filled back to sharp, so the golden is again
    `l*w*h`. The intermediate filleted volume, `l*w*h - (1 - pi/4)*r^2*4h`, is
    recorded so the case proves the round was really there before the fill.

  * `DIRECT.FILL.FACE_SET` -- a rectangular pocket is cut into the block and its
    five faces are removed, restoring `l*w*h`. The intermediate pocketed volume
    `l*w*h - pl*pw*pd` is likewise recorded.

  * `DIRECT.FILL.LOOP_PATCH` -- patching a closed loop yields a face, not a
    solid, so the golden is an *area*: a `w x h` rectangular loop patches to
    exactly `w*h`.

The check picks its faces by geometric predicate every time -- internal
cylinders for a hole, cylinders of the fillet radius for a round, the planar
faces that do not lie on the block's own bounding planes for a pocket -- never
by a guessed index.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/fill/authoring/author_cases.py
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


def _yaml(case_id, operation, description, body, golden, quantity="volume", unit="mm^3"):
    return (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/direct/fill/authoring/author_cases.py\n"
        "#\n"
        "# The golden below is the plain shape's own closed form, known before\n"
        f"# the feature was made -- NOT read from {operation}.\n"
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
        + ("  solids: 1\n" if quantity == "volume" else "  solids: 0\n")
        + "  valid: true\n"
        f"  {quantity}: {{ value: {golden}, unit: {unit}, tol_rel: {_TOL} }}\n"
        "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )


# ------------------------------------------------------------------ FILL.HOLE

# Every DIRECT.FILL.HOLE case is one `feature` dict with a `kind` discriminator.
# That single spelling is deliberate. This row used to carry two authoring
# generations: the cases below named the bore under `hole`, while the two
# ISSUE-1 regression fixtures (`through_bore`, `fused_boss`) named theirs under
# `feature`/`fixture` with no `case_id` at all. No script emitted the latter
# pair, so the check filtered them out with `requires=("case_id",)` and they
# certified nothing -- the regression cases for a fixed medium-severity defect
# sat dark. `kind` now carries the distinction that the two schemas used to,
# and one list emits all four.
#
#   kind "bore" -- material is cut OUT of the block and filled back, so the
#                  golden is the plain block, l*w*h. `depth` None means through.
#   kind "boss" -- a cylinder is fused ON TOP of the block and then removed,
#                  so the golden is again the plain block. The boss is the
#                  case where the kept faces already close the gap once the
#                  cylinder goes, which is a different heal path from a bore
#                  (KNOWN_ISSUES ISSUE-1) and is why both kinds are carried.
#
# (name, l, w, h, kind, diameter, depth, description)
FEATURE = [
    ("fillhole_through_55x38x22_d12", 55, 38, 22, "bore", 12, None,
     "fill a through bore, whose removal opens a loop in both end faces"),
    ("fillhole_blind_48x36x24_d10x9", 48, 36, 24, "bore", 10, 9,
     "fill a blind hole, whose flat bottom has no neighbour to sew to"),
    ("through_bore", 40, 30, 20, "bore", 10, None,
     "ISSUE-1 regression: fill a through bore in a 40x30x20 block"),
    ("fused_boss", 40, 30, 20, "boss", 10, 8,
     "ISSUE-1 regression: remove an R5 x 8 boss fused onto a 40x30x20 block"),
]


def author_feature(index, log):
    for name, l, w, h, kind, diameter, depth, description in FEATURE:
        block = float(l * w * h)
        radius = diameter / 2.0
        through = kind == "bore" and depth is None
        if kind == "bore":
            # A blind hole is drilled down from the top face, so its tool starts
            # at z = h - depth; a through hole is cut over the whole height.
            extent = float(h) if through else float(depth)
            z0 = 0.0 if through else float(h - depth)
            before = block - math.pi * radius ** 2 * extent
            selection = "internal_cylinders"
            rule_before = "l*w*h - pi*r^2*extent"
        else:
            # The boss stands ON the top face, so its own volume adds to the
            # block's; filling it back removes exactly that cylinder.
            #
            # A boss contributes TWO faces, not one: the cylindrical side and
            # the flat disc capping its free end at z = h + extent. Removing
            # only the side leaves the cap with nothing to sew to and the heal
            # correctly refuses; removing both restores the plain block's six
            # faces. Both are named by predicate -- the cylinder of the boss
            # radius, and the plane at the boss's free end -- never by index.
            extent = float(depth)
            z0 = float(h)
            before = block + math.pi * radius ** 2 * extent
            selection = "boss_cylinder_and_free_end"
            rule_before = "l*w*h + pi*r^2*extent"
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  feature: { kind: %s, diameter: %g, through: %s, depth: %s, "
              "extent: %g, position: [%g, %g, %g] }\n"
            % (kind, diameter, "true" if through else "false",
               "null" if depth is None else f"{depth:g}", extent, l / 2.0, w / 2.0, z0)
            + f"  face_selection: {selection}\n"
            + "  expect_faces: %d\n" % (2 if kind == "boss" else 1)
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.fill.{name}", "DIRECT.FILL.HOLE", description, body, block))
        truth = {
            "case_id": f"direct.fill.{name}",
            "operation": "DIRECT.FILL.HOLE",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "feature": {"kind": kind, "diameter": diameter, "through": through,
                        "depth": depth, "extent": extent,
                        "position": [l / 2.0, w / 2.0, z0]},
            "face_selection": selection,
            "expect_faces": 2 if kind == "boss" else 1,
            "analytic": {"volume_before_mm3": before,
                         "feature_volume_mm3": abs(block - before),
                         "volume_mm3": block, "rule": "l*w*h",
                         "before_rule": rule_before,
                         "faces_after": 6},
            "expect": {"solids": 1, "valid": True, "cylindrical_faces_after": 0},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": f"{kind} filled; the plain block's closed form"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.FILL.HOLE", "volume_mm3": block})
        log(f"  {name:<34} l*w*h -> {block}   ({kind} before {before})")


# ----------------------------------------------------------------- FILL.ROUND

# (name, l, w, h, radius, description)
ROUND = [
    ("fillround_42x34x18_r6", 42, 34, 18, 6,
     "remove four R6 vertical rounds and restore the sharp block"),
    ("fillround_30x24x14_r3", 30, 24, 14, 3,
     "remove four R3 vertical rounds from a smaller block"),
]


def author_round(index, log):
    for name, l, w, h, r, description in ROUND:
        block = float(l * w * h)
        length_total = float(4 * h)
        before = block - (1.0 - math.pi / 4.0) * r ** 2 * length_total
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  round: { edge_selection: parallel_to_z, radius: %g }\n" % r
            + "  face_selection: cylinders_of_round_radius\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.fill.{name}", "DIRECT.FILL.ROUND", description, body, block))
        truth = {
            "case_id": f"direct.fill.{name}",
            "operation": "DIRECT.FILL.ROUND",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "round": {"edge_selection": "parallel_to_z", "radius": r, "expect_edges": 4},
            "face_selection": "cylinders_of_round_radius",
            "analytic": {"volume_before_mm3": before, "edge_length_total_mm": length_total,
                         "volume_mm3": block, "rule": "l*w*h",
                         "before_rule": "l*w*h - (1 - pi/4)*r^2*L"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "rounds removed; the sharp block's closed form"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.FILL.ROUND", "volume_mm3": block})
        log(f"  {name:<34} l*w*h -> {block}   (rounded {before})")


# -------------------------------------------------------------- FILL.FACE_SET

# (name, l, w, h, pocket l/w/depth, description)
FACE_SET = [
    ("fillfaceset_pocket_52x44x20", 52, 44, 20, 14, 11, 7,
     "remove a rectangular pocket's five faces and restore the block"),
    ("fillfaceset_pocket_36x30x16", 36, 30, 16, 9, 8, 5,
     "remove a smaller pocket's five faces from a smaller block"),
]


def author_face_set(index, log):
    for name, l, w, h, pl, pw, pd, description in FACE_SET:
        block = float(l * w * h)
        before = block - float(pl * pw * pd)
        # Centred in plan, opening at the top face: z runs from h - pd to h.
        px, py, pz = (l - pl) / 2.0, (w - pw) / 2.0, float(h - pd)
        body = (
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  pocket: { length: %d, width: %d, depth: %d, position: [%g, %g, %g] }\n"
            % (pl, pw, pd, px, py, pz)
            + "  face_selection: planes_off_the_bounding_hull\n"
            + "  expect_faces: 5\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.fill.{name}", "DIRECT.FILL.FACE_SET", description, body, block))
        truth = {
            "case_id": f"direct.fill.{name}",
            "operation": "DIRECT.FILL.FACE_SET",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "pocket": {"length": pl, "width": pw, "depth": pd, "position": [px, py, pz]},
            "face_selection": "planes_off_the_bounding_hull",
            "expect_faces": 5,
            "analytic": {"volume_before_mm3": before, "pocket_volume_mm3": block - before,
                         "volume_mm3": block, "rule": "l*w*h"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "pocket faces removed; the plain block's closed form"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.FILL.FACE_SET", "volume_mm3": block})
        log(f"  {name:<34} l*w*h -> {block}   (pocketed {before})")


# ------------------------------------------------------------ FILL.LOOP_PATCH

# (name, loop width, loop height, description)
LOOP_PATCH = [
    ("filllooppatch_28x19", 28, 19, "patch a 28 x 19 rectangular loop"),
    ("filllooppatch_45x12", 45, 12, "patch a slender 45 x 12 rectangular loop"),
]


def author_loop_patch(index, log):
    for name, lw, lh, description in LOOP_PATCH:
        golden = float(lw * lh)
        body = (
            "  loop: { type: rectangle, plane: XY, width: %d, height: %d }\n" % (lw, lh)
            + "  wire: 0\n"
        )
        case = _ROOT / name
        _write(case / "case.yaml",
               _yaml(f"direct.fill.{name}", "DIRECT.FILL.LOOP_PATCH", description, body,
                     golden, quantity="area", unit="mm^2"))
        truth = {
            "case_id": f"direct.fill.{name}",
            "operation": "DIRECT.FILL.LOOP_PATCH",
            "loop": {"type": "rectangle", "plane": "XY", "width": lw, "height": lh},
            "wire": 0,
            "analytic": {"area_mm2": golden, "rule": "w*h"},
            "expect": {"solids": 0, "valid": True},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "patch of a closed rectangular loop; closed-form area"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.FILL.LOOP_PATCH", "area_mm2": golden})
        log(f"  {name:<34} w*h -> {golden} mm^2")


_AUTHORS = (
    ("DIRECT.FILL.HOLE", author_feature, FEATURE),
    ("DIRECT.FILL.ROUND", author_round, ROUND),
    ("DIRECT.FILL.FACE_SET", author_face_set, FACE_SET),
    ("DIRECT.FILL.LOOP_PATCH", author_loop_patch, LOOP_PATCH),
)


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/direct/fill")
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
