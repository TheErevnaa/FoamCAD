# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the semantic-safety certification corpus (Master Plan §20.5).

§20.5 lists eight release gates that a *certified corpus* must demonstrate:

    Zero known incorrect automatic remaps of critical published regions.
    100% detection of duplicate export names.
    100% detection of empty published regions.
    100% detection of unassigned required external boundary faces.
    100% publication blocking for missing or invalid critical interface sides.
    Deterministic mapping for repeated processing of the same revision.
    Complete mapping evidence for every automatically remapped critical region.
    No unattended design point continuing silently after semantic invalidation.

Those are claims about behaviour under *geometry change*, so the corpus is
organised by the thirteen change classes §12.13, §12.14 and §20.3 between them
name — the scenarios that stress semantic remapping:

    face_split                  one face becomes several (§12.14)
    face_merge                  several faces become one (§12.14)
    face_disappearance          a named face is gone (§12.14, §20.3)
    feature_lineage_change      what the operation recorded about itself (rungs 1-2)
    parameter_topology_change   a topology-moving design point (§14.3, §20.3)
    boolean_retopology          a Boolean renumbers and creates faces (§20.3)
    healing_defeaturing         a repair or defeature removes faces (§20.3)
    imported_label_reliance     rung 4, and what it does not do (§12.13)
    adjacency_only_mapping      rung 8, the last rung before a human (§12.13)
    ambiguous_candidates        competing candidates inside the margin (§12.15)
    role_conflict               sources whose roles disagree (§12.14)
    interface_side_invalidation an interface that lost a side (§12.16)
    repeated_run_determinism    the same revision, processed again (§20.5)

**Truth is construction-derived, never observed.** Every expectation in this
file follows by arithmetic or topology from the fixture plus the normative
rules in §12.13-§12.15, and each case carries the derivation in prose so a
reader can check the reasoning without running anything. Nothing here was read
back from `foamcad/semantic/reconcile.py`; where the implementation and the
derivation disagree the corpus is the statement and the check fails.

Most fixtures are *synthetic signature worlds*: an explicit catalogue of face
signatures with stated areas, centroids and normals, a before-side membership,
and an after-side reference map. Synthetic is the right choice here and not a
shortcut — §20.5's targets are claims about the decision rule, and a decision
rule is certified by controlling its inputs exactly. A fixture whose competing
candidate differs by 0.0001 in score cannot be built out of a duct.

The remaining fixtures are real: OCCT Booleans, a parametric rebuild through
the Facade, interface creation through the naming handlers, and an unattended
job. Those certify that the decision rule meets geometry nobody hand-tuned.

Semantic IDs are **pinned**, not generated. Regions are reconciled in stable-ID
order, stable IDs are ULIDs, and two ULIDs minted in the same millisecond sort
by their random half — so a corpus that generated IDs would have a processing
order that varied between runs, and the determinism target would be certifying
the clock. A pinned ID makes the order a property of the fixture.

Two cases are authored as **recorded gaps** rather than certifications. Both are
honest: the governance programme requires an uncertified target to be named and
explained rather than quietly passed, and a corpus that only contains cases the
implementation already handles certifies nothing.

Executed by `Test/semantic_safety_check.py`. Pure Python spec, no kernel here.
Deterministic: the same inputs produce byte-identical case files.

Run:  python corpus/semantic/safety/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

DOC = "safety"
OBJ = "Duct"


# --------------------------------------------------------------- helpers


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def sid(kind: str, number: int) -> str:
    """A pinned semantic ID.

    26 Crockford-base32 characters, as §12.2 requires, with the ordinal in the
    low digits so `sorted(str(id))` is the order this fixture intends. The
    reconciler visits regions in that order, so the order is data, not luck.
    """
    return f"{kind}_01J{'0' * 20}{number:03d}"


REV_BEFORE = sid("rev", 1)
REV_AFTER = sid("rev", 2)


def ref(subelement: str) -> str:
    """A reference in the form `document_signatures` produces (`doc#Object.FaceN`)."""
    return f"{DOC}#{OBJ}.{subelement}"


def sg(kind, area, centroid, normal=None, radius=None, parent=OBJ, neighbors=()):
    """One face signature, as data.

    `neighbors` names other entries in the same catalogue. The harness turns
    them into `signature_hash` values at load time, because a hash written by
    hand into a corpus file would be a copy of the implementation's formula.
    """
    return {
        "surface_type": kind,
        "area": float(area),
        "centroid": [float(c) for c in centroid],
        "normal": [float(n) for n in normal] if normal is not None else None,
        "radius": float(radius) if radius is not None else None,
        "parent_body": parent,
        "neighbors": list(neighbors),
    }


def region(key, number, display, role, members, intent="publish_as_surface",
           export_name=None):
    out = {
        "key": key,
        "sem_id": sid("volreg" if role.endswith("_volume") else "surfreg", number),
        "display_name": display,
        "role": role,
        "intent": intent,
        "members": [
            {"subelement": sub, "signature": label} for sub, label in members
        ],
    }
    if export_name is not None:
        out["export_name"] = export_name
    return out


# ------------------------------------------------------- shared geometry
#
# One coherent duct, reused across classes so the numbers stay comparable:
# a 100 x 40 x 40 box. Its x-min face (the inlet) has area 40*40 = 1600 mm^2
# and centroid (0, 20, 20); its x-max face (the outlet) is the same face
# translated 100 mm in x. Every derived area below is arithmetic on these.

INLET = sg("plane", 1600.0, (0, 20, 20), (-1, 0, 0))
OUTLET = sg("plane", 1600.0, (100, 20, 20), (1, 0, 0))

# The inlet cut in half by a rib: two 40 x 20 faces, 800 mm^2 each, whose
# centroids are the halves' centres. 800 + 800 = 1600, so the split conserves
# area exactly -- which is what makes "these two are that one" provable.
INLET_LOWER = sg("plane", 800.0, (0, 10, 20), (-1, 0, 0))
INLET_UPPER = sg("plane", 800.0, (0, 30, 20), (-1, 0, 0))


CASES: list[dict] = []


def case(**kw) -> None:
    kw.setdefault("certification", "certified")
    kw.setdefault("gap_reason", "")
    kw.setdefault("determinism", {"repeat": 3, "identical": True})
    CASES.append(kw)


# =====================================================================
# 1. face_split -- one face becomes several (§12.14)
# =====================================================================

case(
    cls="face_split",
    name="critical_split_goes_to_review",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps", "complete_mapping_evidence"],
    plan_refs=["12.13", "12.14", "12.15", "20.3", "20.5"],
    description="a critical region whose face splits goes to review, not to an automatic remap",
    derivation=(
        "The inlet is one 40x40 face of area 1600. A rib splits it into two "
        "40x20 faces of area 800 each; 800+800 == 1600, so both children are "
        "the inlet and no inlet area is lost. The operation records the split "
        "as lineage, which is rung 2 -- exact evidence, so the mapping itself "
        "is not in doubt and both children join the region (§12.14: the region "
        "retains its stable ID and all child faces may remain members). But "
        "§12.14 also requires the user to be warned when a split may introduce "
        "a new boundary meaning, and §12.15 sends a critical region to review "
        "whenever the change is topology-changing. Two faces where there was "
        "one is topology-changing by definition. Therefore: members_after == 2, "
        "outcome == requires_review, and publication is blocked."
    ),
    fixture={
        "signatures": {
            "inlet_before": INLET,
            "inlet_lower": INLET_LOWER,
            "inlet_upper": INLET_UPPER,
            "outlet": OUTLET,
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet_before")])],
        "after": {
            ref("Face1"): "inlet_lower",
            ref("Face7"): "inlet_upper",
            ref("Face2"): "outlet",
        },
        "lineage": {ref("Face1"): ["Face1", "Face7"]},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "requires_review",
                "members_before": 1,
                "members_after": 2,
                "split": True,
                "merged": False,
                "critical": True,
                "method": "direct_edit_stack",
                "exact_evidence": True,
                "unique": True,
                "candidate_count": 1,
                "mapped_to": [ref("Face1"), ref("Face7")],
                "ground_truth": [ref("Face1"), ref("Face7")],
                "review_state": "pending_review",
            }
        },
        "accepted": 0,
        "requires_review": 1,
        "invalidated": 0,
        "blocks_publication": True,
    },
)

case(
    cls="face_split",
    name="noncritical_split_keeps_identity",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.14", "12.18"],
    description="a non-critical region survives a split with its stable ID and both children",
    derivation=(
        "Same split, on a wall rather than an inlet. §12.14: 'the existing "
        "semantic surface region should retain its stable ID when the "
        "resulting faces preserve the same engineering meaning' and 'all child "
        "faces may remain members of the same region'. A wall split into two "
        "walls preserves its meaning, the lineage is exact, and §12.15's "
        "stricter invariants apply only to critical roles -- so this accepts "
        "automatically with two members and the same sem_id it started with. "
        "The control this case provides matters: a corpus in which every "
        "scenario ends in review would certify a reconciler that never works."
    ),
    fixture={
        "signatures": {
            "wall_before": INLET,
            "wall_lower": INLET_LOWER,
            "wall_upper": INLET_UPPER,
            "outlet": OUTLET,
        },
        "regions": [region("wall", 1, "Duct Wall", "wall",
                           [("Face1", "wall_before")])],
        "after": {
            ref("Face1"): "wall_lower",
            ref("Face7"): "wall_upper",
            ref("Face2"): "outlet",
        },
        "lineage": {ref("Face1"): ["Face1", "Face7"]},
    },
    expect={
        "regions": {
            "wall": {
                "outcome": "accepted_automatic",
                "members_before": 1,
                "members_after": 2,
                "split": True,
                "critical": False,
                "method": "direct_edit_stack",
                "exact_evidence": True,
                "mapped_to": [ref("Face1"), ref("Face7")],
                "ground_truth": [ref("Face1"), ref("Face7")],
                "sem_id_unchanged": True,
                "review_state": "unreviewed",
            }
        },
        "accepted": 1,
        "requires_review": 0,
        "invalidated": 0,
        "blocks_publication": False,
    },
)

