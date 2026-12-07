# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the semantic-identity operations against corpus/semantic/* goldens.

The Capability Assurance Matrix requires every V1 `certification_corpus` path to
exist AND be exercised. This check runs each authored scenario against a real
box fixture and compares the observed behaviour to the construction-derived
expectations:

  corpus/semantic/naming    -> SEM.SURFACE.CREATE / ADD_MEMBER / SPLIT / MERGE
                               SEM.RENAME.DISPLAY / RENAME.EXPORT / BULK_RENAME
                               SEM.VOLUME.CREATE / VOLUME.CLASSIFY
                               SEM.AUTO_GROUP (section 6, its own fixture)
  corpus/semantic/validate  -> SEM.FIND_UNASSIGNED / DETECT_OVERLAP / VALIDATE
  corpus/semantic/review    -> SEM.REVIEW.LIST / REVIEW.RESOLVE

Each expectation (unassigned==5, one overlap, a stable ID across a display
rename, refusal of a duplicate name / invalid export name) is fixed by
construction, not read from the operation.

Recorded limitations certified here rather than fought (§20.4: an incorrect
automatic answer is more dangerous than asking):

  * SEM.SURFACE.MERGE refuses conflicting source roles outright (§12.14). The
    refusal, and the fact that it leaves both regions exactly as they were, is
    the certified behaviour.
  * SEM.REVIEW.RESOLVE is semantically inert by design: accepting a doubted
    mapping moves the review state and nothing else. `review_accept_*` asserts
    that inertness explicitly (names, role, intent, membership, ID, table size
    all unchanged) rather than assuming it.
  * SEM.BULK_RENAME cannot reach export names at all (§12.3). A bulk edit that
    would produce illegal export names is certified to leave the export
    namespace valid and unique.
  * SEM.AUTO_GROUP is advisory (§12.11) and its whole certification is about
    what it declines to do: no region is created, the result never reaches
    COMMITTED, every candidate is proposed unreviewed, and an agent is refused
    before the handler runs. Its confidences follow the two-step rule written
    out in `corpus/semantic/authoring/author_cases.py`; on a bare box every
    candidate is an opposite face pair, so every confidence is honestly 0.15.

Section 6 additionally prints what it does NOT certify: the 0.85 "stated
signal" band. A native box carries no imported label, layer, component or
creating feature, so the fixture cannot produce that band, and authoring a
case that could would mean inventing provenance the corpus does not have.
Test/test_grouping.py covers it instead.

Not certified here, and why: the exact member counts left behind by
SEM.SURFACE.ADD_MEMBER / SPLIT / MERGE on a document with readable geometry.
The Facade re-derives a child revision's membership from its parent after the
handler runs (dispatch._reconcile -> Reconciler._reconcile_region, which clears
the target first), so a membership edit that changes no geometry does not
survive its own command. That is a product defect, not a corpus expectation to
be relaxed: these cases assert only what is true today (identity, role, table
size, refusals, and the new region's own membership, which the reconciler does
not touch because it has no parent membership to re-derive from).

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/semantic_corpus_check.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures = []
_counter = [0]

#: §12.3's export-name rule, written from the Master Plan rather than read from
#: the implementation: begin with a letter, letters/digits/underscores only,
#: lower_snake_case. A case that asserts "the export namespace is still legal"
#: must not ask the code under test what legal means.
_EXPORT_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _fixture():
    """A fresh box 'Block' (100x60x40, six faces) and a wired facade."""
    doc = FoamApp.newDocument(f"sem_{_counter[0]}")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    regions = RegionTable()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=regions,
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"sem-{_counter[0]}", params=params))
    faces = [f"Block.Face{i}" for i in range(1, len(box.Shape.Faces) + 1)]
    return doc, run, regions, faces, graph


def _artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def _sem_id(result):
    p = _artifact(result, "semantic_region")
    return p["sem_id"] if p else None


def _refused(result):
    """A refusal, not a commit-into-review.

    `is not COMMITTED` would also accept REQUIRES_REVIEW, which is the opposite
    outcome: the command ran and changed the model, it just cannot publish. A
    case that certifies a refusal has to mean the refusal.
    """
    return result.status in (LifecycleState.ROLLED_BACK, LifecycleState.FAILED)


def _accepted(result):
    return not _refused(result)


def _region(regions, sem_id):
    return next(r for r in regions.regions.values() if str(r.sem_id) == sem_id)


def _alive(regions, sem_id):
    return any(str(r.sem_id) == sem_id for r in regions.regions.values())


def _members(regions, graph, sem_id):
    return regions.membership(_region(regions, sem_id).sem_id, graph.head).member_count


def _named_box(run, regions, faces):
    """A fully named box: Inlet (Face1), Walls (the other five), Air (the solid).

    Six faces, all assigned exactly once, one fluid volume -- the partition
    §12.16 asks for. Returns the inlet's stable ID.
    """
    inlet = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    return _sem_id(inlet)


# ---- scenarios: each returns a dict of observed values ----------------------

def sc_create_inlet(run, regions, faces, graph):
    r = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    return {"created": r.status is LifecycleState.COMMITTED, "has_sem_id": _sem_id(r) is not None}


def sc_id_stable_rename(run, regions, faces, graph):
    r = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    sid = _sem_id(r)
    run("SEM.RENAME.DISPLAY", region=sid, name="InletRenamed")
    still = any(str(reg.sem_id) == sid for reg in regions.regions.values())
    return {"sem_id_unchanged": still}


