# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the assembly corpus (WP-I1; artifact 5 §4).

Certifies CAD.ASSEMBLY.PLACE (6.6): placing a part at a new position is a rigid
motion, so the part's volume is preserved exactly.

**The golden is the invariant that a rigid placement cannot change volume**, a
closed-form fact about the operation rather than a reading of its output.

Pure Python. Deterministic.

Run:  python corpus/cad/assembly/authoring/author_cases.py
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


# (name, l, w, h, position)
CASES = [
    ("place_12x8x6_at_100", 12, 8, 6, [100, 0, 0]),
    ("place_20x20x20_at_xyz", 20, 20, 20, [50, 60, 70]),
]


def main() -> int:
    failures = []
    index = []
    print("Authoring corpus/cad/assembly")
    for name, l, w, h, pos in CASES:
        golden = float(l * w * h)
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden volume is preserved by\n"
               "# a rigid placement; NOT read from CAD.ASSEMBLY.PLACE.\n"
               f"case_id: cad.assembly.{name}\n"
               "operation: CAD.ASSEMBLY.PLACE\n"
               "geometry_class: assembly\n"
               "source: native\n"
               f'description: "place a {l}x{w}x{h} part at {pos}"\n'
               "input:\n"
               "  units: mm\n"
               "  part: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  position: [{pos[0]}, {pos[1]}, {pos[2]}]\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cad.assembly.{name}", "operation": "CAD.ASSEMBLY.PLACE",
             "part": {"type": "box", "length": l, "width": w, "height": h},
             "position": pos, "analytic": {"volume_mm3": golden, "rule": "l*w*h (rigid, preserved)"},
             "expect": {"volume_mm3": golden}, "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "volume_mm3": golden})
        print(f"  {name} -> V={golden}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} assembly cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
