# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author more gapped/invalid geometry (WP-I1; artifact 5 §4 / §20.1).

The "Gapped and invalid geometry" reference class needs a dozen dirty inputs.
These complement corpus/prep/diagnose with shapes the check constructs
in-process and classifies through PREP.ANALYZE. The expected classification and
finding IDs are facts about the constructed shape, not readings of the
operation: each case states the topology it built and the §9.1 bar that
topology crosses, and `Test/prep_corpus_check.py` re-derives both from raw
kernel measurements before it trusts the diagnostic's answer.

Why these live here rather than in corpus/prep/diagnose: a diagnose case ships
a STEP file, and STEP is a *normalising* format. Two of the shapes below do not
survive it --

  * `invalid_solid` is a `Part.Solid` built over an open shell. It fails
    `isValid()` deterministically in memory, which is what makes it the first
    authorable `GEOM.INVALID_SHAPE` case; write it to STEP and the translator
    hands back a valid open shell, so a file-based case would assert a defect
    its own input no longer carries.
  * `coincident_boxes` is a compound of two *overlapping* solids. STEP keeps it,
    but the case pins both what is diagnosed (the overlap, IB-06) and what is
    not (coincident bodies), and that is clearer next to the shape than behind
    a file.

What this class still does NOT contain, on the record (§3.14):

  * Self-intersecting geometry. Not authorable from OCCT primitives.
  * Non-manifold topology. `Part.Shell` over three faces sharing an edge does
    not yield a 3-incidence edge -- OCCT rebuilds the shell with the edges
    duplicated (measured incidence histogram {1: 10, 2: 1}). Neither authorable
    nor detected.
  * Gaps, duplicate faces, duplicate edges/vertices, inconsistent tolerances.
    `diagnose.analyze` has no check for any of them, so a case would have
    nothing to assert. See the §9.1 audit.

Executed by Test/prep_corpus_check.py. Pure Python spec. Deterministic.

Run:  python corpus/prep/dirty/authoring/author_cases.py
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


#: Each case: the recipe the check builds, the classification and GEOM finding
#: IDs PREP.ANALYZE must report, and `construction` -- the raw-topology facts
#: the check verifies about the fixture *before* it believes the diagnostic.
#: `not_detected` is not decoration: it is the case's statement of which §9.1
#: conditions are present in the shape and absent from the report.
CASES = [
    {
        "name": "open_box_missing_top",
        "recipe": "open_shell",
        "description": "a box with its top face removed",
        "classification": "open_shell",
        "finding_ids": ["GEOM.FREE_EDGES", "GEOM.NO_SOLID"],
        "construction": {
            "faces": 5,
            "solids": 0,
            "free_edges": 4,
            "valid": True,
            "rule": "one face removed from a 6-face box shell leaves its 4 edges used once",
        },
    },
    {
        "name": "two_solid_compound",
        "recipe": "multiple_solids",
        "description": "a compound of two disjoint solids (analyzed as solid-bearing)",
        "classification": "solid",
        "finding_ids": ["GEOM.MULTIPLE_SOLIDS"],
        "construction": {
            "faces": 12,
            "solids": 2,
            "free_edges": 0,
            "valid": True,
            "volume_mm3": 11375.0,
            "rule": "20^3 + 15^3 = 8000 + 3375; the solids are disjoint so the sum is the union",
        },
    },
    {
        "name": "sliver_plate",
        "recipe": "sliver",
        "description": "a 10000:1 aspect plate that no §9.1 bar catches",
        "classification": "solid",
        # IB-03: caught now -- its edge faces exceed SLIVER_ASPECT and its
        # 0.01 mm edges are under 1e-4 of the 141 mm diagonal.
        "finding_ids": ["GEOM.SHORT_EDGES", "GEOM.SLIVER_FACES"],
        "construction": {
            "faces": 6,
            "solids": 1,
            "free_edges": 0,
            "valid": True,
            "volume_mm3": 100.0,
            "min_face_area_mm2": 1.0,
            "min_edge_mm": 0.01,
            "aspect_ratio": 10000.0,
            "rule": "100 x 100 x 0.01: V = 100 mm^3, smallest face 100 x 0.01 = 1 mm^2",
        },
        # The plate is 10000x longer than it is thick and is reported clean.
        # `diagnose.SLIVER_ASPECT = 1000.0` exists for exactly this shape and is
        # referenced by nothing in the module, so the shape-based half of §9.1's
        # "sliver faces" is unimplemented. The case asserts the empty report --
        # the honest one -- and names what is missing rather than pretending a
        # finding it does not get.
    },
    {
        "name": "tiny_model",
        "recipe": "tiny",
        "description": "an implausibly small solid (unit-review candidate)",
        "classification": "solid",
        "finding_ids": ["GEOM.ZERO_VOLUME"],
        "construction": {
            "faces": 6,
            "solids": 1,
            "free_edges": 0,
            "valid": True,
            "volume_mm3": 1e-06,
            "rule": "0.01^3 = 1e-6 mm^3, at the zero-volume bar (the test is <=)",
        },
        # Diagonal sqrt(3) x 0.01 = 0.0173 mm, above scale_sanity's 1e-3 bar, so
        # the shape is called zero-volume but NOT called a unit error. Both are
        # correct; the case records that they are separate checks.
        "not_detected": [
            "mixed unit or scale (the 0.0173 mm diagonal clears the 1e-3 mm bar)",
        ],
    },
    {
        "name": "invalid_solid_open_boundary",
        "recipe": "invalid_solid",
        "description": "a Part.Solid built over an open shell: the kernel calls it invalid",
        "classification": "invalid",
        "finding_ids": [
            "GEOM.FREE_EDGES",
            "GEOM.INVALID_SHAPE",
            "GEOM.OPEN_SHELL",
        ],
        "construction": {
            "faces": 5,
            "solids": 1,
            "free_edges": 4,
            "valid": False,
            "rule": (
                "a 46 x 34 x 28 box shell with the +Z face removed, promoted to a "
                "Solid: 1 solid whose boundary is open, so isValid() is False by "
                "construction"
            ),
        },
        # This is the case the FC5 ledger recorded as missing. It closes the
        # `GEOM.INVALID_SHAPE` half of "kernel-invalid ... not deterministically
        # authorable": promoting an open shell to a Solid is a deterministic,
        # primitive-only recipe that OCCT reports invalid every time. It does
        # NOT close the self-intersecting half, which remains unauthorable.
        "closes": "GEOM.INVALID_SHAPE (kernel-invalid solid), previously untested outside mocks",
    },
    {
        "name": "coincident_boxes_overlap",
        "recipe": "coincident_boxes",
        "description": "two overlapping solids: the interference is reported as GEOM.OVERLAP",
        "classification": "solid",
        # IB-06: PREP.ANALYZE now reports the interference, located.
        "finding_ids": ["GEOM.MULTIPLE_SOLIDS", "GEOM.OVERLAP"],
        "construction": {
            "faces": 12,
            "solids": 2,
            "free_edges": 0,
            "valid": True,
            "overlap_volume_mm3": 4320.0,
            "compound_volume_mm3": 25920.0,
            "union_volume_mm3": 21600.0,
            "rule": (
                "two 30 x 24 x 18 boxes offset 20 mm in x. Each is 12960 mm^3; the "
                "overlap is the 10 x 24 x 18 slab they share = 4320 mm^3. A compound "
                "sums its solids (25920) while the union is 25920 - 4320 = 21600, so "
                "the interference is measurable to the millimetre."
            ),
        },
        # §9.1 asks for "coincident bodies" and "interferences". The shape has a
        # 4320 mm^3 interference; `interference_findings` documents GEOM.OVERLAP
        # as "two bodies share volume", so the overlap is reported (BUG-198).
        # The compound's reported volume still double-counts the overlap. There
        # is no separate check for coincident (duplicated) bodies, so that
        # condition stays named as not detected.
        "not_detected": [
            "coincident bodies",
        ],
    },
]


