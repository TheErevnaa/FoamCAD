# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-split cases of the combine corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.SPLIT.BODY (7.5): splitting a solid with a tool that passes
through it divides it into pieces whose volumes sum to the original — a split
adds no material and removes none.

**The golden is the conserved total volume**, the original box volume, in closed
form. The check builds a tool that cleanly bisects the box.

Companion to author_cases.py (merge/subtract/intersect). Pure Python, deterministic.

Run:  python corpus/direct/combine/authoring/author_split.py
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


# (name, base(l,w,h), cut_z, description). The tool is a half-space box covering
# z >= cut_z, so the base splits into exactly two pieces at that plane.
CASES = [
    ("split_cube40_at_z20", (40, 40, 40), 20, "bisect a cube at mid-height"),
    ("split_block_at_z10", (50, 30, 30), 10, "split a block one third up"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/direct/combine (DIRECT.SPLIT.BODY)")
    print("=" * 72)

    for name, base, cut_z, description in CASES:
        total = float(base[0] * base[1] * base[2])
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is the conserved total\n"
               "# volume; NOT read from DIRECT.SPLIT.BODY.\n"
               f"case_id: direct.combine.{name}\n"
               "operation: DIRECT.SPLIT.BODY\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % base
               + f"  cut_z: {cut_z}\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 2\n"
               f"  total_volume: {{ value: {total}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"direct.combine.{name}", "operation": "DIRECT.SPLIT.BODY",
             "base": {"type": "box", "length": base[0], "width": base[1], "height": base[2]},
             "cut_z": cut_z,
             "analytic": {"total_volume_mm3": total, "rule": "split conserves volume (sum of pieces = l*w*h)"},
             "expect": {"solids": 2, "total_volume_mm3": total},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "total_volume_mm3": total})
        print(f"  {name:<24} total={total} (2 pieces)")

    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print(f"AUTHORED {len(CASES)} split cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
