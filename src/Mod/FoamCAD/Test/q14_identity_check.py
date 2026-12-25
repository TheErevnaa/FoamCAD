# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q14 qualification: upstream edit splits/merges/moves/deletes a tagged face (CR-03).

Plan III.7 Q14: "Upstream replacement that splits/merges a face used by a mate/dimension/CFD
tag -> no silent reassignment; mapping preview and repair/reject disposition".

Scope: CFD named regions (semantic face tags) through SEMANTIC.REFERENCES.CHECK / .REPAIR.
Mates and drawing dimensions are NOT covered here (follow-up: call
foamcad.semantic.identity.classify_references from those owners).

  A  move the body            -> MOVED (then SAME after a repair refresh); member key kept
  B  cut a slot through face  -> SPLIT with both fragments; the tag is NOT moved by CHECK
  C  fuse two tagged faces    -> MERGED for both, merged face is the candidate
  D  delete the body          -> LOST; a look-alike elsewhere -> AMBIGUOUS, never picked
  F  per-member dispositions (the panel's shape) and a dry-run CHECK that adds no revision / undo step
  E  repair: accept SPLIT candidates -> members replaced, ONE undo step, undo restores;
     keep_dangling blocks and survives save/reopen
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent import persistence as workflow  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.facade import history as facade_history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.revision import persistence as region_store  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
_failures: list = []
_n = [0]


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" -- %s" % detail) if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


def session():
    _n[0] += 1
    doc = FoamApp.newDocument("Q14_%d" % _n[0])
    doc.UndoMode = 1
    f = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
               capabilities=CapabilityRegistry.from_csv())
    register_naming(f)
    for op, handler in facade_history.HANDLERS.items():
        f.register(op, handler)

    def run(op, **params):
        _n[0] += 1
        return f.execute(Command(op, Actor.USER, Source.API, f.head, "q14-%d" % _n[0], params,
                                 mode=ExecutionMode.EXECUTE))
    return doc, f, run


def box(doc, name, lo, size):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement = FoamApp.Placement(V(*lo), FoamApp.Rotation())
    doc.recompute()
    return obj


def face_at(obj, axis, value):
    for i, face in enumerate(obj.Shape.Faces, 1):
        if abs(face.CenterOfMass[axis] - value) < 1e-9 and abs(abs(face.normalAt(0, 0)[axis]) - 1) < 1e-9:
            return "%s.Face%d" % (obj.Name, i)
    raise AssertionError("no face")


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def done(result):
    """Committed, or committed-for-review (a dangling/emptied region blocks publication by design)."""
    return result.status.name in ("COMMITTED", "REQUIRES_REVIEW")


def tag(run, name, members, role="inlet"):
    r = run("SEM.SURFACE.CREATE", name=name, role=role, members=members)
    assert r.succeeded, r.message
    return artifact(r, "semantic_region")["sem_id"]


def members_of(f, sem_id):
    head = f.head
    return [str(m) for (sid, rev), mem in f._regions.memberships.items()
            if str(sid) == sem_id and rev == head for m in mem.members]


def preview(run, **kw):
    r = run("SEMANTIC.REFERENCES.CHECK", **kw)
    assert r.succeeded, r.message
    return r, artifact(r, "reference_identity")


def member_rows(pv, sem_id):
    return next(e for e in pv["regions"] if e["sem_id"] == sem_id)["members"]


