# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the DIRECT.MOVE.COMPONENT cases of the direct-move corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.MOVE.COMPONENT (7.3): placing a component is a *rigid* motion,
so the whole case is a set of invariants and one equality, all closed-form:

    volume   -> l*w*h                 (invariant: a rigid motion moves material,
    area     -> 2*(l*w + l*h + w*h)    it neither creates nor destroys it)
    bbox min -> the commanded position (the handler sets Placement.Base
                                        absolutely, and the box is built at the
                                        origin, so its minimum corner lands on p)
    bbox max -> p + (l, w, h)
    centroid -> p + (l/2, w/2, h/2)   (a box's centre is its half-extent offset)

**The goldens are closed-form, never read from the operation.** A case that only
compared volume would pass for a move that did nothing; the bbox and centroid
equalities are what make this a certification of the *motion*.

Note DIRECT.MOVE.COMPONENT modifies the target in place (Placement is a live
property) and creates no new object, so the check measures the base itself.

LAYOUT: these cases live in `corpus/direct/move/component/`, not at the top
level of `corpus/direct/move/`. `Test/direct_corpus_check.py` (owned elsewhere)
iterates *every* top-level case directory of move/ and dispatches on the
truth.json "operation" key with a two-way branch (MOVE.FACE vs everything else,
which it treats as MOVE.BODY with a `translate` key); a MOVE.COMPONENT case
without `translate` placed at the top level would crash it. The subfamily
directory keeps the families independent. Certified by
`Test/direct_structure_corpus_check.py`.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/move/authoring/author_component_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_FAMILY = Path(__file__).resolve().parents[1]      # corpus/direct/move
_ROOT = _FAMILY / "component"                       # corpus/direct/move/component


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _merge_index(path: Path, entries: list) -> None:
    """Add *entries* to an INDEX.json without removing anything already there."""
    existing = []
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    mine = {e["case"]: e for e in entries}
    merged = [mine.pop(e["case"], e) for e in existing]
    merged += [e for e in entries if e["case"] in mine]
    _write(path, json.dumps(merged, indent=2, sort_keys=True) + "\n")


# (name, l, w, h, position, description). Dimensions pairwise distinct across
# cases; the second case moves to a partly negative position so the equality is
# not satisfiable by an absolute value or a magnitude.
CASES = [
    ("component_17x13x11_to_23_31_41", 17, 13, 11, (23, 31, 41),
     "place a component at a positive station"),
    ("component_9x7x5_to_-12_6_-3", 9, 7, 5, (-12, 6, -3),
     "place a component at a partly negative station"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print(f"Authoring {_ROOT} (DIRECT.MOVE.COMPONENT)")
    print("=" * 72)

    for name, l, w, h, p, description in CASES:
        volume = float(l * w * h)
        area = float(2 * (l * w + l * h + w * h))
        bbox_min = [float(p[0]), float(p[1]), float(p[2])]
        bbox_max = [float(p[0] + l), float(p[1] + w), float(p[2] + h)]
        centroid = [p[0] + l / 2.0, p[1] + w / 2.0, p[2] + h / 2.0]
        case_dir = _ROOT / name

        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/move/authoring/author_component_cases.py\n"
               "#\n"
               "# Goldens are rigid-motion invariants plus the commanded position\n"
               "# in closed form, NOT read from DIRECT.MOVE.COMPONENT.\n"
               "# Lives in the component/ subfamily so consumers that branch on\n"
               "# MOVE.FACE vs MOVE.BODY never see it.\n"
               f"case_id: direct.move.component.{name}\n"
               "operation: DIRECT.MOVE.COMPONENT\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  position: [{p[0]}, {p[1]}, {p[2]}]\n"
               + "tolerance_basis:\n"
               "  derived_tol_rel: 1e-09\n"
               "  derived_tol_abs_mm: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 1\n"
               "  valid: true\n"
               f"  volume: {{ value: {volume}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  area: {{ value: {area}, unit: mm^2, tol_rel: 1e-09 }}\n"
               f"  bbox_min: {bbox_min}\n"
               f"  bbox_max: {bbox_max}\n"
               f"  centroid: {centroid}\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")

        truth = {
            "case_id": f"direct.move.component.{name}",
            "operation": "DIRECT.MOVE.COMPONENT",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "position": list(p),
            "analytic": {
                "volume_mm3": volume,
                "area_mm2": area,
                "bbox_min_mm": bbox_min,
                "bbox_max_mm": bbox_max,
                "centroid_mm": centroid,
                "rule": "rigid placement: V = l*w*h and A = 2*(l*w+l*h+w*h) are "
                        "invariant; the box is built at the origin and Placement.Base "
                        "is absolute, so bbox min = p, bbox max = p + (l,w,h) and the "
                        "centroid = p + (l/2, w/2, h/2)",
            },
            "expect": {"solids": 1, "valid": True, "creates_object": False},
            "tolerance_basis": {"derived_tol_rel": 1e-09, "derived_tol_abs_mm": 1e-06},
        }
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": f"component/{name}", "operation": "DIRECT.MOVE.COMPONENT",
                      "volume_mm3": volume, "position_mm": list(p)})
        print(f"  {name:<34} V={volume} at {list(p)}")

    # The subfamily gets its own complete INDEX.json. corpus/direct/move/ has
    # never carried a family-level INDEX.json (the top-level move cases are
    # authored without one), and writing one here that listed only the
    # component subfamily would misrepresent the family as having two cases.
    _merge_index(_ROOT / "INDEX.json",
                 [dict(e, case=e["case"].split("/", 1)[1]) for e in index])

    for name, *_ in CASES:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} move-component cases into {_ROOT}"
          if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
