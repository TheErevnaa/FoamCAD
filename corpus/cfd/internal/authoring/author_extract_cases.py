# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author facade-level CFD.EXTRACT_INTERNAL cases (artifact 5 §4; ADR-RG4-001).

The existing cases in this directory certify the *extraction engine* against
STEP inputs (Test/rg4_extraction_check.py). These two cases certify the
registered facade operation `CFD.EXTRACT_INTERNAL` itself, inside the bounded
classes ADR-RG4-001 certifies -- and nothing beyond them:

  extract_sealed_box_cavity   an enclosed cavity in a single solid: the wall is
                              a box with a box void cut out, so the fluid volume
                              is the void's own l*w*h, closed form.
  extract_leak_split_vessel   two solids that should mate but sit a constructed
                              gap apart: the operation must REFUSE a fluid
                              volume and report the leak's width (leak
                              detection is part of the contract, ADR-RG4-001
                              criterion 1). The gap is the construction's own
                              offset, closed form.

Goldens are construction arithmetic; the check builds the geometry from these
parameters and never reads a value from the operation. Pure Python.

The directory's truth.json "operation" key selects these cases; the RG4 cases
carry no such key and are untouched. INDEX.json is updated additively.

Run:  python corpus/cfd/internal/authoring/author_extract_cases.py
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


SEALED = {
    "name": "extract_sealed_box_cavity",
    "outer": {"length": 60, "width": 50, "height": 40},
    "cavity": {"length": 30, "width": 20, "height": 10, "x": 15, "y": 15, "z": 15},
    "description": "a box vessel with a rectangular void; the fluid is the void, exactly",
}

LEAK = {
    "name": "extract_leak_split_vessel",
    # Lower half: box with a pocket cut into its top face. Upper half: a lid
    # that should mate at z = lower.height but is placed gap_mm higher.
    "lower": {"length": 60, "width": 50, "height": 20},
    "pocket": {"length": 30, "width": 20, "height": 10, "x": 15, "y": 15, "z": 10},
    "lid": {"length": 60, "width": 50, "height": 20},
    "gap_mm": 0.1,
    "description": "a two-part vessel whose lid floats 0.1 mm high: refused, leak located",
}


