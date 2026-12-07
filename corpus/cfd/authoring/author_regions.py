# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the remaining CFD region corpus (WP-I1; artifact 5 §4).

  corpus/cfd/refine -> CFD.REFINEMENT_VOLUME  (analytic: bbox + margins box)
  corpus/cfd/cht    -> CFD.CHT_SPLIT          (behavioural: touching pair; gap refused)
  corpus/cfd/thin   -> CFD.BAFFLE_DEFINE       (behavioural: surface ok; solid refused)

Analytic goldens are closed-form; behavioural expectations are fixed by
construction. Neither is read from the operation. Executed by
Test/cfd_corpus_check.py. Pure Python. Deterministic.

Run:  python corpus/cfd/authoring/author_regions.py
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


REFINE = [
    ("refine_around_cube20", (20, 20, 20),
     {"upstream": 5, "downstream": 5, "side": 5, "top": 5, "bottom": 5},
     "a refinement box around a 20 mm cube"),
    ("refine_around_body", (40, 24, 16),
     {"upstream": 10, "downstream": 20, "side": 8, "top": 6, "bottom": 12},
     "an asymmetric refinement box around a body"),
]

# Parametric CHT: coolant box at the origin, a solid box placed at `pos`. When
# they share a face (offset == a dimension) they pair; a gap wider than the
# tolerance is refused. Each entry: (name, coolant(l,w,h), solid(l,w,h),
# pos(x,y,z), expect_paired, description).
CHT = [
    ("stacked_plate", (100, 100, 50), (100, 100, 20), (0, 0, 50), True,
     "a plate stacked on the coolant pairs at the top face"),
    ("side_plate", (80, 60, 40), (20, 60, 40), (80, 0, 0), True,
     "a plate against the +X side pairs at that face"),
    ("thin_lid", (60, 60, 30), (60, 60, 6), (0, 0, 30), True,
     "a thin lid pairs across the whole top"),
    ("gapped_far", (100, 100, 50), (10, 10, 10), (500, 0, 0), False,
     "a body 500 mm away does not pair"),
    ("gapped_small", (100, 100, 50), (100, 100, 20), (0, 0, 51), False,
     "a 1 mm gap (> tolerance) does not pair"),
]

THIN = [
    ("surface_accepted_as_baffle", "surface", {"defined": True},
     "a zero-thickness surface is accepted as a baffle"),
    ("solid_refused_as_baffle", "solid", {"defined": False},
     "a solid is refused as a baffle (it is an obstacle)"),
]


def _refine_volume(body, m):
    bx, by, bz = body
    return float((bx + m["upstream"] + m["downstream"])
                 * (by + 2 * m["side"])
                 * (bz + m["top"] + m["bottom"]))


def _emit_refine():
    idx = []
    for name, body, m, desc in REFINE:
        v = _refine_volume(body, m)
        case_dir = _ROOT / "refine" / name
        my = "".join(f"    {k}: {val}\n" for k, val in m.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 4). Golden is bbox+margins product;\n"
               "# NOT read from CFD.REFINEMENT_VOLUME.\n"
               f"case_id: cfd.refine.{name}\noperation: CFD.REFINEMENT_VOLUME\n"
               "geometry_class: analytic_solid\nsource: native\n"
               f'description: "{desc}"\ninput:\n  units: mm\n'
               "  body: { type: box, length: %d, width: %d, height: %d }\n" % body
               + "  margins:\n" + my + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               f"expect:\n  status: COMMITTED\n  volume: {{ value: {v}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.refine.{name}", "operation": "CFD.REFINEMENT_VOLUME",
             "body": {"type": "box", "length": body[0], "width": body[1], "height": body[2]},
             "margins": m, "analytic": {"volume_mm3": v, "rule": "(bx+up+dn)*(by+2side)*(bz+top+bot)"},
             "expect": {"volume_mm3": v}, "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        idx.append({"case": name, "volume_mm3": v})
        print(f"  refine/{name} vol={v}")
    _write(_ROOT / "refine" / "INDEX.json", json.dumps(idx, indent=2, sort_keys=True) + "\n")


def _emit_scenarios(sub, cases, op):
    idx = []
    for name, scenario, expect, desc in cases:
        case_dir = _ROOT / sub / name
        ey = "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 4).\n"
               f"case_id: cfd.{sub}.{name}\noperation: {op}\ngeometry_class: any\nsource: native\n"
               f'description: "{desc}"\ninput:\n  scenario: {scenario}\nexpect:\n' + ey
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.{sub}.{name}", "operation": op, "scenario": scenario, "expect": expect},
            indent=2, sort_keys=True) + "\n")
        idx.append({"case": name, "scenario": scenario})
        print(f"  {sub}/{name} -> {scenario}")
    _write(_ROOT / sub / "INDEX.json", json.dumps(idx, indent=2, sort_keys=True) + "\n")


def _emit_cht():
    idx = []
    for name, coolant, solid, pos, paired, desc in CHT:
        case_dir = _ROOT / "cht" / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 4).\n"
               f"case_id: cfd.cht.{name}\noperation: CFD.CHT_SPLIT\ngeometry_class: any\nsource: native\n"
               f'description: "{desc}"\ninput:\n'
               "  coolant: { length: %d, width: %d, height: %d }\n" % coolant
               + "  solid: { length: %d, width: %d, height: %d }\n" % solid
               + "  position: [%d, %d, %d]\n" % pos
               + f"expect:\n  paired: {json.dumps(paired)}\n"
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.cht.{name}", "operation": "CFD.CHT_SPLIT",
             "coolant": {"length": coolant[0], "width": coolant[1], "height": coolant[2]},
             "solid": {"length": solid[0], "width": solid[1], "height": solid[2]},
             "position": list(pos), "expect": {"paired": paired}}, indent=2, sort_keys=True) + "\n")
        idx.append({"case": name, "paired": paired})
        print(f"  cht/{name} paired={paired}")
    _write(_ROOT / "cht" / "INDEX.json", json.dumps(idx, indent=2, sort_keys=True) + "\n")


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/cfd/{refine,cht,thin}")
    print("=" * 72)
    _emit_refine()
    _emit_cht()
    _emit_scenarios("thin", THIN, "CFD.BAFFLE_DEFINE")
    failures = []
    for name, *_ in REFINE:
        for a in (_ROOT / "refine" / name / "case.yaml", _ROOT / "refine" / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"refine/{name}")
    for name, *_ in CHT:
        for a in (_ROOT / "cht" / name / "case.yaml", _ROOT / "cht" / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"cht/{name}")
    for name, *_ in THIN:
        for a in (_ROOT / "thin" / name / "case.yaml", _ROOT / "thin" / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"thin/{name}")
    print(f"\nAUTHORED {len(REFINE) + len(CHT) + len(THIN)} cfd cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
