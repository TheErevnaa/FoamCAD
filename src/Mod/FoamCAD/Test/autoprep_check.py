# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q08-lite: Auto-Prep on a dirty assembly with a protected thin passage.

Proves, on the shared fixture (Test/_autoprep_fixture.py):
  * a protected passage is refused when a repair is aimed at it, and left
    geometrically unchanged by PREP.AUTO;
  * the repair is bounded and reviewed: PREP.AUTO in DRY_RUN reports per-stage
    deviation and volume change and commits nothing; Apply is one revision and
    the original is retained;
  * the 0.05 mm gap is reported, not closed, and the run is not called ready;
  * duplicates and the sliver go;
  * a second run changes nothing (idempotent).

Judged by [PASS]/[FAIL] lines.  Run:  foamcadcmd Test/autoprep_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

import _autoprep_fixture as fx  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _setup(tag):
    doc = FoamApp.newDocument(f"autoprep_{tag}")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_prep(facade)

    def run(cid, **params):
        _counter[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, mode=mode,
                                      idempotency_key=f"ap-{_counter[0]}", params=params))
    return doc, run, graph


def _artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def _passage(shape):
    """(count, area) of 0.8 mm bore walls: the geometry the passage compare uses."""
    faces = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"
             and abs(f.Surface.Radius - fx.PASSAGE_DIAMETER / 2.0) < 1e-6]
    return len(faces), round(sum(f.Area for f in faces), 6)


def _volume(shape):
    return sum(s.Volume for s in shape.Solids)


def main():
    print("[autoprep] Q08-lite dirty assembly")
    doc, run, graph = _setup("a")
    obj = fx.build(doc)
    shape0 = obj.Shape
    check(len(shape0.Solids) == 3, "fixture has 3 solids (plate, block, duplicate block)")
    passage0 = _passage(shape0)
    check(passage0[0] == 1, "fixture has exactly one 0.8 mm passage wall")
    vol0 = _volume(shape0)

    r = run("PREP.PROTECT", target=obj.Name, faces=[fx.passage_face_index(shape0)], label="bleed passage")
    print("     PROTECT ->", r.status, str(r.message)[:120])
    check("refus" not in str(r.status).lower() and "fail" not in str(r.status).lower(),
          "PREP.PROTECT accepted")

    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=[fx.passage_face_index(shape0)])
    text = " ".join([str(r.message)] + [str(w) for w in r.warnings]).lower()
    print("     DEFEATURE ->", r.status, str(r.message)[:160])
    check("protect" in text and "face" in text, "defeature aimed at the passage names the protection")
    check(_passage(obj.Shape) == passage0, "passage geometry unchanged after the refused defeature")

    head = graph.head
    objects_before = len(doc.Objects)
    r = run("PREP.AUTO", target=obj.Name, preset="external_aero", _mode=ExecutionMode.DRY_RUN)
    rep = _artifact(r, "autoprep_report")
    check(rep is not None, "DRY_RUN returns an autoprep_report")
    check(len(doc.Objects) == objects_before and graph.head == head, "DRY_RUN committed nothing")
    if rep:
        for st in rep["stages"]:
            print("     ", st["stage"], st["status"], st.get("max_deviation_mm"), st.get("volume_change_mm3"),
                  st["message"][:150])
        geo = [s for s in rep["stages"] if s["status"] == "applied" and s["stage"] != "check"]
        check(bool(geo) and all(s.get("max_deviation_mm") is not None and s.get("volume_change_mm3") is not None
                                for s in geo),
              "every applied stage reports deviation and volume change before Apply")
        check(_artifact(r, "prep_review") is not None, "per-stage prep_review artifacts are present")

    r = run("PREP.AUTO", target=obj.Name, preset="external_aero")
    rep = _artifact(r, "autoprep_report")
    check(rep is not None and rep["changed"], "PREP.AUTO changed the model")
    check(graph.head != head, "Apply is a new revision")
    result = doc.getObject(rep["result"]) if rep and rep["result"] else None
    check(result is not None and doc.getObject(obj.Name) is not None, "result exists and the original is retained")
    if result is None:
        return _finish()
    check(len(result.Shape.Solids) == 2, "duplicate solid removed (3 -> 2 solids)")
    check(_passage(result.Shape) == passage0,
          "protected passage unchanged: %s == %s" % (_passage(result.Shape), passage0))
    vol1 = _volume(result.Shape)
    expected = vol0 - fx.BLOCK[0] * fx.BLOCK[1] * fx.BLOCK[2]
    check(abs(vol1 - expected) < 0.5 * fx.BLOCK[0],
          "volume change is the duplicate block plus bounded detail (%.3f -> %.3f)" % (vol0, vol1))
    small0 = sum(1 for f in shape0.Faces if f.Area < 0.5)
    small1 = sum(1 for f in result.Shape.Faces if f.Area < 0.5)
    check(small0 > 0 and small1 == 0, "sliver faces removed (%d -> %d faces under 0.5 mm^2)" % (small0, small1))
    budget = rep["parameters"]["max_deviation_mm"]
    check(all((s.get("max_deviation_mm") or 0) <= budget + 1e-9 for s in rep["stages"]),
          "no stage exceeded the deviation budget (%.4f mm)" % budget)
    xs = sorted(s.BoundBox.XMin for s in result.Shape.Solids)
    check(abs(xs[1] - (fx.PLATE[0] + fx.GAP_MM)) < 1e-6, "the %.2f mm gap was reported, not closed" % fx.GAP_MM)
    check(rep["ready"] is False and bool(rep["not_ready_because"]),
          "not called ready with an unresolved fault: %s" % rep["not_ready_because"][:2])
    check(rep["protected"]["intact"], "report says protection intact")
    check("not ready" in " ".join(str(w) for w in r.warnings).lower(), "warning says not ready")

    count2 = len(doc.Objects)
    faces1 = len(result.Shape.Faces)
    r2 = run("PREP.AUTO", target=result.Name, preset="external_aero")
    rep2 = _artifact(r2, "autoprep_report")
    check(rep2 is not None and rep2["changed"] is False, "second run reports no change")
    check(len(doc.Objects) == count2, "second run created no object")
    check(abs(_volume(result.Shape) - vol1) < 1e-9 and len(result.Shape.Faces) == faces1,
          "second run left the geometry identical")
    check(rep2 is not None and rep2["ready"] is False, "second run still not ready (gap persists)")

    doc3, run3, _g3 = _setup("c")
    o3 = fx.build(doc3, name="NoProtect", gap=False, duplicates=False, sliver=False)
    r4 = run3("PREP.AUTO", target=o3.Name, preset="internal_flow")
    rep4 = _artifact(r4, "autoprep_report")
    res4 = doc3.getObject(rep4["result"]) if rep4 and rep4["result"] else o3
    check(_passage(res4.Shape) == passage0, "internal_flow keeps a through passage even unprotected")
    return _finish()


def _finish():
    print("\n" + "=" * 72)
    if _failures:
        print(f"AUTOPREP CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("AUTOPREP CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
