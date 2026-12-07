# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the healing-governance corpus (Master Plan §9.3 and §10.3).

corpus/prep/{diagnose,dirty} certify §9.1 -- that a defect is *found*.
corpus/prep/{heal,defeature} certify §9.2 and §10.1-10.2 -- that a repair
*runs*. Neither certifies the thing those two sections exist to guarantee:

    §9.3  Each repair operation must record [ten things].
    §10.3 Automatic defeaturing must preview, allow per-feature inclusion or
          exclusion, estimate topology changes, identify affected named
          regions, create a reversible operation, and report failures
          individually rather than failing the complete batch without
          explanation.

A repair that happened and a repair that can be audited are different claims. A
record whose `max_deviation_mm` is absent, or whose `semantic_impacts` is an
empty list because nothing bothered to look, satisfies "an operation record was
emitted" and defeats the entire purpose of §9.3 -- which is that six months
later somebody can ask "what moved, by how much, and which named boundary did
it touch" and get an answer. So these cases assert the ten fields are *present
and populated*, on operations chosen so that every one of them has a non-empty
value that follows from the fixture's own arithmetic.

Two design rules, both learned the hard way elsewhere in this corpus:

  * **The fixture's holes are cut, not drilled through CAD.HOLE.** A hole cut
    by `Part.makeCylinder` based *below* the block presents a hole face whose
    axis is +Z, and `PREP.DEFEATURE.HOLE` fills it correctly: 7 faces -> 6, one
    solid, volume exactly l*w*h, deviation 0. The same hole made by CAD.HOLE
    presents an axis of -Z and the fill silently misfires (see the §10.1 note
    in Test/prep_corpus_check.py). These cases certify §9.3's *bookkeeping*, so
    they are built on the path where the geometry is known-good and the record
    is the only thing under test.
  * **Every golden is closed-form.** Volumes are l*w*h minus pi/4 d^2 h per
    hole; face counts are counted off the construction (a box is 6; a through
    hole adds 1; a seam splits 4 of them); the deviation golden is 0 because
    the operations chosen are structural, and "0" is a stronger assertion than
    any positive number -- it is the one value a broken deviation metric
    cannot accidentally produce.

Pure Python spec: the check builds the geometry from these numbers. Nothing
here imports FoamCAD, and nothing is measured from the operation under test.

Run:  python corpus/prep/govern/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: §9.3's list, verbatim, as the keys an OperationRecord must carry. The check
#: reads this from the case rather than restating it, so the requirement lives
#: in the corpus and a check that quietly stopped asserting one of them would
#: have to delete it from a file somebody reviews.
NINE_THREE_FIELDS = [
    {"requirement": "Input revision", "field": "input_revision"},
    {"requirement": "Selected bodies or entities", "field": "entities"},
    {"requirement": "Repair policy", "field": "tolerance.policy"},
    {"requirement": "Working tolerance", "field": "tolerance.working_mm"},
    {"requirement": "Maximum tolerance", "field": "tolerance.maximum_mm"},
    {"requirement": "Changed entity count", "field": "changed_entity_count"},
    {"requirement": "Maximum reported deviation", "field": "max_deviation_mm"},
    {"requirement": "Topology changes", "field": "topology"},
    {"requirement": "Created entities", "field": "created"},
    {"requirement": "Deleted entities", "field": "deleted"},
    {"requirement": "Named-region impacts", "field": "semantic_impacts"},
    {"requirement": "Validation result", "field": "validation"},
]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _bore(diameter, height):
    """Closed-form volume of one through bore."""
    return math.pi / 4.0 * diameter * diameter * height


# --------------------------------------------------------------- the cases


