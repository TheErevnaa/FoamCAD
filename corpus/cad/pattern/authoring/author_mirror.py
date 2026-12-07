# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the CAD.MIRROR cases of the pattern corpus (WP-I1; artifact 5 §4).

Certifies CAD.MIRROR (6.4): reflecting a box across a principal plane must
produce a rigid mirror image -- same volume, same face count, one solid -- whose
bounding box is the exact arithmetic reflection of the source's.

**Every golden here is closed-form arithmetic on the requested source placement,
never a value read back from CAD.MIRROR.** A reflection across the plane whose
normal is axis k, through the pivot, maps a coordinate c to ``2*pivot_k - c``.
Applied to the source box's interval [p_k, p_k + s_k] that gives, in order:

  reflected_min_k = 2*pivot_k - (p_k + s_k)
  reflected_max_k = 2*pivot_k - p_k

and the two other axes are carried through unchanged. Volume is invariant under
a reflection (an isometry), so ``volume = l*w*h`` exactly, with 6 faces and 1
solid.

Contract note (probed before the goldens were fixed): the object CAD.MIRROR
creates is the mirrored copy **alone** -- a ``Part::Mirroring`` feature, not a
fused body. Only the optional ``fuse: true`` adds a second, separate fusion
object. These cases therefore assert the copy's own extents and its
volume-preservation, not a doubled volume.

Plane -> reflected axis: XY reflects z, XZ reflects y, YZ reflects x (the plane
name is the pair of axes the plane spans, so the reflected axis is the third).

Dimensions and offsets are pairwise distinct so no symmetry can mask an axis
mix-up, and every source box is offset off the origin so a reflection is
distinguishable from the identity.

Pure Python (no CAD kernel): the golden is arithmetic. Deterministic.

Run:  python corpus/cad/pattern/authoring/author_mirror.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: Plane name -> index of the axis the reflection negates.
REFLECTED_AXIS = {"YZ": 0, "XZ": 1, "XY": 2}
AXIS_NAME = ("x", "y", "z")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# name, plane, (l, w, h), position, pivot, fuse, description
#
# `fuse` asks CAD.MIRROR to additionally build the union of the source and its
# copy. Because every source here sits strictly off its mirror plane, the two
# never overlap, so the fused body is a disjoint pair: volume 2*l*w*h in two
# solids. That is still closed-form arithmetic on the construction dimensions.
CASES = [
    ("mirror_yz_11x7x5", "YZ", (11, 7, 5), (3, 2, 1), None, False,
     "a box reflected across YZ through the origin"),
    ("mirror_xz_9x13x4", "XZ", (9, 13, 4), (2, 5, 3), None, False,
     "a box reflected across XZ through the origin"),
    ("mirror_xy_6x10x15", "XY", (6, 10, 15), (1, 4, 7), None, False,
     "a box reflected across XY through the origin"),
    ("mirror_yz_8x14x3_pivot20", "YZ", (8, 14, 3), (2, 6, 9), (20, 0, 0), False,
     "a box reflected across a YZ plane offset 20 mm along X"),
    # Adopted from an earlier authoring generation that called the box `seed`
    # rather than `source`, gave the reflected extent as a min/max pair along a
    # named axis rather than a bounding box, and carried no `pivot`. No script
    # emitted them. The second of the two is the only `fuse: true` case in the
    # corpus, so it is carried rather than dropped and this script grew a
    # `fuse` column to keep it -- its fused goldens are derived below.
    ("mirror_box_yz_7x5x3", "YZ", (7, 5, 3), (10, 0, 0), None, False,
     "a box reflected across YZ from 10 mm off the plane"),
    ("mirror_fuse_xz_9x6x4", "XZ", (9, 6, 4), (0, 12, 0), None, True,
     "a box reflected across XZ and fused with its copy into a disjoint pair"),
]


def _reflected_bbox(size, position, plane, pivot):
    """Closed-form bounding box of the reflected copy."""
    k = REFLECTED_AXIS[plane]
    lo = [float(position[i]) for i in range(3)]
    hi = [float(position[i] + size[i]) for i in range(3)]
    p_k = float(pivot[k]) if pivot is not None else 0.0
    lo[k], hi[k] = 2.0 * p_k - hi[k], 2.0 * p_k - lo[k]
    return {"min": lo, "max": hi}