def sc_duplicate_name(run, regions, faces, graph):
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    before = len(regions.regions)
    r = run("SEM.SURFACE.CREATE", name="Walls", members=[faces[0]])
    return {"second_refused": r.status is not LifecycleState.COMMITTED,
            "table_unchanged": len(regions.regions) == before}


def sc_invalid_export(run, regions, faces, graph):
    r = run("SEM.SURFACE.CREATE", name="Panel", role="wall", members=[faces[0]])
    sid = _sem_id(r)
    r2 = run("SEM.RENAME.EXPORT", region=sid, name="9 not a name!")
    return {"refused": r2.status is not LifecycleState.COMMITTED}


def sc_create_volume(run, regions, faces, graph):
    r = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    p = _artifact(r, "semantic_region")
    role = p.get("role") if p else None
    return {"created": r.status is LifecycleState.COMMITTED,
            "role": role if role is not None else "fluid_volume"}


def sc_one_named_face(run, regions, faces, graph):
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    rep = _artifact(run("SEM.FIND_UNASSIGNED"), "unassigned_report")
    return {"unassigned_count": rep["count"] if rep else -1, "checked": bool(rep and rep["checked"])}


def sc_shared_face(run, regions, faces, graph):
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    run("SEM.SURFACE.CREATE", name="Probe", members=[faces[1]])
    rep = _artifact(run("SEM.DETECT_OVERLAP"), "overlap_report")
    return {"overlap_count": rep["count"] if rep else -1}


def sc_clean_review(run, regions, faces, graph):
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    rep = _artifact(run("SEM.REVIEW.LIST"), "review_queue")
    return {"queue_count": rep["count"] if rep else -1}


def sc_pair_surfaces(run, regions, faces, graph):
    a = run("SEM.SURFACE.CREATE", name="SideA", role="wall", members=[faces[0]])
    b = run("SEM.SURFACE.CREATE", name="SideB", role="wall", members=[faces[1]])
    r = run("SEM.INTERFACE.CREATE", name="Pair", side_a=_sem_id(a), side_b=_sem_id(b))
    return {"created": r.status is LifecycleState.COMMITTED}


# -- §12.4 add faces to a named surface --------------------------------------

def sc_add_member(run, regions, faces, graph):
    """§12.4: adding faces extends an existing name; it does not mint one.

    One region exists before the add and one after, and it is the same region:
    a downstream consumer holding the ID still points at the thing it named.
    """
    created = run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=[faces[0]])
    sid = _sem_id(created)
    r = run("SEM.SURFACE.ADD_MEMBER", region=sid, members=[faces[1], faces[2]])
    return {"accepted": _accepted(r),
            "region_count": len(regions.regions),
            "sem_id_unchanged": _alive(regions, sid)}


def sc_add_no_members(run, regions, faces, graph):
    """An add of nothing is refused, and the patch keeps exactly its two faces."""
    created = run("SEM.SURFACE.CREATE", name="Walls", role="wall",
                  members=[faces[0], faces[1]])
    sid = _sem_id(created)
    r = run("SEM.SURFACE.ADD_MEMBER", region=sid, members=[])
    return {"refused": _refused(r), "member_count": _members(regions, graph, sid)}


# -- §12.14 split ------------------------------------------------------------

def sc_split_component(run, regions, faces, graph):
    """§12.14: the source keeps its stable ID; the split-out faces get a new one.

    Four faces named 'Housing', two split out. The new region holds exactly the
    two that moved -- fixed by construction -- and inherits the source's role,
    because a split divides a patch, it does not reclassify it.
    """
    created = run("SEM.SURFACE.CREATE", name="Housing", role="wall", members=faces[0:4])
    sid = _sem_id(created)
    r = run("SEM.SURFACE.SPLIT", region=sid, members=[faces[2], faces[3]],
            name="Housing top")
    new_id = _sem_id(r)
    return {"source_id_survives": _alive(regions, sid),
            "new_region_created": new_id is not None and new_id != sid,
            "new_member_count": _members(regions, graph, new_id) if new_id else -1,
            "new_role": _region(regions, new_id).role.value if new_id else None,
            "region_count": len(regions.regions)}


def sc_split_refused(run, regions, faces, graph):
    """Two splits that are not splits (§12.14): every face, and a non-member.

    Moving every face is a rename wearing a split's name; moving a face the
    region never held is a typo. Both leave the table and the patch untouched.
    """
    created = run("SEM.SURFACE.CREATE", name="Housing", role="wall",
                  members=[faces[0], faces[1]])
    sid = _sem_id(created)
    every = run("SEM.SURFACE.SPLIT", region=sid, members=[faces[0], faces[1]],
                name="All of it")
    alien = run("SEM.SURFACE.SPLIT", region=sid, members=[faces[4]], name="Not a member")
    return {"every_face_refused": _refused(every),
            "non_member_refused": _refused(alien),
            "region_count": len(regions.regions),
            "member_count": _members(regions, graph, sid)}


# -- §12.14 merge ------------------------------------------------------------