def record_remove_small_seam():
    """§9.3 on PREP.REMOVE_SMALL, where the deviation golden is exactly zero.

    Fixture: a 52 x 26 x 14 block built as two boxes fused at x = 19. The fuse
    leaves the seam standing: the four faces that span x (both y-faces, both
    z-faces) are each split in two, while the two x-caps are not, so the block
    has 4 x 2 + 2 = 10 faces where a box has 6.

    Face areas follow from the split:

        x-caps          26 x 14 = 364    (2 faces)
        y-faces  19 x 14 = 266, 33 x 14 = 462   (2 each)
        z-faces  19 x 26 = 494, 33 x 26 = 858   (2 each)

    A threshold of 400 mm^2 therefore selects exactly four faces -- the two
    364s and the two 266s -- and the next face up is 462, so the count is not
    sitting on a boundary. `removeSplitter` merges the seam away, leaving the 6
    faces of the original block.

    The volume is 52 x 26 x 14 = 18928 mm^3 before and after, because merging
    coplanar faces is structural. That makes `max_deviation_mm == 0.0` a golden
    rather than an observation: material did not move, so anything else in that
    field is a defect.
    """
    length, width, height, seam = 52.0, 26.0, 14.0, 19.0
    volume = length * width * height
    return {
        "operation": "PREP.REMOVE_SMALL",
        "description": "a seamed block: the record must carry all ten §9.3 fields, "
                       "with a deviation of exactly zero",
        "fixture": {
            "kind": "seamed_block",
            "length": length,
            "width": width,
            "height": height,
            "seam_x": seam,
        },
        "params": {
            "min_area_mm2": 400.0,
            "policy": "declared_tolerance",
            # Working may not exceed the declared maximum (TI-E-012); the old
            # 0.01 over a 0.001 ceiling was a contradiction the policy now refuses.
            "working_tolerance_mm": 0.001,
            "maximum_tolerance_mm": 0.001,
        },
        "named_region": "Plate Wall",
        "analytic": {
            "volume_before_mm3": volume,
            "volume_after_mm3": volume,
            "faces_before": 10,
            "faces_after": 6,
            "faces_below_threshold": 4,
            "changed_entity_count": 4,
            "max_deviation_mm": 0.0,
            "rule": (
                "52 x 26 x 14 = 18928 mm^3, unchanged: merging coplanar faces moves "
                "no material. Faces 4x2+2 = 10 -> 6. Below 400 mm^2: 364, 364, 266, "
                "266 (the next is 462)."
            ),
        },
        "expect": {
            "lifecycle": "REQUIRES_REVIEW",
            "validation": "valid",
            "within_budget": True,
            "semantic_impacts_populated": True,
        },
        "certifies": "9.3",
    }


def record_defeature_hole_named_region():
    """§9.3 on PREP.DEFEATURE.HOLE, where `deleted` and `semantic_impacts` are
    both non-empty and the review gate fires.

    Fixture: a 64 x 38 x 22 block with one 9 mm through bore, cut by a cylinder
    based below the block so the bore face's axis is +Z.

        V_before = 64 x 38 x 22 - pi/4 x 9^2 x 22 = 53504 - 1399.5795...
                 = 52104.4205... mm^3
        V_after  = 53504 mm^3 exactly -- the block, restored
        faces    = 7 -> 6 (the bore wall is the seventh)

    §9.3's last clause is the point of the named region: "if a repair affects
    named geometry, semantic remapping must run before the operation can be
    committed as publishable." With a region registered on the target the
    Facade does not report COMMITTED -- it reports REQUIRES_REVIEW, and the
    case asserts that, because a repair that touched a named boundary and
    committed anyway would satisfy every field of the record and still break
    the rule the record exists to enforce.
    """
    length, width, height, diameter = 64.0, 38.0, 22.0, 9.0
    restored = length * width * height
    return {
        "operation": "PREP.DEFEATURE.HOLE",
        "description": "filling a bore under a named region: all ten §9.3 fields, "
                       "and the review gate §9.3's last clause requires",
        "fixture": {
            "kind": "drilled_block",
            "length": length,
            "width": width,
            "height": height,
            "holes": [{"diameter": diameter, "x": 32.0, "y": 19.0}],
        },
        "params": {
            "max_diameter_mm": 12.0,
            "policy": "declared_tolerance",
            "working_tolerance_mm": 0.01,
            # 12.0 mm, not 0.5. Filling this bore moves the wall by its radius,
            # 4.5 mm, and the budget has to admit that for the operation to
            # proceed. The old 0.5 was chosen while the deviation
            # misreported as 0.0, so it only looked sufficient; 9.3 wants the
            # consent to a real number to be explicit, which is what this is.
            "maximum_tolerance_mm": 12.0,
        },
        "named_region": "Duct Wall",
        "analytic": {
            "volume_before_mm3": restored - _bore(diameter, height),
            "volume_after_mm3": restored,
            "faces_before": 7,
            "faces_after": 6,
            "solids_after": 1,
            "deleted_count": 1,
            "changed_entity_count": 1,
            "max_deviation_mm": diameter / 2.0,
            "rule": (
                "64 x 38 x 22 = 53504 mm^3 restored; the bore removed "
                "pi/4 x 9^2 x 22 = 1399.5795... mm^3. A box is 6 faces and a through "
                "bore adds its wall, so 7 -> 6. Filling a void adds material inside "
                "the original boundary, so NO VERTEX MOVES -- which is exactly why "
                "the reported deviation is how far the changed material reaches from "
                "the original faces -- the bore radius d/2 -- rather than the vertex "
                "distance of 0 that would read as though nothing had happened (3.8)."
            ),
        },
        "expect": {
            "lifecycle": "REQUIRES_REVIEW",
            "validation": "valid",
            "within_budget": True,
            "semantic_impacts_populated": True,
        },
        "certifies": "9.3",
    }


