# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the defeature corpus (Master Plan WP-I1; artifact 5 §4).

Four operations share this directory; each case names its own in the
`operation` key of `expected/truth.json`, and `Test/prep_corpus_check.py`
dispatches on it. This script is the sole author of all of them: an earlier
generation left six cases here that no script emitted and that spelled the same
facts differently (`max_hole_diameter` at the top level rather than under
`rule`, `holed_volume_mm3` rather than `drilled_volume_mm3`,
`expect.rule_matched_holes` rather than `expect.matched`, `seam_x` rather than a
`fixture` dict). They have been folded into the lists below unchanged in
geometry, so one run reproduces every case here byte-for-byte.

`PREP.DEFEATURE.HOLE` (10.1): removing a through hole from a box fills the
cylinder back in, so the volume returns to the plain box volume.

    defeatured = l*w*h

`PREP.DEFEATURE.RULE` (10.2, 10.3): a diameter threshold selects which holes go.
The drilled block loses one cylinder per hole; the rule fills back exactly the
matching ones and leaves the rest, so the golden is the box minus the holes that
were *kept*:

    defeatured = l*w*h - sum(pi*r^2*h) over the holes above the threshold

Written that way on purpose: it is wrong for both interesting mistakes. A rule
that removed nothing lands on the drilled volume; one that removed everything
lands on l*w*h.

`PREP.REMOVE_SMALL` (10.1, 10.2): sliver faces below a face-area threshold are
dropped. Two fixtures, one `fixture` dict discriminated by `kind`: a wafer-thin
slab fused flush on top (slivers l*t and w*t, golden l*w*(h+t)), or the block
split at x = s and fused back (slivers s*w and s*h, golden l*w*h). Either way
simplification is *structural*: the slivers merge into the faces they are
coplanar with, so the material is untouched and the golden is the closed form of
the fused fixture, exactly, deviation 0, with the face count falling from 10 to 6
and no face left below the threshold. A golden of "the volume changed" would be
the wrong expectation: an operation that moved a wall to lose a sliver would be a
silent geometry edit (3.8).

`PREP.DEFEATURE.FILLET` (10.1): removing a vertical round restores the sharp
edge, so the golden is again the plain box. The filleted input is the block less
the material between the sharp corner and the quarter-cylinder,

    filleted = l*w*h - n*(1 - pi/4)*r^2*h

Every case is closed-form arithmetic on chosen dimensions; the geometry is built
by the check. Pure Python, no CAD kernel, deterministic.

Run:  python corpus/prep/defeature/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# (name, l, w, h, diameter, description)
CASES = [
    ("defeature_hole_50x50x40_d10", 50, 50, 40, 10, "remove a 10 mm through hole from a plate"),
    ("defeature_hole_60x40x30_d8", 60, 40, 30, 8, "remove an 8 mm through hole from a block"),
]


# -------------------------------------------------------------- rule cases
#
# (name, (l, w, h), [(diameter, x, y), ...], threshold, description)
# Dimensions are pairwise distinct so no two holes and no two box axes can be
# confused for one another in a golden.
RULE_CASES = [
    ("rule_holes_80x50x20_d6_keep_d16", (80, 50, 20),
     [(6, 20, 25), (16, 60, 25)], 10,
     "a 10 mm threshold removes the 6 mm hole and leaves the 16 mm one"),
    ("rule_holes_90x55x18_d4_d8_keep_d20", (90, 55, 18),
     [(4, 15, 14), (8, 45, 30), (20, 72, 27)], 10,
     "two holes below the threshold go, the 20 mm bore stays"),
    ("rule_threshold_below_all_80x50x20_d6", (80, 50, 20),
     [(6, 20, 25)], 2,
     "a threshold below every hole matches nothing and the batch is refused, "
     "with the per-rule count reported (10.3)"),
    # Adopted from an earlier authoring generation that put the threshold at the
    # top level as `max_hole_diameter` (not under `rule`), called the drilled
    # volume `holed_volume_mm3` (not `drilled_volume_mm3`), and reported the
    # match count as `expect.rule_matched_holes` (not `expect.matched`). No
    # script emitted them, and the check carried a `_first(...)` fallback for
    # each of the three spellings. Holes and thresholds are unchanged, so the
    # defeatured volumes below reproduce their goldens; they are now derived at
    # full precision instead of pre-rounded, which is why the tolerance tightens
    # from 1e-06 to this file's 1e-09.
    ("rule_small_hole_60x40x20", (60, 40, 20),
     [(5.0, 15.0, 20.0), (16.0, 45.0, 20.0)], 6.0,
     "a 6 mm threshold removes the 5 mm hole and leaves the 16 mm bore"),
    ("rule_two_small_holes_70x30x24", (70, 30, 24),
     [(4.0, 18.0, 15.0), (3.0, 35.0, 15.0), (12.0, 55.0, 15.0)], 6.0,
     "two holes below a 6 mm threshold go, the 12 mm bore stays"),
]

