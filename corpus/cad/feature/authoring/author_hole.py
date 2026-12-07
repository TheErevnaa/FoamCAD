# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the drilled-hole cases of the feature corpus (WP-I1; artifact 5 §4).

Certifies CAD.HOLE: does drilling a through hole of diameter d along Z, centred
in a box, remove exactly a cylinder of volume pi*(d/2)^2*H?

**The golden is closed-form, not read from CAD.HOLE.** A through hole along the
box's full height H removes a cylinder pi*(d/2)^2*H, so the result volume is
l*w*H - pi*(d/2)^2*H. Arithmetic on chosen dimensions.

Companion to author_cases.py (which authors the CAD.PAD cases); both write into
corpus/cad/feature. Pure Python, deterministic.

Run:  python corpus/cad/feature/authoring/author_hole.py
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


# (name, l, w, h, diameter, description). Through hole along Z, centred.
CASES = [
    ("hole_through_50x50x40_d10", 50, 50, 40, 10, "10 mm through hole in a plate"),
    ("hole_through_30x30x30_d8", 30, 30, 30, 8, "8 mm through hole in a cube"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/feature (CAD.HOLE)")
    print("=" * 72)

    for name, l, w, h, d, description in CASES:
        box_v = float(l * w * h)
        removed = math.pi * (d / 2.0) ** 2 * h
        golden = box_v - removed
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/feature/authoring/author_hole.py\n"
            "#\n"
            "# Golden volume is l*w*h - pi*(d/2)^2*h in closed form, NOT read\n"
            "# from CAD.HOLE.\n"
            f"case_id: cad.feature.{name}\n"
            "operation: CAD.HOLE\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + f"  diameter: {d}\n"
            + "  axis: Z\n"
            + "  through: true\n"
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-06\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  valid: true\n"
            f"  volume: {{ value: {round(golden, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.feature.{name}",
            "operation": "CAD.HOLE",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "diameter": d, "axis": "Z", "through": True,
            "analytic": {"volume_box_mm3": box_v, "removed_mm3": round(removed, 6),
                         "volume_mm3": round(golden, 6), "rule": "l*w*h - pi*(d/2)^2*h"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-06,
                                "note": "through cylinder removal; closed-form volume"},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "CAD.HOLE", "volume_mm3": round(golden, 6)})
        print(f"  {name:<28} removed={removed:.4f} golden={golden:.4f}")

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
        print(f"AUTHORED {len(CASES)} CAD.HOLE cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