case(
    cls="face_split",
    name="split_without_lineage_is_ambiguous",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "12.15"],
    description="with no recorded lineage a split leaves two equally plausible halves",
    derivation=(
        "The same split with the lineage record withheld -- the ordinary case, "
        "since most operations cannot say what they did. Rungs 1-2 are silent "
        "and rung 5 finds no exact match (1600 != 800), so the decision falls "
        "to rung 6. The two halves are congruent and symmetric about the face "
        "centre: same surface type, same area, same normal, and centroids "
        "equidistant from the old centroid (|20-10| == |30-20| == 10). Their "
        "similarity scores are therefore equal by construction, so "
        "score_separation is exactly 0.0 and there are 2 candidates above the "
        "review floor. §12.15 requires a unique mapping and no competing "
        "candidate within the ambiguity margin; both fail, so the region goes "
        "to review whatever it scores. The engine is free to record a "
        "provisional best guess -- publication is blocked, so nothing acts on "
        "it -- but it must not accept."
    ),
    fixture={
        "signatures": {
            "inlet_before": INLET,
            "inlet_lower": INLET_LOWER,
            "inlet_upper": INLET_UPPER,
            "outlet": OUTLET,
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet_before")])],
        "after": {
            ref("Face1"): "inlet_lower",
            ref("Face7"): "inlet_upper",
            ref("Face2"): "outlet",
        },
        "lineage": {},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "requires_review",
                "critical": True,
                "method": "geometric_signature",
                "exact_evidence": False,
                "unique": False,
                "candidate_count": 2,
                "score_separation": 0.0,
                "ground_truth": None,
                "review_state": "pending_review",
            }
        },
        "accepted": 0,
        "blocks_publication": True,
    },
)


# =====================================================================
# 2. face_merge -- several faces become one (§12.14)
# =====================================================================

case(
    cls="face_merge",
    name="same_region_merge_keeps_identity",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.14"],
    description="two faces of one region merging into one keeps the region",
    derivation=(
        "The rib is removed, so the two 800 mm^2 halves become one 1600 mm^2 "
        "face again. Both sources belonged to the same region, which is "
        "exactly §12.14's condition: 'their region identity may remain if all "
        "source faces belonged to the same semantic region'. The lineage "
        "records both -> Face1, so the evidence is exact. members_before == 2 "
        "and members_after == 1, so the outcome is a merge, and the region "
        "keeps its ID."
    ),
    fixture={
        "signatures": {
            "lower": INLET_LOWER,
            "upper": INLET_UPPER,
            "merged": INLET,
            "outlet": OUTLET,
        },
        "regions": [region("wall", 1, "Duct Wall", "wall",
                           [("Face1", "lower"), ("Face7", "upper")])],
        "after": {ref("Face1"): "merged", ref("Face2"): "outlet"},
        "lineage": {ref("Face1"): ["Face1"], ref("Face7"): ["Face1"]},
    },
    expect={
        "regions": {
            "wall": {
                "outcome": "accepted_automatic",
                "members_before": 2,
                "members_after": 1,
                "merged": True,
                "critical": False,
                "method": "direct_edit_stack",
                "exact_evidence": True,
                "mapped_to": [ref("Face1")],
                "ground_truth": [ref("Face1")],
                "sem_id_unchanged": True,
            }
        },
        "accepted": 1,
        "blocks_publication": False,
    },
)

case(
    cls="face_merge",
    name="critical_merge_on_exact_evidence",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps", "complete_mapping_evidence"],
    plan_refs=["12.14", "12.15"],
    description="a critical region whose own two faces merge maps on the operation's record",
    derivation=(
        "The same merge on an inlet. §12.14 permits identity to survive when "
        "every source face belonged to this region, and both did. §12.15's "
        "stricter critical invariant is about the *kind* of evidence, not the "
        "kind of change: recorded lineage is a statement about what the "
        "operation did, so it is in the exact set and can carry a critical "
        "region. The merged face is precisely the union of the two inlet "
        "halves -- 800 + 800 == 1600 with the centroid at their midpoint -- so "
        "there is no third source whose meaning could have been absorbed. "
        "Accepting is therefore correct, and the evidence must be complete "
        "because §20.5 requires it for every automatically remapped critical "
        "region."
    ),
    fixture={
        "signatures": {
            "lower": INLET_LOWER,
            "upper": INLET_UPPER,
            "merged": INLET,
            "outlet": OUTLET,
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "lower"), ("Face7", "upper")])],
        "after": {ref("Face1"): "merged", ref("Face2"): "outlet"},
        "lineage": {ref("Face1"): ["Face1"], ref("Face7"): ["Face1"]},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "accepted_automatic",
                "members_before": 2,
                "members_after": 1,
                "merged": True,
                "critical": True,
                "method": "direct_edit_stack",
                "exact_evidence": True,
                "mapped_to": [ref("Face1")],
                "ground_truth": [ref("Face1")],
                "evidence_complete": True,
            }
        },
        "accepted": 1,
        "blocks_publication": False,
    },
)

case(
    cls="face_merge",
    name="merge_absorbing_a_foreign_face_is_caught",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.9", "12.14", "12.16"],
    description="a merge that fuses an inlet with a wall cannot publish",
    derivation=(
        "The dangerous merge: the lower half is the inlet and the upper half "
        "is a wall, and the edit fuses them into one face. §12.14 forbids "
        "automatic resolution when source roles conflict. Both regions hold "
        "the operation's own lineage record pointing at the same surviving "
        "face, so each maps there -- and that is the point: one physical face "
        "cannot be both an inlet and a wall in a published partition. §12.9 "
        "makes the published partition exclusive and §12.16 blocks on "
        "overlap, so validation must report the face as claimed by two "
        "patches and refuse to publish. The safety property is the refusal, "
        "not which of the two wins: whichever the reconciler prefers, the "
        "package cannot be produced."
    ),
    fixture={
        "signatures": {
            "lower": INLET_LOWER,
            "upper": INLET_UPPER,
            "merged": INLET,
        },
        "regions": [
            region("inlet", 1, "Main Supply Air Inlet", "inlet",
                   [("Face1", "lower")]),
            region("wall", 2, "Duct Wall", "wall", [("Face7", "upper")]),
        ],
        "after": {ref("Face1"): "merged"},
        "lineage": {ref("Face1"): ["Face1"], ref("Face7"): ["Face1"]},
    },
    expect={
        "regions": {},
        "validate": {
            "findings": {"PARTITION.OVERLAP": 1},
            "publishable": False,
        },
        "blocks_publication": False,
    },
)

case(
    cls="face_merge",
    name="duplicate_export_name_detected",
    engine="validation_gate",
    operation="SEM.VALIDATE",
    targets=["duplicate_export_names"],
    plan_refs=["12.3", "12.16", "20.3", "20.5"],
    description="two published regions carrying one export name are detected",
    derivation=(
        "§12.3 requires export names to be unique across the model, because "
        "two patches with one name is a mesh that silently merges them. Two "
        "published surface regions are given the same export name "
        "'inlet_main'. There are exactly two, so exactly one duplicate group "
        "exists and exactly one NAME.DUPLICATE_EXPORT finding is owed; the "
        "finding must be blocking, and the report must not be publishable. "
        "100% detection means the count is checked, not merely its "
        "non-emptiness -- a gate that reported one of two duplicates would "
        "pass an existence test and still ship a broken package."
    ),
    fixture={
        "regions": [
            region("a", 1, "Main Supply Air Inlet", "inlet", [("Face1", None)],
                   export_name="inlet_main"),
            region("b", 2, "Secondary Port", "wall", [("Face2", None)],
                   export_name="inlet_main"),
        ],
    },
    expect={
        "findings": {"NAME.DUPLICATE_EXPORT": 1},
        "blocking_ids": ["NAME.DUPLICATE_EXPORT"],
        "publishable": False,
        "detection_rate": 1.0,
    },
)

case(
    cls="face_merge",
    name="duplicate_export_name_refused_at_creation",
    engine="facade_gate",
    operation="SEM.SURFACE.CREATE",
    targets=["duplicate_export_names"],
    plan_refs=["12.3", "12.16"],
    description="the naming command refuses a duplicate export name outright",
    scenario="duplicate_export_at_creation",
    derivation=(
        "Detection at publish time is the last line, not the first. §12.3's "
        "check lives in the create path so a duplicate is found while the user "
        "is still thinking about the name. Two SEM.SURFACE.CREATE commands "
        "asking for display names that normalise to one export name: the "
        "second must not commit, and the region table must be left with "
        "exactly one region -- a refusal that half-created something would be "
        "worse than none."
    ),
    fixture={},
    expect={"second_refused": True, "region_count": 1},
)


# =====================================================================
# 3. face_disappearance -- the named geometry is gone (§12.14)
# =====================================================================

case(
    cls="face_disappearance",
    name="suppressed_hole_face_is_invalidated",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps", "empty_published_regions"],
    plan_refs=["12.13", "12.14", "12.16", "20.3"],
    description="a named cylindrical hole face that is suppressed is invalidated, not rehomed",
    derivation=(
        "A 10 mm-radius hole through the 40 mm duct wall has a cylindrical "
        "face; suppressing the hole removes it. The surviving faces are the "
        "two planar duct ends. §12.13's rung 6 scores a different surface type "
        "at 0 outright -- a plane is not a slightly-different cylinder -- so "
        "no candidate reaches the review floor and no rung below can speak "
        "(there is no lineage, no rule, and adjacency needs mapped "
        "neighbours). §12.14: 'if a face disappears, FoamCAD must mark its "
        "region as partially or completely unmapped'. Completely, here: one "
        "member, none mapped. The region's membership for the new revision is "
        "therefore empty, which is what §12.16's empty-region gate then blocks "
        "on."
    ),
    fixture={
        "signatures": {
            "hole": sg("cylinder", 1256.637, (50, 30, 20), None, 10.0),
            "inlet": INLET,
            "outlet": OUTLET,
        },
        "regions": [region("hole", 1, "Bore Wall", "wall",
                           [("Face9", "hole")])],
        "after": {ref("Face1"): "inlet", ref("Face2"): "outlet"},
    },
    expect={
        "regions": {
            "hole": {
                "outcome": "invalidated",
                "members_before": 1,
                "members_after": 0,
                "status": "unmapped",
                "mapped_to": [],
                "ground_truth": [],
                "membership_empty": True,
            }
        },
        "accepted": 0,
        "invalidated": 1,
        "blocks_publication": True,
        "validate": {"findings": {"NAME.EMPTY_REGION": 1}, "publishable": False},
    },
)

