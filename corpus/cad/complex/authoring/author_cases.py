# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the complex Part-Design corpus (Master Plan WP-I1; artifact 5 §4 / §20.1).

The "Complex Part Design models" reference class exercises history depth and
recompute across multi-feature and swept/lofted geometry. Each case carries a
closed-form golden:

  loft    : a ruled loft between two axis-aligned rectangles is a prismatoid,
            V = (h/6)(A1 + 4*Am + A2), Am the mid-section area.
  sweep   : a constant rectangular section swept along a rectangular path is
            V = profile_area * path_perimeter.
  pad_hole: pad a rectangle to a box, then drill a through hole:
            V = w*h*length - pi*(d/2)^2*length.

**Goldens are closed-form, not read from the operations.** Executed by
Test/complex_corpus_check.py. Pure Python. Deterministic.

Run:  python corpus/cad/complex/authoring/author_cases.py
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


_OP_OF = {"loft": "CAD.LOFT", "sweep": "CAD.SWEEP", "revolve": "CAD.REVOLVE", "pad_hole": "CAD.HOLE"}


def _loft(a, b, h):
    a1, a2 = a * a, b * b
    am = ((a + b) / 2.0) ** 2
    return (h / 6.0) * (a1 + 4 * am + a2)


def _sweep(pw, ph, W, H):
    return float(pw * ph) * float(2 * (W + H))


def _pad_hole(w, h, length, d):
    return float(w * h * length) - math.pi * (d / 2.0) ** 2 * length


def _revolve(cx, w, h):
    # A rectangle (centred at radius cx, size w x h) revolved 360 deg about the
    # axis is a ring. Pappus: V = 2*pi*R_centroid*Area = 2*pi*cx*(w*h).
    return 2.0 * math.pi * cx * w * h


# recipe: (name, kind, params, golden, description)
CASES = [
    ("loft_sq20_to_sq10_h30", "loft", {"a": 20, "b": 10, "h": 30}, _loft(20, 10, 30),
     "ruled loft between a 20 and a 10 mm square, 30 mm apart"),
    ("loft_sq30_to_sq12_h40", "loft", {"a": 30, "b": 12, "h": 40}, _loft(30, 12, 40),
     "ruled loft between a 30 and a 12 mm square, 40 mm apart"),
    ("sweep_4x4_on_40x30", "sweep", {"pw": 4, "ph": 4, "W": 40, "H": 30}, _sweep(4, 4, 40, 30),
     "a 4 mm square section swept around a 40x30 rectangular path"),
    ("sweep_5x5_on_50x40", "sweep", {"pw": 5, "ph": 5, "W": 50, "H": 40}, _sweep(5, 5, 50, 40),
     "a 5 mm square section swept around a 50x40 rectangular path"),
    ("pad_hole_80x60x10_d12", "pad_hole", {"w": 80, "h": 60, "length": 10, "d": 12},
     _pad_hole(80, 60, 10, 12), "pad an 80x60 plate 10 mm, then drill a 12 mm hole"),
    ("pad_hole_50x50x20_d10", "pad_hole", {"w": 50, "h": 50, "length": 20, "d": 10},
     _pad_hole(50, 50, 20, 10), "pad a 50x50 plate 20 mm, then drill a 10 mm hole"),
    ("loft_sq40_to_sq8_h50", "loft", {"a": 40, "b": 8, "h": 50}, _loft(40, 8, 50),
     "a steep loft between a 40 and an 8 mm square"),
    ("sweep_6x3_on_60x20", "sweep", {"pw": 6, "ph": 3, "W": 60, "H": 20}, _sweep(6, 3, 60, 20),
     "a 6x3 section swept around a 60x20 path"),
    ("revolve_ring_cx20_w10_h20", "revolve", {"cx": 20, "w": 10, "h": 20}, _revolve(20, 10, 20),
     "a rectangular section revolved 360 into a ring (Pappus 2*pi*cx*w*h)"),
    ("revolve_ring_cx30_w8_h24", "revolve", {"cx": 30, "w": 8, "h": 24}, _revolve(30, 8, 24),
     "a taller ring, offset further from the axis"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/complex")
    print("=" * 72)
    for name, kind, params, golden, description in CASES:
        golden = float(golden)
        case_dir = _ROOT / name
        py = "".join(f"    {k}: {v}\n" for k, v in params.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is closed-form; NOT read\n"
               "# from the operation. Complex Part Design reference class (§20.1).\n"
               f"case_id: cad.complex.{name}\n"
               f"operation: {_OP_OF[kind]}\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               f"  recipe: {kind}\n"
               "  params:\n" + py
               + "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  volume: {{ value: {round(golden, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cad.complex.{name}", "recipe": kind, "params": params,
             "analytic": {"volume_mm3": round(golden, 6)},
             "tolerance_basis": {"derived_tol_rel": 1e-06}}, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "recipe": kind, "volume_mm3": round(golden, 6)})
        print(f"  {name:<26} {kind:<8} golden={round(golden, 4)}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print(f"AUTHORED {len(CASES)} complex cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