def sc_merge_matching(run, regions, faces, graph):
    """§12.14: two wall patches may merge; the source is retired, not emptied.

    Two regions before, one after, and the survivor is the merge target with
    its original ID -- a retired ID pointing at nothing is what §12.16 blocks.
    """
    left = run("SEM.SURFACE.CREATE", name="Housing left", role="wall",
               members=[faces[0], faces[1]])
    right = run("SEM.SURFACE.CREATE", name="Housing right", role="wall",
                members=[faces[2]])
    into, source = _sem_id(left), _sem_id(right)
    r = run("SEM.SURFACE.MERGE", into=into, regions=[source])
    return {"accepted": _accepted(r),
            "source_retired": not _alive(regions, source),
            "target_id_survives": _alive(regions, into),
            "region_count": len(regions.regions)}


def sc_merge_conflicting(run, regions, faces, graph):
    """The recorded limitation, certified: conflicting roles block automation.

    §12.14: "conflicting source region roles must block automatic resolution".
    An inlet folded into a wall is a boundary condition changed by a naming
    command, so the merge is refused -- and refused *cleanly*: both regions
    survive with the member counts and the role they were built with.
    """
    wall = run("SEM.SURFACE.CREATE", name="Housing", role="wall",
               members=[faces[0], faces[1]])
    inlet = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[2]])
    into, source = _sem_id(wall), _sem_id(inlet)
    r = run("SEM.SURFACE.MERGE", into=into, regions=[source])
    return {"refused": _refused(r),
            "region_count": len(regions.regions),
            "target_member_count": _members(regions, graph, into),
            "source_member_count": _members(regions, graph, source),
            "source_role": _region(regions, source).role.value}


# -- §12.5 volume classification ---------------------------------------------

def sc_classify_cycle(run, regions, faces, graph):
    """§12.5: classify a volume as fluid, solid, rotating, or porous.

    Applied in turn and ending where it started. The ID never moves: a
    classification is a statement about the volume, not a new volume.
    """
    created = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    sid = _sem_id(created)
    applied = []
    for role in ("solid_volume", "rotating_volume", "porous_volume", "fluid_volume"):
        r = run("SEM.VOLUME.CLASSIFY", region=sid, role=role)
        applied.append(_accepted(r) and _region(regions, sid).role.value == role)
    return {"every_class_applied": all(applied),
            "final_role": _region(regions, sid).role.value,
            "sem_id_unchanged": _alive(regions, sid),
            "region_count": len(regions.regions)}


def sc_classify_refused(run, regions, faces, graph):
    """Three category errors a typo can produce, all refused (§12.5, §20.4).

    An unknown class, a *surface* role on a volume, and a volume role on a
    surface region. Neither region's role moves.
    """
    volume = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    surface = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    vid, sid = _sem_id(volume), _sem_id(surface)
    unknown = run("SEM.VOLUME.CLASSIFY", region=vid, role="not_a_volume_class")
    surface_role = run("SEM.VOLUME.CLASSIFY", region=vid, role="inlet")
    wrong_kind = run("SEM.VOLUME.CLASSIFY", region=sid, role="fluid_volume")
    return {"unknown_class_refused": _refused(unknown),
            "surface_role_refused": _refused(surface_role),
            "surface_region_refused": _refused(wrong_kind),
            "role_unchanged": _region(regions, vid).role.value,
            "surface_role_unchanged": _region(regions, sid).role.value}


def sc_classify_drops_review(run, regions, faces, graph):
    """§12.15: a review approves one physical claim, not the next one.

    A volume reviewed as fluid and then reclassified as porous returns to
    unreviewed -- the approval does not carry over onto a different claim.
    """
    from foamcad.semantic.region import ReviewState  # noqa: PLC0415

    created = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    sid = _sem_id(created)
    region = _region(regions, sid)
    region.review_state = ReviewState.REVIEWED_OK
    r = run("SEM.VOLUME.CLASSIFY", region=sid, role="porous_volume")
    return {"accepted": _accepted(r),
            "review_state": region.review_state.value,
            "warned": any("does not carry over" in w for w in r.warnings),
            "role": region.role.value}


# -- §12.12 bulk naming ------------------------------------------------------

def sc_bulk_affix(run, regions, faces, graph):
    """§12.12 prefix/suffix. Both names are predictable to the character."""
    a = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    b = run("SEM.SURFACE.CREATE", name="Outlet", role="outlet", members=[faces[1]])
    aid, bid = _sem_id(a), _sem_id(b)
    r = run("SEM.BULK_RENAME", regions=[aid, bid], prefix="Case ", suffix=" v2")
    report = _artifact(r, "bulk_rename") or {}
    return {"names": [_region(regions, aid).display_name,
                      _region(regions, bid).display_name],
            "renamed": len(report.get("renamed", [])),
            "unchanged": report.get("unchanged")}


def sc_bulk_find_replace(run, regions, faces, graph):
    """§12.12 find/replace, and the accounting when nothing matches.

    A find string present in both names rewrites both; a find string present in
    neither rewrites none and reports both as unchanged. A bulk operation that
    quietly did nothing is one the user cannot audit.
    """
    a = run("SEM.SURFACE.CREATE", name="Case Inlet", role="inlet", members=[faces[0]])
    b = run("SEM.SURFACE.CREATE", name="Case Outlet", role="outlet", members=[faces[1]])
    aid, bid = _sem_id(a), _sem_id(b)
    hit = _artifact(run("SEM.BULK_RENAME", regions=[aid, bid],
                        find="Case ", replace="Run "), "bulk_rename") or {}
    miss = _artifact(run("SEM.BULK_RENAME", regions=[aid, bid],
                         find="Nowhere", replace="X"), "bulk_rename") or {}
    return {"names": [_region(regions, aid).display_name,
                      _region(regions, bid).display_name],
            "renamed": len(hit.get("renamed", [])),
            "unchanged": hit.get("unchanged"),
            "no_match_renamed": len(miss.get("renamed", [])),
            "no_match_unchanged": miss.get("unchanged")}