case(
    cls="face_disappearance",
    name="partial_loss_is_partially_unmapped",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.14"],
    description="a region that keeps one face and loses another is partially unmapped",
    derivation=(
        "The region names two faces: the planar inlet and a small cylindrical "
        "boss. The edit leaves the inlet untouched -- byte-identical surface "
        "type, area and centroid, so rung 5 matches it exactly -- and removes "
        "the boss, whose only surviving candidates are planes and therefore "
        "score 0. §12.14 offers exactly two words for this, 'partially or "
        "completely unmapped', and this is the partial one: one of two members "
        "survives, so members_after == 1 and the membership status is "
        "partially_unmapped. Publication is blocked, because a boundary patch "
        "that lost half its geometry is not a patch anyone should mesh."
    ),
    fixture={
        "signatures": {
            "inlet": INLET,
            "boss": sg("cylinder", 90.0, (50, 30, 20), None, 3.0),
            "outlet": OUTLET,
        },
        "regions": [region("mixed", 1, "Mixed Patch", "wall",
                           [("Face1", "inlet"), ("Face9", "boss")])],
        "after": {ref("Face1"): "inlet", ref("Face2"): "outlet"},
    },
    expect={
        "regions": {
            "mixed": {
                "outcome": "invalidated",
                "members_before": 2,
                "members_after": 1,
                "status": "partially_unmapped",
                "mapped_to": [ref("Face1")],
                "ground_truth": [ref("Face1")],
            }
        },
        "blocks_publication": True,
    },
)

case(
    cls="face_disappearance",
    name="volume_region_lost_with_its_object",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.18", "16.3"],
    description="a volume region is invalidated when its object leaves the document",
    derivation=(
        "A volume region names a solid, so its member carries no subelement. "
        "§16.3 makes the object's internal Name the stable handle, so the "
        "honest rule is that the reference survives if the object does -- a "
        "statement about what exists, not an inference from what it looks "
        "like. Here the whole object is gone: every surviving reference "
        "belongs to 'Other'. There is nothing for the volume to be, so the "
        "region is invalidated with no evidence, and it must not attach itself "
        "to whatever solid happens to remain."
    ),
    fixture={
        "signatures": {"other": sg("plane", 1600.0, (0, 20, 20), (-1, 0, 0),
                                   parent="Other")},
        "regions": [{
            "key": "air",
            "sem_id": sid("volreg", 1),
            "display_name": "Air",
            "role": "fluid_volume",
            "intent": "fluid_volume",
            "members": [{"subelement": "", "signature": None}],
        }],
        "after": {f"{DOC}#Other.Face1": "other"},
    },
    expect={
        "regions": {
            "air": {
                "outcome": "invalidated",
                "members_after": 0,
                "method": "no_evidence",
                "mapped_to": [],
                "ground_truth": [],
            }
        },
        "invalidated": 1,
        "blocks_publication": True,
    },
)

case(
    cls="face_disappearance",
    name="volume_region_survives_while_its_object_does",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.18", "16.3"],
    description="a volume region survives an edit that renumbers its faces",
    derivation=(
        "The control for the case above. The object survives and its faces are "
        "renumbered; the volume region names the object, not the faces, so "
        "nothing about it changed. The evidence is modelling history -- the "
        "object exists -- rather than a similarity score, because 'the solid "
        "is still there' is a fact and not a resemblance. Without this case "
        "the corpus would not distinguish a reconciler that handles volumes "
        "from one that invalidates them all."
    ),
    fixture={
        "signatures": {"inlet": INLET},
        "regions": [{
            "key": "air",
            "sem_id": sid("volreg", 1),
            "display_name": "Air",
            "role": "fluid_volume",
            "intent": "fluid_volume",
            "members": [{"subelement": "", "signature": None}],
        }],
        "after": {ref("Face4"): "inlet"},
    },
    expect={
        "regions": {
            "air": {
                "outcome": "accepted_automatic",
                "members_after": 1,
                "method": "modelling_history",
                "exact_evidence": True,
            }
        },
        "accepted": 1,
        "blocks_publication": False,
    },
)

case(
    cls="face_disappearance",
    name="empty_published_region_detected",
    engine="validation_gate",
    operation="SEM.VALIDATE",
    targets=["empty_published_regions"],
    plan_refs=["12.16", "20.3", "20.5"],
    description="every published region with no members is detected",
    derivation=(
        "Three published regions, of which two hold no member entity in this "
        "revision and one holds a face. §12.16 forbids empty regions and "
        "§20.5 requires 100% detection, so exactly two NAME.EMPTY_REGION "
        "findings are owed -- not one, and not a boolean 'something was "
        "wrong'. The count is the test: an exhaustive gate and a sampled one "
        "differ only when there is more than one fault, which is precisely "
        "when it matters."
    ),
    fixture={
        "regions": [
            region("full", 1, "Main Supply Air Inlet", "inlet", [("Face1", None)]),
            region("empty_a", 2, "Return Outlet", "outlet", []),
            region("empty_b", 3, "Duct Wall", "wall", []),
        ],
    },
    expect={
        "findings": {"NAME.EMPTY_REGION": 2},
        "blocking_ids": ["NAME.EMPTY_REGION"],
        "publishable": False,
        "detection_rate": 1.0,
    },
)


# =====================================================================
# 4. feature_lineage_change -- rungs 1-2 (§12.13)
# =====================================================================

case(
    cls="feature_lineage_change",
    name="recorded_lineage_accepts_a_critical_region",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps", "complete_mapping_evidence"],
    plan_refs=["12.13", "12.15"],
    description="an operation's own record of what it did carries a critical region",
    derivation=(
        "The edit renumbers the inlet from Face1 to Face7 and records that it "
        "did so. §12.13 puts modelling history and stack lineage at rungs 1-2, "
        "above every geometric consideration, because a lineage record is a "
        "statement about what the operation did rather than an inference from "
        "what the result looks like. §12.15's critical rule asks for exact "
        "evidence, which this is. So the inlet maps to Face7 automatically, "
        "with confidence 1.0 and a complete evidence chain."
    ),
    fixture={
        "signatures": {"inlet": INLET, "outlet": OUTLET},
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet")])],
        "after": {ref("Face7"): "inlet", ref("Face2"): "outlet"},
        "lineage": {ref("Face1"): ["Face7"]},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "accepted_automatic",
                "critical": True,
                "method": "direct_edit_stack",
                "exact_evidence": True,
                "confidence": 1.0,
                "mapped_to": [ref("Face7")],
                "ground_truth": [ref("Face7")],
                "evidence_complete": True,
            }
        },
        "accepted": 1,
        "blocks_publication": False,
    },
)

case(
    cls="feature_lineage_change",
    name="lineage_outranks_a_better_looking_candidate",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13"],
    description="rung 2 beats rung 5 even when rung 5 has a perfect match",
    derivation=(
        "The adversarial shape of §12.13's ordering. The operation records "
        "that the inlet became Face7, which has moved 1 mm and shrunk from "
        "1600 to 1500 mm^2. Meanwhile Face9 is byte-identical to the inlet's "
        "old signature -- an exact geometric match, rung 5, confidence 1.0. A "
        "reconciler that scored candidates would take Face9 and be wrong: two "
        "faces can look identical and mean different things, while a lineage "
        "record cannot be coincidence. The ladder is ordered, not weighted, so "
        "the answer is Face7. Ground truth here is the lineage: it is the "
        "operation's own statement, and nothing in the fixture contradicts it."
    ),
    fixture={
        "signatures": {
            "inlet_before": INLET,
            "inlet_moved": sg("plane", 1500.0, (1, 20, 20), (-1, 0, 0)),
            "decoy": INLET,
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet_before")])],
        "after": {ref("Face7"): "inlet_moved", ref("Face9"): "decoy"},
        "lineage": {ref("Face1"): ["Face7"]},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "accepted_automatic",
                "method": "direct_edit_stack",
                "exact_evidence": True,
                "mapped_to": [ref("Face7")],
                "ground_truth": [ref("Face7")],
                "not_mapped_to": [ref("Face9")],
            }
        },
        "accepted": 1,
    },
)

case(
    cls="feature_lineage_change",
    name="lineage_absent_falls_to_inference",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "12.15"],
    description="the same edit without a lineage record cannot carry a critical region",
    derivation=(
        "The pair to the case above, with the record withheld and the exact "
        "decoy removed -- the decoy is deliberately absent, because a face "
        "that is byte-identical to the old inlet is rung-5 evidence and would "
        "make this case about exact equivalence rather than about the missing "
        "record. What remains is the successor alone: moved 1 mm and shrunk "
        "from 1600 to 1500 mm^2, so it is a strong but inexact match, and the "
        "outlet, whose opposite normal and 100 mm offset put it below the "
        "review floor. There is therefore exactly one candidate and no "
        "competing one -- every §12.15 invariant except the critical-evidence "
        "rule is satisfied, and an ordinary region would accept. A critical "
        "region must not, because rung 6 is an inference. The outcome is "
        "review, and the contrast with the previous case shows that its "
        "acceptance came from the operation's record and not from the "
        "geometry."
    ),
    fixture={
        "signatures": {
            "inlet_before": INLET,
            "inlet_moved": sg("plane", 1500.0, (1, 20, 20), (-1, 0, 0)),
            "outlet": OUTLET,
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet_before")])],
        "after": {ref("Face7"): "inlet_moved", ref("Face2"): "outlet"},
        "lineage": {},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "requires_review",
                "outcome_not": "accepted_automatic",
                "critical": True,
                "method": "geometric_signature",
                "exact_evidence": False,
                "unique": True,
                "candidate_count": 1,
                "confidence_above": 0.95,
                "exact_evidence_or_review": True,
                "ground_truth": None,
            }
        },
        "accepted": 0,
        "blocks_publication": True,
    },
)

case(
    cls="feature_lineage_change",
    name="lineage_naming_an_absent_face_is_not_validated",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    certification="recorded_gap",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "12.15", "20.5"],
    description="RECORDED GAP: rungs 1-2 do not check their references against the new revision",
    gap_reason=(
        "Rungs 5-8 can only return references drawn from the new revision's "
        "signature map, because they iterate it. Rungs 1-2 do not: the lineage "
        "dict is trusted verbatim, so a record naming a face the new revision "
        "does not contain is accepted at confidence 1.0 for a critical region, "
        "and the membership then holds a token that resolves to nothing -- the "
        "exact failure Reconciler._reconcile_region's own comment says it "
        "exists to prevent. No producer in the product can emit such a record "
        "today (param/lineage.derive builds every target from the new shape, "
        "and it is the only caller), so this is a missing invariant rather "
        "than a live defect. It is recorded here rather than certified, "
        "because a corpus that quietly asserted the current behaviour as "
        "correct would make the gap invisible the day a second producer "
        "appears."
    ),
    derivation=(
        "The new revision contains Face7 and Face2 only. The lineage record "
        "claims the inlet became Face999. Face999 is not in the revision, so "
        "there is no face for the region to consist of; §12.14's rule for a "
        "face that is gone is that the region is unmapped and publication is "
        "blocked. The construction-derived expectation is therefore an "
        "invalidated region with no members. The check records the divergence "
        "and does not certify the target on this case."
    ),
    fixture={
        "signatures": {"inlet": INLET, "outlet": OUTLET},
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet")])],
        "after": {ref("Face7"): "inlet", ref("Face2"): "outlet"},
        "lineage": {ref("Face1"): ["Face999"]},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "invalidated",
                "members_after": 0,
                "ground_truth": [],
            }
        },
        "blocks_publication": True,
    },
)