def _yaml_block(key, value, indent="  "):
    if isinstance(value, list):
        return "%s%s: %s\n" % (indent, key, json.dumps(value))
    return "%s%s: %s\n" % (indent, key, json.dumps(value))


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/prep/dirty")
    print("=" * 72)
    for case in CASES:
        name = case["name"]
        case_dir = _ROOT / name
        expect = {
            "classification": case["classification"],
            "finding_ids": case["finding_ids"],
        }
        lines = [
            "# FoamCAD-authored (artifact 5 §4). Gapped/invalid class (§20.1).",
            "# Regenerate with:",
            "#   python corpus/prep/dirty/authoring/author_cases.py",
            "case_id: prep.dirty.%s" % name,
            "operation: PREP.ANALYZE",
            "geometry_class: any",
            "source: native",
            'description: "%s"' % case["description"].replace('"', "'"),
            "input:",
            "  recipe: %s" % case["recipe"],
            "expect:",
            "  classification: %s" % case["classification"],
            "  finding_ids: %s" % json.dumps(case["finding_ids"]),
        ]
        if case.get("not_detected"):
            lines.append("# §9.1 conditions present in this shape and NOT reported:")
            for item in case["not_detected"]:
                lines.append("#   - %s" % item)
        if case.get("closes"):
            lines.append("# closes: %s" % case["closes"])
        lines += ["determinism:", "  repeat: 3", "  identical: true", ""]
        _write(case_dir / "case.yaml", "\n".join(lines))

        truth = {
            "case_id": "prep.dirty.%s" % name,
            "operation": "PREP.ANALYZE",
            "recipe": case["recipe"],
            "derivation": (
                "constructed: the defect was put there; the check re-measures the "
                "construction from raw topology before believing the diagnostic"
            ),
            "authored_by": "corpus/prep/dirty/authoring/author_cases.py",
            "expect": expect,
            "construction": case["construction"],
        }
        if case.get("not_detected"):
            truth["not_detected"] = case["not_detected"]
        if case.get("closes"):
            truth["closes"] = case["closes"]
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")

        index.append({
            "case": name,
            "recipe": case["recipe"],
            "classification": case["classification"],
            "finding_ids": case["finding_ids"],
        })
        print("  %-30s %-16s -> %s %s"
              % (name, case["recipe"], case["classification"], case["finding_ids"]))

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for case in CASES:
        for a in (_ROOT / case["name"] / "case.yaml",
                  _ROOT / case["name"] / "expected" / "truth.json"):
            if not a.exists():
                failures.append(case["name"])
    print("AUTHORED %d dirty cases" % len(CASES) if not failures else "FAILED %s" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