# ------------------------------------------------------- remove_small cases
#
# Two fixture recipes make the same point -- the sliver faces are coplanar with
# the walls they sit on, so a correct simplification merges them away and moves
# no material -- and both are one `fixture` dict discriminated by `kind`, the
# same spelling prep/govern already uses. The two recipes used to be two top
# level keys (`slab_thickness` / `seam_x`), which is two schemas for one row.
#
#   kind "slab" -- a wafer of thickness t fused flush on the block's top face.
#                  Slivers are the wafer's four sides, l*t and w*t.
#                  Golden volume l*w*(h+t).
#   kind "seam" -- the block split at x = s and fused back. Slivers are the thin
#                  piece's four sides, s*w and s*h. Golden volume l*w*h, because
#                  the two pieces tile the original block exactly.
#
# Either way the fixture carries ten faces by construction -- four slivers, four
# outer walls and two caps -- and a correct simplification leaves the plain
# block's six.
#
# (name, (l, w, h), kind, size, min_area, expect_removed, description)
REMOVE_SMALL_CASES = [
    ("remove_small_44x28x16_t0p01", (44, 28, 16), "slab", 0.01, 1.0, True,
     "a 0.01 mm wafer leaves four sliver faces (0.28 and 0.44 mm^2); they merge "
     "away and the material is untouched"),
    ("remove_small_72x36x25_t0p02", (72, 36, 25), "slab", 0.02, 2.0, True,
     "a 0.02 mm wafer on a larger block, same structural simplification"),
    ("remove_small_supra_60x40x30_t3", (60, 40, 30), "slab", 3.0, 1.5, False,
     "a 3 mm step is not a sliver: its smallest face is 120 mm^2, nothing is "
     "below the threshold, and the operation refuses rather than touching it"),
    # Adopted from an earlier authoring generation that spelled the seam recipe
    # as a top-level `seam_x` and declared `expect.faces_below_threshold_after`
    # instead of the face counts every other case here carries. No script
    # emitted them. The seams, blocks and thresholds are unchanged, so the
    # sliver areas and volumes below reproduce their goldens exactly.
    ("remove_small_seam_40x30x10", (40, 30, 10), "seam", 0.4, 15.0, True,
     "a 0.4 mm seam leaves four slivers (4 and 12 mm^2) that merge away"),
    ("remove_small_seam_52x26x14", (52, 26, 14), "seam", 0.3, 10.0, True,
     "a 0.3 mm seam in a larger block, same structural simplification"),
]

# ------------------------------------------------------------ fillet cases
#
# PREP.DEFEATURE.FILLET removes a blend and restores the sharp edge, so the
# golden is the plain block, l*w*h. The filleted input is the block less the
# material between the sharp corner and the quarter-cylinder, (1 - pi/4)*r^2
# per unit of edge, over n vertical edges of length h.
#
# (name, (l, w, h), radius, n_edges, description)
FILLET_CASES = [
    ("fillet_one_edge_40x30x20_r3", (40, 30, 20), 3.0, 1,
     "remove a single R3 vertical round and restore the sharp block"),
    ("fillet_two_edges_36x28x18_r4", (36, 28, 18), 4.0, 2,
     "remove two R4 vertical rounds from a smaller block"),
]


def _hole_volume(diameter, height):
    return math.pi * (diameter / 2.0) ** 2 * height