def main() -> int:
    failures = []
    print("=" * 72)
    print("Authoring corpus/cfd/internal facade-level EXTRACT_INTERNAL cases")
    print("=" * 72)

    c = SEALED["cavity"]
    cavity_v = float(c["length"] * c["width"] * c["height"])
    centroid = [c["x"] + c["length"] / 2.0, c["y"] + c["width"] / 2.0,
                c["z"] + c["height"] / 2.0]
    case_dir = _ROOT / SEALED["name"]
    _write(case_dir / "case.yaml",
           "# FoamCAD-authored (artifact 5 §4; ADR-RG4-001 bounded class: enclosed\n"
           "# cavity in a single solid). Golden is the void's own l*w*h, closed\n"
           "# form; NOT read from CFD.EXTRACT_INTERNAL.\n"
           f"case_id: cfd.internal.{SEALED['name']}\n"
           "operation: CFD.EXTRACT_INTERNAL\n"
           "geometry_class: analytic_solid\n"
           "source: native\n"
           f'description: "{SEALED["description"]}"\n'
           "input:\n"
           "  units: mm\n"
           "  outer: { type: box, length: %(length)s, width: %(width)s, height: %(height)s }\n" % SEALED["outer"]
           + "  cavity: { type: box, length: %(length)s, width: %(width)s, height: %(height)s, x: %(x)s, y: %(y)s, z: %(z)s }\n" % c
           + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
           "expect:\n"
           "  status: COMMITTED\n"
           "  cavities: 1\n"
           "  leaks: 0\n"
           f"  fluid_volume: {{ value: {cavity_v}, unit: mm^3, tol_rel: 1e-09 }}\n"
           "determinism:\n  repeat: 3\n  identical: true\n")
    _write(case_dir / "expected" / "truth.json", json.dumps(
        {"case_id": f"cfd.internal.{SEALED['name']}",
         "operation": "CFD.EXTRACT_INTERNAL",
         "outer": SEALED["outer"], "cavity": c,
         "analytic": {"fluid_volume_mm3": cavity_v, "centroid_mm": centroid,
                      "rule": "fluid = cavity l*w*h (wall cut from the void's construction)"},
         "expect": {"cavities": 1, "leaks": 0, "sealed": True},
         "tolerance_basis": {"derived_tol_rel": 1e-09}},
        indent=2, sort_keys=True) + "\n")
    print(f"  {SEALED['name']:<28} fluid={cavity_v} centroid={centroid}")

    case_dir = _ROOT / LEAK["name"]
    _write(case_dir / "case.yaml",
           "# FoamCAD-authored (artifact 5 §4; ADR-RG4-001 criterion 1: a joint gap\n"
           "# is detected, measured and located, and a leaking assembly gets NO\n"
           "# fluid volume). The gap is the construction's own lid offset.\n"
           f"case_id: cfd.internal.{LEAK['name']}\n"
           "operation: CFD.EXTRACT_INTERNAL\n"
           "geometry_class: analytic_solid\n"
           "source: native\n"
           f'description: "{LEAK["description"]}"\n'
           "input:\n"
           "  units: mm\n"
           "  lower: { type: box, length: %(length)s, width: %(width)s, height: %(height)s }\n" % LEAK["lower"]
           + "  pocket: { type: box, length: %(length)s, width: %(width)s, height: %(height)s, x: %(x)s, y: %(y)s, z: %(z)s }\n" % LEAK["pocket"]
           + "  lid: { type: box, length: %(length)s, width: %(width)s, height: %(height)s }\n" % LEAK["lid"]
           + f"  gap_mm: {LEAK['gap_mm']}\n"
           "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
           "expect:\n"
           "  status: REFUSED\n"
           "  cavities_extracted: 0\n"
           "  leaks: 1\n"
           f"  leak_gap: {{ value: {LEAK['gap_mm']}, unit: mm, tol_rel: 1e-09 }}\n"
           "determinism:\n  repeat: 3\n  identical: true\n")
    _write(case_dir / "expected" / "truth.json", json.dumps(
        {"case_id": f"cfd.internal.{LEAK['name']}",
         "operation": "CFD.EXTRACT_INTERNAL",
         "lower": LEAK["lower"], "pocket": LEAK["pocket"], "lid": LEAK["lid"],
         "gap_mm": LEAK["gap_mm"],
         "analytic": {"leak_gap_mm": LEAK["gap_mm"],
                      "rule": "gap = the lid's constructed z offset; no fluid exists"},
         "expect": {"cavities": 0, "leaks": 1, "sealed": False},
         "tolerance_basis": {"derived_tol_rel": 1e-09}},
        indent=2, sort_keys=True) + "\n")
    print(f"  {LEAK['name']:<28} gap={LEAK['gap_mm']} mm -> refused")

    # INDEX.json: additive merge, preserving the RG4 entries untouched.
    index_path = _ROOT / "INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    additions = [
        {"case": SEALED["name"], "operation": "CFD.EXTRACT_INTERNAL",
         "cavities": 1, "leaks": 0, "description": SEALED["description"]},
        {"case": LEAK["name"], "operation": "CFD.EXTRACT_INTERNAL",
         "cavities": 0, "leaks": 1, "description": LEAK["description"]},
    ]
    names = {entry["case"] for entry in index}
    for entry in additions:
        if entry["case"] not in names:
            index.append(entry)
        else:
            index[[e["case"] for e in index].index(entry["case"])] = entry
    _write(index_path, json.dumps(index, indent=2, sort_keys=True) + "\n")

    for name in (SEALED["name"], LEAK["name"]):
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print("AUTHORED 2 facade extract cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
