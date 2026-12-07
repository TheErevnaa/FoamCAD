# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-combine corpus (Master Plan WP-I1; artifact 5 §4).

Certifies DIRECT.COMBINE.MERGE / SUBTRACT / INTERSECT (7.5). These are the
Boolean tools under the Direct Edit naming; the goldens are the same closed-form
inclusion-exclusion as corpus/cad/boolean, driven through the DIRECT.* commands
to prove that path independently.

    MERGE     (A u B) = V(A) + V(B) - V(A n B)
    SUBTRACT  (A \\ B) = V(A) - V(A n B)
    INTERSECT (A n B) = V(A n B)

**The golden is closed-form, not read from the operation.** Axis-aligned boxes,
so V(A n B) is exact.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/combine/authoring/author_cases.py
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


def _overlap(a0, al, b0, bl):
    return max(0.0, min(a0 + al, b0 + bl) - max(a0, b0))


# Base A: 50 x 40 x 30 at origin (V = 60000).
# Tool B: 30 x 30 x 30 at (30, 20, 10). Overlap: x[30,50]=20, y[20,40]=20,
# z[10,30]=20 -> V_int = 8000. V_B = 27000.
A = {"length": 50, "width": 40, "height": 30, "position": [0, 0, 0]}
B = {"length": 30, "width": 30, "height": 30, "position": [30, 20, 10]}
VA = 50 * 40 * 30
VB = 30 * 30 * 30
VINT = (_overlap(0, 50, 30, 30) * _overlap(0, 40, 20, 30) * _overlap(0, 30, 10, 30))

CASES = [
    ("merge_two_blocks", "DIRECT.COMBINE.MERGE", VA + VB - VINT, "merge two overlapping blocks"),
    ("subtract_pocket", "DIRECT.COMBINE.SUBTRACT", VA - VINT, "subtract B from A"),
    ("intersect_overlap", "DIRECT.COMBINE.INTERSECT", VINT, "keep only the overlap"),
]


def _box_yaml(b):
    return ("{ type: box, length: %d, width: %d, height: %d, position: [%d, %d, %d] }"
            % (b["length"], b["width"], b["height"], b["position"][0], b["position"][1], b["position"][2]))


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print(f"Authoring corpus/direct/combine (VA={VA} VB={VB} VINT={VINT})")
    print("=" * 72)

    for name, op, golden, description in CASES:
        golden = float(golden)
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/direct/combine/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is closed-form inclusion-exclusion, NOT read from\n"
            f"# {op}.\n"
            f"case_id: direct.combine.{name}\n"
            f"operation: {op}\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            f"  base: {_box_yaml(A)}\n"
            f"  tool: {_box_yaml(B)}\n"
            "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  valid: true\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"direct.combine.{name}",
            "operation": op,
            "operands": {"base": A, "tool": B},
            "analytic": {"volume_A_mm3": float(VA), "volume_B_mm3": float(VB),
                         "volume_intersection_mm3": float(VINT), "volume_mm3": golden},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09,
                                "note": "axis-aligned boxes; closed-form inclusion-exclusion"},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": op, "volume_mm3": golden})
        print(f"  {name:<20} {op:<24} golden V={golden}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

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
        print(f"AUTHORED {len(CASES)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
