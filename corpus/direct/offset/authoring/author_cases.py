# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-offset corpus (Master Plan WP-I1; artifact 5 §4).

Certifies DIRECT.OFFSET.FACE (7.6): offsetting the +Z planar face of an
l x w x h box outward by d makes it l x w x (h + d), so the new volume is
l*w*(h+d) = l*w*h + (l*w)*d.

**The golden is closed-form, not read from the operation.** The check selects
the +Z face by its normal.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/offset/authoring/author_cases.py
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


CASES = [
    ("offset_top_40x30x20_by6", 40, 30, 20, 6, "offset the top face +6 mm"),
    ("offset_top_25x25x25_by10", 25, 25, 25, 10, "offset a cube's top face +10 mm"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/direct/offset")
    print("=" * 72)

    for name, l, w, h, d, description in CASES:
        golden = float(l * w * (h + d))
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/direct/offset/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is l*w*(h+d) in closed form, NOT read from\n"
            "# DIRECT.OFFSET.FACE.\n"
            f"case_id: direct.offset.{name}\n"
            "operation: DIRECT.OFFSET.FACE\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
            + "  face_selection: plus_z\n"
            + f"  distance: {d}\n"
            + "tolerance_basis:\n"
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
            "case_id": f"direct.offset.{name}", "operation": "DIRECT.OFFSET.FACE",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "face_selection": "plus_z", "distance": d,
            "analytic": {"volume_mm3": golden, "rule": "l*w*(h+d)"},
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "volume_mm3": golden})
        print(f"  {name:<28} golden={golden}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} cases into {_ROOT}" if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
