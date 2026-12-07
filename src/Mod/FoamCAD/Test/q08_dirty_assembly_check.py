# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q08 qualification: dirty exact-CAD assembly with protected passages (CF-1..3, CR-11).

Plan III.7, Q08: "Dirty exact-CAD assembly: gaps/slivers/duplicates plus an intentionally protected
passage  ->  bounded repair, unchanged protected passage and original retained; no false 'ready' on
unresolved faults".

This extends autoprep_check (the Q08-lite fixture) with the III.7 variations it lacked:

  * a second, independently protected passage (0.9 mm) in a second body;
  * a gap sweep (0.30 mm, 0.05 mm, touching): a gap is reported or left, never closed by Auto-Prep;
  * original retained byte-for-byte (BRep digest) and Undo removes the result;
  * Dry-run commits nothing and Apply is one undo step;
  * negative cases: unknown target refused with no change; a repair aimed at a protected passage
    refused naming the protection; an unprotected passage under external_aero is either kept or its
    removal is stated in the report (never silent);
  * a clean variant (no gap/duplicate/sliver) must not be reported not-ready for a defect it lacks.

Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import _autoprep_fixture as fx  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
SECOND_PASSAGE = 0.9
_failures: list = []
_n = [0]


def check(ok, description, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", description, (" -- %s" % detail) if detail else ""))
    if not ok:
        _failures.append(description)
    return ok


def session(tag):
    doc = FoamApp.newDocument("q08_%s" % tag)
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_prep(facade)

    def run(cid, **params):
        _n[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, mode=mode,
                                      idempotency_key="q08-%d" % _n[0], params=params))
    return doc, run, graph


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def bore_walls(shape, diameter):
    faces = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"
             and abs(f.Surface.Radius - diameter / 2.0) < 1e-6]
    return len(faces), round(sum(f.Area for f in faces), 6)


def bore_index(shape, diameter):
    for i, f in enumerate(shape.Faces, start=1):
        if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - diameter / 2.0) < 1e-6:
            return i
    raise LookupError("no %.2f mm bore" % diameter)


def digest(shape):
    return hashlib.sha256(shape.exportBrepToString().encode()).hexdigest()


def volume(shape):
    return sum(s.Volume for s in shape.Solids)


def two_passage_shape(gap_mm, *, sliver=True):
    """fixture (plate with the 0.8 passage, gap, no duplicates) plus a 0.9 mm through-bore in the block."""
    base = fx.build_shape(gap=False, duplicates=False, sliver=sliver)
    plate, block = base.Solids[0], base.Solids[1]
    block = block.translated(V(gap_mm, 0, 0))
    block = block.cut(Part.makeCylinder(SECOND_PASSAGE / 2.0, fx.BLOCK[2] + 2.0,
                                        V(fx.PLATE[0] + gap_mm + 15.0, 10.0, -1.0)))
    return Part.makeCompound([plate, block])


