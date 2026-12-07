# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the DIRECT.STACK.REORDER corpus (WP-I1; artifact 5 §4).

Artifact 1 records this row's limitation in four words -- "Safe only when
independent" -- so half of this corpus is refusals. A reorder corpus that only
certified reorders that work would certify the easy half of the row and leave
the dangerous half, which is exactly the geometry §3.8 forbids changing
silently, entirely unmeasured.

**Every golden is closed-form arithmetic on the chosen dimensions, and is never
read from the operation.** Each case stacks two planar pulls on a box:

  * `lower` runs first, `upper` second, so the shown body is `upper`'s;
  * the command asks to move `upper` below `lower`;
  * `expect_reorder` says whether that is permitted.

WHY EACH PAIR IS OR IS NOT INDEPENDENT
--------------------------------------
A planar pull moves one face and, in doing so, changes the *neighbouring* faces
it is joined to. So on a box:

  * pulling the **+Z** face leaves the **-Z** face untouched -- same area, same
    centroid, same plane. An edit stored against the -Z face still means the
    same thing one rung lower, so the pair is independent and the reorder is
    permitted. Both permitted cases are of this shape, in both orders.

  * pulling the **+Z** face lengthens all four **side** faces, so an edit stored
    against the +X face cannot be reinterpreted against the un-pulled block: the
    face it names has a different area there. The reorder is refused. (§3.11:
    a stale reference reinterpreted against new state.)

  * pulling the **+Z** face and then pulling *the face that pull created* is
    dependent by construction -- one rung lower, that face does not exist at
    all. Refused.

LAYOUT
------
These cases live in `corpus/direct/stack/reorder/`, not at the top level of
`corpus/direct/stack/`. `Test/direct_corpus_check.py::certify_stack` iterates
every top-level case directory of that family and runs each one as a
DIRECT.STACK.SUPPRESS case without filtering on the truth's `operation` key, so
a reorder case placed beside them would be run as the wrong operation. The
subfamily directory is never descended into, which is the same reason
`select/rule/`, `move/component/` and `offset/shell/` exist.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/stack/authoring/author_reorder_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1] / "reorder"

_TOL = 1e-09


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


#: (name, l, w, h, lower_face, lower_d, upper_face, upper_d, permitted, why)
#:
#: `lower_face` / `upper_face` are geometric predicates the check resolves by
#: measurement -- never a stored index, which would certify the numbering this
#: file happened to be written against rather than the operation.
CASES = [
    ("reorder_top_then_bottom_40x30x20_d5_e7", 40, 30, 20,
     "plus_z", 5, "minus_z", 7, True,
     "pulling the top leaves the bottom face untouched, so the two pulls are "
     "independent and may be reordered"),
    ("reorder_bottom_then_top_36x24x18_d4_e9", 36, 24, 18,
     "minus_z", 4, "plus_z", 9, True,
     "the same independence in the opposite order: pulling the bottom leaves "
     "the top face untouched"),
    ("reorder_plusx_after_top_44x28x16_d5_e6", 44, 28, 16,
     "plus_z", 5, "plus_x", 6, False,
     "pulling the top lengthened the +X face, so the +X pull cannot be "
     "reinterpreted against the un-pulled block (3.11)"),
    ("reorder_restacked_top_38x26x14_d6_e3", 38, 26, 14,
     "plus_z", 6, "new_plus_z", 3, False,
     "the second pull acts on the face the first pull created; one rung lower "
     "that face does not exist at all"),
]