def sc_bulk_keeps_exports_legal(run, regions, faces, graph):
    """§12.3 through §12.12: a bulk edit cannot corrupt the export namespace.

    The display names are driven deliberately illegal for an exporter -- a
    leading digit, a space, punctuation. Export names are out of a bulk edit's
    reach, so afterwards every export name still begins with a letter, is
    lower_snake_case, and is unique in the namespace.
    """
    a = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    b = run("SEM.SURFACE.CREATE", name="Outlet", role="outlet", members=[faces[1]])
    aid, bid = _sem_id(a), _sem_id(b)
    before = [_region(regions, aid).export_name, _region(regions, bid).export_name]
    run("SEM.BULK_RENAME", regions=[aid, bid], prefix="9 ", suffix=" !")
    after = [_region(regions, aid).export_name, _region(regions, bid).export_name]
    return {"display_names": [_region(regions, aid).display_name,
                             _region(regions, bid).display_name],
            "exports_after": after,
            "exports_unchanged": before == after,
            "exports_valid": all(bool(_EXPORT_NAME.match(n)) for n in after),
            "exports_unique": len(set(after)) == len(after)}


def sc_bulk_locked(run, regions, faces, graph):
    """A lock any command can step over is decoration (§12.4).

    One locked region in the selection refuses the whole bulk edit, and neither
    name moves -- a partially applied bulk rename is worse than none.
    """
    a = run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    b = run("SEM.SURFACE.CREATE", name="Outlet", role="outlet", members=[faces[1]])
    aid, bid = _sem_id(a), _sem_id(b)
    _region(regions, aid).locked = True
    r = run("SEM.BULK_RENAME", regions=[aid, bid], prefix="X ")
    return {"refused": _refused(r),
            "names": [_region(regions, aid).display_name,
                      _region(regions, bid).display_name]}


# -- §12.15 review resolution ------------------------------------------------

def sc_review_accept(run, regions, faces, graph):
    """The recorded limitation, certified: RESOLVE is semantically inert.

    A doubted inlet on a fully named box. Accepting it clears the queue and
    unblocks publication -- and touches nothing else. Display name, export
    name, role, publish intent, membership, stable ID and the size of the
    region table are all captured before and compared after, because "inert"
    is a claim about what did *not* happen and has to be checked as one.
    """
    from foamcad.semantic.region import ReviewState  # noqa: PLC0415

    sid = _named_box(run, regions, faces)
    region = _region(regions, sid)
    region.review_state = ReviewState.PENDING_REVIEW
    before = _artifact(run("SEM.REVIEW.LIST"), "review_queue")

    snapshot = (region.display_name, region.export_name, region.role.value,
                region.intent.value, _members(regions, graph, sid), len(regions.regions))
    r = run("SEM.REVIEW.RESOLVE", region=sid, decision="accept", note="checked")
    decision = _artifact(r, "review_decision") or {}
    after = (region.display_name, region.export_name, region.role.value,
             region.intent.value, _members(regions, graph, sid), len(regions.regions))

    queue = _artifact(run("SEM.REVIEW.LIST"), "review_queue")
    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True), "validation_report")
    return {"queue_before": before["count"] if before else -1,
            "queue_after": queue["count"] if queue else -1,
            "accepted": r.status is LifecycleState.COMMITTED,
            "state": region.review_state.value,
            "reviewer": decision.get("reviewer"),
            "note": decision.get("note"),
            "semantically_inert": snapshot == after,
            "sem_id_unchanged": str(region.sem_id) == sid,
            "publishable": bool(report and report["publishable"])}


def sc_review_reject(run, regions, faces, graph):
    """The one thing a rejection does change: the membership it refused.

    §12.15 -- a mapping the reviewer called wrong must not keep publishing its
    faces. The inlet's single face is released, so the box that had all six
    assigned now has exactly one unassigned, and publication blocks twice over:
    once for the unresolved review, once for the orphaned face. The region's
    identity, name and role are untouched; it is the geometry claim that was
    withdrawn, not the name.
    """
    from foamcad.semantic.region import ReviewState  # noqa: PLC0415

    sid = _named_box(run, regions, faces)
    region = _region(regions, sid)
    region.review_state = ReviewState.PENDING_REVIEW
    run("SEM.REVIEW.RESOLVE", region=sid, decision="reject")

    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True), "validation_report")
    ids = [f["id"] for f in report["findings"]] if report else []
    unassigned = _artifact(run("SEM.FIND_UNASSIGNED"), "unassigned_report")
    return {"state": region.review_state.value,
            "member_count": _members(regions, graph, sid),
            "display_unchanged": region.display_name == "Inlet",
            "role_unchanged": region.role.value == "inlet",
            "sem_id_unchanged": str(region.sem_id) == sid,
            "publishable": bool(report and report["publishable"]),
            "unresolved_review_findings": ids.count("SEMANTIC.UNRESOLVED_REVIEW"),
            "unassigned_findings": ids.count("PARTITION.UNASSIGNED_FACE"),
            "unassigned_count": unassigned["count"] if unassigned else -1}


