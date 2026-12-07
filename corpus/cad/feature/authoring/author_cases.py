# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the solid-feature corpus (Master Plan WP-I1; artifact 5 §4).

Certifies the sketch-and-pad journey (CAD.SKETCH.CONSTRAIN -> CAD.PAD): does a
rectangular profile of width w and height h, padded by length L, produce a solid
of volume w*h*L?

**The ground truth is w*h*L in closed form, not read from CAD.PAD.** A padded
rectangle is a rectangular prism; its volume is the product of its three
dimensions, chosen here, never measured from the operation.

This class covers CAD.PAD. The other operations sharing corpus/cad/feature
(POCKET, REVOLVE, SWEEP, LOFT, HOLE) are not yet authored; see INDEX.json.

Pure Python (no CAD kernel): the golden is arithmetic. Deterministic.

Run:  python corpus/cad/feature/authoring/author_cases.py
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


# (name, width, height, length, description). Rectangular profile padded along
# its normal. Volume = width * height * length, exactly.
CASES = [
    ("pad_plate_80x60x10", 80, 60, 10, "a wide thin plate"),
    ("pad_bar_20x20x100", 20, 20, 100, "a long square bar"),
    ("pad_cube_25", 25, 25, 25, "a padded square to a cube"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/feature (CAD.PAD)")
    print("=" * 72)

    for name, w, h, length, description in CASES:
        golden = float(w * h * length)
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/feature/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is w*h*L in closed form, NOT read from CAD.PAD.\n"
            f"case_id: cad.feature.{name}\n"
            "operation: CAD.PAD\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  profile: { plane: XY, width: %d, height: %d }\n" % (w, h)
            + "  pad_length: %d\n" % length
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "  note: rectangular prism; volume is exact\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  faces: 6\n"
            "  valid: true\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.feature.{name}",
            "operation": "CAD.PAD",
            "profile": {"plane": "XY", "width": w, "height": h},
            "pad_length": length,
            "analytic": {"volume_mm3": golden, "rule": "width*height*length"},
            "expect": {"solids": 1, "faces": 6, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09, "note": "rectangular prism; closed-form volume"},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "CAD.PAD", "volume_mm3": golden})
        print(f"  {name:<24} golden V={golden}")

    _write(_ROOT / "INDEX.json", json.dumps(
        {"operation_coverage": ["CAD.PAD"],
         "not_yet_authored": ["CAD.POCKET", "CAD.REVOLVE", "CAD.SWEEP", "CAD.LOFT", "CAD.HOLE"],
         "cases": index}, indent=2, sort_keys=True) + "\n")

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