def rule_preview_exclude_larger_hole():
    """§10.3: preview the affected features, exclude one, process the rest.

    Fixture: an 84 x 52 x 17 panel with two through bores, 5 mm at (21, 26) and
    7 mm at (63, 26).

        V_before = 84 x 52 x 17 - pi/4 x (5^2 + 7^2) x 17
                 = 74256 - 988.0308... = 73267.9691... mm^3

    The workflow §10.3 describes, in the two commands that implement it:

      1. `PREP.DEFEATURE.RULE` in DRY_RUN emits a `defeature_plan` -- the
         preview. It lists both bores against the rule that matched them.
      2. The operator excludes one. The exclusion is by *predicate* (keep the
         larger radius), never by index: which face number a bore carries is
         the kernel's business and changes without warning.
      3. `PREP.DEFEATURE.HOLE` runs on the surviving selection.

        V_after = 84 x 52 x 17 - pi/4 x 7^2 x 17 = 73601.7633... mm^3

    Both halves are asserted. The included bore is gone -- no cylindrical face
    of radius 2.5 survives -- and the excluded bore is still there, radius 3.5,
    found by predicate. A volume check alone cannot tell those apart from a
    block that simply shrank.
    """
    length, width, height = 84.0, 52.0, 17.0
    holes = [
        {"diameter": 5.0, "x": 21.0, "y": 26.0},
        {"diameter": 7.0, "x": 63.0, "y": 26.0},
    ]
    drilled = length * width * height - sum(_bore(h["diameter"], height) for h in holes)
    return {
        "operation": "PREP.DEFEATURE.RULE",
        "description": "preview by rule, exclude the larger bore by predicate, "
                       "fill the rest (§10.3 per-feature inclusion)",
        "fixture": {
            "kind": "drilled_block",
            "length": length,
            "width": width,
            "height": height,
            "holes": holes,
        },
        "params": {"max_hole_diameter_mm": 10.0, "policy": "unbounded"},
        "analytic": {
            "volume_before_mm3": drilled,
            "volume_after_mm3": length * width * height - _bore(7.0, height),
            "faces_before": 8,
            "faces_after": 7,
            "preview_matched": 2,
            "included_diameter": 5.0,
            "excluded_diameter": 7.0,
            "surviving_radii": [3.5],
            "deleted_count": 1,
            "changed_entity_count": 1,
            "max_deviation_mm": 2.5,
            "rule": (
                "both bores are under the 10 mm threshold so the preview matches 2. "
                "The reported deviation is how far the fill reaches from the original "
                "faces, the bore radius 5/2; no vertex moves, so the "
                "vertex measure alone would report 0 (3.8). "
                "Filling only the 5 mm bore leaves 84 x 52 x 17 - pi/4 x 7^2 x 17 = "
                "73601.7633... mm^3 and a single cylindrical face of radius 3.5."
            ),
        },
        "expect": {"lifecycle": "COMMITTED", "validation": "valid"},
        "certifies": "10.3",
    }