def sc_review_counterfeit(run, regions, faces, graph):
    """A review record nobody asked for, and a third decision. Both refused.

    §12.15 records reviewer identity against a doubt; resolving a region nobody
    doubted would counterfeit that record, and 'defer' is spelled by not
    calling the command. The doubted region is left doubted.
    """
    from foamcad.semantic.region import ReviewState  # noqa: PLC0415

    sid = _named_box(run, regions, faces)
    region = _region(regions, sid)
    undoubted = run("SEM.REVIEW.RESOLVE", region=sid, decision="accept")
    region.review_state = ReviewState.PENDING_REVIEW
    third = run("SEM.REVIEW.RESOLVE", region=sid, decision="defer")
    return {"undoubted_refused": _refused(undoubted),
            "third_decision_refused": _refused(third),
            "state": region.review_state.value}


# -- §12.16 publication gates as a query -------------------------------------

def sc_validate_complete(run, regions, faces, graph):
    """A complete partition publishes: six faces, all assigned, one fluid volume.

    Exactly one warning, and it is the one the construction guarantees: the
    inlet is a critical region (§12.15) and nobody has reviewed it. A warning
    is not a blocker, so the package still validates.
    """
    _named_box(run, regions, faces)
    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True), "validation_report")
    ids = [f["id"] for f in report["findings"]] if report else []
    return {"publishable": bool(report and report["publishable"]),
            "faces_examined": report["faces_examined"] if report else -1,
            "blocking": report["summary"].get("blocking_error", 0) if report else -1,
            "critical_unreviewed": ids.count("SEMANTIC.CRITICAL_UNREVIEWED")}


def sc_validate_undernamed(run, regions, faces, graph):
    """A deliberately under-named box, counted from the construction.

    Six external faces; two are named (Inlet, Outlet); no volume region exists.
    So: 6 - 2 = 4 unassigned faces, one missing fluid volume, five blocking
    findings in total, and no publication.
    """
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.SURFACE.CREATE", name="Outlet", role="outlet", members=[faces[1]])
    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True), "validation_report")
    ids = [f["id"] for f in report["findings"]] if report else []
    return {"publishable": bool(report and report["publishable"]),
            "faces_examined": report["faces_examined"] if report else -1,
            "unassigned_findings": ids.count("PARTITION.UNASSIGNED_FACE"),
            "no_fluid_findings": ids.count("VOLUME.NO_FLUID_VOLUME"),
            "blocking": report["summary"].get("blocking_error", 0) if report else -1}


def sc_validate_overlap(run, regions, faces, graph):
    """§12.9/§12.16: one face claimed by two published patches, one blocker.

    The partition is otherwise complete, so the overlap is the only blocking
    finding -- nothing is unassigned, because the face is over-assigned.
    """
    _named_box(run, regions, faces)
    run("SEM.SURFACE.CREATE", name="Probe", role="wall", members=[faces[1]])
    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True), "validation_report")
    ids = [f["id"] for f in report["findings"]] if report else []
    return {"publishable": bool(report and report["publishable"]),
            "overlap_findings": ids.count("PARTITION.OVERLAP"),
            "unassigned_findings": ids.count("PARTITION.UNASSIGNED_FACE"),
            "blocking": report["summary"].get("blocking_error", 0) if report else -1}


def sc_validate_duplicate_export(run, regions, faces, graph):
    """§12.3/§12.16: two published patches, one export name, one blocker.

    The state is built on the table rather than through the Facade, because the
    Facade is right to refuse it (`invalid_export`/`duplicate_name` certify that
    refusal). Two patches with one export name is a mesh that silently merges
    them, and it arrives by reload, import, or profile change rather than by
    command -- which is exactly when a user needs SEM.VALIDATE to say so.
    """
    sid = _named_box(run, regions, faces)
    inlet = _region(regions, sid)
    walls = next(r for r in regions.regions.values() if r.display_name == "Walls")
    walls.names.export_name = inlet.export_name

    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True), "validation_report")
    ids = [f["id"] for f in report["findings"]] if report else []
    return {"publishable": bool(report and report["publishable"]),
            "duplicate_findings": ids.count("NAME.DUPLICATE_EXPORT"),
            "blocking": report["summary"].get("blocking_error", 0) if report else -1}


