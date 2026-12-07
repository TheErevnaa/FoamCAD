# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: an object a feature only references is not consumed (BUG-2508).

A B1 solid feature (cad.replay_feature) links every object its parameters name, so CAD.SCALE about="Other.Vertex1"
counted Other as consumed: the default STEP export and the model's bodies left it out although it stays shown. The
record now lists the inputs the result replaces (the scaled target), and only those are consumed.

Checks: CAD.SCALE S about Other.Vertex1 commits; Other stays a shown leaf (default export: Other and S_scaled), S is
hidden and not a leaf; after save/reopen the same; CAD.SCALE copy=true still keeps its target (BUG-2504).
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.agent.inspection import inspect_document  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.dispatch import top_level_objects  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def state(doc):
    leaves = sorted(o.Name for o in top_level_objects(doc) if getattr(getattr(o, "Shape", None), "Solids", None))
    shown = {o["id"]: o["visible"] for o in inspect_document(doc)["objects"]}
    return leaves, shown


def main():
    doc = FoamApp.newDocument("Bug2508")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    count = [0]

    def run(operation, **params):
        count[0] += 1
        result = facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                        expected_revision=graph.head, idempotency_key=f"b2508-{count[0]}",
                                        params=params))
        if not result.succeeded:
            print(f"  {operation}: {result.status.value} {result.message}", flush=True)
        return result

    def box(name, x):
        return run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(5), width=mm(5), height=mm(5),
                   position=[mm(x), mm(0), mm(0)])

    try:
        ok = [box("S", 0.0), box("Other", 40.0), run("CAD.SCALE", target=["S"], factor=2, about="Other.Vertex1",
                                                      name="S_scaled"),
              box("K", 80.0), run("CAD.SCALE", target=["K"], factor=2, copy=True, name="K_copy")]
        check(f"fixture: S scaled about Other.Vertex1, K scaled with copy=true ({[r.status.value for r in ok]})",
              all(r.succeeded for r in ok))
        leaves, shown = state(doc)
        check(f"Other, only referenced, stays a shown leaf; S is replaced: leaves {leaves}; Other shown "
              f"{shown.get('Other')}, S shown {shown.get('S')}",
              "Other" in leaves and shown.get("Other") is True and "S" not in leaves and shown.get("S") is False
              and "S_scaled" in leaves)
        check(f"CAD.SCALE copy=true keeps K a shown leaf: leaves {leaves}, K shown {shown.get('K')}",
              "K" in leaves and "K_copy" in leaves and shown.get("K") is True)
        path = os.path.join(tempfile.mkdtemp(prefix="bug2508_"), "ref.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        leaves, shown = state(doc)
        check(f"after save/reopen: leaves {leaves}", sorted(leaves) == ["K", "K_copy", "Other", "S_scaled"])
    finally:
        FoamApp.closeDocument(doc.Name)
    print(f"bug2508_reference_not_consumed_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