def rule_mixed_batch_unfillable_face():
    """§10.3: "report failures individually rather than failing the complete
    batch without explanation" -- both halves, honestly.

    Fixture: a 70 x 46 x 15 plate with one 4 mm through bore. Face areas are
    fixed by the construction:

        x-caps    46 x 15 = 690      (2 faces)
        y-faces   70 x 15 = 1050     (2 faces)
        z-faces   70 x 46 - pi/4 x 4^2 = 3207.4336...  (2 faces)
        bore wall pi x 4 x 15 = 188.4955...            (1 face)

    Two rules are given at once:

        max_hole_diameter = 6 mm   -> matches the bore wall           (1 face)
        min_face_area     = 1200   -> matches 690, 690, 1050, 1050,
                                      and the 188.5 bore wall         (5 faces)

    The bore is fillable. The four planar faces are not -- a plug is only
    meaningful for a cylinder. So this is precisely the batch §10.3 legislates
    for, and the two halves come apart:

      * **Reported individually: yes.** The plan carries each rule separately,
        with its own threshold, match count and face list, and the refusal
        names the specific offending face *and its actual surface type* before
        restating what each rule matched. Nothing about the failure is
        anonymous.
      * **Others still processed: no.** `_fill_holes` fuses every selected plug
        in one pass and raises on the first face that is not a cylinder, so the
        fillable bore is not filled, nothing is created, and the target is
        returned untouched. The batch is atomic.

    The case WAS a pinned §10.3 non-conformance (the batch was atomic: one
    unsupported face refused it and the fillable bore was not filled).  The
    batch now falls back to one feature group at a time, so the bore is filled
    and what could not be removed is listed per rule in the result.  This case
    failed exactly as its previous docstring predicted and the expectation was
    updated here.  It stays as a REGRESSION case.
    """
    length, width, height, diameter = 70.0, 46.0, 15.0, 4.0
    return {
        "operation": "PREP.DEFEATURE.RULE",
        "description": "a mixed rule batch where one selected feature cannot be "
                       "processed (§10.3 individual failure reporting)",
        "fixture": {
            "kind": "drilled_block",
            "length": length,
            "width": width,
            "height": height,
            "holes": [{"diameter": diameter, "x": 35.0, "y": 23.0}],
        },
        "params": {
            "max_hole_diameter_mm": 6.0,
            "min_face_area_mm2": 1200.0,
            "policy": "unbounded",
        },
        "analytic": {
            "volume_before_mm3": length * width * height - _bore(diameter, height),
            "faces_before": 7,
            "hole_rule_matched": 1,
            "area_rule_matched": 5,
            "union_matched": 5,
            "rule": (
                "areas 690, 690, 1050, 1050, 3207.4336, 3207.4336 and a bore wall of "
                "pi x 4 x 15 = 188.4955. Under 1200: the four small planes plus the "
                "bore wall = 5. The bore is also the one face under the 6 mm diameter "
                "rule, so the union is 5, not 6."
            ),
        },
        "expect": {
            "lifecycle": "COMMITTED",
            "batch_refused": False,
            "created": 1,
            "target_unchanged": True,
            "failure_reported_individually": True,
            "failure_names_each_rule": True,
            "others_still_processed": True,
        },
        "certifies": "10.3",
    }


