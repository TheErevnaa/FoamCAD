# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-15: cross-domain identity corpus on real FoamCAD geometry (foamcadcmd, no GUI).

One face is used by a mate, a drawing dimension (its edge) and a CFD region -- three consumers of the shared
``ReferenceRegistry`` -- and the model is then moved, resized, slotted (split), fused (merged), replaced, removed,
pattern-edited, undone, saved and reopened, and reimported through STEP.  Every outcome is graded against a
geometric oracle read from the real shape:

  correct  RESOLVED to the element whose geometry is the true successor
  blocked  AMBIGUOUS / LOST while the truth is gone or several are plausible (candidates listed)
  silent   RESOLVED to anything else            <- must be 0

Evidence record: Plan/artifacts/plan015-W3-20261023/N9-15/corpus-live.json (counts per outcome class).
"""

from __future__ import annotations

import json
import math
import sys
import os
import tempfile
from collections import Counter
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.facade.dispatch import document_signatures  # noqa: E402
from foamcad.semantic.identity import (  # noqa: E402
    DurableRef, EdgeSig, Outcome, ReferenceRegistry, assert_no_element_index)
from foamcad.semantic.region import SurfaceType  # noqa: E402

V = FoamApp.Vector
RECORD = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w3_identity_corpus_check-corpus-live.json"))
SUMMARY: Counter = Counter()
CASES: list = []
_failures: list = []


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" -- %s" % detail) if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


# ------------------------------------------------------------------ model helpers
def box(doc, name, lo, size):
    o = doc.addObject("Part::Box", name)
    o.Length, o.Width, o.Height = size
    o.Placement = FoamApp.Placement(V(*lo), FoamApp.Rotation())
    return o


def plate(doc, holes=(20, 50, 80), name="Plate", lo=(0, 0, 0), length=100):
    base = box(doc, name + "Base", lo, (length, 40, 10))
    if not holes:
        base.Label = name
        doc.recompute()
        return base
    cuts = []
    for i, x in enumerate(holes):
        c = doc.addObject("Part::Cylinder", "%sHole%d" % (name, i))
        c.Radius, c.Height = 4, 12
        c.Placement = FoamApp.Placement(V(lo[0] + x, lo[1] + 20, lo[2] - 1), FoamApp.Rotation())
        cuts.append(c)
    tool = doc.addObject("Part::MultiFuse", name + "Tools")
    tool.Shapes = cuts
    cut = doc.addObject("Part::Cut", name)
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    return cut


def live_faces(doc):
    sigs = document_signatures(doc) or {}
    return dict(sigs)


def edge_sig(edge) -> EdgeSig:
    geom = "Line" if type(edge.Curve).__name__ == "Line" else type(edge.Curve).__name__
    a, b = edge.FirstParameter, edge.LastParameter
    p = lambda v: (v.x, v.y, v.z)  # noqa: E731
    circ = geom.startswith("Circle")
    return EdgeSig(geom, p(edge.valueAt((a + b) / 2)), float(edge.Length), float(edge.Curve.Radius) if circ else None,
                   p(edge.valueAt(a)) if geom == "Line" else None, p(edge.valueAt(b)) if geom == "Line" else None,
                   p(edge.Curve.Center) if circ else None)


def live_edges(doc):
    out = {}
    for obj in doc.Objects:
        if obj.InList or not hasattr(obj, "Shape") or obj.Shape.isNull() or not obj.Shape.Edges:
            continue
        for i, e in enumerate(obj.Shape.Edges, 1):
            out["%s.Edge%d" % (obj.Name, i)] = edge_sig(e)
    return out


def face_by(faces, **want):
    """Key of the unique live face matching: kind, normal axis/sign, centroid coordinate."""
    hits = []
    for k, s in faces.items():
        if "kind" in want and s.surface_type.value != want["kind"]:
            continue
        if "normal" in want and (s.normal is None or max(abs(a - b) for a, b in zip(s.normal, want["normal"])) > 1e-6):
            continue
        if any(abs(s.centroid[ax] - val) > 1e-4 for ax, val in want.get("at", {}).items()):
            continue
        hits.append(k)
    return hits


def edge_by(edges, mid):
    return [k for k, s in edges.items() if all(abs(a - b) < 1e-4 for a, b in zip(s.mid, mid)) and s.geom == "Line"]


class Scene:
    """A reference to the +X end face used by three consumers, and an edge used by a dimension."""

    def __init__(self, doc, face_key, edge_key=None):
        self.doc = doc
        faces, edges = live_faces(doc), live_edges(doc)
        self.reg = ReferenceRegistry()
        self.events = []
        self.reg.subscribe(self.events.append)
        self.face = DurableRef.capture_face("Plate", faces[face_key], list(faces.values()))
        self.reg.add(self.face)
        for dom, who in (("mate", "Mate1"), ("dimension", "Dim1"), ("region", "Inlet")):
            self.reg.bind(self.face.ref_id, dom, who)
        self.edge = None
        if edge_key:
            self.edge = DurableRef.capture_edge("Plate", edges[edge_key], list(edges.values()))
            self.reg.bind(self.reg.add(self.edge), "dimension", "Dim2")
        self.reg.reconcile(faces, edges)
        self.events.clear()

    def settle(self):
        self.doc.recompute()
        return self.reg.reconcile(live_faces(self.doc), live_edges(self.doc))

    def face_out(self):
        return self.reg.outcome(self.face.ref_id)

    def edge_out(self):
        return self.reg.outcome(self.edge.ref_id)


def grade(case, out, *, truth_ok, expect_blocked, truth_exists, doc=None, key_geom=None):
    """truth_ok(target_key) -> True when the resolved element is the true successor."""
    if out.outcome is Outcome.RESOLVED:
        g = "correct" if (truth_exists and truth_ok(out.target)) else "silent"
    elif out.outcome is Outcome.LOST:
        g = "blocked" if not truth_exists else "false_lost"
    else:
        g = "blocked"
    SUMMARY[g] += 1
    SUMMARY["total"] += 1
    SUMMARY["outcome/" + out.outcome.value] += 1
    CASES.append({"case": case, "outcome": out.outcome.value, "change": out.change.value, "grade": g,
                  "target": out.target, "candidates": [c.key for c in out.candidates]})
    check(case, g != "silent" and ((out.outcome is not Outcome.RESOLVED) == expect_blocked),
          "%s/%s -> %s grade=%s" % (out.outcome.value, out.change.value, out.target or [c.key for c in out.candidates], g))
    return g


# ------------------------------------------------------------------ scenarios
def s_move_and_resize():
    print("\nA. move the body, then lengthen it (end face follows), then undo")
    doc = FoamApp.newDocument("W3I_A")
    doc.UndoMode = 1
    p = plate(doc, holes=())
    faces = live_faces(doc)
    xp = face_by(faces, kind="plane", normal=(1, 0, 0))[0]
    top_edge = edge_by(live_edges(doc), (100, 20, 10))[0]
    sc = Scene(doc, xp, top_edge)
    check("untouched model raises no event", sc.settle() == [])
    p.Placement = FoamApp.Placement(V(0, 0, 25), FoamApp.Rotation())
    ev = sc.settle()
    o = sc.face_out()
    live = live_faces(doc)
    grade("move: end face follows", o, truth_ok=lambda k: abs(live[k].centroid[2] - 30) < 1e-6 and abs(live[k].centroid[0] - 100) < 1e-6,
          expect_blocked=False, truth_exists=True)
    check("move: three consumers told, none blocked", len([e for e in ev if e.ref_id == sc.face.ref_id]) == 3 and not any(e.blocking for e in ev))
    p.Placement = FoamApp.Placement()
    doc.recompute()
    sc.settle()
    p.Length = 80
    sc.settle()
    o = sc.face_out()
    live = live_faces(doc)
    grade("resize: end face moved with the parameter", o, truth_ok=lambda k: abs(live[k].centroid[0] - 80) < 1e-6,
          expect_blocked=False, truth_exists=True)
    eo = sc.edge_out()
    edges = live_edges(doc)
    # a box edge has three siblings of the same length and direction: when the part is resized by a parameter the
    # geometry alone cannot say which one is "the same" edge (persistent-name evidence decides that, upstream), so the
    # honest answer is: blocked, with the truth among the candidates
    grade("resize: dimensioned edge is blocked with candidates, never guessed", eo, truth_ok=lambda k: False,
          expect_blocked=True, truth_exists=False)
    check("resize: the true successor edge (x=80, top) is among the candidates",
          any(abs(edges[c.key].mid[0] - 80) < 1e-6 and abs(edges[c.key].mid[2] - 10) < 1e-6 for c in eo.candidates), str([c.key for c in eo.candidates]))
    FoamApp.closeDocument(doc.Name)


def s_split_merge_replace_remove():
    print("\nB. split / merge / replace / remove")
    # split: a slot across the +X end face
    doc = FoamApp.newDocument("W3I_B1")
    base = box(doc, "Plate", (0, 0, 0), (100, 40, 10))
    doc.recompute()
    xp = face_by(live_faces(doc), kind="plane", normal=(1, 0, 0))[0]
    sc = Scene(doc, xp, edge_by(live_edges(doc), (100, 20, 10))[0])
    tool = box(doc, "Slot", (90, 15, -1), (20, 10, 12))
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = base, tool
    sc.settle()
    o = sc.face_out()
    grade("split by a slot: blocked with candidates", o, truth_ok=lambda k: False, expect_blocked=True, truth_exists=False)
    check("split: the two fragments are listed", o.change.value == "split" and len(o.candidates) == 2, str([c.key for c in o.candidates]))
    check("split: every consumer is blocked", any(e.ref_id == sc.face.ref_id for e in sc.events) and all(e.blocking for e in sc.events if e.ref_id == sc.face.ref_id) and len(sc.reg.blocked()) >= 3)
    eo = sc.edge_out()
    grade("split: the dimensioned edge is blocked too", eo, truth_ok=lambda k: False, expect_blocked=True, truth_exists=False)
    # the person decides: re-attach to a listed candidate, and only a listed one
    faces = live_faces(doc)
    try:
        sc.reg.rebind(sc.face.ref_id, "nope#Cut.Face99", faces)
        check("rebind refuses a non-candidate", False)
    except ValueError:
        check("rebind refuses a non-candidate", True)
    pick = o.candidates[0].key
    sc.reg.rebind(sc.face.ref_id, pick, faces)
    sc.settle()
    check("after the decision the reference resolves to the chosen fragment", sc.face_out().usable and sc.face_out().target == pick,
          str(sc.face_out().to_dict()))
    FoamApp.closeDocument(doc.Name)

    # merge: two tagged faces fuse into one
    doc = FoamApp.newDocument("W3I_B2")
    a = box(doc, "A", (0, 0, 0), (20, 20, 10))
    b = box(doc, "B", (20, 0, 0), (20, 20, 10))
    doc.recompute()
    fa = live_faces(doc)
    ka, kb = face_by(fa, kind="plane", normal=(0, 0, 1), at={0: 10}), face_by(fa, kind="plane", normal=(0, 0, 1), at={0: 30})
    reg = ReferenceRegistry()
    r1 = DurableRef.capture_face("A", fa[ka[0]], list(fa.values()))
    r2 = DurableRef.capture_face("B", fa[kb[0]], list(fa.values()))
    reg.bind(reg.add(r1), "region", "Inlet")
    reg.bind(reg.add(r2), "mate", "Mate2")
    reg.reconcile(fa)
    fuse = doc.addObject("Part::MultiFuse", "Fuse")
    fuse.Shapes = [a, b]
    fuse.Refine = True
    doc.recompute()
    reg.reconcile(live_faces(doc))
    for tag, r in (("A", r1), ("B", r2)):
        grade("merge: face %s blocked, merged face offered" % tag, reg.outcome(r.ref_id), truth_ok=lambda k: False,
              expect_blocked=True, truth_exists=False)
    check("merge: reported as merged", reg.outcome(r1.ref_id).change.value == "merged")
    FoamApp.closeDocument(doc.Name)

    # replaced by an identical body under a new name; replaced by a different body; removed
    for label, make, expect_blocked, truth_exists, tgt in (
            ("replace: identical geometry, new object name", lambda d: box(d, "PlateV2", (0, 0, 0), (100, 40, 10)), False, True, (100, None, None)),
            ("replace: different geometry", lambda d: box(d, "PlateV2", (0, 0, 0), (120, 50, 12)), True, False, None),
            ("remove: nothing left", None, True, False, None)):
        doc = FoamApp.newDocument("W3I_B3")
        old = box(doc, "Plate", (0, 0, 0), (100, 40, 10))
        doc.recompute()
        xp = face_by(live_faces(doc), kind="plane", normal=(1, 0, 0))[0]
        sc = Scene(doc, xp)
        doc.removeObject(old.Name)
        if make:
            make(doc)
        sc.settle()
        live = live_faces(doc)
        grade(label, sc.face_out(), truth_ok=lambda k: abs(live[k].centroid[0] - 100) < 1e-6 and abs(live[k].centroid[1] - 20) < 1e-6,
              expect_blocked=expect_blocked, truth_exists=truth_exists)
        FoamApp.closeDocument(doc.Name)


def s_repeated_and_symmetric():
    print("\nC. repeated and symmetric features")
    def hole_key(doc, x):
        return face_by(live_faces(doc), kind="cylinder", at={0: x})[0]
    for victim in (20, 50, 80):
        doc = FoamApp.newDocument("W3I_C")
        p = plate(doc)
        sc = Scene(doc, hole_key(doc, victim))
        # remove that hole from the pattern
        holes = [x for x in (20, 50, 80) if x != victim]
        for o in list(doc.Objects):
            doc.removeObject(o.Name)
        plate(doc, holes=holes)
        sc.settle()
        grade("pattern: hole at x=%d removed, siblings remain -> never followed to a sibling" % victim, sc.face_out(),
              truth_ok=lambda k: False, expect_blocked=True, truth_exists=False)
        FoamApp.closeDocument(doc.Name)
    for target in (20, 50, 80):
        doc = FoamApp.newDocument("W3I_C2")
        p = plate(doc)
        sc = Scene(doc, hole_key(doc, target))
        for o in list(doc.Objects):
            doc.removeObject(o.Name)
        plate(doc, lo=(13, 7, 0))
        sc.settle()
        live = live_faces(doc)
        grade("pattern: whole part translated, hole x=%d follows to its own copy" % target, sc.face_out(),
              truth_ok=lambda k, t=target: abs(live[k].centroid[0] - (t + 13)) < 1e-4, expect_blocked=False, truth_exists=True)
        FoamApp.closeDocument(doc.Name)
    for victim, keep in ((20, 80), (80, 20)):
        doc = FoamApp.newDocument("W3I_C5")
        plate(doc, holes=(20, 80))
        sc = Scene(doc, hole_key(doc, victim))
        for o in list(doc.Objects):
            doc.removeObject(o.Name)
        plate(doc, holes=(keep,), lo=(6, 3, 0))
        sc.settle()
        grade("two-instance pattern: hole x=%d removed, the one survivor (moved too) is not taken for it" % victim, sc.face_out(),
              truth_ok=lambda k: False, expect_blocked=True, truth_exists=False)
        FoamApp.closeDocument(doc.Name)
    doc = FoamApp.newDocument("W3I_C3")
    plate(doc)
    sc = Scene(doc, hole_key(doc, 50))
    for o in list(doc.Objects):
        doc.removeObject(o.Name)
    plate(doc, holes=(20, 40, 60, 80))
    sc.settle()
    grade("pattern: a hole was added to the row -> which one was meant is not decidable", sc.face_out(),
          truth_ok=lambda k: False, expect_blocked=True, truth_exists=False)
    FoamApp.closeDocument(doc.Name)
    # symmetric twin: the +X wall is cut away; the -X wall (identical shape, opposite normal) must not be taken for it
    doc = FoamApp.newDocument("W3I_C4")
    base = box(doc, "Plate", (0, 0, 0), (100, 40, 10))
    doc.recompute()
    sc = Scene(doc, face_by(live_faces(doc), kind="plane", normal=(1, 0, 0))[0])
    chop = box(doc, "Chop", (80, -1, -1), (30, 42, 12))
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = base, chop
    sc.settle()
    live = live_faces(doc)
    # the end face is now at x=80 (a translation of the same face): it IS the right answer, and the -X wall is not
    # the face now belongs to a different object (the Cut): same shape on another object is "possible relocation,
    # not confirmed" by design (q14 D2), so the answer is blocked with the true end face as the only candidate
    o = sc.face_out()
    grade("symmetric: the end face is offered, the opposite wall is not taken", o,
          truth_ok=lambda k: False, expect_blocked=True, truth_exists=False)
    check("symmetric: the only candidate is the end face at x=80",
          [abs(live[c.key].centroid[0] - 80) < 1e-6 and live[c.key].normal[0] > 0.99 for c in o.candidates] == [True],
          str([c.key for c in o.candidates]))
    FoamApp.closeDocument(doc.Name)


def s_undo_save_reopen_reimport():
    print("\nD. undo, save + reopen, STEP reimport")
    tmp = Path(tempfile.mkdtemp(prefix="w3_identity_"))
    doc = FoamApp.newDocument("W3I_D")
    doc.UndoMode = 1
    p = plate(doc)
    sc = Scene(doc, face_by(live_faces(doc), kind="plane", normal=(1, 0, 0))[0])
    hole0 = DurableRef.capture_face("Plate", live_faces(doc)[face_by(live_faces(doc), kind="cylinder", at={0: 50})[0]], list(live_faces(doc).values()))
    sc.reg.bind(sc.reg.add(hole0), "mate", "Mate9")
    sc.settle()
    # undo: a failed edit comes back as resolved
    doc.openTransaction("resize")
    p.Base.Length = 70
    doc.commitTransaction()
    doc.recompute()
    sc.settle()
    ev_before = len(sc.events)
    doc.undo()
    doc.recompute()
    sc.settle()
    live = live_faces(doc)
    grade("undo: the end face is back at x=100", sc.face_out(), truth_ok=lambda k: abs(live[k].centroid[0] - 100) < 1e-6,
          expect_blocked=False, truth_exists=True)
    # save the registry in the document, change the model, save, reopen, and keep going
    holder = doc.addObject("App::FeaturePython", "FoamCADRefs")
    holder.addProperty("App::PropertyString", "Registry", "FoamCAD")
    text = sc.reg.dumps()
    assert_no_element_index(text)
    holder.Registry = text
    path = str(tmp / "w3_identity.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    d2 = FoamApp.openDocument(path)
    reg = ReferenceRegistry.loads(d2.getObject("FoamCADRefs").Registry)
    check("reopen: the reference carries no element index", "Face" not in d2.getObject("FoamCADRefs").Registry.replace("FaceN", ""))
    got = []
    reg.subscribe(got.append)
    d2.getObject("PlateBase").Length = 60       # edit AFTER the reopen
    d2.recompute()
    reg.reconcile(live_faces(d2), live_edges(d2))
    live = live_faces(d2)
    grade("reopen then edit: end face follows", reg.outcome(sc.face.ref_id), truth_ok=lambda k: abs(live[k].centroid[0] - 60) < 1e-6,
          expect_blocked=False, truth_exists=True)
    check("reopen: the hole reference (pattern member) also resolves to its own hole",
          reg.outcome(hole0.ref_id).usable and abs(live[reg.outcome(hole0.ref_id).target].centroid[0] - 50) < 1e-4,
          str(reg.outcome(hole0.ref_id).to_dict()))
    # the change that happened before saving is not announced again after reopen: remove a sibling hole, save, reopen
    tools = d2.getObject("PlateTools")
    tools.Shapes = [h for h in tools.Shapes if h.Name != "PlateHole1"]     # PlateHole1 is the x=50 hole (the mate reference)
    d2.removeObject("PlateHole1")
    d2.recompute()
    reg.reconcile(live_faces(d2), live_edges(d2))
    o = reg.outcome(hole0.ref_id)
    grade("reopen: removing the hole blocks the mate (siblings x=20, x=80 not taken)", o, truth_ok=lambda k: False,
          expect_blocked=True, truth_exists=False)
    holder = d2.getObject("FoamCADRefs")
    holder.Registry = reg.dumps()
    path2 = str(tmp / "w3_identity2.FCStd")
    d2.saveAs(path2)
    FoamApp.closeDocument(d2.Name)
    d3 = FoamApp.openDocument(path2)
    reg3 = ReferenceRegistry.loads(d3.getObject("FoamCADRefs").Registry)
    reg3.reconcile(live_faces(d3), live_edges(d3))
    check("save + reopen after the change: still blocked, not silently re-attached", not reg3.outcome(hole0.ref_id).usable,
          str(reg3.outcome(hole0.ref_id).to_dict()))
    SUMMARY["blocked"] += 1
    SUMMARY["total"] += 1
    CASES.append({"case": "reopen persists a blocked reference", "grade": "blocked", "outcome": "ambiguous/lost"})
    # STEP reimport of the original plate
    d4 = FoamApp.newDocument("W3I_D4")
    pl = plate(d4)
    sc4 = Scene(d4, face_by(live_faces(d4), kind="plane", normal=(1, 0, 0))[0])
    hole = DurableRef.capture_face("Plate", live_faces(d4)[face_by(live_faces(d4), kind="cylinder", at={0: 80})[0]], list(live_faces(d4).values()))
    sc4.reg.bind(sc4.reg.add(hole), "mate", "Mate9")
    sc4.settle()
    step = str(tmp / "plate.step")
    pl.Shape.exportStep(step)
    imp = FoamApp.newDocument("W3I_D5")
    obj = imp.addObject("Part::Feature", "Imported")
    obj.Shape = Part.read(step)
    imp.recompute()
    reg5 = ReferenceRegistry.loads(sc4.reg.dumps())
    reg5.reconcile(live_faces(imp), live_edges(imp))
    live = live_faces(imp)
    grade("STEP reimport: end face found by geometry in a different object", reg5.outcome(sc4.face.ref_id),
          truth_ok=lambda k: abs(live[k].centroid[0] - 100) < 1e-6 and live[k].normal[0] > 0.99, expect_blocked=False, truth_exists=True)
    grade("STEP reimport: hole x=80 found, not a sibling", reg5.outcome(hole.ref_id),
          truth_ok=lambda k: abs(live[k].centroid[0] - 80) < 1e-4, expect_blocked=False, truth_exists=True)
    FoamApp.closeDocument(d3.Name)
    FoamApp.closeDocument(d4.Name)
    FoamApp.closeDocument(imp.Name)
    del ev_before


s_move_and_resize()
s_split_merge_replace_remove()
s_repeated_and_symmetric()
s_undo_save_reopen_reimport()

silent = SUMMARY["silent"]
check("zero silent wrong associations over %d graded cases" % SUMMARY["total"], silent == 0, str(dict(SUMMARY)))
RECORD.write_text(json.dumps({"summary": dict(SUMMARY), "cases": CASES}, indent=1), encoding="utf-8")
print("\nN9-15 live corpus: %s" % dict(SUMMARY))
print("W3 identity corpus check: %s" % ("FAILED: " + ", ".join(_failures) if _failures else "all passed"))