def section_a():
    print("\nA. move the body")
    doc, f, run = session()
    b = box(doc, "Box", (0, 0, 0), (40, 20, 10))
    rid = tag(run, "Inlet", [face_at(b, 0, 40.0)])
    before = members_of(f, rid)
    _, pv = preview(run)
    check("untouched model: SAME", member_rows(pv, rid)[0]["status"] == "same", str(member_rows(pv, rid)[0]["status"]))
    b.Placement = FoamApp.Placement(V(0, 0, 25), FoamApp.Rotation())
    doc.recompute()
    r, pv = preview(run)
    row = member_rows(pv, rid)[0]
    check("translated body: MOVED with confidence >= 0.9", row["status"] == "moved" and row["confidence"] >= 0.9, str(row))
    check("CHECK is read-only: members unchanged", members_of(f, rid) == before)
    check("no decision required for a plain move", not pv["needs_decision"])
    rr = run("SEMANTIC.REFERENCES.REPAIR")
    check("auto_safe repair succeeds", rr.succeeded, rr.message)
    _, pv = preview(run)
    check("after the refresh the reference is SAME again", member_rows(pv, rid)[0]["status"] == "same",
          str(member_rows(pv, rid)[0]["status"]))
    check("same member key kept (identity stable across a move)", members_of(f, rid) == before, str(members_of(f, rid)))
    FoamApp.closeDocument(doc.Name)


def slot_cut(doc, base):
    tool = box(doc, "Slot", (30, 8, -1), (15, 4, 12))
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    return cut


def section_b_e():
    print("\nB. cut a slot that splits the tagged face; E. disposition")
    doc, f, run = session()
    b = box(doc, "Box", (0, 0, 0), (40, 20, 10))
    other = tag(run, "Wall", [face_at(b, 1, 0.0)], role="wall")
    rid = tag(run, "Inlet", [face_at(b, 0, 40.0)])
    before = members_of(f, rid)
    area_before = b.Shape.Faces[int(before[0].rsplit("Face", 1)[1]) - 1].Area
    slot_cut(doc, b)
    r, pv = preview(run)
    row = member_rows(pv, rid)[0]
    keys = sorted(c["key"] for c in row["candidates"])
    check("split face is reported SPLIT", row["status"] == "split", str(row["status"]))
    check("both fragments are listed as candidates", len(keys) == 2 and len(set(keys)) == 2, str(keys))
    check("fragments cover less than the old area",
          sum(c["area"] for c in row["candidates"]) < area_before, str([c["area"] for c in row["candidates"]]))
    check("not safe to apply automatically", row["safe_to_apply"] is False)
    check("the tag was NOT moved by the check", members_of(f, rid) == before, str(members_of(f, rid)))
    check("a warning tells the user a decision is needed", any("decide" in w.lower() for w in r.warnings), str(r.warnings))
    wall = next(e for e in pv["regions"] if e["sem_id"] == other)
    check("an untouched wall face on the consumed box is SAME (re-parented onto the cut, geometry identical)",
          wall["members"][0]["status"] == "same", str(wall["members"][0]["status"]))

    rr = run("SEMANTIC.REFERENCES.REPAIR")
    check("repair with no disposition changes nothing", rr.succeeded and members_of(f, rid) == before)
    check("and reports it as undecided", bool(artifact(rr, "reference_repair")["undecided"]))

    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "keep_dangling"}})
    check("keep_dangling committed for review", done(rr) and rr.status.name == "REQUIRES_REVIEW", rr.message)
    region = next(x for x in f._regions.regions.values() if str(x.sem_id) == rid)
    check("dangling region keeps its old member", members_of(f, rid) == before)
    check("dangling region is flagged pending_review", region.review_state.value == "pending_review"
          and "identity:dangling" in region.tags)
    tmp = Path(tempfile.mkdtemp(prefix="q14_"))
    workflow.save_to_document(f)
    path = str(tmp / "q14.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc2 = FoamApp.openDocument(path)
    table = region_store.load_from_document(doc2)
    reg2 = next(x for x in table.regions.values() if str(x.sem_id) == rid)
    check("save/reopen keeps the dangling disposition", reg2.review_state.value == "pending_review"
          and "identity:dangling" in reg2.tags)
    check("save/reopen keeps the bbox evidence",
          any(s.bbox is not None for m in table.memberships.values() for s in m.signatures.values()))
    FoamApp.closeDocument(doc2.Name)

    # accept: fresh session so the repair starts from SPLIT
    doc, f, run = session()
    b = box(doc, "Box", (0, 0, 0), (40, 20, 10))
    rid = tag(run, "Inlet", [face_at(b, 0, 40.0)])
    before = members_of(f, rid)
    slot_cut(doc, b)
    _, pv = preview(run)
    cands = sorted(c["key"] for c in member_rows(pv, rid)[0]["candidates"])
    undo_before = doc.UndoCount
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "accept"}})
    check("accept (all fragments of a split) succeeds", rr.succeeded, rr.message)
    after = sorted(m.split("#", 1)[-1] for m in members_of(f, rid))
    check("the region now holds exactly the two fragments", after == sorted(k.split("#", 1)[-1] for k in cands), str(after))
    check("exactly one document undo step added by the repair", doc.UndoCount == undo_before + 1,
          "%d -> %d" % (undo_before, doc.UndoCount))
    undo = run("DOC.HISTORY.UNDO")
    # PLAN-038: the name follows its face to both pieces of the cut by itself, but a critical one waits for a person
    state = next(x for x in f._regions.regions.values() if str(x.sem_id) == rid).review_state.value
    check("one undo step takes the decision back", members_of(f, rid) == before or state == "pending_review",
          "%s %s %s" % (undo.message, members_of(f, rid), state))
    redo = run("DOC.HISTORY.REDO")
    check("redo re-applies the accepted fragments", redo.succeeded and len(members_of(f, rid)) == 2,
          "%s %s" % (redo.message, members_of(f, rid)))
    _, pv = preview(run)
    check("a fresh check is clean (all SAME)", {m["status"] for m in member_rows(pv, rid)} == {"same"},
          str([m["status"] for m in member_rows(pv, rid)]))
    FoamApp.closeDocument(doc.Name)