def defect_hole_plug_axis_sign():
    """§10.1 "Remove selected hole": a pinned non-conformance, isolated to one
    geometric variable.

    Two blocks, identical to the millimetre: 58 x 36 x 24 with one 8 mm through
    bore. The only difference is how the bore was made, and therefore which way
    the bore face's surface axis points.

      * cut by `Part.makeCylinder` based below the block  -> face axis +Z
      * drilled by `CAD.HOLE`                             -> face axis -Z,
        because CAD.HOLE places its tool at `origin - axis * depth/2` (depth =
        2 x the bounding diagonal) and `Part::Cut` reverses the resulting
        cylindrical face

    `PREP.DEFEATURE.HOLE` fills the first correctly and does not fill the second
    at all. `_plug_for` computes

        base = centre + axis.multiply(low)

    and `FoamApp.Vector.multiply` mutates in place, so `axis` becomes
    `axis * low`. With the -Z face, `low` is negative, the direction flips, and
    the plug is built on the far side of the block. The arithmetic is exact and
    the consequences are closed-form:

        centre_z = -D  (D = the bounding diagonal, from CAD.HOLE's overshoot)
        axis     = (0, 0, -1)
        low      = -(h + D),  high = -D,  height = h        (still correct)
        axis.multiply(low) = (0, 0, h + D)                  (SIGN FLIPPED)
        base     = (x, y, -D) + (0, 0, h + D) = (x, y, h)

    so the plug occupies z in [h, 2h]: a free-floating cylinder stacked on top
    of the part, of exactly the bore's volume. Hence:

      * the result's ZMax is 2h, not h;
      * the bore wall is still there -- a cylindrical face of radius 4 survives;
      * the result is a compound of 2 solids, not 1;
      * the recorded deviation is exactly h, which is the metric working
        correctly and being ignored;
      * **and the total volume equals l x w x h to the last bit**, because the
        misplaced plug displaces exactly what the bore removed.

    That last line is why this case exists. A volume golden alone -- which is
    what corpus/prep/defeature's hole cases assert -- cannot distinguish "the
    bore was filled" from "a cylinder of the bore's volume was left floating
    above the part". This case asserts the geometry, so the distinction is made
    somewhere.

    Pinned, not fixed: product code is out of scope here. When it is fixed,
    this case fails, which is the correct signal.
    """
    length, width, height, diameter = 58.0, 36.0, 24.0, 8.0
    restored = length * width * height
    return {
        "operation": "PREP.DEFEATURE.HOLE",
        "description": "the same bore, made two ways: one fills, one silently does not "
                       "(§10.1 non-conformance, pinned)",
        "fixture": {
            "kind": "paired_bore",
            "length": length,
            "width": width,
            "height": height,
            "holes": [{"diameter": diameter, "x": 29.0, "y": 18.0}],
        },
        "params": {"max_diameter_mm": 12.0, "policy": "unbounded"},
        "analytic": {
            "volume_before_mm3": restored - _bore(diameter, height),
            "volume_after_mm3": restored,
            "faces_before": 7,
            "bore_radius": diameter / 2.0,
            # Filling a bore MOVES MATERIAL, and 3.8 requires that to be
            # reported. The vertex-distance measure reads 0.0 for it -- the
            # plug adds no vertex outside the solid -- so the deviation is how
            # far the changed material reaches from the original faces: the
            # bore radius d/2, exact for the bore this case drills.
            "cut_below": {
                "faces_after": 6,
                "solids_after": 1,
                "surviving_radii": [],
                "max_deviation_mm": diameter / 2.0,
                "zmax_after": height,
            },
            # Both drilling directions now behave identically. This case was
            # authored to PIN the defect (a -Z bore left the hole in place and
            # stacked a plug at z in [24, 48]); the defect is fixed, so the
            # case now certifies the fix instead. It is kept as a REGRESSION
            # case precisely because the failure was invisible to a volume
            # check: the misplaced plug displaced exactly what the bore
            # removed, so V matched while nothing had been filled. The radii,
            # solid count and zmax below are what actually caught it.
            "drilled_by_cad_hole": {
                "solids_after": 1,
                "surviving_radii": [],
                "max_deviation_mm": diameter / 2.0,
                "zmax_after": height,
            },
            "rule": (
                "58 x 36 x 24 = 50112 mm^3; the bore removes pi/4 x 8^2 x 24 = "
                "1206.3715... mm^3. Both paths report 50112 mm^3 afterwards "
                "because the void is filled. Volume alone cannot distinguish a "
                "filled bore from a plug stacked outside the part -- both give "
                "l*w*h -- so surviving radii, solid count and zmax carry the "
                "assertion."
            ),
        },
        "expect": {"lifecycle": "COMMITTED", "hole_actually_removed": True},
        "certifies": "10.1",
        "regression_of": (
            "PREP.DEFEATURE.HOLE used to leave a bore whose face axis is -Z, which "
            "is every bore CAD.HOLE produces: _plug_for's `axis.multiply(low)` "
            "mutates the axis in place, and a negative `low` flipped the plug's "
            "direction so it was built outside the part. Total volume still equalled "
            "l*w*h, so a volume-only golden reported success on a part where nothing "
            "had been filled. Fixed by `axis * low`, which leaves `axis` alone"
        ),
    }


