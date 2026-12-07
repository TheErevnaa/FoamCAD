# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the DIRECT.SELECT.RULE cases of the direct-select corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.SELECT.RULE (6.1, 12.8): a rule is previewable and reports how
many entities it matches, so the truth of a rule case is a *count* plus the
*total area* of the matched set -- both fixed by box-face combinatorics:

    surface_type=Plane on a box   -> exactly 6 faces, total area
                                     2*(l*w + l*h + w*h)   (the whole boundary)
    an area band around l*h       -> exactly 2 faces (the y=0 and y=w faces),
                                     total area 2*l*h
    surface_type=Cylinder on a box-> exactly 0 faces, total area 0

A box with pairwise-distinct l > w > h has exactly three distinct face areas,
    w*h  <  l*h  <  l*w
each occurring twice. Banding strictly between the midpoints of consecutive
distinct areas therefore isolates exactly one of those pairs. The band bounds
are themselves construction-derived: (w*h + l*h)/2 and (l*h + l*w)/2.

**The goldens are closed-form, never read from the operation.** The check does
not guess face indices: the rule is the geometric predicate, and the check
verifies both how many faces came back and that their summed area equals the
closed-form total.

Unit note: DIRECT.SELECT.RULE routes `min_area`/`max_area` through `to_scalar`,
so the check must pass them as *dimensionless* Quantities (`Quantity(v, "")`,
mm^2 implied). A `mm^2` unit is rejected by the units layer. The truth files
therefore store plain numbers and name the convention in `rule_units`.

LAYOUT: these cases live in `corpus/direct/select/rule/`, not at the top level
of `corpus/direct/select/`. `Test/direct_corpus_check.py` (owned elsewhere)
iterates *every* top-level case directory of select/ and executes each one as a
DIRECT.SELECT case, without filtering on the truth.json "operation" key; a
DIRECT.SELECT.RULE case placed at the top level would be run as the wrong
operation and crash that check. The subfamily directory keeps the two families
independent. Certified by `Test/direct_structure_corpus_check.py`.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/select/authoring/author_rule_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_FAMILY = Path(__file__).resolve().parents[1]      # corpus/direct/select
_ROOT = _FAMILY / "rule"                            # corpus/direct/select/rule


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _merge_index(path: Path, entries: list) -> None:
    """Add *entries* to an INDEX.json without removing anything already there.

    Existing entries keep their order and their fields; an entry whose "case"
    matches one of ours is replaced (re-authoring must be idempotent), and the
    rest are appended. Never truncates: the family INDEX.json is shared with
    other authoring scripts.
    """
    existing = []
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    mine = {e["case"]: e for e in entries}
    merged = [mine.pop(e["case"], e) for e in existing]
    merged += [e for e in entries if e["case"] in mine]
    _write(path, json.dumps(merged, indent=2, sort_keys=True) + "\n")


# (name, l, w, h, mode, description); l > w > h and pairwise distinct so the
# three face areas are distinct and an area band can isolate exactly one pair.
CASES = [
    ("rule_all_planes_31x23x17", 31, 23, 17, "planes",
     "surface_type=Plane matches all six faces of a box"),
    ("rule_area_band_44x28x19", 44, 28, 19, "area_band",
     "an area band isolates exactly the two l*h faces"),
    ("rule_no_cylinders_37x29x13", 37, 29, 13, "cylinders",
     "surface_type=Cylinder matches nothing on a box"),
]


def golden(l: int, w: int, h: int, mode: str):
    """Closed-form (matched count, matched area, rule dict, rule text)."""
    if mode == "planes":
        return (6, float(2 * (l * w + l * h + w * h)),
                {"surface_type": "Plane"},
                "a box has exactly 6 planar faces; their total area is the whole "
                "boundary 2*(l*w + l*h + w*h)")
    if mode == "area_band":
        a1, a2, a3 = float(w * h), float(l * h), float(l * w)
        return (2, 2.0 * a2,
                {"min_area": (a1 + a2) / 2.0, "max_area": (a2 + a3) / 2.0},
                "with l > w > h the three distinct face areas are w*h < l*h < l*w, "
                "each occurring twice; a band between the midpoints of consecutive "
                "distinct areas isolates exactly the two l*h faces, total area 2*l*h")
    if mode == "cylinders":
        return (0, 0.0,
                {"surface_type": "Cylinder"},
                "a box has no cylindrical faces, so the rule matches 0 faces of 0 area")
    raise ValueError(mode)


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print(f"Authoring {_ROOT} (DIRECT.SELECT.RULE)")
    print("=" * 72)

    for name, l, w, h, mode, description in CASES:
        count, area, rule, rule_text = golden(l, w, h, mode)
        case_dir = _ROOT / name
        rule_yaml = "".join(
            f"    {k}: {v}\n" for k, v in sorted(rule.items())
        )
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/select/authoring/author_rule_cases.py\n"
               "#\n"
               "# Goldens are box-face combinatorics in closed form, NOT read from\n"
               "# DIRECT.SELECT.RULE. min_area/max_area are mm^2 magnitudes passed\n"
               "# as dimensionless Quantities (the handler uses to_scalar).\n"
               "# Lives in the rule/ subfamily so it is not mistaken for a\n"
               "# DIRECT.SELECT case by consumers that do not filter on operation.\n"
               f"case_id: direct.select.rule.{name}\n"
               "operation: DIRECT.SELECT.RULE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + "  rule:\n" + rule_yaml
               + "  rule_units: min_area/max_area are mm^2 magnitudes, dimensionless Quantity\n"
               + "tolerance_basis:\n"
               "  derived_tol_rel: 1e-09\n"
               "  counts_are_exact: true\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  matched_faces: {count}\n"
               f"  matched_area: {{ value: {area}, unit: mm^2, tol_rel: 1e-09 }}\n"
               "  semantically_inert: true\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")
        truth = {
            "case_id": f"direct.select.rule.{name}",
            "operation": "DIRECT.SELECT.RULE",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "rule": rule,
            "rule_units": "min_area/max_area are mm^2 magnitudes; pass as Quantity(v, '')",
            "analytic": {
                "matched_faces": count,
                "matched_area_mm2": area,
                "rule": rule_text,
            },
            "expect": {"matched_faces": count, "total_faces": 6, "semantically_inert": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09, "counts_are_exact": True},
        }
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": f"rule/{name}", "operation": "DIRECT.SELECT.RULE",
                      "matched_faces": count, "matched_area_mm2": area})
        print(f"  {name:<30} matched={count} area={area}")

    _merge_index(_ROOT / "INDEX.json",
                 [dict(e, case=e["case"].split("/", 1)[1]) for e in index])
    _merge_index(_FAMILY / "INDEX.json", index)

    for name, *_ in CASES:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} select-rule cases into {_ROOT}"
          if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
