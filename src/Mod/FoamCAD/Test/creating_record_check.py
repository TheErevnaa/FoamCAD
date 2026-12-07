"""Headless native check: loose results carry their creating record (A2-07, A4-11).

A Hole (Part::Cut) and a Surface curve (CAD.CURVE.BLEND) are committed through the facade; each result must
store ``Operation`` = its operation id and ``Params`` = ``{"params": {...}}`` holding exactly the declared
parameters given (picks as their ``Obj.SubN`` refs). Writing the record must leave the geometry, the undo step
count (one per command) and the touched state alone, the record must survive save and reopen, and a feature
made without it (a document saved before this change) simply has no record.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.cad import replay_feature  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

HOLE = dict(base="Box", face="Face6", diameter=mm(4), depth=mm(5), name="Drill", body=False)  # BUG-3023: loose Part result
BLEND = dict(start="L1.Edge1", start_end="end", end="L2.Edge1", end_end="start", continuity="G1", name="Bridge")


def build(records: bool):
    """A document with a box and two lines; Hole + Blend committed. Returns (doc, results, undo counts)."""
    doc = FoamApp.newDocument("CreatingRecord" + ("On" if records else "Off"))
    doc.UndoMode = 1
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    if records:
        register_all(facade)
    else:  # the handlers as they were before the record (what an older build wrote)
        register_all(facade)
        for op in replay_feature.RECORDED_OPERATIONS:
            handler = facade._handlers.get(op)
            facade._handlers[op] = getattr(handler, "__wrapped__", handler)
    counter = [0]

    def run(operation, **params):
        counter[0] += 1
        return facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, idempotency_key=f"rec-{counter[0]}",
                                      params=params))

    run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(10), name="Box")
    run("CAD.CURVE.CREATE", kind="polyline", name="L1", points=[[mm(0), mm(0), mm(30)], [mm(10), mm(0), mm(30)]])
    run("CAD.CURVE.CREATE", kind="polyline", name="L2", points=[[mm(20), mm(5), mm(35)], [mm(30), mm(5), mm(35)]])
    undo = [doc.UndoCount]
    out = {}
    for op, params in (("CAD.HOLE", HOLE), ("CAD.CURVE.BLEND", BLEND)):
        result = run(op, **params)
        undo.append(doc.UndoCount)
        out[op] = (result, doc.getObject(result.created[0].identifier) if result.succeeded and result.created
                   else None)
    run("CAD.CURVE.CREATE", kind="spline", name="Sp",
        points=[[mm(x), mm(y), mm(50)] for x, y in ((0, 0), (10, 6), (20, -4), (30, 2))])
    spline = doc.getObject("Sp")
    before_edit, count = getattr(spline, "Operation", None), doc.UndoCount
    edit = run("CAD.CURVE.EDIT", target="Sp", action="raise_degree", degree=4)
    out["edit"] = (edit, before_edit, getattr(spline, "Operation", None), getattr(spline, "Params", None),
                   doc.UndoCount - count)
    return doc, out, undo


def main():
    on = off = None
    path = os.path.join(tempfile.mkdtemp(prefix="foamcad_record_"), "record.FCStd")
    try:
        on, results, undo = build(True)
        off, plain, undo_off = build(False)
        for op, params in (("CAD.HOLE", HOLE), ("CAD.CURVE.BLEND", BLEND)):
            result, obj = results[op]
            check(f"{op} committed ({result.status.value}: {result.message})", obj is not None)
            if obj is None:
                continue
            check(f"{op}: {obj.Name} Operation = {getattr(obj, 'Operation', None)!r}",
                  getattr(obj, "Operation", None) == op)
            record = json.loads(getattr(obj, "Params", "") or "{}")
            stored = record.get("params", {})
            check(f"{op}: Params is {{'params': ...}} and round-trips through JSON",
                  set(record) == {"params"} and json.loads(json.dumps(record)) == record)
            check(f"{op}: stored keys {sorted(stored)} are exactly those given",
                  sorted(stored) == sorted(params))
            refs = {k: v for k, v in params.items() if isinstance(v, str) and "." in v}
            check(f"{op}: picks kept as Obj.SubN refs {refs}", all(stored.get(k) == v for k, v in refs.items()))
            check(f"{op}: the record does not leave the feature touched (state {obj.State})",
                  "Touched" not in obj.State)
            twin = plain[op][1]
            same = twin is not None and abs(twin.Shape.Volume - obj.Shape.Volume) < 1e-9 and \
                abs(twin.Shape.Length - obj.Shape.Length) < 1e-9 and not hasattr(twin, "Operation")
            check(f"{op}: same geometry as the handler without the record (volume {obj.Shape.Volume:.6f}, "
                  f"length {obj.Shape.Length:.6f})", same)
        check(f"one undo step per command: {undo} vs without record {undo_off}",
              undo == undo_off and all(b - a == 1 for a, b in zip(undo, undo[1:])))

        edit, before_edit, op_after, params_after, steps = results["edit"]
        check(f"CAD.CURVE.EDIT ({edit.status.value}: {edit.message}) clears the target's record: {before_edit!r} -> "
              f"{op_after!r}, {steps} undo step (without record {plain['edit'][4]})",
              edit.succeeded and before_edit == "CAD.CURVE.CREATE" and op_after == "" and params_after == ""
              and steps == 1 and plain["edit"][4] == 1)
        on.undo()
        spline = on.getObject("Sp")
        check(f"one Undo restores the record: {getattr(spline, 'Operation', None)!r}",
              spline is not None and spline.Operation == "CAD.CURVE.CREATE"
              and json.loads(spline.Params)["params"].get("name") == "Sp")
        hole = results["CAD.HOLE"][1]
        hole_name = hole.Name if hole is not None else "Drill"
        on.saveAs(path)
        FoamApp.closeDocument(on.Name)
        on = FoamApp.openDocument(path)
        back = on.getObject(hole_name)
        check(f"record survives save + reopen: {getattr(back, 'Operation', None)!r}",
              back is not None and back.Operation == "CAD.HOLE"
              and json.loads(back.Params)["params"]["face"] == "Face6")
        old = plain["CAD.HOLE"][1]
        check("a feature made without the record (older document) has none",
              old is not None and "Operation" not in old.PropertiesList and "Params" not in old.PropertiesList)
    finally:
        for doc in (on, off):
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print(f"creating_record_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
