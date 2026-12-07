# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the cap-opening corpus (WP-I1; artifact 5 §4).

Certifies PREP.CAP_OPENING (11.2) after the free-edge-loop fix: capping the
opening of an open box (a box missing its top face) closes it into a solid whose
volume equals the box volume. Golden = l*w*h (closed form), not read from the
operation; the check builds the open box. Pure Python. Deterministic.

Run:  python corpus/prep/internal/authoring/author_cases.py
"""
from __future__ import annotations
import io, json, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parents[1]
def _write(p, t):
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", encoding="utf-8", newline="\n") as h: h.write(t)
CASES = [
    ("cap_open_box_40x30x20", 40, 30, 20, "cap the open top of a 40x30x20 box"),
    ("cap_open_box_50x50x25", 50, 50, 25, "cap the open top of a 50x50x25 box"),
]
def main():
    failures, index = [], []
    print("Authoring corpus/prep/internal")
    for name, l, w, h, desc in CASES:
        v = float(l*w*h); cd = _ROOT / name
        _write(cd/"case.yaml",
            "# FoamCAD-authored (artifact 5 §4). Golden is the closed box volume;\n"
            "# NOT read from PREP.CAP_OPENING.\n"
            f"case_id: prep.internal.{name}\noperation: PREP.CAP_OPENING\n"
            "geometry_class: any\nsource: native\n"
            f'description: "{desc}"\ninput:\n  units: mm\n'
            "  open_box: { length: %d, width: %d, height: %d, open_face: plus_z }\n" % (l,w,h) +
            "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
            "expect:\n  status: COMMITTED\n  solids: 1\n"
            f"  capped_volume: {{ value: {v}, unit: mm^3, tol_rel: 1e-06 }}\n"
            "determinism:\n  repeat: 3\n  identical: true\n")
        _write(cd/"expected"/"truth.json", json.dumps(
            {"case_id":f"prep.internal.{name}","operation":"PREP.CAP_OPENING",
             "open_box":{"length":l,"width":w,"height":h,"open_face":"plus_z"},
             "analytic":{"capped_volume_mm3":v},"expect":{"solids":1},
             "tolerance_basis":{"derived_tol_rel":1e-06}}, indent=2, sort_keys=True)+"\n")
        index.append({"case":name,"capped_volume_mm3":v}); print(f"  {name} -> {v}")
    _write(_ROOT/"INDEX.json", json.dumps(index, indent=2, sort_keys=True)+"\n")
    for name,*_ in CASES:
        for a in (_ROOT/name/"case.yaml", _ROOT/name/"expected"/"truth.json"):
            if not a.exists(): failures.append(name)
    print(f"AUTHORED {len(CASES)} cap cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0
if __name__=="__main__": sys.exit(main())
