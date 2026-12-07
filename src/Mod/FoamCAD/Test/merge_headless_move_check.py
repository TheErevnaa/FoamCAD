# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.BODY.MERGE: a merged Body moved by a headless script moves as one.

A script run by FoamCADCmd sets the base Body's Placement directly, outside
the facade and with no GUI. The App-side merge observer, registered by the
module's Init.py, carries the merged tool Bodies along at once; inside an
open transaction the move and the tools' move are one undo step.
A facade op that moves the merged Body lists the carried tools in its
`modified` result.

Run:  foamcadcmd Test/merge_headless_move_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def close(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def mm(v):
    return Quantity(float(v), "mm")


def main() -> int:
    check(not FoamApp.GuiUp, "running headless (no GUI)")
    doc = FoamApp.newDocument("merge_headless_move")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    register_direct(facade)
    counter = [0]

    def run(command_id, **params):
        counter[0] += 1
        return facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"mh-{counter[0]}", params=params))

    names = []
    for x in (0, 10):
        r = run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(20),
                position=(mm(x), mm(0), mm(0)))
        names.append(r.created[0].identifier)
    r = run("CAD.BODY.MERGE", base=names[0], tools=[names[1]])
    merge = next(doc.getObject(e.identifier) for e in r.created
                 if doc.getObject(e.identifier).TypeId == "PartDesign::Boolean")
    body = merge.getParentGeoFeatureGroup()
    tool = merge.Group[0].LinkedObject
    box = body.Shape.BoundBox
    check(r.succeeded and close(box.XMin, 0) and close(box.XMax, 30), "merge: one Body x 0..30")

    print("[1] Placement set directly, no transaction")
    body.Placement = FoamApp.Placement(FoamApp.Vector(50, 0, 0), FoamApp.Rotation())
    doc.recompute()
    box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
    check(close(box.XMin, 50) and close(box.XMax, 80) and close(body.Shape.Volume, 30 * 20 * 20),
          "merged result moves as one, x %.3f..%.3f == 50..80" % (box.XMin, box.XMax))
    check(close(tbox.XMin, 60) and close(tbox.XMax, 80),
          "the hidden tool Body followed, x %.3f..%.3f == 60..80" % (tbox.XMin, tbox.XMax))

    print("[2] Placement set inside an open transaction, then undo")
    doc.UndoMode = 1
    undo_before = doc.UndoCount
    doc.openTransaction("Script move")
    body.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation())
    doc.commitTransaction()
    doc.recompute()
    box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
    check(close(box.XMin, 100) and close(box.XMax, 130) and close(tbox.XMin, 110),
          "move in a transaction: x %.3f..%.3f / tool %.3f == 100..130 / 110"
          % (box.XMin, box.XMax, tbox.XMin))
    check(doc.UndoCount == undo_before + 1,
          "the move and the tools' move are one undo step (%d -> %d)" % (undo_before, doc.UndoCount))
    doc.undo()
    doc.recompute()
    box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
    check(close(box.XMin, 50) and close(box.XMax, 80) and close(tbox.XMin, 60),
          "one undo puts base and tool back, x %.3f..%.3f / tool %.3f == 50..80 / 60"
          % (box.XMin, box.XMax, tbox.XMin))
    doc.redo()
    doc.recompute()
    box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
    check(close(box.XMin, 100) and close(tbox.XMin, 110),
          "redo moves both again, x %.3f / tool %.3f" % (box.XMin, tbox.XMin))

    print("[3] a later facade operation does not move the tool a second time")
    r = run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(5), width=mm(5), height=mm(5),
            position=(mm(0), mm(200), mm(0)))
    tbox = tool.Shape.BoundBox
    check(r.succeeded and close(tbox.XMin, 110), "tool stays at x %.3f == 110" % tbox.XMin)
    check(tool.Name not in [e.identifier for e in r.modified],
          "an earlier script move is not reported by a later operation")

    # ISSUE-25 limit: a facade op that itself sets the merged Body's Placement
    # must list the tools it carried along in `modified`.
    for step, (command_id, x) in enumerate((("CAD.ASSEMBLY.PLACE", 150), ("DIRECT.MOVE.BODY", 170)), 4):
        print("[%d] %s moves the merged Body" % (step, command_id))
        undo_before = doc.UndoCount
        r = run(command_id, target=body.Name, frame="World", position=(mm(x), mm(0), mm(0)))
        box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
        modified = [e.identifier for e in r.modified]
        check(r.succeeded and close(box.XMin, x) and close(box.XMax, x + 30) and close(tbox.XMin, x + 10),
              "moved as one, once: x %.3f..%.3f / tool %.3f == %d..%d / %d"
              % (box.XMin, box.XMax, tbox.XMin, x, x + 30, x + 10))
        check(body.Name in modified and tool.Name in modified,
              "modified lists the Body and the tool it carried: %s" % modified)
        check(modified.count(tool.Name) == 1, "the tool is listed once")
        check(doc.UndoCount == undo_before + 1, "one undo step (%d -> %d)" % (undo_before, doc.UndoCount))
    FoamApp.closeDocument(doc.Name)

    print("")
    print("MERGE HEADLESS MOVE CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else
                                            "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