def add(doc, shape, name):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def scenario_two_passages():
    print("[q08] A. two protected passages, 0.05 mm gap, sliver, no duplicates")
    doc, run, graph = session("a")
    obj = add(doc, two_passage_shape(0.05), "Dirty2")
    s0 = obj.Shape
    p1, p2 = bore_walls(s0, fx.PASSAGE_DIAMETER), bore_walls(s0, SECOND_PASSAGE)
    check(p1[0] == 1 and p2[0] == 1, "fixture holds both passages", "%s %s" % (p1, p2))
    d0, v0 = digest(s0), volume(s0)
    r = run("PREP.PROTECT", target=obj.Name, faces=[bore_index(s0, fx.PASSAGE_DIAMETER), bore_index(s0, SECOND_PASSAGE)],
            label="bleed passages")
    check(r.succeeded, "PREP.PROTECT accepts both passages", str(r.message)[:120])

    for passage, label in ((fx.PASSAGE_DIAMETER, "0.8"), (SECOND_PASSAGE, "0.9")):
        r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=[bore_index(obj.Shape, passage)])
        text = " ".join([str(r.message)] + [str(w) for w in r.warnings]).lower()
        check("protect" in text and "face" in text,
              "defeature aimed at the %s mm passage names the protection" % label, text[:140])
        check(bore_walls(obj.Shape, passage) == (p1 if passage == fx.PASSAGE_DIAMETER else p2),
              "%s mm passage unchanged after the refusal" % label)
    check(digest(obj.Shape) == d0, "the refused repairs left the original byte-identical")

    head, count = graph.head, len(doc.Objects)
    r = run("PREP.AUTO", target=obj.Name, preset="external_aero", _mode=ExecutionMode.DRY_RUN)
    rep = artifact(r, "autoprep_report")
    check(rep is not None, "DRY_RUN returns a report")
    check(len(doc.Objects) == count and graph.head == head, "DRY_RUN committed nothing")

    undo_before = doc.UndoCount
    r = run("PREP.AUTO", target=obj.Name, preset="external_aero")
    rep = artifact(r, "autoprep_report")
    check(rep is not None and rep["changed"], "Apply changed the model")
    check(doc.UndoCount == undo_before + 1, "Apply is exactly one undo step", "%d -> %d" % (undo_before, doc.UndoCount))
    result = doc.getObject(rep["result"]) if rep and rep.get("result") else None
    check(result is not None, "a result object exists")
    check(digest(doc.getObject(obj.Name).Shape) == d0, "original retained byte-for-byte (BRep digest)")
    if result is not None:
        check(bore_walls(result.Shape, fx.PASSAGE_DIAMETER) == p1, "0.8 mm protected passage unchanged in the result",
              "%s vs %s" % (bore_walls(result.Shape, fx.PASSAGE_DIAMETER), p1))
        check(bore_walls(result.Shape, SECOND_PASSAGE) == p2, "0.9 mm protected passage unchanged in the result",
              "%s vs %s" % (bore_walls(result.Shape, SECOND_PASSAGE), p2))
        small0 = sum(1 for f in s0.Faces if f.Area < 0.5)
        small1 = sum(1 for f in result.Shape.Faces if f.Area < 0.5)
        check(small0 > 0 and small1 == 0, "sliver removed (%d -> %d small faces)" % (small0, small1))
        xs = sorted(s.BoundBox.XMin for s in result.Shape.Solids)
        check(len(xs) == 2 and abs(xs[1] - (fx.PLATE[0] + 0.05)) < 1e-6, "the 0.05 mm gap was left, not closed",
              str(xs))
        check(abs(volume(result.Shape) - v0) < 0.5 * fx.BLOCK[0],
              "volume change is bounded detail only (%.3f -> %.3f)" % (v0, volume(result.Shape)))
        budget = rep["parameters"]["max_deviation_mm"]
        check(all((s.get("max_deviation_mm") or 0) <= budget + 1e-9 for s in rep["stages"]),
              "no stage exceeded the deviation budget (%.4f mm)" % budget)
    check(rep["ready"] is False and bool(rep["not_ready_because"]),
          "not called ready with an unresolved gap", str(rep["not_ready_because"][:2]))
    check(rep["protected"]["intact"], "report says protection intact")
    check(any("thin_gap" in str(x).lower() or "gap" in str(x).lower() for x in rep["not_ready_because"]),
          "the not-ready reason names the gap", str(rep["not_ready_because"][:3]))

    u = run("DOC.HISTORY.UNDO")
    check(u.succeeded and doc.getObject(rep["result"]) is None, "Undo removes the result", u.message[:120])
    check(digest(doc.getObject(obj.Name).Shape) == d0, "after Undo the original is still byte-identical")
    FoamApp.closeDocument(doc.Name)


def scenario_gap_sweep():
    print("[q08] B. gap sweep: the gap is reported, never closed")
    for gap in (0.30, 0.05, 0.0):
        doc, run, graph = session("g")
        obj = add(doc, two_passage_shape(gap), "Gap")
        run("PREP.PROTECT", target=obj.Name,
            faces=[bore_index(obj.Shape, fx.PASSAGE_DIAMETER), bore_index(obj.Shape, SECOND_PASSAGE)], label="p")
        r = run("PREP.AUTO", target=obj.Name, preset="external_aero")
        rep = artifact(r, "autoprep_report")
        check(rep is not None, "gap %.2f mm: report returned" % gap, str(r.message)[:100])
        if rep is None:
            FoamApp.closeDocument(doc.Name)
            continue
        result = doc.getObject(rep["result"]) if rep.get("result") else obj
        xs = sorted(s.BoundBox.XMin for s in result.Shape.Solids)
        check(len(result.Shape.Solids) == 2,
              "gap %.2f mm: the two bodies stay two solids (no silent merge)" % gap,
              "%d solid(s) after Auto-Prep (BUG-571 if 1 at gap 0)" % len(result.Shape.Solids))
        if len(xs) == 2:  # (a merged result is already failed above; do not count it twice)
            check(abs(xs[1] - (fx.PLATE[0] + gap)) < 1e-6,
                  "gap %.2f mm: block position unchanged (not closed)" % gap, str(xs))
        check(bore_walls(result.Shape, fx.PASSAGE_DIAMETER)[0] == 1 and bore_walls(result.Shape, SECOND_PASSAGE)[0] == 1,
              "gap %.2f mm: both protected passages survive" % gap)
        if gap > 0.0:
            check(rep["ready"] is False and bool(rep["not_ready_because"]),
                  "gap %.2f mm: not ready while the gap is unresolved" % gap, str(rep["not_ready_because"][:2]))
        else:
            check(rep["ready"] is False or not rep["not_ready_because"],
                  "touching bodies: ready flag and reasons agree", "ready=%s because=%s" % (rep["ready"], rep["not_ready_because"][:2]))
        FoamApp.closeDocument(doc.Name)