def _author_rule(index, failures):
    for name, (l, w, h), holes, threshold, description in RULE_CASES:
        box_v = float(l * w * h)
        drilled_v = box_v - sum(_hole_volume(d, h) for d, _, _ in holes)
        removed = [d for d, _, _ in holes if d <= threshold]
        kept = [d for d, _, _ in holes if d > threshold]
        # The golden: everything the rule did NOT match is still a hole.
        defeatured_v = box_v - sum(_hole_volume(d, h) for d in kept)
        succeeds = bool(removed)
        case_dir = _ROOT / name
        holes_yaml = "".join(
            f"    - {{ diameter: {d}, x: {x}, y: {y} }}\n" for d, x, y in holes
        )
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/prep/defeature/authoring/author_cases.py\n"
               "#\n"
               "# Golden is closed-form: the box minus the holes the rule KEEPS.\n"
               "# NOT read from PREP.DEFEATURE.RULE.\n"
               f"case_id: prep.defeature.{name}\n"
               "operation: PREP.DEFEATURE.RULE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + "  holes:\n"
               + holes_yaml
               + f"  max_hole_diameter: {threshold}\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               f"  status: {'COMMITTED' if succeeds else 'REFUSED'}\n"
               f"  matched: {len(removed)}\n"
               f"  removed_diameters: {removed}\n"
               f"  kept_diameters: {kept}\n"
               f"  drilled_volume: {{ value: {round(drilled_v, 9)}, unit: mm^3, tol_rel: 1e-09 }}\n"
               + (f"  defeatured_volume: {{ value: {round(defeatured_v, 9)}, "
                  f"unit: mm^3, tol_rel: 1e-09 }}\n" if succeeds else "")
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"prep.defeature.{name}",
             "operation": "PREP.DEFEATURE.RULE",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "holes": [{"diameter": d, "x": x, "y": y} for d, x, y in holes],
             "rule": {"max_hole_diameter": threshold},
             "analytic": {
                 "box_volume_mm3": box_v,
                 "drilled_volume_mm3": round(drilled_v, 9),
                 "defeatured_volume_mm3": round(defeatured_v, 9) if succeeds else None,
                 "rule": "defeatured = l*w*h - sum(pi*r^2*h) over holes ABOVE the "
                         "threshold (the ones the rule keeps)"},
             "expect": {"succeeds": succeeds, "matched": len(removed),
                        "removed_diameters": removed, "kept_diameters": kept},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "PREP.DEFEATURE.RULE",
                      "matched": len(removed),
                      "defeatured_volume_mm3": round(defeatured_v, 9) if succeeds else None})
        print(f"  {name:<38} drilled={drilled_v:.3f} matched={len(removed)} "
              f"-> {('%.3f' % defeatured_v) if succeeds else 'refused'}")
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")


def _author_fillet(index, failures):
    for name, (l, w, h), radius, edges, description in FILLET_CASES:
        box_v = float(l * w * h)
        removed_v = edges * (1.0 - math.pi / 4.0) * radius ** 2 * float(h)
        filleted_v = box_v - removed_v
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/prep/defeature/authoring/author_cases.py\n"
               "#\n"
               "# Golden is the plain box volume l*w*h; the filleted input is\n"
               "# l*w*h - n*(1-pi/4)*r^2*h. NOT read from PREP.DEFEATURE.FILLET.\n"
               f"case_id: prep.defeature.{name}\n"
               "operation: PREP.DEFEATURE.FILLET\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  fillet_radius: {radius}\n"
               + f"  filleted_vertical_edges: {edges}\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 1\n"
               f"  filleted_volume: {{ value: {filleted_v}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  defeatured_volume: {{ value: {box_v}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"prep.defeature.{name}",
             "operation": "PREP.DEFEATURE.FILLET",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "fillet_radius": radius,
             "filleted_vertical_edges": edges,
             "analytic": {"box_volume_mm3": box_v,
                          "filleted_volume_mm3": filleted_v,
                          "removed_volume_mm3": removed_v,
                          "defeatured_volume_mm3": box_v,
                          "rule": "defeatured = l*w*h; filleted = l*w*h - "
                                  "n*(1-pi/4)*r^2*h"},
             "expect": {"solids": 1},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "PREP.DEFEATURE.FILLET",
                      "defeatured_volume_mm3": box_v})
        print(f"  {name:<38} filleted={filleted_v:.3f} -> defeatured={box_v}")
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")