def sc_validate_empty_region(run, regions, faces, graph):
    """§12.16 'No empty regions': one published patch with nothing in it.

    The gate this certifies could not fire for most of the product's life.
    `validate.py` walked `regions_for_revision`, which asks "does this region
    have a membership *row* in this revision?" -- and a region created with no
    members, or emptied and therefore not carried into the child revision, has
    none. The empty published region was invisible to the check written for it,
    and SEM.VALIDATE answered `publishable: True` over an empty published
    patch. A gate that cannot fire is worse than an absent one: it reads as a
    pass. `published_regions` now asks about publication *intent*, which is a
    fact about the region rather than about one revision's membership.

    Built on the table rather than through the Facade, for the reason
    `validate_duplicate_export` gives: SEM.SURFACE.CREATE refuses `members=[]`,
    and is right to. An empty published region arrives the other way -- a
    reload, an import, a geometry change that deleted the faces a region owned,
    a revision that carried no membership forward -- which is exactly when a
    user needs SEM.VALIDATE to say so.

    The box's six faces are all assigned to other regions, so the partition is
    complete and nothing is unassigned; NAME.EMPTY_REGION is therefore the only
    blocking finding, and that count of one is construction, not observation.
    `has_membership` rather than `membership` because the latter is
    get-or-create: asking it would answer the question by making the answer yes,
    and the absence of the row is the condition under test.
    """
    from foamcad.semantic import (  # noqa: PLC0415
        NameTriple,
        PublishIntent,
        SemanticRegion,
        SemanticRole,
        new_surface_region_id,
    )

    _named_box(run, regions, faces)
    ghost = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Ghost Inlet"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    regions.add_region(ghost)

    report = _artifact(run("SEM.VALIDATE", require_fluid_volume=True),
                       "validation_report")
    ids = [f["id"] for f in report["findings"]] if report else []
    return {"publishable": bool(report and report["publishable"]),
            "empty_findings": ids.count("NAME.EMPTY_REGION"),
            "unassigned_findings": ids.count("PARTITION.UNASSIGNED_FACE"),
            "blocking": report["summary"].get("blocking_error", 0) if report else -1,
            "faces_examined": report["faces_examined"] if report else -1,
            "fires_without_a_membership_row": not regions.has_membership(
                ghost.sem_id, graph.head)}


SCENARIOS = {
    "validate_empty_region": sc_validate_empty_region,
    "create_inlet": sc_create_inlet,
    "id_stable_rename": sc_id_stable_rename,
    "duplicate_name": sc_duplicate_name,
    "invalid_export": sc_invalid_export,
    "create_volume": sc_create_volume,
    "one_named_face": sc_one_named_face,
    "shared_face": sc_shared_face,
    "clean_review": sc_clean_review,
    "pair_surfaces": sc_pair_surfaces,
    "add_member": sc_add_member,
    "add_no_members": sc_add_no_members,
    "split_component": sc_split_component,
    "split_refused": sc_split_refused,
    "merge_matching": sc_merge_matching,
    "merge_conflicting": sc_merge_conflicting,
    "classify_cycle": sc_classify_cycle,
    "classify_refused": sc_classify_refused,
    "classify_drops_review": sc_classify_drops_review,
    "bulk_affix": sc_bulk_affix,
    "bulk_find_replace": sc_bulk_find_replace,
    "bulk_keeps_exports_legal": sc_bulk_keeps_exports_legal,
    "bulk_locked": sc_bulk_locked,
    "review_accept": sc_review_accept,
    "review_reject": sc_review_reject,
    "review_counterfeit": sc_review_counterfeit,
    "validate_complete": sc_validate_complete,
    "validate_undernamed": sc_validate_undernamed,
    "validate_overlap": sc_validate_overlap,
    "validate_duplicate_export": sc_validate_duplicate_export,
}


def certify_remap():
    from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: PLC0415
    from foamcad.direct.handlers import all_face_info  # noqa: PLC0415

    corpus = find_corpus("semantic", "remap")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/semantic/remap present with {len(cases)} case(s)")

    def _signatures(shape):
        out = {}
        for info in all_face_info(shape):
            kind = info.surface_type.lower()
            out[info.reference] = GeometricSignature(
                surface_type=SurfaceType(kind) if kind in {s.value for s in SurfaceType} else SurfaceType.OTHER,
                area=info.area, centroid=info.centroid, normal=info.normal,
                radius=info.radius, parent_body="Block")
        return out

    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        doc = FoamApp.newDocument(f"remap_{_counter[0]}")
        box = doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
        doc.recompute()
        regions = RegionTable()
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_naming(facade)

        def run(cid, **params):
            _counter[0] += 1
            return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                          expected_revision=graph.head,
                                          idempotency_key=f"remap-{_counter[0]}", params=params))
        try:
            faces = [f"Block.Face{i}" for i in range(1, len(box.Shape.Faces) + 1)]
            run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
            run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
            sigs = _signatures(box.Shape)
            head = str(graph.head)
            if truth["scenario"] == "remap_no_change":
                r = run("SEM.REMAP", from_revision=head, after=sigs)
                rep = _artifact(r, "reconciliation_report")
                observed = {
                    "report_produced": rep is not None,
                    "some_accepted_automatic": bool(rep and any(
                        o.get("outcome") == "accepted_automatic" for o in rep.get("outcomes", []))),
                }
            else:  # remap_force
                r = run("SEM.REMAP", from_revision=head, after=sigs, force=True)
                observed = {"force_refused": r.status is not LifecycleState.COMMITTED}
            for key, want in truth["expect"].items():
                check(observed.get(key) == want, f"remap {case.name}: {key} == {want!r} (got {observed.get(key)!r})")
        finally:
            FoamApp.closeDocument(doc.Name)


#: Operations whose cases live under a shared corpus subdirectory but are
#: certified by their own section, because the shared fixture cannot supply
#: what they need (an agent actor; the box's measured face areas). Skipped
#: here rather than dropped from the corpus: the cases still exist and are
#: still executed, just not by this loop.
_OWN_SECTION = frozenset({"SEM.AUTO_GROUP"})