def scenario_clean_and_negative():
    print("[q08] C. clean variant, unprotected passage, refusals")
    doc, run, graph = session("c")
    obj = add(doc, fx.build_shape(gap=False, duplicates=False, sliver=False), "Clean")
    d0 = digest(obj.Shape)
    r = run("PREP.AUTO", target=obj.Name, preset="internal_flow")
    rep = artifact(r, "autoprep_report")
    check(rep is not None, "clean assembly: report returned", str(r.message)[:100])
    if rep is not None:
        gap_reasons = [x for x in rep["not_ready_because"] if "gap" in str(x).lower() or "sliver" in str(x).lower()]
        check(not gap_reasons, "clean assembly is not blamed for a gap/sliver it does not have", str(gap_reasons[:2]))
        check(rep["ready"] == (not rep["not_ready_because"]), "ready flag agrees with the reasons list",
              "ready=%s reasons=%s" % (rep["ready"], rep["not_ready_because"][:2]))
    check(digest(doc.getObject(obj.Name).Shape) == d0, "clean assembly: original retained byte-for-byte")
    FoamApp.closeDocument(doc.Name)

    doc, run, graph = session("u")
    obj = add(doc, fx.build_shape(), "Unprotected")
    s0 = obj.Shape
    p0 = bore_walls(s0, fx.PASSAGE_DIAMETER)
    r = run("PREP.AUTO", target=obj.Name, preset="external_aero")
    rep = artifact(r, "autoprep_report")
    result = doc.getObject(rep["result"]) if rep and rep.get("result") else None
    if result is not None:
        kept = bore_walls(result.Shape, fx.PASSAGE_DIAMETER) == p0
        holes = next((st for st in rep["stages"] if st["stage"] == "holes"), {})
        listed = holes.get("status") == "applied" and bool((holes.get("review") or {}).get("findings"))
        check(kept or listed,
              "unprotected passage under external_aero: kept, or its removal is a listed finding of the holes stage",
              "kept=%s holes stage=%s findings=%d" % (kept, holes.get("status"), len((holes.get("review") or {}).get("findings", []))))
        check(rep["ready"] is False, "unprotected dirty assembly is still not ready")
    else:
        check(False, "unprotected run produced a result", str(r.message)[:120])
    FoamApp.closeDocument(doc.Name)

    doc, run, graph = session("n")
    head, count = graph.head, len(doc.Objects)
    r = run("PREP.AUTO", target="NoSuchBody", preset="external_aero")
    check(not r.succeeded and len(doc.Objects) == count and graph.head == head,
          "unknown target refused with no change", str(r.message)[:140])
    check(len(str(r.message)) > 15 and "NoSuchBody" in str(r.message), "the refusal names the target (actionable)", str(r.message)[:140])
    FoamApp.closeDocument(doc.Name)


def main():
    print("[q08] Q08 dirty assembly + protected passages")
    scenario_two_passages()
    scenario_gap_sweep()
    scenario_clean_and_negative()
    print("\n" + "=" * 72)
    if _failures:
        print("Q08 CHECK: FAILED (%d)" % len(_failures))
        for f in _failures:
            print("  - " + f)
        return 1
    print("Q08 CHECK: ALL CHECKS PASSED")
    return 0


def _run():
    try:
        return main()
    except Exception:
        import traceback
        traceback.print_exc()
        print("  [FAIL] check raised")
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_run())
