# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct replace-face corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.REPLACE_FACE.ANALYTIC (7.6): replacing the +Z planar face of a
box with a parallel plane at offset d makes it l x w x (h+d), volume l*w*(h+d).
Golden is closed-form, not read from the operation. The check selects the +Z
face. Pure Python. Deterministic.

Run:  python corpus/direct/replace/authoring/author_cases.py
"""
from __future__ import annotations
import io, json, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parents[1]
def _write(p, t):
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", encoding="utf-8", newline="\n") as h: h.write(t)
CASES = [
    ("replace_top_40x30x20_by7", 40, 30, 20, 7, "replace the top face, +7 mm offset"),
    ("replace_top_30x30x30_by12", 30, 30, 30, 12, "replace a cube's top face, +12 mm"),
]
def main():
    failures, index = [], []
    print("Authoring corpus/direct/replace")
    for name, l, w, h, d, desc in CASES:
        golden = float(l*w*(h+d)); cd = _ROOT / name
        _write(cd/"case.yaml",
            "# FoamCAD-authored (artifact 5 §4). Golden is l*w*(h+d); NOT read\n"
            "# from DIRECT.REPLACE_FACE.ANALYTIC.\n"
            f"case_id: direct.replace.{name}\noperation: DIRECT.REPLACE_FACE.ANALYTIC\n"
            "geometry_class: analytic_solid\nsource: native\n"
            f'description: "{desc}"\ninput:\n  units: mm\n'
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l,w,h) +
            f"  face_selection: plus_z\n  offset: {d}\n"
            "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
            "expect:\n  status: COMMITTED\n  solids: 1\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            "determinism:\n  repeat: 3\n  identical: true\n")
        _write(cd/"expected"/"truth.json", json.dumps(
            {"case_id":f"direct.replace.{name}","operation":"DIRECT.REPLACE_FACE.ANALYTIC",
             "base":{"type":"box","length":l,"width":w,"height":h},"face_selection":"plus_z","offset":d,
             "analytic":{"volume_mm3":golden,"rule":"l*w*(h+d)"},"expect":{"solids":1},
             "tolerance_basis":{"derived_tol_rel":1e-09}}, indent=2, sort_keys=True)+"\n")
        index.append({"case":name,"volume_mm3":golden}); print(f"  {name} golden={golden}")
    _write(_ROOT/"INDEX.json", json.dumps(index, indent=2, sort_keys=True)+"\n")
    for name,*_ in CASES:
        for a in (_ROOT/name/"case.yaml", _ROOT/name/"expected"/"truth.json"):
            if not a.exists(): failures.append(name)
    print(f"AUTHORED {len(CASES)} replace cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0
if __name__=="__main__": sys.exit(main())