CASES = [
    ("record_remove_small_seam", record_remove_small_seam),
    ("record_defeature_hole_named_region", record_defeature_hole_named_region),
    ("rule_preview_exclude_larger_hole", rule_preview_exclude_larger_hole),
    ("rule_mixed_batch_unfillable_face", rule_mixed_batch_unfillable_face),
    ("defect_hole_plug_axis_sign", defect_hole_plug_axis_sign),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/prep/govern (§9.3 healing governance, §10.3 audit)")
    print("=" * 72)

    for name, builder in CASES:
        case = builder()
        case_dir = _ROOT / name
        truth = {
            "case_id": "prep.govern.%s" % name,
            "operation": case["operation"],
            "certifies": case["certifies"],
            "derivation": (
                "closed-form: every golden is arithmetic on the fixture's own "
                "dimensions, never a reading of the operation under test"
            ),
            "authored_by": "corpus/prep/govern/authoring/author_cases.py",
            "fixture": case["fixture"],
            "params": case["params"],
            "analytic": case["analytic"],
            "expect": case["expect"],
            "tolerance_basis": {"derived_tol_rel": 1e-09},
        }
        if case.get("named_region"):
            truth["named_region"] = case["named_region"]
        if case["certifies"] == "9.3":
            truth["required_fields"] = NINE_THREE_FIELDS
        if case.get("nonconformance"):
            truth["nonconformance"] = case["nonconformance"]

        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")

        lines = [
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:",
            "#   python corpus/prep/govern/authoring/author_cases.py",
            "case_id: prep.govern.%s" % name,
            "operation: %s" % case["operation"],
            "certifies: \"Master Plan §%s\"" % case["certifies"],
            "geometry_class: analytic_solid",
            "source: native",
            'description: "%s"' % case["description"].replace('"', "'"),
            "input:",
            "  units: mm",
            "  fixture: %s" % json.dumps(case["fixture"]),
            "params: %s" % json.dumps(case["params"]),
            "tolerance_basis:",
            "  derived_tol_rel: 1e-09",
            "expect: %s" % json.dumps(case["expect"]),
        ]
        if case.get("nonconformance"):
            lines.append("# NON-CONFORMANCE pinned by this case:")
            for chunk in case["nonconformance"].split(". "):
                if chunk.strip():
                    lines.append("#   %s" % chunk.strip().rstrip(".") + ".")
        lines += ["determinism:", "  repeat: 3", "  identical: true", ""]
        _write(case_dir / "case.yaml", "\n".join(lines))

        index.append({
            "case": name,
            "operation": case["operation"],
            "certifies": case["certifies"],
            "description": case["description"],
        })
        print("  %-38s %-22s §%s" % (name, case["operation"], case["certifies"]))

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, _builder in CASES:
        for artefact in (_ROOT / name / "case.yaml",
                         _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append("%s: %s was not written" % (name, artefact.name))

    print("\n" + "=" * 72)
    if failures:
        print("AUTHORING FAILED: %d" % len(failures))
        for failure in failures:
            print("  - %s" % failure)
    else:
        print("AUTHORED %d governance cases into %s" % (len(CASES), _ROOT))
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