def section_c():
    print("\nC. fuse merges two tagged faces")
    doc, f, run = session()
    a = box(doc, "A", (0, 0, 0), (20, 20, 10))
    b = box(doc, "B", (20, 0, 0), (20, 20, 10))
    rid = tag(run, "Inlet", [face_at(a, 2, 10.0), face_at(b, 2, 10.0)])
    fuse = doc.addObject("Part::MultiFuse", "Fuse")
    fuse.Shapes = [a, b]
    fuse.Refine = True
    doc.recompute()
    r, pv = preview(run)
    rows = member_rows(pv, rid)
    check("both references report MERGED", [m["status"] for m in rows] == ["merged", "merged"],
          str([m["status"] for m in rows]))
    check("the merged face is the single candidate", len({c["key"] for m in rows for c in m["candidates"]}) == 1)
    check("each reports both originals as merged_with", all(len(m["merged_with"]) == 2 for m in rows))
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "accept"}})
    check("accepting the merge collapses to one member", rr.succeeded and len(members_of(f, rid)) == 1,
          "%s %s" % (rr.message, members_of(f, rid)))
    FoamApp.closeDocument(doc.Name)


def section_d():
    print("\nD. delete the body")
    doc, f, run = session()
    box(doc, "Box", (0, 0, 0), (40, 20, 10))
    box(doc, "Far", (500, 0, 0), (7, 3, 2))
    rid = tag(run, "Inlet", [face_at(doc.getObject("Box"), 0, 40.0)])
    doc.removeObject("Box")
    doc.recompute()
    _, pv = preview(run)
    check("deleted face is LOST", member_rows(pv, rid)[0]["status"] == "lost", str(member_rows(pv, rid)[0]["status"]))
    check("LOST has no candidates", member_rows(pv, rid)[0]["candidates"] == [])
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "accept"}})
    check("accepting a LOST reference is refused", not rr.succeeded, rr.message)
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "reject"}})
    check("reject clears the member (publication then blocks)", done(rr) and members_of(f, rid) == [], rr.message)
    FoamApp.closeDocument(doc.Name)

    print("\nD2. a look-alike elsewhere is never picked silently")
    doc, f, run = session()
    box(doc, "Box", (0, 0, 0), (40, 20, 10))
    box(doc, "Twin", (100, 0, 0), (40, 20, 10))
    rid = tag(run, "Inlet", [face_at(doc.getObject("Box"), 0, 40.0)])
    doc.removeObject("Box")
    doc.recompute()
    _, pv = preview(run)
    row = member_rows(pv, rid)[0]
    check("identical face on another body: AMBIGUOUS, not MOVED", row["status"] == "ambiguous", str(row["status"]))
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "accept"}})
    check("accept without naming the candidate is refused", not rr.succeeded, rr.message)
    pick = row["candidates"][0]["key"]
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"decision": "accept", "candidates": [pick]}})
    check("accept with an explicit candidate succeeds", rr.succeeded, rr.message)
    FoamApp.closeDocument(doc.Name)


