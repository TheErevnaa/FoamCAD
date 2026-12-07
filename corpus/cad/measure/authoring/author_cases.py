# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the measurement corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CAD.MEASURE: does it report the right volume and surface area for a
primitive of known dimensions?

**The goldens are closed-form, not read from CAD.MEASURE.**

    box(l,w,h):      V = l*w*h              A = 2*(l*w + l*h + w*h)
    cylinder(r,h):   V = pi*r^2*h           A = 2*pi*r*(r + h)
    sphere(r):       V = 4/3*pi*r^3         A = 4*pi*r^2
    cone(r,h):       V = pi*r^2*h/3         A = pi*r*(r + sqrt(r^2 + h^2))

The sphere and the cone extend the original two cases to the other primitive
families `_primitive_op_params` in Test/cad_corpus_check.py can build, so the
curved-surface area formulae are certified and not only the ruled ones. A
richer inspection corpus covering centre of mass, bounding dimensions and
topology counts lives in corpus/measure (Test/measure_corpus_check.py); these
stay volume-and-area so the existing consumer keeps working unchanged.

Pure Python (no CAD kernel): arithmetic on chosen dimensions. Deterministic.

Run:  python corpus/cad/measure/authoring/author_cases.py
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


def _box(l, w, h):
    return ({"type": "box", "length": l, "width": w, "height": h},
            float(l * w * h),
            2.0 * (l * w + l * h + w * h))


def _cylinder(r, h):
    return ({"type": "cylinder", "radius": r, "height": h},
            math.pi * r * r * h,
            2.0 * math.pi * r * (r + h))


def _sphere(r):
    return ({"type": "sphere", "radius": r},
            4.0 / 3.0 * math.pi * r ** 3,
            4.0 * math.pi * r * r)


def _cone(r, h):
    return ({"type": "cone", "radius": r, "height": h},
            math.pi * r * r * h / 3.0,
            math.pi * r * (r + math.sqrt(r * r + h * h)))


#: Closed-form rules per primitive family, keyed by the truth's `params.type`.
_RULES = {
    "box": ("l*w*h", "2*(lw+lh+wh)"),
    "cylinder": ("pi*r^2*h", "2*pi*r*(r+h)"),
    "sphere": ("4/3*pi*r^3", "4*pi*r^2"),
    "cone": ("pi*r^2*h/3", "pi*r*(r+sqrt(r^2+h^2))"),
}

CASES = [
    ("box_50x40x30", lambda: _box(50, 40, 30), "a rectangular block"),
    ("cylinder_r10_h40", lambda: _cylinder(10, 40), "a right circular cylinder"),
    ("sphere_r23", lambda: _sphere(23), "a sphere"),
    ("cone_r17_h33", lambda: _cone(17, 33), "a right circular cone"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/measure")
    print("=" * 72)

    for name, builder, description in CASES:
        params, vol, area = builder()
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/measure/authoring/author_cases.py\n"
            "#\n"
            "# Goldens are closed-form, NOT read from CAD.MEASURE.\n"
            f"case_id: cad.measure.{name}\n"
            "operation: CAD.MEASURE\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  params:\n"
            + "".join(f"    {k}: {v}\n" for k, v in params.items())
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-06\n"
            "expect:\n"
            f"  volume: {{ value: {round(vol, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
            f"  area: {{ value: {round(area, 6)}, unit: mm^2, tol_rel: 1e-06 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.measure.{name}",
            "operation": "CAD.MEASURE",
            "params": params,
            "analytic": {
                "volume_mm3": round(vol, 6),
                "area_mm2": round(area, 6),
                "volume_rule": _RULES[params["type"]][0],
                "area_rule": _RULES[params["type"]][1],
            },
            "tolerance_basis": {"derived_tol_rel": 1e-06},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "volume_mm3": round(vol, 6), "area_mm2": round(area, 6)})
        print(f"  {name:<22} V={vol:.4f}  A={area:.4f}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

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