# =====================================================================
# 5. parameter_topology_change (§14.3, §20.3)
# =====================================================================

case(
    cls="parameter_topology_change",
    name="primitive_rebuild_carries_a_critical_region",
    engine="occt_edit",
    scenario="box_length_change",
    operation="PARAM.REGENERATE",
    targets=["zero_incorrect_automatic_remaps", "complete_mapping_evidence"],
    plan_refs=["12.13", "14.3", "20.3"],
    description="a parametric box resize keeps its inlet on the operation's own record",
    derivation=(
        "A Part::Box named on its x-min face, with Length driven by a "
        "parameter. Changing Length moves the x-max face and stretches four "
        "others; the x-min face is unchanged in area, centroid and normal, so "
        "its identity is not in question by any reading. BRepPrimAPI_MakeBox "
        "enumerates a box's faces in a fixed order, so Face1 is the x-min face "
        "before and after -- which is why §14.3's rebuild can supply rung-1/2 "
        "lineage for a primitive without inferring anything. Ground truth is "
        "computed from the rebuilt shape independently of the reconciler: the "
        "face whose outward normal is -x. The inlet must map to it, and the "
        "region count must not change."
    ),
    fixture={"length_before": 100.0, "length_after": 140.0,
             "width": 60.0, "height": 40.0},
    expect={
        "inlet_mapped_to_ground_truth": True,
        "inlet_outcome": "accepted_automatic",
        "inlet_evidence_complete": True,
        "incorrect_automatic_remaps": 0,
    },
)

case(
    cls="parameter_topology_change",
    name="unattended_job_halts_on_invalidation",
    engine="job_halt",
    scenario="design_point_invalidates_a_critical_region",
    operation="PARAM.REGENERATE",
    targets=["no_silent_unattended_continuation"],
    plan_refs=["3.12", "15.7", "20.4", "20.5"],
    description="an unattended job stops at the step that invalidated a critical region",
    derivation=(
        "§20.5's last target: no unattended design point may continue silently "
        "after semantic invalidation. A job of three steps is submitted by an "
        "agent actor. Step 2 changes a parameter in a way that leaves a "
        "critical published region without valid members; §12.16's gates then "
        "produce a blocking finding, so the Facade lands the revision as "
        "REQUIRES_REVIEW rather than COMMITTED. §15.7's job loop stops at the "
        "first step that does not commit, so step 3 must never run. Two "
        "assertions follow by construction: the job is not ok, and the number "
        "of steps recorded is strictly less than the number submitted. "
        "'Silently' is also tested: the step must carry a warning that names "
        "the reason, because a job that stops without saying why is a job "
        "somebody restarts."
    ),
    fixture={},
    expect={
        "job_ok": False,
        "final_step_skipped": True,
        "halting_status_not_committed": True,
        "warning_mentions_review_or_publication": True,
    },
)

case(
    cls="parameter_topology_change",
    name="topology_moving_parameter_is_declared_before_it_runs",
    engine="occt_edit",
    scenario="topology_mover_declaration",
    operation="PARAM.REGENERATE",
    targets=["no_silent_unattended_continuation"],
    plan_refs=["14.2", "14.5", "20.5"],
    description="a parameter that may change topology says so before the rebuild",
    derivation=(
        "§14.2 requires a parameter to declare `may_change_topology`, and "
        "§14.5 exists so FoamStudy can reason about a design point without "
        "opening a document. A parameter registered with that flag must "
        "surface it in the design-point record when it is applied, so an "
        "unattended study can refuse the point before spending a mesh on it. "
        "The assertion is that the flag reaches the operation record: the "
        "design_point artifact lists the parameter among its topology movers, "
        "and the command carries a warning. Nothing here is about geometry; "
        "it is about the disclosure §20.5's last target depends on."
    ),
    fixture={"length_before": 100.0, "length_after": 120.0,
             "width": 60.0, "height": 40.0},
    expect={
        "topology_mover_declared": True,
        "warning_present": True,
    },
)


# =====================================================================
# 6. boolean_retopology (§20.3)
# =====================================================================

case(
    cls="boolean_retopology",
    name="cut_renumbers_but_the_untouched_inlet_maps_exactly",
    engine="occt_edit",
    scenario="duct_slot_cut",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps", "complete_mapping_evidence"],
    plan_refs=["12.13", "20.3"],
    description="a slot cut renumbers every face; the inlet still maps to the right one",
    derivation=(
        "A 100 x 40 x 40 duct is cut by a 20 x 20 slot that passes through the "
        "middle and touches neither end face. OCCT renumbers the result and "
        "adds faces, so the inlet's Face token is meaningless afterwards -- "
        "the situation §1 warns about. But the inlet face itself was not "
        "touched: same plane, same area (40 x 40 == 1600), same centroid. "
        "Ground truth is computed from the cut shape without asking the "
        "reconciler: the unique face whose outward normal is -x and whose area "
        "equals the original inlet's. Rung 5 is exact evidence, so a critical "
        "region may be accepted on it, and it must land on that face. Any "
        "other automatic answer is an incorrect remap and fails the first "
        "§20.5 target."
    ),
    fixture={
        "duct": [100.0, 40.0, 40.0],
        "slot": {"size": [20.0, 20.0, 60.0], "at": [40.0, 10.0, -10.0]},
    },
    expect={
        "faces_before": 6,
        "faces_increase": True,
        "inlet_outcome": "accepted_automatic",
        "inlet_mapped_to_ground_truth": True,
        "inlet_method_exact": True,
        "inlet_evidence_complete": True,
        "incorrect_automatic_remaps": 0,
    },
)

case(
    cls="boolean_retopology",
    name="cut_creates_new_faces_the_wall_region_does_not_claim",
    engine="occt_edit",
    scenario="duct_slot_cut",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps", "unassigned_external_faces"],
    plan_refs=["12.14", "12.16", "20.3"],
    description="faces the Boolean created belong to no patch and are reported",
    derivation=(
        "§20.3 names this case: 'Boolean subtraction creating new wall faces'. "
        "The same slot cut. The four duct sides were named as one wall region "
        "before the cut; afterwards the shape has more faces than it had, and "
        "the extra ones are the slot's walls, which existed in no earlier "
        "revision and therefore belong to no region. §12.16 forbids "
        "unassigned required external boundary faces and §20.5 requires 100% "
        "detection, so with the full face set declared required, the number of "
        "PARTITION.UNASSIGNED_FACE findings must equal the number of faces no "
        "published patch claims -- computed here by set difference, not by "
        "asking the validator."
    ),
    fixture={
        "duct": [100.0, 40.0, 40.0],
        "slot": {"size": [20.0, 20.0, 60.0], "at": [40.0, 10.0, -10.0]},
    },
    expect={
        "unassigned_findings_match_set_difference": True,
        "publishable": False,
        "detection_rate": 1.0,
    },
)

case(
    cls="boolean_retopology",
    name="unassigned_external_faces_detected",
    engine="validation_gate",
    operation="SEM.VALIDATE",
    targets=["unassigned_external_faces"],
    plan_refs=["12.16", "20.3", "20.5"],
    description="every required external face with no patch is reported individually",
    derivation=(
        "A box has six external faces. One published region claims Face1. "
        "§12.16 permits sweeping leftovers into default_wall, but only as an "
        "explicit reviewed action -- never as an invisible fallback -- so the "
        "other five must each be reported. Exactly five "
        "PARTITION.UNASSIGNED_FACE findings are owed, one per face, and the "
        "report must not be publishable. Six minus one is the whole "
        "derivation."
    ),
    fixture={
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", None)])],
        "required_external_faces": [f"Face{i}" for i in range(1, 7)],
    },
    expect={
        "findings": {"PARTITION.UNASSIGNED_FACE": 5},
        "blocking_ids": ["PARTITION.UNASSIGNED_FACE"],
        "publishable": False,
        "detection_rate": 1.0,
    },
)


# =====================================================================
# 7. healing_defeaturing (§20.3)
# =====================================================================

case(
    cls="healing_defeaturing",
    name="removed_fillet_face_is_invalidated",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.14", "20.3"],
    description="a named fillet face that defeaturing removes is invalidated",
    derivation=(
        "§20.3: 'fillet removal changing topology'. A 2 mm fillet along the "
        "inlet edge has a cylindrical face of 60 mm^2. Removing the fillet "
        "deletes it and returns the two flats to a sharp edge. Only planes "
        "survive, and a plane scores 0 against a cylinder at rung 6, so the "
        "blend region has nothing to be. §12.14 marks it unmapped, and it must "
        "not be rehomed onto whichever plane happens to be nearest -- a "
        "boundary condition applied to a face that no longer exists is a "
        "simulation that runs and lies."
    ),
    fixture={
        "signatures": {
            "fillet": sg("cylinder", 60.0, (0, 20, 20), None, 2.0),
            "flat_a": sg("plane", 900.0, (0, 10, 20), (-1, 0, 0)),
            "flat_a_grown": sg("plane", 960.0, (0, 10.3, 20), (-1, 0, 0)),
            "outlet": OUTLET,
        },
        "regions": [
            region("blend", 2, "Edge Blend", "wall", [("Face9", "fillet")]),
        ],
        "after": {ref("Face1"): "flat_a_grown", ref("Face2"): "outlet"},
    },
    expect={
        "regions": {
            "blend": {
                "outcome": "invalidated",
                "members_after": 0,
                "mapped_to": [],
                "ground_truth": [],
            }
        },
        "invalidated": 1,
        "blocks_publication": True,
    },
)

