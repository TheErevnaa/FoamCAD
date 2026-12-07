# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the DIRECT.SPLIT.FACE and DIRECT.IMPRINT cases of the combine corpus
(WP-I1; artifact 5 §4).

DIRECT.SPLIT.FACE (7.5)
-----------------------
Slicing an l x w x h box with an unbounded plane at z = c (0 < c < h) in
"Standard" mode imprints the section onto the boundary and divides the solid:

    faces   6 -> 11   the four lateral faces each split in two (+4) and the
                      section itself is added (+1)
    solids  2         piece volumes l*w*c and l*w*(h-c), which sum to l*w*h
                      (a split adds no material and removes none)
    area    2*(l*w + l*h + w*h) + 2*(l*w)

    The area formula's second term is the trap: OCCT reports a compound's area
    as the sum of each closed solid's boundary, and the section face bounds
    *both* pieces, so it is counted twice. The whole expression stays pure
    arithmetic on the construction dimensions.

DIRECT.IMPRINT (7.5)
--------------------
Boolean fragments of a base box B and a tool box T partition B u T, so by
inclusion-exclusion the total volume is

    V = Vb + Vt - Vint

and each fragment volume is predicted individually. With the tool's x/y
footprint strictly inside the base's, the fragments are:

    B \\ T                                          (Vb - Vint)
    B n T                                          (Vint)
    the part of T below the base, if T starts below z = 0
    the part of T above the base, if T ends above z = h

so the fragment *count* is 2 plus the number of ends that stick out -- 4 for a
tool that passes clean through, 3 for a blind tool that pokes out one end. That
count and every fragment volume are closed-form, so an imprint that quietly
performed a Boolean would fail.

**All goldens are closed-form and construction-derived, never read from the
operation under test.**

LAYOUT: unlike select/, move/ and offset/, these cases sit at the *top level* of
corpus/direct/combine/. Every consumer of the combine family filters on the
truth.json "operation" key (`Test/direct_corpus_check.py` selects
DIRECT.COMBINE.{MERGE,SUBTRACT,INTERSECT} for its combine pass and
DIRECT.SPLIT.BODY for its split pass), so extra operations are ignored rather
than misexecuted. Certified by `Test/direct_structure_corpus_check.py`.

This script is the SOLE author of every DIRECT.SPLIT.FACE and DIRECT.IMPRINT
case in this directory. It previously shared them with author_split_face.py and
author_imprint.py, which emitted the same scenarios under an earlier truth.json
schema -- `base`/`tool` at the top level instead of `operands`,
`piece_volumes_mm3` instead of `fragment_volumes_mm3`, and no `analytic.solids`.
Two spellings of one fact meant the check had to guard every read, so those two
scripts were retired and their cases moved into the lists below unchanged.
Re-running this script alone now reproduces all eight cases byte-for-byte.

Companion to author_cases.py (merge/subtract/intersect) and author_split.py
(DIRECT.SPLIT.BODY). Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/combine/authoring/author_split_face_imprint.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]         # corpus/direct/combine


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _merge_index(path: Path, entries: list) -> None:
    """Add *entries* to an INDEX.json without removing anything already there.

    combine/INDEX.json is shared with author_cases.py; existing entries keep
    their order and fields, ours are updated in place or appended.
    """
    existing = []
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    mine = {e["case"]: e for e in entries}
    merged = [mine.pop(e["case"], e) for e in existing]
    merged += [e for e in entries if e["case"] in mine]
    _write(path, json.dumps(merged, indent=2, sort_keys=True) + "\n")


# (name, (l, w, h), cut_z, description); 0 < cut_z < h, dimensions pairwise
# distinct across cases and distinct from the SPLIT.BODY cases beside them.
SPLIT_FACE_CASES = [
    ("split_face_plane_36x26x16_at_z6", (36, 26, 16), 6,
     "imprint and divide a block with a plane one part-way up"),
    ("split_face_plane_22x18x14_at_z9", (22, 18, 14), 9,
     "imprint and divide a smaller block above mid-height"),
    # Carried over from the retired author_split_face.py, which emitted the same
    # scenarios under an older truth.json that omitted `analytic.solids`. The
    # dimensions and cut heights are unchanged, so the coverage is identical;
    # only the spelling of the golden moved onto this script's schema.
    ("split_face_44x28x16_at_z6", (44, 28, 16), 6, "slice a block at z=6"),
    ("split_face_36x22x12_at_z9", (36, 22, 12), 9, "slice a block at z=9"),
]