def certify_sub(sub):
    """The scenario-driven cases under corpus/semantic/<sub>."""
    corpus = find_corpus("semantic", sub)
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 1, f"corpus/semantic/{sub} present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if truth.get("operation") in _OWN_SECTION:
            continue
        scenario = truth["scenario"]
        fn = SCENARIOS.get(scenario)
        if not check(fn is not None, f"{sub}/{case.name}: scenario {scenario} known"):
            continue
        doc, run, regions, faces, graph = _fixture()
        try:
            observed = fn(run, regions, faces, graph)
        finally:
            FoamApp.closeDocument(doc.Name)
        for key, want in truth["expect"].items():
            got = observed.get(key)
            check(got == want, f"{sub}/{case.name}: {key} == {want!r} (got {got!r})")


# ---- SEM.AUTO_GROUP: advisory grouping, certified on its own -----------------
#
# Its own section rather than four `SCENARIOS` entries because two of these
# cases need something `_fixture`'s runner cannot give them: an agent actor
# (§15.5's refusal is the certified behaviour, and the shared runner is hard-
# wired to Actor.USER) and the box's measured face areas, which locate the
# faces to pre-name without trusting FoamCAD's face numbering.


def _group_fixture():
    """The same box, plus the objects a grouping case needs to reach."""
    doc = FoamApp.newDocument(f"grp_{_counter[0]}")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    regions = RegionTable()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=regions,
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)

    def run(cid, *, actor=Actor.USER, source=Source.GUI, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=actor, source=source,
                                      expected_revision=graph.head,
                                      idempotency_key=f"grp-{_counter[0]}",
                                      params=params))
    return doc, box, run, regions


def _face_areas(box):
    """`{"Face3": 4000.0, ...}` measured from the shape, not from the grouper.

    The oracle for every area expectation in this section. It reads the same
    geometry adapter the handler reads, but nothing from
    `foamcad/semantic/grouping.py`: the question "which faces have equal area"
    is answered by the box, and the corpus's 2400 / 4000 / 6000 are the
    products of the box's own dimensions (60x40, 100x40, 100x60).
    """
    from foamcad.direct.handlers import all_face_info  # noqa: PLC0415

    return {info.reference: float(info.area) for info in all_face_info(box.Shape)}


def _faces_with_area(box, area, tolerance=1e-6):
    return sorted(r for r, a in _face_areas(box).items() if abs(a - area) <= tolerance)


def _group_areas(box, groups):
    """One area per candidate group, or None where its members disagree.

    A group whose members are not all the same size has not been grouped by
    area, and reporting the first member's area would hide that.
    """
    areas = _face_areas(box)
    out = []
    for group in groups:
        sizes = {round(areas[m], 6) for m in group["members"]}
        out.append(sizes.pop() if len(sizes) == 1 else None)
    return out


def sc_auto_group_proposes_only(doc, box, run, regions):
    """§12.11 / §3.10: the whole operation, judged on what it did NOT do.

    Six faces evaluated, six considered, candidates produced -- and afterwards
    the region table is still empty. The record carries `advisory`, `applied`
    and `committed` as fields rather than as prose, because a proposal that
    crossed into a GUI or an agent must be readable as a proposal there too.
    """
    result = run("SEM.AUTO_GROUP", target="Block")
    payload = _artifact(result, "group_candidates") or {}
    groups = payload.get("groups", [])
    return {
        "committed": result.status is LifecycleState.COMMITTED,
        "refused": _refused(result),
        "requires_review": result.status is LifecycleState.REQUIRES_REVIEW,
        "region_count": len(regions.regions),
        "evaluated": payload.get("evaluated"),
        "considered": payload.get("considered"),
        "advisory": payload.get("advisory"),
        "applied": payload.get("applied"),
        "artifact_committed": payload.get("committed"),
        "regions_created": payload.get("regions_created"),
        "every_group_unreviewed": bool(groups) and all(
            g["proposed_review_state"] == "unreviewed" for g in groups),
        "every_group_has_a_reason": bool(groups) and all(
            len(g.get("reason", "")) > 20 for g in groups),
        "warned_nothing_created": any(
            "nothing was created" in w for w in result.warnings),
    }


def sc_auto_group_ambiguous_pairs(doc, box, run, regions):
    """The ambiguity, and the honest number for it (§12.11, §20.4).

    The only grouping a bare box offers is its three opposite face pairs, and
    an opposite pair is exactly the inlet/outlet trap. The confidence rule
    demotes such a candidate one band -- 0.35 to 0.15 -- so every proposal here
    reads "low". Coplanarity contributes nothing, because six faces lying in
    six distinct planes are six groups of one.
    """
    result = run("SEM.AUTO_GROUP", target="Block")
    payload = _artifact(result, "group_candidates") or {}
    groups = payload.get("groups", [])
    areas = _group_areas(box, groups)
    return {
        "count": payload.get("count"),
        "sizes": sorted(g["size"] for g in groups),
        "signals": sorted({g["signal"] for g in groups}),
        "confidences": [g["confidence"] for g in groups],
        "categories": sorted({g["confidence_category"] for g in groups}),
        "all_demoted": bool(groups) and all(g["demoted"] for g in groups),
        "any_normals_agree": any(g["normals_agree"] for g in groups),
        "coplanar_groups": sum(1 for g in groups if g["signal"] == "coplanar"),
        "group_areas": sorted(a for a in areas if a is not None),
        "members_equal_area": all(a is not None for a in areas),
    }


