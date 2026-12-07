# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the parametric-variant corpus (Master Plan WP-I1; artifact 5 §4).

Certifies PARAM.REGENERATE (14.x, FC8): a parameter bound to a box dimension,
swept across a set of values, rebuilds the geometry so the box volume tracks the
swept dimension.

**The goldens are closed-form, not read from the operation.** For a box l x w x h
with the length swept to value L, the rebuilt volume is L*w*h; sweeping the width
to W gives l*W*h. Arithmetic on chosen dimensions.

Each case declares the base box, which dimension is bound to the parameter, and
the swept values with their expected volumes. Pure Python. Deterministic.

Run:  python corpus/param/variant/authoring/author_cases.py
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


# (name, base(l,w,h), dim, register_name, param_slug, property, sweep_values)
CASES = [
    ("length_sweep_block", (100, 60, 40), "length", "Block length", "block_length", "Length", [120, 160, 200]),
    ("width_sweep_block", (100, 60, 40), "width", "Block width", "block_width", "Width", [40, 80, 100]),
]


def _volume(base, prop, value):
    l, w, h = base
    if prop == "Length":
        return float(value * w * h)
    if prop == "Width":
        return float(l * value * h)
    return float(l * w * value)  # Height


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/param/variant")
    print("=" * 72)

    for name, base, dim, reg_name, slug, prop, values in CASES:
        points = [{"value": v, "volume_mm3": _volume(base, prop, v)} for v in values]
        case_dir = _ROOT / name
        points_yaml = "".join(f"    - {{ {dim}: {p['value']}, volume: {p['volume_mm3']} }}\n" for p in points)
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden volumes are closed-form\n"
               "# (dimension * the other two), NOT read from PARAM.REGENERATE.\n"
               f"case_id: param.variant.{name}\n"
               "operation: PARAM.REGENERATE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "sweep the {dim} of a box and track its volume"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % base
               + f"  register_name: {reg_name}\n"
               + f"  param: {slug}\n"
               + f"  property: {prop}\n"
               + "  sweep:\n"
               + points_yaml
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"param.variant.{name}", "operation": "PARAM.REGENERATE",
             "base": {"type": "box", "length": base[0], "width": base[1], "height": base[2]},
             "register_name": reg_name, "param": slug, "property": prop,
             "sweep": points, "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "param": slug, "points": len(points)})
        print(f"  {name:<20} {slug} sweep {values} -> {[p['volume_mm3'] for p in points]}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name}")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} variant cases into {_ROOT}" if not failures else f"FAILED {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