def _stacked_volume(l, w, h, lower_face, lower_d, upper_face, upper_d):
    """The volume of the two-pull stack, from arithmetic on the dimensions.

    Every combination here grows the box along one axis, so the closed form is
    a product of edited extents:

      * `plus_z` then `minus_z` (or the reverse) -- the box grows at both ends
        of Z:                                   `l * w * (h + d + e)`
      * `plus_z` then `plus_x` -- the top pull raises the block, then the +X
        pull widens the raised block over its full height:
                                                `(l + e) * w * (h + d)`
      * `plus_z` then the face that pull created -- two successive raises:
                                                `l * w * (h + d + e)`
    """
    if {lower_face, upper_face} == {"plus_z", "minus_z"}:
        return float(l * w * (h + lower_d + upper_d))
    if (lower_face, upper_face) == ("plus_z", "plus_x"):
        return float((l + upper_d) * w * (h + lower_d))
    if (lower_face, upper_face) == ("plus_z", "new_plus_z"):
        return float(l * w * (h + lower_d + upper_d))
    raise ValueError(f"no closed form recorded for {lower_face} then {upper_face}")


def main() -> int:
    failures, index = [], []
    print("=" * 72)
    print("Authoring corpus/direct/stack/reorder")
    print("=" * 72)

    for (name, l, w, h, lower_face, lower_d, upper_face, upper_d,
         permitted, why) in CASES:
        stacked = _stacked_volume(l, w, h, lower_face, lower_d, upper_face, upper_d)
        # Whether the command is permitted or refused, the body is the same
        # body afterwards. That is the whole assertion: a permitted reorder
        # must not move material (3.8), and a refused one must leave the model
        # exactly as it found it.
        golden = stacked

        case = _ROOT / name
        _write(case / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/stack/authoring/author_reorder_cases.py\n"
               "#\n"
               "# The golden below is closed-form arithmetic on the chosen\n"
               "# dimensions, NOT read from DIRECT.STACK.REORDER.\n"
               f"case_id: direct.stack.reorder.{name}\n"
               "operation: DIRECT.STACK.REORDER\n"
               "geometry_class: any\n"
               "source: native\n"
               f'description: "{why}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  lower: {{ face_selection: {lower_face}, distance: {lower_d} }}\n"
               + f"  upper: {{ face_selection: {upper_face}, distance: {upper_d} }}\n"
               + "  move: { target: upper, direction: down }\n"
               "tolerance_basis:\n"
               f"  derived_tol_rel: {_TOL}\n"
               "expect:\n"
               f"  reorder_permitted: {'true' if permitted else 'false'}\n"
               "  solids: 1\n"
               "  valid: true\n"
               f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: {_TOL} }}\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")

        truth = {
            "case_id": f"direct.stack.reorder.{name}",
            "operation": "DIRECT.STACK.REORDER",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "lower": {"face_selection": lower_face, "distance": lower_d},
            "upper": {"face_selection": upper_face, "distance": upper_d},
            "move": {"target": "upper", "direction": "down"},
            "expect": {"reorder_permitted": permitted, "solids": 1, "valid": True},
            "analytic": {
                "base_volume_mm3": float(l * w * h),
                "stacked_volume_mm3": stacked,
                "volume_mm3": golden,
                "material_delta_mm3": 0.0,
                "rule": (
                    "the two pulls commute, so the stacked volume is the same "
                    "in both orders and reordering moves no material"
                    if permitted else
                    "refused: the body must be exactly the stacked volume "
                    "afterwards, because nothing was reordered"
                ),
            },
            "reason": why,
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "reorder conserves material by "
                                        "definition; the golden is the stack's "
                                        "own closed form"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")

        index.append({"case": name, "operation": "DIRECT.STACK.REORDER",
                      "reorder_permitted": permitted, "volume_mm3": golden})
        print(f"  {name:<44} {'permit' if permitted else 'refuse'} -> {golden}")

    names = [entry["case"] for entry in index]
    if len(set(names)) != len(names):
        failures.append("duplicate case names")
    if not any(e["reorder_permitted"] for e in index):
        failures.append("no permitted case: the happy path would be uncertified")
    if not any(not e["reorder_permitted"] for e in index):
        failures.append("no refusal case: the row's stated limit would be uncertified")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for name in names:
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
        print(f"AUTHORED {len(names)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
