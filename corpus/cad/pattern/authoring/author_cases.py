# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the pattern corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CAD.PATTERN.LINEAR and CAD.PATTERN.CIRCULAR: does a pattern of a seed
solid, spaced so the copies do not overlap, produce `count` copies whose total
volume is `count * seed_volume`?

**The golden is count * seed_volume in closed form, not read from the pattern
operation.** The spacing is chosen larger than the seed so no two copies
intersect, which makes the total exactly additive and the solid count exactly
`count`.

Pure Python (no CAD kernel): the golden is arithmetic. Deterministic.

Run:  python corpus/cad/pattern/authoring/author_cases.py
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


# Linear: a 5 mm cube (V=125), 4 copies, spacing 12 mm along X (no overlap).
# Circular: a 4 mm cube (V=64) offset 20 mm from Z, 6 copies around 360 deg.
LINEAR = {
    "name": "linear_cube_x4",
    "operation": "CAD.PATTERN.LINEAR",
    "seed": {"type": "box", "length": 5, "width": 5, "height": 5},
    "count": 4, "spacing": 12, "axis": "X",
    "seed_volume": 125.0,
    "description": "four non-overlapping cubes spaced along X",
}
CIRCULAR = {
    "name": "circular_cube_x6",
    "operation": "CAD.PATTERN.CIRCULAR",
    "seed": {"type": "box", "length": 4, "width": 4, "height": 4,
             "position": [20, 0, 0]},
    "count": 6, "angle": 360, "axis": "Z",
    "seed_volume": 64.0,
    "description": "six cubes evenly spaced around Z",
}
LINEAR3 = {
    "name": "linear_cube_x3_z",
    "operation": "CAD.PATTERN.LINEAR",
    "seed": {"type": "box", "length": 6, "width": 6, "height": 6},
    "count": 3, "spacing": 15, "axis": "Z",
    "seed_volume": 216.0,
    "description": "three non-overlapping cubes spaced along Z",
}
CIRCULAR8 = {
    "name": "circular_cube_x8",
    "operation": "CAD.PATTERN.CIRCULAR",
    "seed": {"type": "box", "length": 3, "width": 3, "height": 3,
             "position": [25, 0, 0]},
    "count": 8, "angle": 360, "axis": "Z",
    "seed_volume": 27.0,
    "description": "eight cubes evenly spaced around Z",
}
CASES = [LINEAR, CIRCULAR, LINEAR3, CIRCULAR8]


def _seed_yaml(seed):
    parts = ", ".join(f"{k}: {v}" for k, v in seed.items())
    return "{ " + parts + " }"


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/pattern")
    print("=" * 72)

    for case in CASES:
        name = case["name"]
        golden = case["count"] * case["seed_volume"]
        case_dir = _ROOT / name
        if case["operation"] == "CAD.PATTERN.LINEAR":
            geom = f"  count: {case['count']}\n  spacing: {case['spacing']}\n  axis: {case['axis']}\n"
        else:
            geom = f"  count: {case['count']}\n  angle: {case['angle']}\n  axis: {case['axis']}\n"
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/pattern/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is count*seed_volume in closed form (copies do not\n"
            "# overlap), NOT read from the pattern operation.\n"
            f"case_id: cad.pattern.{name}\n"
            f"operation: {case['operation']}\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{case["description"]}"\n'
            "input:\n"
            "  units: mm\n"
            f"  seed: {_seed_yaml(case['seed'])}\n"
            + geom
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "expect:\n"
            "  status: COMMITTED\n"
            f"  solids: {case['count']}\n"
            "  valid: true\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.pattern.{name}",
            "operation": case["operation"],
            "seed": case["seed"],
            "count": case["count"],
            "axis": case["axis"],
            "spacing": case.get("spacing"),
            "angle": case.get("angle"),
            "analytic": {"seed_volume_mm3": case["seed_volume"],
                         "volume_mm3": golden, "rule": "count*seed_volume"},
            "expect": {"solids": case["count"], "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09,
                                "note": "non-overlapping copies; closed-form total"},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": case["operation"], "volume_mm3": golden})
        print(f"  {name:<20} {case['operation']:<22} golden V={golden} solids={case['count']}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for case in CASES:
        for artefact in (_ROOT / case["name"] / "case.yaml", _ROOT / case["name"] / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{case['name']}: {artefact.name} not written")
            else:
                written += 1

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
    else:
        print(f"AUTHORED {len(CASES)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
