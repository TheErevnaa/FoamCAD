# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the semantic corpus (Master Plan WP-I1; artifact 5 §4, §20.5).

Certifies the semantic-identity operations. Unlike the geometry classes, the
truth here is behavioural and construction-derived: on a box with six faces,
naming one of them leaves exactly five unassigned; a second region with the same
display name must be refused; an invalid export name must be refused; a stable
semantic ID must survive a display rename; two regions sharing a face must be
reported as one overlap. These counts and outcomes are fixed by construction,
not read from the operations.

Writes into the paths the matrix declares:
  corpus/semantic/naming    -> SEM.SURFACE.CREATE / ADD_MEMBER / SPLIT / MERGE
                               SEM.RENAME.* / BULK_RENAME
                               SEM.VOLUME.CREATE / VOLUME.CLASSIFY
  corpus/semantic/validate  -> SEM.FIND_UNASSIGNED / DETECT_OVERLAP / VALIDATE
  corpus/semantic/review    -> SEM.REVIEW.LIST / REVIEW.RESOLVE
  corpus/semantic/interface -> SEM.INTERFACE.CREATE

Where the product conservatively refuses, the refusal is the certified
behaviour, not an obstacle: a merge of conflicting roles (12.14), a review
resolution nobody asked for (12.15), and an agent reaching for advisory
auto-grouping (12.11, 15.5) are all authored as refusal cases.

SEM.AUTO_GROUP's confidence goldens and how they were derived
-------------------------------------------------------------
Grouping is the one operation here whose expectations include a *number*, so
the rule that produces it is written down before the cases and the cases are
read off the rule -- never off a run. The rule has two steps and no arithmetic:

  1. Base band, by signal. A grouping the model *stated* (a shared imported
     label, component, layer, or creating feature) is 0.85; FoamCAD is
     repeating what it was told. A grouping FoamCAD *inferred* is weaker:
     coplanarity is 0.60, and "same surface type and the same area" is 0.35,
     because equal size is a coincidence as often as it is a shared role.
  2. Demotion, one band, at most once. An inferred candidate whose members'
     outward normals do not all agree drops one band -- 0.35 becomes 0.15.
     Faces pointing different ways are as likely to be two boundaries as one:
     a duct's inlet and outlet share a surface type and an area and nothing
     else that matters. Stated candidates are never demoted; a wall region
     legitimately wraps a body.

  The bands are 0.85 / 0.60 / 0.35 / 0.15, and 0.15 is the floor.

Applied to the fixture -- a native box, 100 x 60 x 40 -- by hand:

  * Six planar faces, three opposite pairs. Their areas are the products of the
    box's own dimensions: 60x40 = 2400, 100x40 = 4000, 100x60 = 6000. So the
    surface-family signal yields exactly three candidates, of two faces each.
  * Each pair is an opposite pair, so its normals disagree. Base 0.35, demoted
    once: **every confidence in these cases is 0.15**, category "low". That is
    the honest answer for the pairing that would fold an inlet into its outlet,
    and it is derived from the rule above rather than observed.
  * A box has six *distinct* planes, so the coplanar signal produces six groups
    of one -- and a group of one is not a grouping. Coplanarity therefore
    proposes **nothing** on this fixture, which is a construction fact, not a
    missing feature.
  * A native box has no imported label, layer, component, or creating feature,
    so no stated signal fires. **No case here certifies the 0.85 band**; the
    fixture cannot produce it, and inventing a case that could would mean
    inventing provenance the corpus does not have. The band is exercised in
    Test/test_grouping.py instead, and recorded as uncertified-by-corpus here.
  * Naming the two 2400 faces first leaves four faces to consider, in two
    equal-area classes of two -- so two candidates, and the 2400 class is gone
    because one face is not a group. Which faces those are is located by
    measuring the box, never by trusting a Face index.

Pure Python (scenario specs). The scenarios are executed by
Test/semantic_corpus_check.py against a real box. Deterministic.

Run:  python corpus/semantic/authoring/author_cases.py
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