# (name, base(l, w, h), tool(l, w, h), tool position, description). The tool's
# x/y footprint lies strictly inside the base's, so the fragmentation is exactly
# the one described above.
IMPRINT_CASES = [
    ("imprint_through_34x26x18_by_12x8", (34, 26, 18), (12, 8, 50), (6, 7, -16),
     "imprint a tool that passes clean through the block"),
    ("imprint_blind_28x24x15_by_10x6", (28, 24, 15), (10, 6, 20), (9, 8, 5),
     "imprint a blind tool that pokes out only the top"),
    # Carried over from the retired author_imprint.py, which spelled the same
    # two pins with `base`/`tool` at the top level instead of `operands` and
    # called the fragment list `piece_volumes_mm3`. A pin protruding at BOTH
    # ends is the 4-fragment branch of the rule above, so keeping these two is
    # what stops that branch from resting on `imprint_through` alone.
    ("imprint_pin_42x26x14", (42, 26, 14), (8, 6, 30), (10, 9, -8),
     "8x6 pin through a 42x26x14 block, protruding both ends"),
    ("imprint_pin_34x24x10", (34, 24, 10), (6, 5, 24), (12, 8, -7),
     "6x5 pin through a 34x24x10 block, protruding both ends"),
]


def split_face_golden(l: int, w: int, h: int, c: int) -> dict:
    pieces = sorted([float(l * w * c), float(l * w * (h - c))])
    return {
        "faces_before": 6,
        "faces_after": 11,
        "solids": 2,
        "piece_volumes_mm3": pieces,
        "total_volume_mm3": float(l * w * h),
        "total_area_mm2": float(2 * (l * w + l * h + w * h) + 2 * (l * w)),
        "rule": "a plane at z=c takes a box from 6 faces to 11 (4 lateral splits "
                "+ 1 section) and yields 2 solids of l*w*c and l*w*(h-c) summing "
                "to l*w*h; OCCT sums each closed solid's boundary, so the section "
                "face is counted once per piece and the compound area is "
                "2*(l*w + l*h + w*h) + 2*(l*w)",
    }


def imprint_golden(base, tool, position) -> dict:
    bl, bw, bh = base
    tl, tw, th = tool
    tx, ty, tz = position
    if not (0 <= tx and tx + tl <= bl and 0 <= ty and ty + tw <= bw):
        raise ValueError("the tool footprint must lie inside the base footprint")

    overlap = min(bh, tz + th) - max(0, tz)
    if overlap <= 0:
        raise ValueError("the tool must intersect the base")

    v_base = float(bl * bw * bh)
    v_tool = float(tl * tw * th)
    v_int = float(tl * tw * overlap)

    fragments = [v_base - v_int, v_int]
    if tz < 0:
        fragments.append(float(tl * tw * (0 - tz)))
    if tz + th > bh:
        fragments.append(float(tl * tw * (tz + th - bh)))

    return {
        "base_volume_mm3": v_base,
        "tool_volume_mm3": v_tool,
        "intersection_volume_mm3": v_int,
        "fragment_volumes_mm3": sorted(fragments),
        "solids": len(fragments),
        "total_volume_mm3": v_base + v_tool - v_int,
        "rule": "inclusion-exclusion: V = Vb + Vt - Vint; with the tool footprint "
                "inside the base footprint the fragments are B\\T, B^T and one "
                "piece of T per end that protrudes, so solids = 2 + protruding ends",
    }


def _box_yaml(prefix: str, dims, position=None) -> str:
    text = "%s{ type: box, length: %d, width: %d, height: %d" % (prefix, dims[0], dims[1], dims[2])
    if position is not None:
        text += ", position: [%d, %d, %d]" % position
    return text + " }\n"