def _author_remove_small(index, failures):
    for name, (l, w, h), kind, size, min_area, removed, description in REMOVE_SMALL_CASES:
        # The sliver faces. For a slab they are the wafer's sides, l*t and w*t;
        # for a seam they are the thin piece's sides, s*w and s*h. The smallest
        # is the one the threshold has to sit above (or below, for the refusal
        # case). Either way the fixture carries ten faces: four slivers, four
        # outer walls and two caps.
        if kind == "slab":
            sliver_areas = sorted({round(l * size, 9), round(w * size, 9)})
            volume = float(l) * float(w) * (float(h) + float(size))
            volume_rule = ("volume = l*w*(h+t), preserved exactly: dropping sliver "
                           "faces merges coplanar geometry and moves no wall")
            fixture = {"kind": "slab", "thickness": size}
        elif kind == "seam":
            sliver_areas = sorted({round(size * w, 9), round(size * h, 9)})
            volume = float(l) * float(w) * float(h)
            volume_rule = ("volume = l*w*h, preserved exactly: the two seam pieces "
                           "tile the block, so merging the seam moves no wall")
            fixture = {"kind": "seam", "seam_x": size}
        else:
            failures.append(f"{name}: unknown fixture kind {kind!r}")
            continue
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/prep/defeature/authoring/author_cases.py\n"
               "#\n"
               "# Golden is closed-form: the fused fixture's own volume.\n"
               "# Simplification is structural, so the volume must NOT move.\n"
               "# Not read from PREP.REMOVE_SMALL.\n"
               f"case_id: prep.defeature.{name}\n"
               "operation: PREP.REMOVE_SMALL\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + "  fixture: { kind: %s, %s: %g }\n"
               % (kind, "thickness" if kind == "slab" else "seam_x", size)
               + f"  min_area: {min_area}\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               f"  status: {'COMMITTED' if removed else 'REFUSED'}\n"
               f"  sliver_areas_mm2: {sliver_areas}\n"
               f"  faces_before: 10\n"
               + (f"  faces_after: 6\n"
                  f"  max_deviation_mm: 0.0\n"
                  f"  volume: {{ value: {volume}, unit: mm^3, tol_rel: 1e-09 }}\n"
                  if removed else "")
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"prep.defeature.{name}",
             "operation": "PREP.REMOVE_SMALL",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "fixture": fixture,
             "min_area_mm2": min_area,
             "analytic": {
                 "volume_mm3": volume,
                 "sliver_areas_mm2": sliver_areas,
                 "rule": volume_rule},
             "expect": {"succeeds": removed, "faces_before": 10,
                        "faces_after": 6 if removed else 10,
                        "max_deviation_mm": 0.0},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "PREP.REMOVE_SMALL",
                      "volume_mm3": volume if removed else None})
        print(f"  {name:<38} [{kind}] slivers={sliver_areas} min_area={min_area} "
              f"-> {('V=%.3f' % volume) if removed else 'refused'}")
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/prep/defeature")
    print("=" * 72)

    for name, l, w, h, d, description in CASES:
        box_v = float(l * w * h)
        holed_v = box_v - math.pi * (d / 2.0) ** 2 * h
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is the plain box volume\n"
               "# l*w*h; NOT read from PREP.DEFEATURE.HOLE.\n"
               f"case_id: prep.defeature.{name}\n"
               "operation: PREP.DEFEATURE.HOLE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  drill_diameter: {d}\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 1\n"
               f"  holed_volume: {{ value: {round(holed_v, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               f"  defeatured_volume: {{ value: {box_v}, unit: mm^3, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"prep.defeature.{name}", "operation": "PREP.DEFEATURE.HOLE",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "drill_diameter": d,
             "analytic": {"holed_volume_mm3": round(holed_v, 6), "defeatured_volume_mm3": box_v,
                          "rule": "defeatured = l*w*h (hole filled back)"},
             "expect": {"solids": 1},
             "tolerance_basis": {"derived_tol_rel": 1e-06}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "defeatured_volume_mm3": box_v})
        print(f"  {name:<30} holed={holed_v:.3f} -> defeatured={box_v}")

    _author_rule(index, failures)
    _author_remove_small(index, failures)
    _author_fillet(index, failures)

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    total = (len(CASES) + len(RULE_CASES) + len(REMOVE_SMALL_CASES)
             + len(FILLET_CASES))
    # A run that wrote nothing must not be able to look like a run that wrote
    # the same thing (ADR-RG4-001's lesson from a silently dead authoring
    # script): every artefact is asserted above, per case, as it is written.
    print(f"AUTHORED {total} defeature cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