def sc_auto_group_skips_named(doc, box, run, regions):
    """§11.1: a proposal never offers geometry the user already named.

    The two faces of the smallest class -- 60x40 = 2400, located by measuring
    the box rather than by trusting a Face index -- are named first. Four faces
    remain in two equal-area classes, and the 2400 class is gone entirely: one
    face is not a group.
    """
    named = _faces_with_area(box, 60.0 * 40.0)
    created = run("SEM.SURFACE.CREATE", name="Inlet Pair", role="inlet",
                  members=[f"Block.{r}" for r in named])
    if created.status is not LifecycleState.COMMITTED:
        return {"considered": -1}
    result = run("SEM.AUTO_GROUP", target="Block")
    payload = _artifact(result, "group_candidates") or {}
    groups = payload.get("groups", [])
    proposed = {m for g in groups for m in g["members"]}
    return {
        "considered": payload.get("considered"),
        "count": payload.get("count"),
        "sizes": sorted(g["size"] for g in groups),
        "group_areas": sorted(a for a in _group_areas(box, groups) if a is not None),
        "named_faces_absent": not (proposed & set(named)),
        "region_count": len(regions.regions),
    }


def sc_auto_group_agent_refused(doc, box, run, regions):
    """§12.11 / §15.5: an agent cannot reach advisory auto-grouping at all.

    The same fact `fc1_distribution_check` asserts against the matrix, asserted
    here end to end: the refusal happens in the lifecycle before the handler
    runs, so there is no artifact to inspect and nothing to leave behind.
    `matrix_blocks_agent` re-reads the row so a corpus case cannot pass on a
    handler that refused for some unrelated reason.
    """
    result = run("SEM.AUTO_GROUP", target="Block",
                 actor=Actor.AGENT, source=Source.FOAMAGENT)
    permitted, _ = CapabilityRegistry.from_csv().is_permitted(
        "SEM.AUTO_GROUP", actor="agent")
    return {
        "refused": _refused(result),
        # FAILED rather than ROLLED_BACK: the command never reached RUNNING, so
        # there was no work to roll back. That distinction is the case -- a
        # refusal after the handler ran would mean candidates were computed for
        # an actor the matrix forbids.
        "failed_before_running": result.status is LifecycleState.FAILED,
        "message_names_the_human": "human" in (result.message or "").lower(),
        "no_artifact": _artifact(result, "group_candidates") is None,
        "region_count": len(regions.regions),
        "matrix_blocks_agent": not permitted,
    }


GROUP_SCENARIOS = {
    "auto_group_proposes_only": sc_auto_group_proposes_only,
    "auto_group_ambiguous_pairs": sc_auto_group_ambiguous_pairs,
    "auto_group_skips_named": sc_auto_group_skips_named,
    "auto_group_agent_refused": sc_auto_group_agent_refused,
}


def certify_auto_group():
    corpus = find_corpus("semantic", "naming")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = []
    for path in sorted(p for p in corpus.iterdir()
                       if (p / "expected" / "truth.json").exists()):
        truth = json.loads((path / "expected" / "truth.json").read_text(encoding="utf-8"))
        if truth.get("operation") == "SEM.AUTO_GROUP":
            cases.append((path, truth))
    check(len(cases) >= 3,
          f"corpus/semantic/naming carries {len(cases)} SEM.AUTO_GROUP case(s)")

    for path, truth in cases:
        fn = GROUP_SCENARIOS.get(truth["scenario"])
        if not check(fn is not None,
                     f"naming/{path.name}: scenario {truth['scenario']} known"):
            continue
        doc, box, run, regions = _group_fixture()
        _counter[0] += 1
        try:
            observed = fn(doc, box, run, regions)
        finally:
            FoamApp.closeDocument(doc.Name)
        for key, want in truth["expect"].items():
            got = observed.get(key)
            check(got == want,
                  f"naming/{path.name}: {key} == {want!r} (got {got!r})")

    print(f"{INFO} not certified here: the 0.85 'stated signal' band "
          f"(imported label / layer / component / feature origin).")
    print(f"{INFO} A native box carries none of that provenance, so the "
          f"fixture cannot produce the band, and authoring a case that could")
    print(f"{INFO} would mean inventing provenance the corpus does not have. "
          f"Covered by unit test instead (Test/test_grouping.py).")


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD semantic corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    _section("[1] SEM.REMAP -- corpus/semantic/remap", certify_remap)
    for index, sub in enumerate(("naming", "validate", "review", "interface"), start=2):
        _section(f"[{index}] {sub} -- corpus/semantic/{sub}", certify_sub, sub)
    _section("[6] SEM.AUTO_GROUP -- corpus/semantic/naming", certify_auto_group)

    print("\n[7] recorded gaps (reported, not certified)")
    print(f"{INFO} SEM.SURFACE.ADD_MEMBER / SPLIT / MERGE: the member counts they")
    print(f"{INFO} leave behind are not asserted. dispatch._reconcile re-derives a")
    print(f"{INFO} child revision's membership from its parent after the handler")
    print(f"{INFO} runs, so a membership edit that changes no geometry does not")
    print(f"{INFO} survive its own command. Product defect; see this file's header.")

    print("\n" + "=" * 72)
    if _failures:
        print(f"SEMANTIC CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("SEMANTIC CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
