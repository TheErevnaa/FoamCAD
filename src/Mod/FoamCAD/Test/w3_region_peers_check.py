# SPDX-License-Identifier: LGPL-2.1-or-later
"""W3b BUG-1601 (B-E): CFD region tags keep the repeat pattern of a face, so a tagged hole whose
neighbour survives is reported as not-moved (never silently re-tagged onto the sibling).

  A  tag hole 1 of a 3-hole row, translate the part -> still MOVED (pattern unchanged), positive control
  B  tag hole 1, remove hole 1's cutter -> NOT moved and not safe_to_apply
  C  the pattern survives save / reopen (peers are persisted with the signature)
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

import os  # noqa: E402

if os.environ.get("W3B_RED"):  # reproduce the pre-change behaviour: the repeat pattern is not recorded
    from foamcad.naming import identity_handlers as _ih  # noqa: E402

    _ih.with_peers = lambda signature, all_signatures: signature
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



def plate_with_holes(doc, holes=(10.0, 30.0, 50.0)):
    plate = box(doc, "Plate", (0, 0, 0), (60, 20, 10))
    cutters = []
    for k, x in enumerate(holes):
        c = doc.addObject("Part::Cylinder", "Pin%d" % k)
        c.Radius, c.Height = 3, 14
        c.Placement = FoamApp.Placement(V(x, 10, -2), FoamApp.Rotation())
        cutters.append(c)
    comp = doc.addObject("Part::Compound", "Cutters")
    comp.Links = cutters
    cut = doc.addObject("Part::Cut", "Holed")
    cut.Base, cut.Tool = plate, comp
    doc.recompute()
    return plate, comp, cutters, cut


def hole_face(obj, x):
    for i, face in enumerate(obj.Shape.Faces, 1):
        if face.Surface.__class__.__name__ == "Cylinder" and abs(face.CenterOfMass.x - x) < 0.5:
            return "%s.Face%d" % (obj.Name, i)
    raise AssertionError("no hole face at x=%s" % x)


def section_a():
    print("\nA. translate the plate (pattern unchanged) -> still followed")
    doc, f, run = session()
    plate, comp, cutters, cut = plate_with_holes(doc)
    rid = tag(run, "Hole", [hole_face(cut, 30.0)], role="wall")
    sig = next(s for (sid, rev), mem in f._regions.memberships.items()
               if str(sid) == rid and rev == f.head for s in mem.signatures.values())
    check("peers recorded with the signature (2 siblings)", sig.peers is not None and len(sig.peers) == 2, str(sig.peers))
    plate.Placement = FoamApp.Placement(V(0, 0, 25), FoamApp.Rotation())
    for c in cutters:
        c.Placement = FoamApp.Placement(c.Placement.Base + V(0, 0, 25), FoamApp.Rotation())
    doc.recompute()
    _, pv = preview(run)
    row = member_rows(pv, rid)[0]
    check("translated pattern: MOVED and safe", row["status"] == "moved" and row["safe_to_apply"], str(row["status"]))
    FoamApp.closeDocument(doc.Name)


def section_b_c():
    print("\nB. remove the tagged hole (one sibling stays); C. persistence")
    doc, f, run = session()
    plate, comp, cutters, cut = plate_with_holes(doc, (10.0, 40.0))
    rid = tag(run, "Hole", [hole_face(cut, 10.0)], role="wall")
    before = members_of(f, rid)
    comp.Links = [cutters[1]]
    doc.recompute()
    r, pv = preview(run)
    row = member_rows(pv, rid)[0]
    print("   row:", row["status"], row["safe_to_apply"], [c["key"] for c in row["candidates"]])
    check("removed hole is not reported MOVED", row["status"] != "moved", str(row["status"]))
    check("not safe to apply automatically", row["safe_to_apply"] is False)
    check("the tag was not moved", members_of(f, rid) == before, str(members_of(f, rid)))
    FoamApp.closeDocument(doc.Name)

    doc, f, run = session()
    plate, comp, cutters, cut = plate_with_holes(doc)
    rid = tag(run, "Hole", [hole_face(cut, 30.0)], role="wall")
    workflow.save_to_document(f)
    path = str(Path(tempfile.mkdtemp(prefix="w3b_peers_")) / "p.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc2 = FoamApp.openDocument(path)
    table = region_store.load_from_document(doc2)
    peers = [s.peers for m in table.memberships.values() for s in m.signatures.values()]
    check("peers survive save/reopen", peers and all(p is not None and len(p) == 2 for p in peers), str(peers))
    FoamApp.closeDocument(doc2.Name)


section_a()
section_b_c()
print("\nW3b region peers check: %s" % ("FAILED: " + ", ".join(_failures) if _failures else "all passed"))
if _failures:
    raise SystemExit(1)
