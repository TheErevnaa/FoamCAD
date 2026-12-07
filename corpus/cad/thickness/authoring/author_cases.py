# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the thickness/shell corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CAD.SHELL (6.4): hollowing an l x w x h box inward by wall thickness t
with the +Z (top) face removed leaves walls of thickness t on the other five
sides. The remaining material is the box minus the open cavity:

    cavity   = (l - 2t) * (w - 2t) * (h - t)     # open at the top
    material = l*w*h - cavity

**The golden is that closed form, not read from CAD.SHELL.** The check selects
the +Z face to open by its normal.

Pure Python. Deterministic.

Run:  python corpus/cad/thickness/authoring/author_cases.py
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


# (name, l, w, h, t, description)
CASES = [
    ("shell_box_40x40x40_t5", 40, 40, 40, 5, "hollow a cube to 5 mm walls, open top"),
    ("shell_box_60x40x30_t4", 60, 40, 30, 4, "hollow a rectangular box, open top"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/thickness")
    print("=" * 72)

    for name, l, w, h, t, description in CASES:
        cavity = (l - 2 * t) * (w - 2 * t) * (h - t)
        golden = float(l * w * h - cavity)
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is l*w*h minus the open\n"
               "# cavity (l-2t)(w-2t)(h-t); NOT read from CAD.SHELL.\n"
               f"case_id: cad.thickness.{name}\n"
               "operation: CAD.SHELL\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  thickness: {t}\n  open_face: plus_z\n  inward: true\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 1\n"
               "  valid: true\n"
               f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cad.thickness.{name}", "operation": "CAD.SHELL",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "thickness": t, "open_face": "plus_z", "inward": True,
             "analytic": {"cavity_mm3": float(cavity), "volume_mm3": golden,
                          "rule": "l*w*h - (l-2t)(w-2t)(h-t)"},
             "expect": {"solids": 1, "valid": True},
             "tolerance_basis": {"derived_tol_rel": 1e-06}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "volume_mm3": golden})
        print(f"  {name:<26} cavity={cavity} golden={golden}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} thickness cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
