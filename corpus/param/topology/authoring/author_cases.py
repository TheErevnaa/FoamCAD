# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the topology-changing-parameter corpus (WP-I1; artifact 5 §4 / §20.1).

The "Topology-changing parameters" reference class is the remap-stress class:
parameters swept across values that force the geometry to rebuild. These cases
bind a parameter to a box dimension and sweep it; each regenerated design point
has a closed-form volume (the swept dimension times the other two). They share
the PARAM.REGENERATE machinery certified by param/variant.

**Goldens are closed-form, not read from the operation.** Executed by
Test/param_corpus_check.py. Pure Python. Deterministic.

Run:  python corpus/param/topology/authoring/author_cases.py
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


# (name, base(l,w,h), dim, register_name, slug, property, values)
CASES = [
    ("sweep_len_a", (100, 60, 40), "length", "Block length", "block_length", "Length", [80, 130, 170]),
    ("sweep_len_b", (90, 50, 30), "length", "Block length", "block_length", "Length", [60, 110, 150]),
    ("sweep_wid_a", (100, 60, 40), "width", "Block width", "block_width", "Width", [30, 70, 90]),
    ("sweep_wid_b", (80, 40, 40), "width", "Block width", "block_width", "Width", [20, 55, 75]),
    ("sweep_hgt_a", (100, 60, 40), "height", "Block height", "block_height", "Height", [20, 55, 85]),
    ("sweep_hgt_b", (70, 70, 30), "height", "Block height", "block_height", "Height", [15, 40, 60]),
    ("sweep_len_wide", (120, 80, 50), "length", "Block length", "block_length", "Length", [100, 160, 220]),
    ("sweep_hgt_tall", (50, 50, 100), "height", "Block height", "block_height", "Height", [60, 140, 200]),
]


def _vol(base, prop, v):
    l, w, h = base
    if prop == "Length":
        return float(v * w * h)
    if prop == "Width":
        return float(l * v * h)
    return float(l * w * v)


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/param/topology")
    print("=" * 72)
    for name, base, dim, reg, slug, prop, values in CASES:
        points = [{"value": v, "volume_mm3": _vol(base, prop, v)} for v in values]
        case_dir = _ROOT / name
        py = "".join(f"    - {{ {dim}: {p['value']}, volume: {p['volume_mm3']} }}\n" for p in points)
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Topology-changing-parameter\n"
               "# class (§20.1). Golden volumes are closed-form; NOT read from\n"
               "# PARAM.REGENERATE.\n"
               f"case_id: param.topology.{name}\n"
               "operation: PARAM.REGENERATE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "sweep the {dim} of a box across a rebuild"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % base
               + f"  register_name: {reg}\n  param: {slug}\n  property: {prop}\n"
               + "  sweep:\n" + py
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"param.topology.{name}", "operation": "PARAM.REGENERATE",
             "base": {"type": "box", "length": base[0], "width": base[1], "height": base[2]},
             "register_name": reg, "param": slug, "property": prop, "sweep": points,
             "tolerance_basis": {"derived_tol_rel": 1e-09}}, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "param": slug, "points": len(points)})
        print(f"  {name:<16} {slug} {values}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print(f"AUTHORED {len(CASES)} topology cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
