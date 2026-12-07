# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the surface-only corpus (Master Plan WP-I1; artifact 5 §4 / §20.1).

The "Surface-only models" reference class exercises sew/fill/extend on
non-solid geometry.

  fill: CAD.SURFACE.FILL over a closed rectangular boundary produces a face of
        area w*h.
  sew : CAD.SURFACE.SEW over n coplanar w*h faces produces a shell of total
        area n*w*h.

**Goldens are closed-form (areas), not read from the operations.** Executed by
Test/complex_corpus_check.py. Pure Python. Deterministic.

Run:  python corpus/cad/surface/authoring/author_cases.py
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


# (name, kind, params, golden_area, description)
CASES = [
    ("fill_boundary_20x20", "fill", {"w": 20, "h": 20}, 400.0,
     "fill a 20x20 closed boundary into a face"),
    ("fill_boundary_40x25", "fill", {"w": 40, "h": 25}, 1000.0,
     "fill a 40x25 closed boundary into a face"),
    ("sew_two_20x20", "sew", {"w": 20, "h": 20, "n": 2}, 800.0,
     "sew two 20x20 faces into a shell"),
    ("sew_three_15x10", "sew", {"w": 15, "h": 10, "n": 3}, 450.0,
     "sew three 15x10 faces into a shell"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/surface")
    print("=" * 72)
    for name, kind, params, area, description in CASES:
        case_dir = _ROOT / name
        py = "".join(f"    {k}: {v}\n" for k, v in params.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is a closed-form area;\n"
               "# NOT read from the operation. Surface-only reference class (§20.1).\n"
               f"case_id: cad.surface.{name}\n"
               f"operation: {'CAD.SURFACE.FILL' if kind == 'fill' else 'CAD.SURFACE.SEW'}\n"
               "geometry_class: complex_surface\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               f"  recipe: {kind}\n"
               "  params:\n" + py
               + "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  area: {{ value: {area}, unit: mm^2, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cad.surface.{name}", "recipe": kind, "params": params,
             "analytic": {"area_mm2": area},
             "tolerance_basis": {"derived_tol_rel": 1e-06}}, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "recipe": kind, "area_mm2": area})
        print(f"  {name:<22} {kind:<5} area={area}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print(f"AUTHORED {len(CASES)} surface cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