def main() -> int:
    failures = []
    index = []
    names = []
    print("=" * 72)
    print(f"Authoring {_ROOT} (DIRECT.SPLIT.FACE, DIRECT.IMPRINT)")
    print("=" * 72)

    for name, dims, cut_z, description in SPLIT_FACE_CASES:
        l, w, h = dims
        analytic = split_face_golden(l, w, h, cut_z)
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/combine/authoring/author_split_face_imprint.py\n"
               "#\n"
               "# Goldens are closed-form face/solid counts and volumes, NOT read\n"
               "# from DIRECT.SPLIT.FACE. The tool is an unbounded-in-practice\n"
               "# plane at z = cut_z, built large enough to cross the base.\n"
               f"case_id: direct.combine.{name}\n"
               "operation: DIRECT.SPLIT.FACE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               + _box_yaml("  base: ", dims)
               + f"  tool: {{ type: plane, normal: z, cut_z: {cut_z} }}\n"
               + "tolerance_basis:\n"
               "  derived_tol_rel: 1e-09\n"
               "  counts_are_exact: true\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  faces_before: {analytic['faces_before']}\n"
               f"  faces_after: {analytic['faces_after']}\n"
               f"  solids: {analytic['solids']}\n"
               f"  piece_volumes: {analytic['piece_volumes_mm3']}\n"
               f"  total_volume: {{ value: {analytic['total_volume_mm3']}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  total_area: {{ value: {analytic['total_area_mm2']}, unit: mm^2, tol_rel: 1e-09 }}\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"direct.combine.{name}", "operation": "DIRECT.SPLIT.FACE",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "cut_z": cut_z,
             "analytic": analytic,
             "expect": {"solids": analytic["solids"], "faces": analytic["faces_after"]},
             "tolerance_basis": {"derived_tol_rel": 1e-09, "counts_are_exact": True}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.SPLIT.FACE",
                      "volume_mm3": analytic["total_volume_mm3"],
                      "faces_after": analytic["faces_after"]})
        names.append(name)
        print(f"  {name:<34} 6->11 faces, pieces={analytic['piece_volumes_mm3']}")

    for name, base, tool, position, description in IMPRINT_CASES:
        analytic = imprint_golden(base, tool, position)
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/combine/authoring/author_split_face_imprint.py\n"
               "#\n"
               "# Goldens are inclusion-exclusion arithmetic on the construction\n"
               "# dimensions, NOT read from DIRECT.IMPRINT.\n"
               f"case_id: direct.combine.{name}\n"
               "operation: DIRECT.IMPRINT\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               + _box_yaml("  base: ", base)
               + _box_yaml("  tool: ", tool, position)
               + "tolerance_basis:\n"
               "  derived_tol_rel: 1e-09\n"
               "  counts_are_exact: true\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  solids: {analytic['solids']}\n"
               f"  fragment_volumes: {analytic['fragment_volumes_mm3']}\n"
               f"  total_volume: {{ value: {analytic['total_volume_mm3']}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "  edges_increase: true\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"direct.combine.{name}", "operation": "DIRECT.IMPRINT",
             "operands": {
                 "base": {"type": "box", "length": base[0], "width": base[1], "height": base[2]},
                 "tool": {"type": "box", "length": tool[0], "width": tool[1],
                          "height": tool[2], "position": list(position)}},
             "analytic": analytic,
             "expect": {"solids": analytic["solids"], "edges_increase": True},
             "tolerance_basis": {"derived_tol_rel": 1e-09, "counts_are_exact": True}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": "DIRECT.IMPRINT",
                      "volume_mm3": analytic["total_volume_mm3"],
                      "solids": analytic["solids"]})
        names.append(name)
        print(f"  {name:<34} {analytic['solids']} fragments={analytic['fragment_volumes_mm3']}")

    _merge_index(_ROOT / "INDEX.json", index)

    for name in names:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(names)} split-face/imprint cases into {_ROOT}"
          if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