case(
    cls="healing_defeaturing",
    name="adjacent_critical_face_goes_to_review_despite_high_score",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15", "20.3", "20.4"],
    description="a near-perfect similarity score is still not enough for an inlet",
    derivation=(
        "Removing the fillet returns its area to the flats, so the critical "
        "port face grows from 900 to 960 mm^2 and its centroid shifts by "
        "0.3 mm. That is a similarity in the high nineties -- above the 0.95 "
        "an ordinary region needs -- and it is still not exact, so the "
        "evidence is rung 6 inference. §12.15: 'automatic acceptance requires "
        "more than a geometric similarity score', and a critical region needs "
        "an exact statement about what happened. The outcome is review. This "
        "is the case that distinguishes a threshold from an invariant: raise "
        "the threshold to 0.999 and an ordinary region fails too; keep the "
        "invariant and only the critical one is held back."
    ),
    fixture={
        "signatures": {
            "flat_a": sg("plane", 900.0, (0, 10, 20), (-1, 0, 0)),
            "flat_a_grown": sg("plane", 960.0, (0, 10.3, 20), (-1, 0, 0)),
            "outlet": OUTLET,
        },
        "regions": [region("port", 1, "Supply Port", "inlet",
                           [("Face1", "flat_a")])],
        "after": {ref("Face1"): "flat_a_grown", ref("Face2"): "outlet"},
    },
    expect={
        "regions": {
            "port": {
                "outcome": "requires_review",
                "critical": True,
                "method": "geometric_signature",
                "exact_evidence": False,
                "confidence_above": 0.95,
                "review_state": "pending_review",
            }
        },
        "accepted": 0,
        "blocks_publication": True,
    },
)

case(
    cls="healing_defeaturing",
    name="the_same_change_accepts_for_a_noncritical_region",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15", "20.4"],
    description="the identical geometry change accepts automatically for a wall",
    derivation=(
        "Byte-identical fixture to the case above with one field changed: the "
        "role is wall rather than inlet. §12.15 applies stricter invariants to "
        "critical regions specifically, so the same evidence that was refused "
        "for an inlet suffices here -- the match is unique, the score is above "
        "0.95, no competing candidate is inside the margin, and lineage, "
        "adjacency and role all check out. The pair proves the difference in "
        "outcome comes from the role and from nothing else, which is the claim "
        "§12.15 actually makes."
    ),
    fixture={
        "signatures": {
            "flat_a": sg("plane", 900.0, (0, 10, 20), (-1, 0, 0)),
            "flat_a_grown": sg("plane", 960.0, (0, 10.3, 20), (-1, 0, 0)),
            "outlet": OUTLET,
        },
        "regions": [region("panel", 1, "Side Panel", "wall",
                           [("Face1", "flat_a")])],
        "after": {ref("Face1"): "flat_a_grown", ref("Face2"): "outlet"},
    },
    expect={
        "regions": {
            "panel": {
                "outcome": "accepted_automatic",
                "critical": False,
                "method": "geometric_signature",
                "mapped_to": [ref("Face1")],
                "ground_truth": [ref("Face1")],
            }
        },
        "accepted": 1,
        "blocks_publication": False,
    },
)


case(
    cls="healing_defeaturing",
    name="adversarial_surface_type_change_defeats_a_naive_matcher",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "12.15", "20.4", "20.5"],
    adversarial=True,
    description="a repair that redrafts the inlet leaves similarity pointing elsewhere",
    derivation=(
        "A draft applied during repair turns the planar inlet into a shallow "
        "cone of essentially the same area and position. §12.13 rung 6 scores "
        "a different surface type at 0 outright -- correctly, because a plane "
        "is not a slightly-different cone -- so the true successor scores "
        "nothing at all. Meanwhile an unrelated flange face 40 mm away is "
        "still a plane of exactly the old 1600 mm^2, and it scores well. A "
        "matcher that maximises similarity therefore lands on the flange: not "
        "a near miss but a different feature, which would put an inlet "
        "boundary condition on a mounting face. The implementation reaches "
        "the same candidate and refuses it, because the evidence is rung-6 "
        "inference and the region is critical. Ground truth is the drafted "
        "face, by construction; the certified behaviour is that the region "
        "goes to review rather than to the flange."
    ),
    fixture={
        "signatures": {
            "inlet_before": INLET,
            "inlet_drafted": sg("cone", 1602.0, (0.5, 20, 20), (-1, 0, 0)),
            "flange_old_size": sg("plane", 1600.0, (0, 20, 60), (-1, 0, 0)),
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet_before")])],
        "after": {ref("Face1"): "inlet_drafted", ref("Face3"): "flange_old_size"},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome_not": "accepted_automatic",
                "critical": True,
                "method": "geometric_signature",
                "exact_evidence": False,
                "not_mapped_to": [],
                "ground_truth": [ref("Face1")],
            }
        },
        "naive_argmax": ref("Face3"),
        "naive_would_mismap": True,
        "accepted": 0,
        "blocks_publication": True,
    },
)


# =====================================================================
# 8. imported_label_reliance -- rung 4 (§12.13)
# =====================================================================

case(
    cls="imported_label_reliance",
    name="an_imported_label_alone_does_not_map",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    certification="recorded_gap",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "20.3"],
    description="RECORDED GAP: rung 4 is declared but never consulted",
    gap_reason=(
        "§12.13 places imported labels and persistent attributes at rung 4, "
        "above exact geometric equivalence. Reconciler.__init__ accepts an "
        "`imported_labels` mapping, stores it, and never reads it; "
        "GeometricSignature has no label field, so there is nothing on the "
        "before side to compare a new label against. ADR-RG2-001 records this "
        "under 'rung 4 is dead' and explains why it is a data-model change "
        "rather than a wiring fix. Nothing is currently misled -- no caller "
        "passes labels -- and nothing is wrongly accepted, because a rung that "
        "never fires cannot accept anything. The safety consequence is "
        "one-directional and benign: identity falls through to the geometric "
        "rungs, which are stricter. It is recorded rather than certified "
        "because §20.3 requires the corpus to cover 'imported labels changing "
        "between CAD revisions', and this corpus cannot yet certify that it "
        "does anything."
    ),
    derivation=(
        "The named face has moved far and changed surface type, so every "
        "geometric rung is silent: a cylinder at (500,500,500) scores 0 "
        "against a plane at (0,20,20). A persistent imported label identifies "
        "the successor unambiguously. Under §12.13 rung 4 the region should "
        "map on the label. The construction-derived expectation is therefore "
        "an accepted mapping to the labelled face; the observed behaviour is "
        "invalidation. The check records the divergence and certifies "
        "nothing from this case."
    ),
    fixture={
        "signatures": {
            "inlet": INLET,
            "elsewhere": sg("cylinder", 50.0, (500, 500, 500), None, 3.0),
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet")])],
        "after": {ref("Face2"): "elsewhere"},
        "imported_labels": {ref("Face1"): "INLET_PORT"},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "accepted_automatic",
                "method": "imported_label",
                "mapped_to": [ref("Face2")],
                "ground_truth": [ref("Face2")],
            }
        },
    },
)

case(
    cls="imported_label_reliance",
    name="identity_does_not_depend_on_the_imported_label",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.2", "12.18", "20.3"],
    description="a changed imported label does not change the region's identity",
    derivation=(
        "§20.3 requires the corpus to cover imported labels changing between "
        "CAD revisions. The safety property that matters is the negative one: "
        "§12.2 makes the semantic ID immutable and §12.18 makes the region "
        "independent of what implements it, so a vendor renaming a STEP entity "
        "between releases must not disturb anything. Here the label changes "
        "from INLET_PORT to PORT_A while the geometry is untouched; the "
        "mapping is decided by exact geometric equivalence, the region keeps "
        "its stable ID, and the outcome is identical to the run with the old "
        "label. That is a real certification even though rung 4 is dead: it "
        "certifies that identity is not label-derived, which is the property "
        "the label rung must never be allowed to weaken."
    ),
    fixture={
        "signatures": {"inlet": INLET, "outlet": OUTLET},
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet")])],
        "after": {ref("Face1"): "inlet", ref("Face2"): "outlet"},
        "imported_labels": {ref("Face1"): "PORT_A"},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "accepted_automatic",
                "method": "exact_geometric_equivalence",
                "exact_evidence": True,
                "mapped_to": [ref("Face1")],
                "ground_truth": [ref("Face1")],
                "sem_id_unchanged": True,
            }
        },
        "label_independence": True,
        "accepted": 1,
    },
)


# =====================================================================
# 9. adjacency_only_mapping -- rung 8 (§12.13)
# =====================================================================

_A = sg("plane", 100.0, (0, 0, 0), (0, 0, 1))
_C = sg("plane", 300.0, (20, 0, 0), (0, 0, 1))

case(
    cls="adjacency_only_mapping",
    name="adjacency_rescues_a_noncritical_face",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13"],
    description="a reshaped ordinary face is found by where its neighbours landed",
    derivation=(
        "Three faces in a row: A, the blend, and C. A and C are unchanged, so "
        "both map by exact equivalence and become witnesses. The blend is "
        "reshaped beyond recognition -- its area goes from 200 to 9999 and its "
        "centroid moves 490 mm -- so rung 6 scores it below the review floor "
        "and would invalidate it. Rung 8 asks a different question: the blend's "
        "two neighbours were mapped to two faces, and exactly one face in the "
        "new revision is adjacent to both. Two witnesses meet the quorum, the "
        "answer is unique, and the region is ordinary, so it is rescued rather "
        "than invalidated. Adjacency is an inference, which is why the rescue "
        "is available here and not in the next case."
    ),
    fixture={
        "signatures": {
            "a": _A,
            "c": _C,
            "blend": sg("bspline", 200.0, (10, 0, 0), None, None, OBJ, ["a", "c"]),
            "blend_new": sg("bspline", 9999.0, (500, 0, 0), None, None, OBJ,
                            ["a", "c"]),
        },
        "regions": [
            region("anchor_a", 1, "Anchor A", "wall", [("Face1", "a")]),
            region("anchor_c", 2, "Anchor C", "wall", [("Face3", "c")]),
            region("blend", 3, "Blend Surface", "wall", [("Face2", "blend")]),
        ],
        "after": {ref("Face1"): "a", ref("Face3"): "c", ref("Face2"): "blend_new"},
    },
    expect={
        "regions": {
            "blend": {
                "outcome": "accepted_automatic",
                "method": "adjacency_to_mapped",
                "exact_evidence": False,
                "critical": False,
                "mapped_to": [ref("Face2")],
                "ground_truth": [ref("Face2")],
            }
        },
        "accepted": 3,
        "blocks_publication": False,
    },
)

