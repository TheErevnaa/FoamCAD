# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the multiple-unit-systems corpus (WP-I1; artifact 5 §4 / §20.1).

The "Multiple unit systems" reference class exercises unit handling: the same
physical box, its dimensions given in mm, cm, m, inch and foot, must yield the
same volume once converted to the canonical millimetre.

**The golden is the exact converted volume in mm^3**, computed here from the SI
conversion factors, not read from the operation. Executed by
Test/unit_corpus_check.py, which creates the box with `Quantity(value, unit)`.

Run:  python corpus/unit/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

# Exact millimetres per unit.
MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# (name, unit, (l, w, h) in that unit, description)
CASES = [
    ("box_mm_40x30x20", "mm", (40, 30, 20), "a block in millimetres"),
    ("box_cm_4x3x2", "cm", (4, 3, 2), "the same block in centimetres"),
    ("box_m_004x003x002", "m", (0.04, 0.03, 0.02), "the same block in metres"),
    ("cube_in_1", "in", (1, 1, 1), "a one-inch cube (25.4 mm)"),
    ("box_ft_01", "ft", (0.1, 0.1, 0.1), "a 0.1 ft cube (30.48 mm)"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/unit")
    print("=" * 72)
    for name, unit, dims, description in CASES:
        f = MM[unit]
        vol = float(dims[0] * f) * float(dims[1] * f) * float(dims[2] * f)
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is the exact converted\n"
               "# volume in mm^3; NOT read from the operation. Unit-systems class (§20.1).\n"
               f"case_id: unit.{name}\n"
               "operation: CAD.PRIMITIVE.CREATE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               "unit_system: true\n"
               f'description: "{description}"\n'
               "input:\n"
               f"  unit: {unit}\n"
               f"  dims: [{dims[0]}, {dims[1]}, {dims[2]}]\n"
               "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  volume: {{ value: {round(vol, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"unit.{name}", "operation": "CAD.PRIMITIVE.CREATE",
             "unit": unit, "dims": list(dims),
             "analytic": {"volume_mm3": round(vol, 6), "mm_per_unit": f},
             "tolerance_basis": {"derived_tol_rel": 1e-06}}, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "unit": unit, "volume_mm3": round(vol, 6)})
        print(f"  {name:<22} {unit:<3} -> {round(vol, 4)} mm^3")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print(f"AUTHORED {len(CASES)} unit cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
