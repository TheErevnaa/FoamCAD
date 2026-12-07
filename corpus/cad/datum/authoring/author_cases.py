# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the datum corpus (WP-I1; artifact 5 §4).

Certifies CAD.DATUM.CREATE (6.3): creating a datum plane on a principal plane
yields exactly one datum object and touches no semantic region (it is reference
geometry, not a solid).

Truth is topological, not a volume: the operation must create one object and be
semantically inert. Pure Python. Deterministic.

Run:  python corpus/cad/datum/authoring/author_cases.py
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


CASES = [("datum_plane_xy", "XY"), ("datum_plane_xz", "XZ"), ("datum_plane_yz", "YZ")]


def main() -> int:
    failures = []
    index = []
    print("Authoring corpus/cad/datum")
    for name, plane in CASES:
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4).\n"
               f"case_id: cad.datum.{name}\n"
               "operation: CAD.DATUM.CREATE\n"
               "geometry_class: datum\n"
               "source: native\n"
               f'description: "datum plane on {plane}"\n'
               "input:\n"
               "  units: mm\n"
               f"  kind: plane\n  plane: {plane}\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  created_objects: 1\n"
               "  semantically_inert: true\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cad.datum.{name}", "operation": "CAD.DATUM.CREATE",
             "kind": "plane", "plane": plane,
             "expect": {"created_objects": 1, "semantically_inert": True}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "plane": plane})
        print(f"  {name} -> {plane}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, _ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} datum cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