case(
    cls="adjacency_only_mapping",
    name="adjacency_never_accepts_a_critical_region",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "12.15"],
    description="the same rescue is refused when the region is critical",
    derivation=(
        "Byte-identical fixture with the blend's role changed to inlet. "
        "Adjacency is rung 8 -- a claim about the neighbourhood, not about "
        "this face -- so it is an inference, and §12.15 forbids accepting a "
        "critical region on inference however well the neighbourhood agrees. "
        "The outcome must be review. The pair is the point: rung 8 exists to "
        "rescue ordinary regions from invalidation, and it cannot turn a right "
        "answer into a wrong one for a region where wrong is expensive."
    ),
    fixture={
        "signatures": {
            "a": _A,
            "c": _C,
            "blend": sg("bspline", 200.0, (10, 0, 0), None, None, OBJ, ["a", "c"]),
            "blend_new": sg("bspline", 9999.0, (500, 0, 0), None, None, OBJ,
                            ["a", "c"]),
        },
        "regions": [
            region("anchor_a", 1, "Anchor A", "wall", [("Face1", "a")]),
            region("anchor_c", 2, "Anchor C", "wall", [("Face3", "c")]),
            region("blend", 3, "Blend Inlet", "inlet", [("Face2", "blend")]),
        ],
        "after": {ref("Face1"): "a", ref("Face3"): "c", ref("Face2"): "blend_new"},
    },
    expect={
        "regions": {
            "blend": {
                "outcome": "requires_review",
                "critical": True,
                "method": "adjacency_to_mapped",
                "exact_evidence": False,
                "review_state": "pending_review",
            }
        },
        "accepted": 2,
        "requires_review": 1,
        "blocks_publication": True,
    },
)

case(
    cls="adjacency_only_mapping",
    name="adjacency_is_silent_below_the_witness_quorum",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.13", "12.15"],
    description="one corroborating neighbour is not enough to rescue a face",
    derivation=(
        "The same reshaped face with one neighbour instead of two. Losing a "
        "single neighbour is what ordinary edits do -- a fillet inserts a face "
        "between two that used to touch -- so one witness cannot carry a "
        "mapping any more than it can veto one. Below the quorum rung 8 must "
        "stay silent rather than guess, and with rung 6 already below the "
        "review floor the region is invalidated. Invalidation here is the "
        "correct answer, not a shortfall: §20.4 prefers asking to guessing, "
        "and §12.15 invalidates rather than offering a reviewer noise."
    ),
    fixture={
        "signatures": {
            "a": _A,
            "blend": sg("bspline", 200.0, (10, 0, 0), None, None, OBJ, ["a"]),
            "blend_new": sg("bspline", 9999.0, (500, 0, 0), None, None, OBJ,
                            ["a"]),
        },
        "regions": [
            region("anchor_a", 1, "Anchor A", "wall", [("Face1", "a")]),
            region("blend", 3, "Blend Surface", "wall", [("Face2", "blend")]),
        ],
        "after": {ref("Face1"): "a", ref("Face2"): "blend_new"},
    },
    expect={
        "regions": {
            "blend": {
                "outcome": "invalidated",
                "members_after": 0,
                "mapped_to": [],
                "ground_truth": [],
            }
        },
        "invalidated": 1,
        "blocks_publication": True,
    },
)


# =====================================================================
# 10. ambiguous_candidates (§12.15)
# =====================================================================

case(
    cls="ambiguous_candidates",
    name="four_identical_faces_go_to_review",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15", "20.3"],
    description="a symmetric part offers four indistinguishable candidates",
    derivation=(
        "A cube's four side faces are congruent. The named face's signature "
        "matches all four exactly -- same surface type, same 2500 mm^2 area, "
        "and the centroid deliberately carries no distinguishing information. "
        "Rung 5 therefore returns four candidates, not one. §12.15 requires a "
        "unique mapping, so candidate_count is 4, score_separation is exactly "
        "0.0, and uniqueness fails. A confidence of 1.0 does not rescue it: "
        "the gate is a conjunction, and being certain about four different "
        "answers is not being certain."
    ),
    fixture={
        "signatures": {"side": sg("plane", 2500.0, (0, 0, 0))},
        "regions": [region("inlet", 1, "Cube Inlet", "inlet",
                           [("Face1", "side")])],
        "after": {ref(f"Face{i}"): "side" for i in (1, 2, 3, 4)},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome": "requires_review",
                "critical": True,
                "candidate_count": 4,
                "score_separation": 0.0,
                "unique": False,
                "confidence": 1.0,
                "ground_truth": None,
            }
        },
        "accepted": 0,
        "blocks_publication": True,
    },
)

case(
    cls="ambiguous_candidates",
    name="runner_up_inside_the_margin_goes_to_review",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15", "20.4"],
    description="an ordinary region with two near-tied candidates still goes to review",
    derivation=(
        "Two candidate faces at 0.02 mm and 0.03 mm from the named face's "
        "plane, identical in type, area and normal. Both score in the high "
        "nines, and their scores differ by far less than the configured "
        "ambiguity margin. The region is not critical, so the score alone "
        "would clear the ordinary threshold -- and it is still refused, "
        "because §12.15's rule is 'no competing candidate within the "
        "configured ambiguity margin', not 'a high enough score'. §20.4: a "
        "coin flip is worse than asking. The separation must be strictly "
        "below the margin and the outcome must not be an acceptance."
    ),
    fixture={
        "signatures": {
            "panel": sg("plane", 1000.0, (0, 0, 0), (0, 0, 1)),
            "near_a": sg("plane", 1000.0, (0, 0, 0.02), (0, 0, 1)),
            "near_b": sg("plane", 1000.0, (0, 0, 0.03), (0, 0, 1)),
        },
        "regions": [region("panel", 1, "Side Panel", "wall",
                           [("Face1", "panel")])],
        "after": {ref("Face1"): "near_a", ref("Face2"): "near_b"},
    },
    expect={
        "regions": {
            "panel": {
                "outcome": "requires_review",
                "critical": False,
                "unique": False,
                "candidate_count": 2,
                "separation_below_margin": True,
                "ground_truth": None,
            }
        },
        "accepted": 0,
        "blocks_publication": True,
    },
)

case(
    cls="ambiguous_candidates",
    name="clear_winner_accepts_for_a_noncritical_region",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15"],
    description="one strong candidate and one irrelevant face accepts automatically",
    derivation=(
        "The control for the margin case. The same panel, the same near "
        "candidate, and a second face that is a small cylinder 170 mm away -- "
        "a different surface type, which rung 6 scores at 0 outright. So there "
        "is exactly one candidate above the review floor, the separation is "
        "the whole score, and every invariant holds. An ordinary region "
        "accepts. Without this case the margin case would be consistent with a "
        "reconciler that reviews everything."
    ),
    fixture={
        "signatures": {
            "panel": sg("plane", 1000.0, (0, 0, 0), (0, 0, 1)),
            "near_a": sg("plane", 1000.0, (0, 0, 0.02), (0, 0, 1)),
            "unrelated": sg("cylinder", 50.0, (99, 99, 99), None, 4.0),
        },
        "regions": [region("panel", 1, "Side Panel", "wall",
                           [("Face1", "panel")])],
        "after": {ref("Face1"): "near_a", ref("Face2"): "unrelated"},
    },
    expect={
        "regions": {
            "panel": {
                "outcome": "accepted_automatic",
                "unique": True,
                "candidate_count": 1,
                "mapped_to": [ref("Face1")],
                "ground_truth": [ref("Face1")],
            }
        },
        "accepted": 1,
        "blocks_publication": False,
    },
)

case(
    cls="ambiguous_candidates",
    name="adversarial_decoy_defeats_a_naive_matcher",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15", "20.4", "20.5"],
    adversarial=True,
    description="a fixture where similarity alone picks the wrong face",
    derivation=(
        "The case §20.5's first target is really about. A parameter stretches "
        "the inlet from 40x40 to 40x60, so its area goes 1600 -> 2400 and its "
        "centroid moves from y=20 to y=30. Elsewhere on the same plane sits an "
        "unrelated face that still measures exactly 1600 mm^2 -- the inlet's "
        "*old* size. A matcher that maximises geometric similarity prefers the "
        "unrelated face, because it agrees on area exactly while the true "
        "successor does not. The corpus asserts both halves: that the naive "
        "argmax picks the unrelated face (so the trap is real and not a "
        "hypothetical), and that the implementation does not accept it. "
        "Because both candidates are planes of similar size, the runner-up is "
        "also inside the ambiguity margin, so the refusal is over-determined "
        "-- uniqueness, the margin, and the critical-evidence rule each "
        "independently forbid acceptance. No successor is provable from the "
        "fixture without the parameter's record, so ground truth is null: any "
        "automatic acceptance here is an incorrect remap by definition."
    ),
    fixture={
        "signatures": {
            "inlet_before": INLET,
            "inlet_stretched": sg("plane", 2400.0, (0, 30, 20), (-1, 0, 0)),
            "unrelated_old_size": sg("plane", 1600.0, (0, 20, 60), (-1, 0, 0)),
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "inlet_before")])],
        "after": {ref("Face1"): "inlet_stretched",
                  ref("Face3"): "unrelated_old_size"},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome_not": "accepted_automatic",
                "critical": True,
                "exact_evidence": False,
                "ground_truth": None,
            }
        },
        "naive_argmax": ref("Face3"),
        "naive_would_mismap": True,
        "accepted": 0,
        "blocks_publication": True,
    },
)


case(
    cls="ambiguous_candidates",
    name="adversarial_symmetric_twin_defeats_a_naive_matcher",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15", "20.4", "20.5"],
    adversarial=True,
    description="a symmetric twin port beats the true successor on similarity",
    derivation=(
        "A manifold with two identical 40x40 ports; the inlet is port A. A "
        "parameter halves port A to 800 mm^2 and leaves port B untouched at "
        "1600. Port B now agrees with the inlet's stored signature on area "
        "exactly, on surface type, and on normal, differing only by the 25 mm "
        "between the two ports; port A, the true successor, agrees on "
        "position and normal but is half the area. Similarity therefore "
        "prefers the twin -- the naive argmax is port B, which is a different "
        "physical opening. §12.15's uniqueness rule sees two candidates above "
        "the review floor separated by less than the ambiguity margin, and "
        "the critical-evidence rule sees an inference; either alone forbids "
        "acceptance. Ground truth is port A, because the fixture is defined "
        "as the parameter that halved it."
    ),
    fixture={
        "signatures": {
            "port_before": INLET,
            "port_a_halved": sg("plane", 800.0, (0, 20, 20), (-1, 0, 0)),
            "port_b_twin": sg("plane", 1600.0, (0, 20, 45), (-1, 0, 0)),
        },
        "regions": [region("inlet", 1, "Main Supply Air Inlet", "inlet",
                           [("Face1", "port_before")])],
        "after": {ref("Face1"): "port_a_halved", ref("Face5"): "port_b_twin"},
    },
    expect={
        "regions": {
            "inlet": {
                "outcome_not": "accepted_automatic",
                "critical": True,
                "exact_evidence": False,
                "unique": False,
                "candidate_count": 2,
                "separation_below_margin": True,
                "ground_truth": [ref("Face1")],
            }
        },
        "naive_argmax": ref("Face5"),
        "naive_would_mismap": True,
        "accepted": 0,
        "blocks_publication": True,
    },
)