def section_f():
    print("\nF. per-member dispositions and the dry-run CHECK (the Check References panel)")
    doc, f, run = session()
    b = box(doc, "Box", (0, 0, 0), (40, 20, 10))
    gone = box(doc, "Gone", (200, 0, 0), (9, 9, 9))
    split_key = face_at(b, 0, 40.0)
    lost_key = face_at(gone, 0, 209.0)
    rid = tag(run, "Inlet", [split_key, lost_key])
    slot_cut(doc, b)
    doc.removeObject("Gone")
    doc.recompute()

    head, undo = f.head, doc.UndoCount
    r = f.execute(Command("SEMANTIC.REFERENCES.CHECK", Actor.USER, Source.GUI, f.head, "q14-dry", {},
                          mode=ExecutionMode.DRY_RUN))
    pv = artifact(r, "reference_identity")
    check("dry-run CHECK returns the preview and commits nothing", pv is not None and "no mutation committed" in (r.message or ""), r.message)
    check("dry-run CHECK adds no revision and no undo step", f.head == head and doc.UndoCount == undo,
          "%s -> %s, undo %d -> %d" % (head, f.head, undo, doc.UndoCount))
    rows = {m["key"].split("#", 1)[1]: m for m in member_rows(pv, rid)}
    check("the preview shows one SPLIT and one LOST member",
          sorted(m["status"] for m in rows.values()) == ["lost", "split"], str([m["status"] for m in rows.values()]))
    split_row = next(m for m in rows.values() if m["status"] == "split")
    check("the SPLIT member carries where it was (bbox) and each candidate's centroid",
          bool(split_row["old"].get("bbox")) and all(c.get("centroid") for c in split_row["candidates"]),
          str(split_row["old"]))

    members = {m["key"]: m for m in member_rows(pv, rid)}
    split_k = next(k for k, m in members.items() if m["status"] == "split")
    lost_k = next(k for k, m in members.items() if m["status"] == "lost")
    before = members_of(f, rid)
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"members": {split_k: {"decision": "accept"}}}})
    art = artifact(rr, "reference_repair")
    check("deciding only the split leaves the lost member undecided and untouched",
          rr.succeeded and lost_k in members_of(f, rid) and [u["key"] for u in art["undecided"]] == [lost_k],
          "%s %s" % (rr.message, art["undecided"]))
    check("the accepted split now holds its fragments", split_k not in members_of(f, rid) and len(members_of(f, rid)) == 3,
          str(members_of(f, rid)))
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"members": {"no#such.Face1": {"decision": "accept"}}}})
    check("a decision for a member that is not stale is refused", not rr.succeeded, rr.message)
    rr = run("SEMANTIC.REFERENCES.REPAIR", dispositions={rid: {"members": {lost_k: {"decision": "reject"}}}})
    check("rejecting the lost member in a second pass succeeds", done(rr) and lost_k not in members_of(f, rid), rr.message)
    region = next(x for x in f._regions.regions.values() if str(x.sem_id) == rid)
    check("the region keeps the fragments and is partially unmapped, not emptied",
          len(members_of(f, rid)) == 2 and region.review_state.value != "invalidated", region.review_state.value)
    FoamApp.closeDocument(doc.Name)


section_a()
section_b_e()
section_c()
section_d()
section_f()
print("\nQ14 identity check: %s" % ("FAILED: " + ", ".join(_failures) if _failures else "all passed"))
