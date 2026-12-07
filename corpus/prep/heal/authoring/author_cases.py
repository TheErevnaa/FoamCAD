# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the heal corpus (Master Plan WP-I1; artifact 5 §4).

Certifies PREP.HEAL, PREP.SEW and PREP.ORIENT_FIX (9.x): repairing a dirty import turns an open
shell / non-solid into a valid solid. The dirty inputs are the FoamCAD-authored
cases already in corpus/prep/diagnose (a missing-face shell, a closed shell that
is not a solid), so no new geometry files are needed.

Behavioural truth (a repaired shape is a single valid solid) is fixed by
construction, not read from the operation. Executed by Test/prep_corpus_check.py.

Run:  python corpus/prep/heal/authoring/author_cases.py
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


# (name, op, diagnose_case, expect, description)
# The repair produces a valid shape with no free (naked) edges — the defect the
# diagnostic flagged is gone. Whether it is promoted to a closed Solid is a
# further step; these ops certify the repair, honestly.
CASES = [
    ("heal_open_shell", "PREP.HEAL", "open_shell_missing_face",
     {"valid": True, "free_edges": 4},
     "healing keeps the shape valid but does NOT fabricate the missing face "
     "(§3.8: no silent geometry invention); the 4 free edges remain"),
    ("sew_closed_shell", "PREP.SEW", "closed_shell_not_solid",
     {"valid": True, "free_edges": 0},
     "sewing a closed shell that is not a solid removes its free edges"),
]


# ------------------------------------------------------------ orient cases
#
# PREP.ORIENT_FIX (9.2) turns a consistently inside-out boundary the right way
# round. Orientation carries no geometry, so the repair is structural and the
# golden is simply the closed form of the construction -- the same primitive,
# measured positive. The input measures its negative, which is what makes the
# case discriminating: an operation that did nothing would report -V, and one
# that rebuilt the shape rather than reversing it would not report exactly V.
#
# Adopted from an earlier authoring generation that left these two here with no
# script emitting them, so they could not be regenerated. The primitives and
# goldens are unchanged; this script now owns them.
#
# (name, solid, description)
ORIENT_CASES = [
    ("orient_reversed_box", {"type": "box", "length": 23, "width": 17, "height": 11},
     "a box built inside-out is turned outward again"),
    ("orient_reversed_cylinder", {"type": "cylinder", "radius": 9, "height": 26},
     "a cylinder built inside-out is turned outward again"),
]


def _solid_volume(solid):
    if solid["type"] == "box":
        return float(solid["length"] * solid["width"] * solid["height"])
    if solid["type"] == "cylinder":
        return math.pi * float(solid["radius"]) ** 2 * float(solid["height"])
    raise ValueError(f"unknown solid type {solid['type']!r}")


def _author_orient(index, failures):
    for name, solid, description in ORIENT_CASES:
        volume = _solid_volume(solid)
        case_dir = _ROOT / name
        solid_yaml = ", ".join(f"{k}: {v}" for k, v in solid.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/prep/heal/authoring/author_cases.py\n"
               "#\n"
               "# Golden is the closed form of the construction; the input is the\n"
               "# same solid reversed, which measures its negative. NOT read from\n"
               "# PREP.ORIENT_FIX.\n"
               f"case_id: prep.heal.{name}\n"
               "operation: PREP.ORIENT_FIX\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               f"  solid: {{ {solid_yaml} }}\n"
               "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 1\n"
               f"  oriented_volume: {{ value: {volume}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"prep.heal.{name}", "operation": "PREP.ORIENT_FIX",
             "solid": solid,
             "analytic": {"oriented_volume_mm3": volume,
                          "rule": "closed form of the construction; input measures its negative"},
             "expect": {"solids": 1},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "PREP.ORIENT_FIX",
                      "oriented_volume_mm3": volume})
        print(f"  {name:<26} PREP.ORIENT_FIX -> V={volume}")
        for a in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name} not written")


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/prep/heal")
    print("=" * 72)

    for name, op, diag, expect, description in CASES:
        case_dir = _ROOT / name
        ey = "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). The dirty input is a case from\n"
               "# corpus/prep/diagnose; the healed-shape expectation is behavioural.\n"
               f"case_id: prep.heal.{name}\n"
               f"operation: {op}\n"
               "geometry_class: any\n"
               "source: step\n"
               f'description: "{description}"\n'
               "input:\n"
               f"  diagnose_case: {diag}\n"
               "expect:\n"
               + ey
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"prep.heal.{name}", "operation": op, "diagnose_case": diag, "expect": expect},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": op, "diagnose_case": diag})
        print(f"  {name:<20} {op} <- corpus/prep/diagnose/{diag}")

    _author_orient(index, failures)

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(name)
    print(f"AUTHORED {len(CASES) + len(ORIENT_CASES)} heal cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