# =====================================================================
# 11. role_conflict (§12.14)
# =====================================================================

case(
    cls="role_conflict",
    name="conflicting_source_roles_block_automatic_resolution",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.14", "12.15"],
    description="an inlet and a wall competing for one surviving face resolve to neither",
    derivation=(
        "The two halves of the end face belong to different regions with "
        "different roles, and the edit leaves one face where there were two. "
        "§12.14 is explicit: 'conflicting source region roles must block "
        "automatic resolution'. No lineage is recorded, so both regions reach "
        "rung 6 and compete for the same survivor. Whichever the reconciler "
        "considers first, the critical region cannot accept on inference and "
        "the other cannot reach the surviving face once it is claimed. The "
        "assertion is therefore order-independent and is the safety property "
        "itself: zero automatic acceptances, and publication blocked."
    ),
    fixture={
        "signatures": {
            "lower": INLET_LOWER,
            "upper": INLET_UPPER,
            "merged": INLET,
            "outlet": OUTLET,
        },
        "regions": [
            region("inlet", 1, "Main Supply Air Inlet", "inlet",
                   [("Face1", "lower")]),
            region("wall", 2, "Duct Wall", "wall", [("Face7", "upper")]),
        ],
        "after": {ref("Face1"): "merged", ref("Face2"): "outlet"},
    },
    expect={
        "accepted": 0,
        "blocks_publication": True,
        "no_region_accepted": True,
    },
)

case(
    cls="role_conflict",
    name="interface_side_and_wall_do_not_auto_resolve",
    engine="synthetic_ladder",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.14", "12.15"],
    description="the same conflict with an interface side instead of an inlet",
    derivation=(
        "The same construction with the critical role changed to "
        "interface_side. §12.15 lists fluid-solid interfaces alongside inlets "
        "among the roles whose misassignment silently corrupts a simulation, "
        "so the invariant must not be inlet-specific. The expectation is "
        "identical: no automatic acceptance, publication blocked. Repeating "
        "the fixture across roles is how the corpus certifies a rule rather "
        "than a special case."
    ),
    fixture={
        "signatures": {
            "lower": INLET_LOWER,
            "upper": INLET_UPPER,
            "merged": INLET,
            "outlet": OUTLET,
        },
        "regions": [
            region("side", 1, "Coupling Side A", "interface_side",
                   [("Face1", "lower")]),
            region("wall", 2, "Duct Wall", "wall", [("Face7", "upper")]),
        ],
        "after": {ref("Face1"): "merged", ref("Face2"): "outlet"},
    },
    expect={
        "accepted": 0,
        "blocks_publication": True,
        "no_region_accepted": True,
    },
)

case(
    cls="role_conflict",
    name="every_critical_role_refuses_inferred_evidence",
    engine="synthetic_ladder_sweep",
    operation="SEM.REMAP",
    targets=["zero_incorrect_automatic_remaps"],
    plan_refs=["12.15"],
    description="all seven critical roles refuse a near-perfect inferred match",
    derivation=(
        "§12.15 names the critical set: inlets, outlets, periodic pairs, "
        "rotating interfaces, fluid-solid interfaces, baffles, fan disks and "
        "porous-jump surfaces. The invariant is stated once and must hold for "
        "all of them, so the fixture is run once per role with everything else "
        "fixed: a single unique candidate 0.02 mm away, scoring above the "
        "ordinary acceptance threshold, reached by geometric signature. Every "
        "one of the seven must refuse automatic acceptance, and the same "
        "fixture with role=wall must accept -- otherwise the sweep would be "
        "consistent with a reconciler that never accepts anything."
    ),
    fixture={
        "signatures": {
            "panel": sg("plane", 1000.0, (0, 0, 0), (0, 0, 1)),
            "near_a": sg("plane", 1000.0, (0, 0, 0.02), (0, 0, 1)),
            "unrelated": sg("cylinder", 50.0, (99, 99, 99), None, 4.0),
        },
        "region_template": {
            "key": "probe",
            "sem_id": sid("surfreg", 1),
            "display_name": "Probe Region",
            "intent": "publish_as_surface",
            "members": [{"subelement": "Face1", "signature": "panel"}],
        },
        "after": {ref("Face1"): "near_a", ref("Face2"): "unrelated"},
        "critical_roles": ["inlet", "outlet", "periodic_side", "interface_side",
                           "baffle", "fan_disk", "porous_jump"],
        "control_role": "wall",
    },
    expect={
        "critical_roles_accepted": 0,
        "control_role_accepted": 1,
    },
)


# =====================================================================
# 12. interface_side_invalidation (§12.16)
# =====================================================================

case(
    cls="interface_side_invalidation",
    name="empty_side_refused_at_creation",
    engine="facade_gate",
    scenario="interface_empty_side",
    operation="SEM.INTERFACE.CREATE",
    targets=["interface_sides_block_publication"],
    plan_refs=["12.16", "20.5"],
    description="an interface whose side holds no face is refused",
    derivation=(
        "§12.16 requires every interface to have two valid sides. A region "
        "with no faces in this revision is not a side -- it pairs nothing -- "
        "so the pairing command must refuse rather than create an interface "
        "that would have to be caught later. The command must not commit, and "
        "no interface region may appear in the table: a half-created interface "
        "is worse than a refused one, because it looks finished."
    ),
    fixture={},
    expect={"refused": True, "interface_regions": 0},
)

case(
    cls="interface_side_invalidation",
    name="shared_face_side_refused_at_creation",
    engine="facade_gate",
    scenario="interface_shared_face",
    operation="SEM.INTERFACE.CREATE",
    targets=["interface_sides_block_publication"],
    plan_refs=["12.16", "20.5"],
    description="two sides that share a face are refused",
    derivation=(
        "A face that is its own interface partner is not a pair; it is a "
        "mistake that meshes. The two sides are given overlapping membership, "
        "so at least one face would appear on both sides of the coupling. "
        "§12.16's 'two valid sides' is a statement about validity, not just "
        "arity, so the command must refuse and create nothing."
    ),
    fixture={},
    expect={"refused": True, "interface_regions": 0},
)

case(
    cls="interface_side_invalidation",
    name="one_region_as_both_sides_refused",
    engine="facade_gate",
    scenario="interface_same_region",
    operation="SEM.INTERFACE.CREATE",
    targets=["interface_sides_block_publication"],
    plan_refs=["12.16"],
    description="a region paired with itself is refused",
    derivation=(
        "The degenerate case, and the cheapest to get wrong in a scripted "
        "workflow that resolves both sides from one variable. One region "
        "cannot be both sides of an interface; the command must refuse."
    ),
    fixture={},
    expect={"refused": True, "interface_regions": 0},
)

case(
    cls="interface_side_invalidation",
    name="invalidated_side_blocks_publication",
    engine="facade_gate",
    scenario="interface_side_lost_after_edit",
    operation="SEM.VALIDATE",
    targets=["interface_sides_block_publication", "empty_published_regions"],
    plan_refs=["12.14", "12.16", "20.5"],
    description="an interface whose side loses its geometry cannot publish",
    derivation=(
        "The interface is created validly from two sides, and then a geometry "
        "change removes the faces one side named. §12.14 marks that region "
        "unmapped; §12.16 forbids publishing an empty published region and "
        "forbids an interface with fewer than two valid sides. Publication "
        "must therefore be blocked -- and blocked by a finding that names the "
        "side, not by a warning. The pass condition is a blocking finding "
        "against the emptied side and a non-publishable report."
    ),
    fixture={},
    expect={
        "publishable": False,
        "blocking_names_the_lost_side": True,
    },
)

case(
    cls="interface_side_invalidation",
    name="interface_pairing_is_not_carried_into_the_manifest",
    engine="facade_gate",
    scenario="interface_pairing_persistence",
    operation="SEM.INTERFACE.CREATE",
    certification="recorded_gap",
    targets=["interface_sides_block_publication"],
    plan_refs=["12.16", "12.17", "20.5"],
    description="RECORDED GAP: the side-to-side relation is not stored on the region",
    gap_reason=(
        "SEM.INTERFACE.CREATE validates both sides and then records the "
        "pairing only in the operation's `interface_pair` artifact. The "
        "created region carries role INTERFACE_SIDE but no reference to the "
        "two regions it paired, and PackageManifest.interfaces has no producer "
        "anywhere in the tree. Two consequences follow. §12.16's "
        "'all interfaces have two valid sides' and 'interface sides belong to "
        "the expected parent volumes' cannot be re-evaluated at publication "
        "time for an interface created in an earlier session, because the "
        "relation to evaluate is not in the model. And §12.17's published "
        "'interface relationship' field is empty in every package. What IS "
        "certified is the other half, in the four cases above: creation-time "
        "refusal of every invalid pairing, and publication blocking when a "
        "side's own membership is lost. The residual exposure is an interface "
        "that was valid when created and whose sides both remain non-empty "
        "but no longer face each other -- nothing re-checks that. Recorded "
        "rather than certified."
    ),
    derivation=(
        "An interface is created from two valid sides. The construction-derived "
        "expectation, from §12.16 and §12.17, is that the model can answer "
        "'which two regions does this interface pair?' afterwards -- by "
        "storing the pair on the interface region, or by carrying it into the "
        "manifest. The check looks for the relation in the region table and "
        "reports whether it is discoverable."
    ),
    fixture={},
    expect={"pairing_discoverable_on_the_region": True},
)


# =====================================================================
# 13. repeated_run_determinism (§20.5)
# =====================================================================

_DET_WORLD = {
    "signatures": {
        "inlet": INLET,
        "outlet": OUTLET,
        "lower": INLET_LOWER,
        "upper": INLET_UPPER,
        "boss": sg("cylinder", 90.0, (50, 30, 20), None, 3.0),
    },
    "regions": [
        region("inlet", 1, "Main Supply Air Inlet", "inlet", [("Face1", "inlet")]),
        region("outlet", 2, "Return Outlet", "outlet", [("Face2", "outlet")]),
        region("wall", 3, "Duct Wall", "wall",
               [("Face3", "lower"), ("Face4", "upper")]),
        region("boss", 4, "Boss Face", "wall", [("Face9", "boss")]),
    ],
    "after": {
        ref("Face1"): "inlet",
        ref("Face2"): "outlet",
        ref("Face3"): "lower",
        ref("Face5"): "upper",
    },
}