def main() -> int:
    failures = []
    authored = []
    print("=" * 72)
    print("Authoring corpus/cad/pattern (CAD.MIRROR)")
    print("=" * 72)

    for name, plane, size, position, pivot, fuse, description in CASES:
        if plane not in REFLECTED_AXIS:
            failures.append(f"{name}: unknown plane {plane}")
            continue
        golden = float(size[0] * size[1] * size[2])
        bbox = _reflected_bbox(size, position, plane, pivot)
        axis = AXIS_NAME[REFLECTED_AXIS[plane]]
        k = REFLECTED_AXIS[plane]
        # The source must sit strictly off the mirror plane, or the copy would
        # overlap it and the disjoint-pair arithmetic below would not hold.
        p_k = float(pivot[k]) if pivot is not None else 0.0
        if not (min(position[k], position[k] + size[k]) > p_k
                or max(position[k], position[k] + size[k]) < p_k):
            failures.append(f"{name}: source straddles its own mirror plane")
            continue

        case_dir = _ROOT / name
        pivot_yaml = ("  pivot: null\n" if pivot is None
                      else f"  pivot: [{pivot[0]}, {pivot[1]}, {pivot[2]}]\n")
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/pattern/authoring/author_mirror.py\n"
            "#\n"
            "# Golden extents are the arithmetic reflection c -> 2*pivot - c of\n"
            "# the source box, NOT read from CAD.MIRROR. The created object is\n"
            "# the mirrored copy alone (Part::Mirroring), so its volume equals\n"
            "# the source's rather than doubling it.\n"
            f"case_id: cad.pattern.{name}\n"
            "operation: CAD.MIRROR\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            f"  source: {{ type: box, length: {size[0]}, width: {size[1]}, "
            f"height: {size[2]}, position: [{position[0]}, {position[1]}, {position[2]}] }}\n"
            f"  plane: {plane}\n"
            + pivot_yaml
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "  note: reflection is an isometry; volume and extents are exact\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  faces: 6\n"
            "  valid: true\n"
            f"  reflected_axis: {axis}\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            f"  bbox_min: [{bbox['min'][0]}, {bbox['min'][1]}, {bbox['min'][2]}]\n"
            f"  bbox_max: [{bbox['max'][0]}, {bbox['max'][1]}, {bbox['max'][2]}]\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.pattern.{name}",
            "operation": "CAD.MIRROR",
            "source": {"type": "box", "length": size[0], "width": size[1],
                       "height": size[2], "position": list(position)},
            "plane": plane,
            "pivot": list(pivot) if pivot is not None else None,
            "analytic": {
                "volume_mm3": golden,
                "rule": "l*w*h (reflection is an isometry)",
                "reflected_axis": axis,
                "bbox_min_mm": bbox["min"],
                "bbox_max_mm": bbox["max"],
                "bbox_rule": "c -> 2*pivot_k - c on the reflected axis; other axes unchanged",
            },
            "fuse": fuse,
            "expect": {"solids": 1, "faces": 6, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09,
                                "note": "reflection is an isometry; closed-form volume and extents"},
        }
        if fuse:
            # The source is strictly off the plane, so source and copy are
            # disjoint: their union is two solids of l*w*h each.
            truth["analytic"]["fused_volume_mm3"] = 2.0 * golden
            truth["analytic"]["fused_rule"] = "disjoint source + copy: 2*l*w*h"
            truth["expect"]["fused_solids"] = 2
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        authored.append({"case": name, "operation": "CAD.MIRROR", "volume_mm3": golden})
        print(f"  {name:<28} plane={plane} axis={axis} V={golden} "
              f"bbox {bbox['min']} -> {bbox['max']}")

    # Merge into the family index additively: existing pattern entries stay.
    index_path = _ROOT / "INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if not isinstance(index, list):
        failures.append("INDEX.json is not the expected list of case entries")
    else:
        known = {entry.get("case") for entry in index}
        for entry in authored:
            if entry["case"] not in known:
                index.append(entry)
        _write(index_path, json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for name, *_ in CASES:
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
        print(f"AUTHORED {len(CASES)} CAD.MIRROR cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
