# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the sketch corpus (WP-I1; artifact 5 §4).

Certifies CAD.SKETCH.CREATE and CAD.SKETCH.CONSTRAIN (6.2): a constrained
rectangle of width w and height h is a closed profile of exactly four edges whose
bounding box is w x h.

Truth is topological/dimensional (4 edges, bbox w x h), closed-form from the
requested dimensions, not read from the operation. Pure Python. Deterministic.

Run:  python corpus/cad/sketch/authoring/author_cases.py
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
    ("rect_40x30_xy", "XY", 40, 30),
    ("rect_60x60_xz", "XZ", 60, 60),
]


def main() -> int:
    failures = []
    index = []
    print("Authoring corpus/cad/sketch")
    for name, plane, w, h in CASES:
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4).\n"
               f"case_id: cad.sketch.{name}\n"
               "operation: CAD.SKETCH.CONSTRAIN\n"
               "geometry_class: sketch\n"
               "source: native\n"
               f'description: "constrained {w}x{h} rectangle on {plane}"\n'
               "input:\n"
               "  units: mm\n"
               f"  plane: {plane}\n  width: {w}\n  height: {h}\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  edges: 4\n"
               f"  bbox: {{ w: {w}, h: {h} }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cad.sketch.{name}", "operation": "CAD.SKETCH.CONSTRAIN",
             "plane": plane, "width": w, "height": h,
             "expect": {"edges": 4, "bbox_w": w, "bbox_h": h}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "plane": plane, "w": w, "h": h})
        print(f"  {name} -> {plane} {w}x{h}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} sketch cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
