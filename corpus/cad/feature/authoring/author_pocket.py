# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the CAD.POCKET cases of the solid-feature corpus (WP-I1; artifact 5 §4).

Certifies CAD.POCKET (6.4): a rectangular profile of a x b, extruded d along the
profile plane's normal and cut out of a box of l x w x h, must remove exactly the
prism a*b*d and leave a body of volume ``l*w*h - a*b*d``.

**Every golden here is construction arithmetic on the requested dimensions, never
a value read back from CAD.POCKET.** The profile is centred on the box in x and y
and is strictly narrower than it (a < l, b < w), so the pocket walls never meet
the outer walls and the removal is exactly the profile prism. Two closed forms
follow from that same construction:

  volume  = l*w*h - a*b*d
  area    = 2*(l*w + l*h + w*h) + 2*(a + b)*d          (blind, d < h)
          = 2*(l*w + l*h + w*h) - 2*a*b + 2*(a + b)*d  (through, d == h)
  faces   = 6 + 4 + 1 = 11  (blind: box, four pocket walls, one pocket floor)
          = 6 + 4     = 10  (through: box, four pocket walls, no floor;
                             the top and bottom faces each gain an inner loop
                             but remain one face apiece)

The blind area is the box area unchanged (the mouth cut from the entered face is
exactly restored by the pocket floor) plus the four walls; the through area loses
both mouths and keeps the four walls.

Direction convention (probed, then expressed as construction): CAD.POCKET
extrudes the profile along the profile plane's normal, ``Reversed`` by default.
So a profile placed on the +Z face (z = h) with the default cuts downward into
the box, and a profile placed at z = 0 with ``reversed: false`` cuts upward from
the bottom face. Both are exercised.

Dimensions are pairwise distinct within a case (except h == d, which *is* the
through condition) so that a symmetry cannot mask an axis mix-up.

Pure Python (no CAD kernel): the golden is arithmetic. Deterministic.

Run:  python corpus/cad/feature/authoring/author_pocket.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# name, (l, w, h), (a, b, d), entered_face, description
#   entered_face "top"    -> profile at z = h, extruded reversed (downward)
#   entered_face "bottom" -> profile at z = 0, extruded forward  (upward)
CASES = [
    ("pocket_blind_40x26x14_12x8d5", (40, 26, 14), (12, 8, 5), "top",
     "a blind rectangular pocket cut down from the top face"),
    ("pocket_blind_44x30x18_15x9d7", (44, 30, 18), (15, 9, 7), "bottom",
     "a blind rectangular pocket cut up from the bottom face"),
    ("pocket_through_36x22x12_10x7", (36, 22, 12), (10, 7, 12), "top",
     "a rectangular window cut clean through the plate"),
    # Adopted from an earlier authoring generation that left these two in
    # corpus/cad/feature with `profile.placement: centred_on_top_face` instead
    # of an explicit `profile.position`, and with no `entered_face`,
    # `reversed`, `through` or `analytic.area_mm2`. No script emitted them.
    # "Centred on the top face" is exactly the position this script derives for
    # an entered_face of "top", so the geometry is unchanged and the volume
    # goldens below reproduce theirs; the area golden is new coverage the older
    # generation never carried.
    ("pocket_slot_40x30x20_12x8_d5", (40, 30, 20), (12, 8, 5), "top",
     "a blind rectangular slot cut down from the top face"),
    ("pocket_slot_50x35x25_14x9_d6", (50, 35, 25), (14, 9, 6), "top",
     "a deeper blind rectangular slot in a larger block"),
]


def main() -> int:
    failures = []
    authored = []
    print("=" * 72)
    print("Authoring corpus/cad/feature (CAD.POCKET)")
    print("=" * 72)

    for name, (l, w, h), (a, b, d), face, description in CASES:
        if not (0 < a < l and 0 < b < w):
            failures.append(f"{name}: profile is not strictly inside the box footprint")
            continue
        if d > h:
            failures.append(f"{name}: depth {d} exceeds the box height {h}")
            continue

        through = d == h
        golden = float(l * w * h - a * b * d)
        box_area = 2.0 * (l * w + l * h + w * h)
        walls = 2.0 * (a + b) * d
        area = box_area - (2.0 * a * b if through else 0.0) + walls
        faces = 10 if through else 11
        reversed_ = face == "top"
        profile_z = h if reversed_ else 0

        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/feature/authoring/author_pocket.py\n"
            "#\n"
            "# Golden volume is l*w*h - a*b*d in closed form, NOT read from\n"
            "# CAD.POCKET. The profile is strictly inside the box footprint, so\n"
            "# the removal is exactly the profile prism.\n"
            f"case_id: cad.feature.{name}\n"
            "operation: CAD.POCKET\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            f"  base: {{ type: box, length: {l}, width: {w}, height: {h} }}\n"
            f"  profile: {{ plane: XY, width: {a}, height: {b}, "
            f"position: [{l / 2.0}, {w / 2.0}, {profile_z}] }}\n"
            f"  depth: {d}\n"
            f"  reversed: {str(reversed_).lower()}\n"
            f"  entered_face: {face}\n"
            "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "  note: prism removed from a prism; volume and area are exact\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            f"  faces: {faces}\n"
            "  valid: true\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            f"  area: {{ value: {area}, unit: mm^2, tol_rel: 1e-09 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.feature.{name}",
            "operation": "CAD.POCKET",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "profile": {"plane": "XY", "width": a, "height": b,
                        "position": [l / 2.0, w / 2.0, profile_z]},
            "depth": d,
            "reversed": reversed_,
            "entered_face": face,
            "through": through,
            "analytic": {
                "volume_box_mm3": float(l * w * h),
                "removed_mm3": float(a * b * d),
                "volume_mm3": golden,
                "area_mm2": area,
                "rule": "l*w*h - a*b*d",
                "area_rule": ("2*(l*w+l*h+w*h) - 2*a*b + 2*(a+b)*d" if through
                              else "2*(l*w+l*h+w*h) + 2*(a+b)*d"),
            },
            "expect": {"solids": 1, "faces": faces, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09,
                                "note": "prism removed from a prism; closed-form volume and area"},
        }
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        authored.append({"case": name, "operation": "CAD.POCKET", "volume_mm3": golden})
        print(f"  {name:<32} V={golden:<12} A={area:<10} faces={faces}")

    # Merge into the family index additively: existing entries (CAD.PAD, and any
    # other operation sharing corpus/cad/feature) are preserved verbatim.
    index_path = _ROOT / "INDEX.json"
    if index_path.exists():
        index = json.loads(index_path.read_text(encoding="utf-8"))
    else:
        index = {"cases": [], "not_yet_authored": [], "operation_coverage": []}
    cases = list(index.get("cases", []))
    by_name = {c.get("case") for c in cases}
    for entry in authored:
        if entry["case"] not in by_name:
            cases.append(entry)
    index["cases"] = cases
    coverage = list(index.get("operation_coverage", []))
    if "CAD.POCKET" not in coverage:
        coverage.append("CAD.POCKET")
    index["operation_coverage"] = coverage
    index["not_yet_authored"] = [op for op in index.get("not_yet_authored", [])
                                 if op != "CAD.POCKET"]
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
        print(f"AUTHORED {len(CASES)} CAD.POCKET cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