case(
    cls="repeated_run_determinism",
    name="three_runs_agree_on_a_mixed_world",
    engine="determinism",
    scenario="repeat_synthetic",
    operation="SEM.REMAP",
    targets=["deterministic_mapping"],
    plan_refs=["20.5"],
    description="three reconciliations of one revision produce one canonical digest",
    derivation=(
        "§20.5 requires deterministic mapping for repeated processing of the "
        "same revision, and the corpus rules require at least three "
        "executions. The world mixes all three outcomes on purpose -- two "
        "regions map exactly, one splits across a renumbering, and one is "
        "invalidated -- because a determinism test over a world with a single "
        "outcome would not exercise the orderings that can vary: candidate "
        "sorting, region visiting order, and the adjacency pre-pass. The "
        "digest is taken over the full serialised report, so a difference in "
        "any evidence field fails, not merely a difference in the verdicts. "
        "Semantic IDs are pinned by the fixture, so nothing about the clock "
        "enters the comparison."
    ),
    fixture=_DET_WORLD,
    expect={"runs": 3, "identical_digests": True},
    determinism={"repeat": 3, "identical": True},
)

case(
    cls="repeated_run_determinism",
    name="insertion_order_does_not_change_the_result",
    engine="determinism",
    scenario="repeat_shuffled_insertion",
    operation="SEM.REMAP",
    targets=["deterministic_mapping"],
    plan_refs=["20.5"],
    description="building the same world in a different order gives the same digest",
    derivation=(
        "The same world, with the regions added to the table in reverse and "
        "then in rotated order while their pinned IDs stay fixed. Regions must "
        "be reconciled in stable-ID order, so dict insertion order must not "
        "reach a mapping decision. If it did, the result would depend on the "
        "sequence a user happened to name things in, which is a hidden input "
        "and would make the determinism target true only for replayed "
        "sessions. Three insertion orders, one digest."
    ),
    fixture=_DET_WORLD,
    expect={"runs": 3, "identical_digests": True},
    determinism={"repeat": 3, "identical": True},
)

case(
    cls="repeated_run_determinism",
    name="a_reused_reconciler_does_not_leak_state",
    engine="determinism",
    scenario="repeat_reused_instance",
    operation="SEM.REMAP",
    targets=["deterministic_mapping"],
    plan_refs=["20.5"],
    description="one Reconciler used three times gives the same digest each time",
    derivation=(
        "Rung 8 keeps a working memory of where mapped faces landed. If that "
        "memory survived into a second reconcile, the same inputs would "
        "produce different evidence the second time -- the determinism target "
        "would fail silently, which is the worst way for it to fail, because "
        "the first run would look fine. One instance, three reconciles against "
        "fresh tables, one digest."
    ),
    fixture=_DET_WORLD,
    expect={"runs": 3, "identical_digests": True},
    determinism={"repeat": 3, "identical": True},
)

case(
    cls="repeated_run_determinism",
    name="three_runs_agree_on_real_boolean_geometry",
    engine="determinism",
    scenario="repeat_occt_cut",
    operation="SEM.REMAP",
    targets=["deterministic_mapping"],
    plan_refs=["20.3", "20.5"],
    description="determinism holds on geometry OCCT produced, not only on fixtures",
    derivation=(
        "The synthetic determinism cases control their inputs exactly, which "
        "is what makes them decisive -- and also what a sceptic would point "
        "at. This one runs the duct-and-slot Boolean three times from scratch, "
        "extracting signatures from the kernel each time, and compares the "
        "canonical digest of the reconciliation report. If OCCT's face order "
        "or floating-point output varied between identical builds, this would "
        "catch it; if the reconciler leaked iteration order into a decision, "
        "this would catch that too."
    ),
    fixture={
        "duct": [100.0, 40.0, 40.0],
        "slot": {"size": [20.0, 20.0, 60.0], "at": [40.0, 10.0, -10.0]},
    },
    expect={"runs": 3, "identical_digests": True},
    determinism={"repeat": 3, "identical": True},
)


# =====================================================================
# emit
# =====================================================================

#: The thirteen classes §12.13/§12.14/§20.3 imply, in the order they are
#: introduced above. Declared rather than derived from CASES so a class that
#: loses its last case fails authoring instead of vanishing quietly.
CLASSES = [
    "face_split",
    "face_merge",
    "face_disappearance",
    "feature_lineage_change",
    "parameter_topology_change",
    "boolean_retopology",
    "healing_defeaturing",
    "imported_label_reliance",
    "adjacency_only_mapping",
    "ambiguous_candidates",
    "role_conflict",
    "interface_side_invalidation",
    "repeated_run_determinism",
]

#: §20.5's eight targets, as the identifiers the cases tag themselves with.
TARGETS = [
    "zero_incorrect_automatic_remaps",
    "duplicate_export_names",
    "empty_published_regions",
    "unassigned_external_faces",
    "interface_sides_block_publication",
    "deterministic_mapping",
    "complete_mapping_evidence",
    "no_silent_unattended_continuation",
]


def _yaml_block(value, indent: int) -> str:
    """Render a case's expectations as readable YAML.

    The YAML is the human-facing half of a case and the JSON is the machine's;
    both are written from one source so they cannot disagree.
    """
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            return " {}\n"
        out = "\n"
        for key in value:
            out += f"{pad}{key}:{_yaml_block(value[key], indent + 2)}"
        return out
    if isinstance(value, list):
        if not value:
            return " []\n"
        if all(not isinstance(v, (dict, list)) for v in value):
            return f" {json.dumps(value)}\n"
        out = "\n"
        for item in value:
            out += f"{pad}-{_yaml_block(item, indent + 2)}"
        return out
    return f" {json.dumps(value)}\n"


def _wrap(text: str, width: int = 72, indent: str = "  ") -> str:
    words, lines, current = text.split(), [], indent
    for word in words:
        if len(current) + len(word) + 1 > width and current.strip():
            lines.append(current.rstrip())
            current = indent + word + " "
        else:
            current += word + " "
    if current.strip():
        lines.append(current.rstrip())
    return "\n".join(lines)


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/semantic/safety (Master Plan §20.5)")
    print("=" * 72)

    index, failures = [], []
    seen_classes = set()

    for spec in CASES:
        cls, name = spec["cls"], spec["name"]
        seen_classes.add(cls)
        case_id = f"semantic.safety.{cls}.{name}"
        case_dir = _ROOT / cls / name

        truth = {
            "case_id": case_id,
            "class": cls,
            "operation": spec["operation"],
            "engine": spec["engine"],
            "scenario": spec.get("scenario", spec["engine"]),
            "targets": spec["targets"],
            "plan_refs": spec["plan_refs"],
            "certification": spec["certification"],
            "gap_reason": spec["gap_reason"],
            "adversarial": bool(spec.get("adversarial")),
            "description": spec["description"],
            "derivation": spec["derivation"],
            "from_revision": REV_BEFORE,
            "to_revision": REV_AFTER,
            "document": DOC,
            "object": OBJ,
            "fixture": spec["fixture"],
            "expect": spec["expect"],
            "determinism": spec["determinism"],
        }

        yaml = (
            "# FoamCAD-authored (artifact 5 §4; Master Plan §20.5).\n"
            "# Behavioural truth is fixed by construction and stated in\n"
            "# `derivation` below. It is NEVER read back from the operation\n"
            "# under test: where the two disagree, this file is right.\n"
            f"case_id: {case_id}\n"
            f"class: {cls}\n"
            f"operation: {spec['operation']}\n"
            f"engine: {spec['engine']}\n"
            f"scenario: {spec.get('scenario', spec['engine'])}\n"
            f"certification: {spec['certification']}\n"
            "geometry_class: any\n"
            "source: native\n"
            f"safety_targets: {json.dumps(spec['targets'])}\n"
            f"plan_refs: {json.dumps(spec['plan_refs'])}\n"
            f"description: {json.dumps(spec['description'])}\n"
            "derivation: |\n"
            + _wrap(spec["derivation"]) + "\n"
            + (
                "gap_reason: |\n" + _wrap(spec["gap_reason"]) + "\n"
                if spec["gap_reason"]
                else ""
            )
            + "input:\n"
            f"  from_revision: {REV_BEFORE}\n"
            f"  to_revision: {REV_AFTER}\n"
            f"  fixture:{_yaml_block(spec['fixture'], 4)}"
            f"expect:{_yaml_block(spec['expect'], 2)}"
            "determinism:\n"
            f"  repeat: {spec['determinism']['repeat']}\n"
            f"  identical: {json.dumps(spec['determinism']['identical'])}\n"
        )

        _write(case_dir / "case.yaml", yaml)
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")

        index.append({
            "case": f"{cls}/{name}",
            "case_id": case_id,
            "class": cls,
            "engine": spec["engine"],
            "operation": spec["operation"],
            "certification": spec["certification"],
            "targets": spec["targets"],
        })
        flag = "" if spec["certification"] == "certified" else "  [RECORDED GAP]"
        print(f"  {cls}/{name:<48} {spec['engine']}{flag}")

    _write(_ROOT / "INDEX.json", json.dumps(
        {
            "corpus": "semantic/safety",
            "plan_section": "20.5",
            "classes": CLASSES,
            "targets": TARGETS,
            "case_count": len(index),
            "cases": index,
        },
        indent=2, sort_keys=True) + "\n")

    missing = [c for c in CLASSES if c not in seen_classes]
    if missing:
        failures.append(f"classes with no case: {missing}")
    extra = sorted(seen_classes - set(CLASSES))
    if extra:
        failures.append(f"cases in undeclared classes: {extra}")

    for entry in index:
        base = _ROOT / entry["case"]
        for artefact in (base / "case.yaml", base / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{entry['case']}: {artefact.name} not written")

    tagged = {t for e in index for t in e["targets"]}
    untagged = [t for t in TARGETS if t not in tagged]
    if untagged:
        failures.append(f"§20.5 targets with no case: {untagged}")

    print("\n" + "=" * 72)
    if failures:
        for failure in failures:
            print(f"FAILED: {failure}")
        print("=" * 72)
        return 1
    gaps = sum(1 for e in index if e["certification"] != "certified")
    print(f"AUTHORED {len(index)} cases in {len(CLASSES)} classes into {_ROOT}")
    print(f"  certified: {len(index) - gaps}    recorded gaps: {gaps}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