# (subdir, name, operation, scenario, expect, description)
CASES = [
    ("naming", "surface_region_created", "SEM.SURFACE.CREATE", "create_inlet",
     {"created": True, "has_sem_id": True},
     "naming one face creates a surface region with a stable ID"),
    ("naming", "semantic_id_survives_display_rename", "SEM.RENAME.DISPLAY", "id_stable_rename",
     {"sem_id_unchanged": True},
     "a display rename does not change the semantic ID (3.6, 12.2)"),
    ("naming", "duplicate_display_name_refused", "SEM.SURFACE.CREATE", "duplicate_name",
     {"second_refused": True, "table_unchanged": True},
     "a second region with an existing display name is refused (16.5)"),
    ("naming", "invalid_export_name_refused", "SEM.RENAME.EXPORT", "invalid_export",
     {"refused": True},
     "an invalid export name is refused (12.3)"),
    ("naming", "volume_region_created", "SEM.VOLUME.CREATE", "create_volume",
     {"created": True, "role": "fluid_volume"},
     "the solid can be named as a fluid volume"),
    # -- 12.4 add faces to a named surface --------------------------------
    ("naming", "add_member_extends_one_region", "SEM.SURFACE.ADD_MEMBER", "add_member",
     {"accepted": True, "region_count": 1, "sem_id_unchanged": True},
     "adding faces extends the existing name; one region before, one after (12.4)"),
    ("naming", "add_member_without_members_refused", "SEM.SURFACE.ADD_MEMBER", "add_no_members",
     {"refused": True, "member_count": 2},
     "an add of nothing is refused and the two-face patch is untouched"),
    # -- 12.14 split ------------------------------------------------------
    ("naming", "split_keeps_the_source_identity", "SEM.SURFACE.SPLIT", "split_component",
     {"source_id_survives": True, "new_region_created": True,
      "new_member_count": 2, "new_role": "wall", "region_count": 2},
     "splitting 2 of 4 faces out keeps the source ID and gives the new region "
     "exactly the 2 that moved, with the source's role (12.14)"),
    ("naming", "split_that_is_a_rename_refused", "SEM.SURFACE.SPLIT", "split_refused",
     {"every_face_refused": True, "non_member_refused": True,
      "region_count": 1, "member_count": 2},
     "moving every face, or a face the region never held, is refused (12.14)"),
    # -- 12.14 merge ------------------------------------------------------
    ("naming", "merge_of_matching_roles", "SEM.SURFACE.MERGE", "merge_matching",
     {"accepted": True, "source_retired": True, "target_id_survives": True,
      "region_count": 1},
     "two wall patches merge: two regions before, one after, target ID kept"),
    ("naming", "merge_of_conflicting_roles_refused", "SEM.SURFACE.MERGE", "merge_conflicting",
     {"refused": True, "region_count": 2, "target_member_count": 2,
      "source_member_count": 1, "source_role": "inlet"},
     "RECORDED LIMITATION, certified: conflicting source roles block automatic "
     "resolution (12.14); both regions survive exactly as built"),
    # -- 12.5 volume classification ---------------------------------------
    ("naming", "volume_classified_every_class", "SEM.VOLUME.CLASSIFY", "classify_cycle",
     {"every_class_applied": True, "final_role": "fluid_volume",
      "sem_id_unchanged": True, "region_count": 1},
     "fluid, solid, rotating and porous each apply in turn; the ID never moves (12.5)"),
    ("naming", "invalid_volume_class_refused", "SEM.VOLUME.CLASSIFY", "classify_refused",
     {"unknown_class_refused": True, "surface_role_refused": True,
      "surface_region_refused": True, "role_unchanged": "fluid_volume",
      "surface_role_unchanged": "inlet"},
     "an unknown class, a surface role on a volume, and a volume role on a "
     "surface are all refused, and no role moves (12.5, 20.4)"),
    ("naming", "reclassification_drops_a_stale_review", "SEM.VOLUME.CLASSIFY",
     "classify_drops_review",
     {"accepted": True, "review_state": "unreviewed", "warned": True,
      "role": "porous_volume"},
     "a review approved one physical claim, so reclassifying returns the "
     "region to unreviewed (12.15)"),
    # -- 12.12 bulk naming -------------------------------------------------
    ("naming", "bulk_prefix_and_suffix_exact", "SEM.BULK_RENAME", "bulk_affix",
     {"names": ["Case Inlet v2", "Case Outlet v2"], "renamed": 2, "unchanged": 0},
     "prefix and suffix produce both names to the character (12.12)"),
    ("naming", "bulk_find_and_replace_exact", "SEM.BULK_RENAME", "bulk_find_replace",
     {"names": ["Run Inlet", "Run Outlet"], "renamed": 2, "unchanged": 0,
      "no_match_renamed": 0, "no_match_unchanged": 2},
     "find/replace rewrites both names, and a find nobody matches rewrites "
     "none and says so (12.12)"),
    ("naming", "bulk_rename_keeps_exports_legal", "SEM.BULK_RENAME",
     "bulk_keeps_exports_legal",
     {"display_names": ["9 Inlet !", "9 Outlet !"],
      "exports_after": ["inlet", "outlet"], "exports_unchanged": True,
      "exports_valid": True, "exports_unique": True},
     "display names driven deliberately illegal for an exporter leave the "
     "export namespace unchanged, lower_snake_case, letter-initial and "
     "unique (12.3, 12.12)"),
    ("naming", "bulk_rename_refuses_a_locked_region", "SEM.BULK_RENAME", "bulk_locked",
     {"refused": True, "names": ["Inlet", "Outlet"]},
     "one locked region refuses the whole bulk edit; neither name moves (12.4)"),
    # -- 12.11 advisory grouping -------------------------------------------
    #
    # Certified by semantic_corpus_check.certify_auto_group, not by the shared
    # scenario runner: two of these need an agent actor and the box's measured
    # face areas, neither of which the shared fixture can supply.
    ("naming", "auto_group_proposes_without_committing", "SEM.AUTO_GROUP",
     "auto_group_proposes_only",
     {"committed": False, "refused": False, "requires_review": True,
      "region_count": 0, "evaluated": 6, "considered": 6, "advisory": True,
      "applied": False, "artifact_committed": False, "regions_created": 0,
      "every_group_unreviewed": True, "every_group_has_a_reason": True,
      "warned_nothing_created": True},
     "advisory grouping proposes and commits nothing: no region exists "
     "afterwards, the record says so in its own fields, every candidate is "
     "proposed unreviewed, and the result never reaches COMMITTED (12.11, "
     "15.5, 3.10)"),
    ("naming", "auto_group_of_a_box_is_honestly_ambiguous", "SEM.AUTO_GROUP",
     "auto_group_ambiguous_pairs",
     {"count": 3, "sizes": [2, 2, 2], "signals": ["surface_family"],
      "confidences": [0.15, 0.15, 0.15], "categories": ["low"],
      "all_demoted": True, "any_normals_agree": False, "coplanar_groups": 0,
      "group_areas": [2400.0, 4000.0, 6000.0], "members_equal_area": True},
     "the box's three opposite face pairs are the only grouping geometry "
     "offers, and each pair's normals disagree -- so the confidence rule "
     "demotes 0.35 to 0.15 and the proposal says 'low' rather than pretending "
     "to know (12.11, 20.4). Coplanarity proposes nothing: six faces, six "
     "distinct planes, six groups of one"),
    ("naming", "auto_group_leaves_named_faces_alone", "SEM.AUTO_GROUP",
     "auto_group_skips_named",
     {"considered": 4, "count": 2, "sizes": [2, 2],
      "group_areas": [4000.0, 6000.0], "named_faces_absent": True,
      "region_count": 1},
     "faces a user already named are excluded before any signal runs, so the "
     "2400 class drops to one face and stops being a group at all: 6-2=4 "
     "considered, two candidates left (11.1, 12.11)"),
    ("naming", "auto_group_refused_for_an_agent", "SEM.AUTO_GROUP",
     "auto_group_agent_refused",
     {"refused": True, "failed_before_running": True,
      "message_names_the_human": True, "no_artifact": True,
      "region_count": 0, "matrix_blocks_agent": True},
     "RECORDED LIMITATION, certified: an agent cannot reach advisory "
     "auto-grouping at all. The matrix row is human_review_required, so the "
     "command fails before it ever reaches RUNNING -- no candidates are "
     "computed, there is no artifact, and nothing is left behind (12.11, 15.5)"),
    ("validate", "unassigned_five_of_six", "SEM.FIND_UNASSIGNED", "one_named_face",
     {"unassigned_count": 5, "checked": True},
     "with one of six box faces named, five are unassigned"),
    ("validate", "overlap_detected_once", "SEM.DETECT_OVERLAP", "shared_face",
     {"overlap_count": 1},
     "two regions sharing a face are reported as one overlap"),
    # -- 12.16 publication gates as a query --------------------------------
    ("validate", "complete_partition_publishes", "SEM.VALIDATE", "validate_complete",
     {"publishable": True, "faces_examined": 6, "blocking": 0,
      "critical_unreviewed": 1},
     "six faces all assigned plus one fluid volume publishes, with exactly the "
     "one warning the construction guarantees: the inlet is unreviewed (12.16)"),
    ("validate", "undernamed_box_blocks", "SEM.VALIDATE", "validate_undernamed",
     {"publishable": False, "faces_examined": 6, "unassigned_findings": 4,
      "no_fluid_findings": 1, "blocking": 5},
     "2 of 6 faces named and no volume: 6-2=4 unassigned faces, 1 missing "
     "fluid volume, 5 blocking findings, no publication (12.16)"),
    ("validate", "overlapping_partition_blocks", "SEM.VALIDATE", "validate_overlap",
     {"publishable": False, "overlap_findings": 1, "unassigned_findings": 0,
      "blocking": 1},
     "one face claimed by two published patches is the single blocker: nothing "
     "is unassigned because the face is over-assigned (12.9, 12.16)"),
    ("validate", "empty_published_region_blocks", "SEM.VALIDATE",
     "validate_empty_region",
     {"publishable": False, "empty_findings": 1, "unassigned_findings": 0,
      "blocking": 1, "faces_examined": 6,
      "fires_without_a_membership_row": True},
     "a published region with no member entities is the single blocker: the "
     "six faces are all assigned elsewhere so nothing is unassigned, and the "
     "gate fires on a region that has no membership row at all -- the hole "
     "that made it silently unfireable (12.16, 20.5)"),
    ("validate", "duplicate_export_name_blocks", "SEM.VALIDATE",
     "validate_duplicate_export",
     {"publishable": False, "duplicate_findings": 1, "blocking": 1},
     "two published patches carrying one export name -- reached the way a "
     "reload reaches it, since the Facade refuses to create it -- is one "
     "blocking finding (12.3, 12.16)"),
    ("review", "clean_model_empty_queue", "SEM.REVIEW.LIST", "clean_review",
     {"queue_count": 0},
     "a fully-assigned, unedited model has an empty review queue"),
    # -- 12.15 review resolution -------------------------------------------
    ("review", "accept_clears_the_queue_and_nothing_else", "SEM.REVIEW.RESOLVE",
     "review_accept",
     {"queue_before": 1, "queue_after": 0, "accepted": True,
      "state": "reviewed_ok", "reviewer": "user", "note": "checked",
      "semantically_inert": True, "sem_id_unchanged": True, "publishable": True},
     "RECORDED LIMITATION, certified: accepting a doubted mapping clears the "
     "queue and unblocks publication and changes nothing else -- names, role, "
     "intent, membership, ID and table size are all compared before/after (12.15)"),
    ("review", "reject_releases_the_faces_and_blocks", "SEM.REVIEW.RESOLVE",
     "review_reject",
     {"state": "invalidated", "member_count": 0, "display_unchanged": True,
      "role_unchanged": True, "sem_id_unchanged": True, "publishable": False,
      "unresolved_review_findings": 1, "unassigned_findings": 1,
      "unassigned_count": 1},
     "a refused mapping must not keep publishing its faces: the inlet's one "
     "face is released, so exactly one of six is unassigned and publication "
     "blocks twice over; the name and ID are untouched (12.15, 12.16)"),
    ("review", "counterfeit_review_refused", "SEM.REVIEW.RESOLVE", "review_counterfeit",
     {"undoubted_refused": True, "third_decision_refused": True,
      "state": "pending_review"},
     "resolving a region nobody doubted, and a third decision, are both "
     "refused; the doubted region stays doubted (12.15)"),
    ("interface", "pair_two_surfaces", "SEM.INTERFACE.CREATE", "pair_surfaces",
     {"created": True},
     "two surface regions can be paired into an interface (12.6)"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/semantic")
    print("=" * 72)

    for subdir, name, op, scenario, expect, description in CASES:
        case_dir = _ROOT / subdir / name
        expect_yaml = "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Behavioural truth is fixed by\n"
               "# construction, NOT read from the operation under test.\n"
               f"case_id: semantic.{subdir}.{name}\n"
               f"operation: {op}\n"
               "geometry_class: any\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  fixture: box_100x60x40\n"
               f"  scenario: {scenario}\n"
               "expect:\n"
               + expect_yaml
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"semantic.{subdir}.{name}", "operation": op,
             "scenario": scenario, "expect": expect,
             "fixture": {"type": "box", "length": 100, "width": 60, "height": 40}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": f"{subdir}/{name}", "operation": op, "scenario": scenario})
        print(f"  {subdir}/{name:<38} {op}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for subdir, name, *_ in CASES:
        for a in (_ROOT / subdir / name / "case.yaml", _ROOT / subdir / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{subdir}/{name}: {a.name}")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} semantic cases into {_ROOT}" if not failures else f"FAILED {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
