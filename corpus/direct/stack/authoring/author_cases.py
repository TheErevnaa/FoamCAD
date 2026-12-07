# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-stack corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.STACK.SUPPRESS (7.7): suppressing a Direct Edit feature returns
the geometry to its state before that feature. Pull the +Z face of a 40x30x20
box outward by 5 (volume 30000), then suppress the pull -> the volume returns to
40*30*20 = 24000.

**The golden is closed-form** (the pre-pull box volume), not read from the op.
Pure Python. Deterministic.

Run:  python corpus/direct/stack/authoring/author_cases.py
"""
from __future__ import annotations
import io, json, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parents[1]

def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as h: h.write(text)

# (name, l, w, h, pull_distance) -> suppressed volume = l*w*h, pulled = l*w*(h+d)
CASES = [
    ("suppress_pull_40x30x20_by5", 40, 30, 20, 5, "suppress a +5 pull; volume reverts"),
    ("suppress_pull_50x50x10_by20", 50, 50, 10, 20, "suppress a +20 pull on a plate"),
]

def main():
    failures, index = [], []
    print("Authoring corpus/direct/stack")
    for name, l, w, h, d, desc in CASES:
        base_v = float(l*w*h); pulled_v = float(l*w*(h+d))
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Golden is the pre-pull box\n"
               "# volume; NOT read from DIRECT.STACK.SUPPRESS.\n"
               f"case_id: direct.stack.{name}\noperation: DIRECT.STACK.SUPPRESS\n"
               "geometry_class: analytic_solid\nsource: native\n"
               f'description: "{desc}"\ninput:\n  units: mm\n'
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h) +
               f"  face_selection: plus_z\n  pull_distance: {d}\n"
               "tolerance_basis:\n  derived_tol_rel: 1e-09\nexpect:\n"
               f"  pulled_volume: {{ value: {pulled_v}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  suppressed_volume: {{ value: {base_v}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"direct.stack.{name}", "operation": "DIRECT.STACK.SUPPRESS",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "face_selection": "plus_z", "pull_distance": d,
             "analytic": {"pulled_volume_mm3": pulled_v, "suppressed_volume_mm3": base_v},
             "tolerance_basis": {"derived_tol_rel": 1e-09}}, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "suppressed_mm3": base_v}); print(f"  {name} pulled={pulled_v} suppressed={base_v}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists(): failures.append(name)
    print(f"AUTHORED {len(CASES)} stack cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0

if __name__ == "__main__":
    sys.exit(main())
