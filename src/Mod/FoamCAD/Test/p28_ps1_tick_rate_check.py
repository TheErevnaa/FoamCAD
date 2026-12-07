# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PS-1: coalesced parameter edits on real geometry, and how many ticks a second they run.

Three fixtures, one ranged parameter bound to a box Length in each:

  box       a lone box;
  groove    a box with a cylindrical groove cut through it (Part::Cut);
  heavy     a box with 60 holes (a Part::MultiFuse of 60 cylinders, cut from the box).

For each: PARAM.EDIT.BEGIN, TICKS coalesced PARAM.REGENERATE ticks over the range, PARAM.EDIT.COMMIT. The model
must follow every tick (volume by formula for box), the whole drag must be ONE undo step, Undo must put the start
value back, and CANCEL must restore the start value with no undo step. A refused value (Length 0) must roll back
to the last good value and say why. Ticks per second are printed (information; the machine is shared).

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd src/Mod/FoamCAD/Test/p28_ps1_tick_rate_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.facade import history  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

TICKS = 30
_failures = []


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _fixture(doc, kind):
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40.0, 30.0, 20.0
    if kind == "groove":
        cyl = doc.addObject("Part::Cylinder", "Groove")
        cyl.Radius, cyl.Height = 4.0, 30.0
        cyl.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 20), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), -90))
        cut = doc.addObject("Part::Cut", "Grooved")
        cut.Base, cut.Tool = box, cyl
    elif kind == "heavy":
        holes = []
        for index in range(60):
            cyl = doc.addObject("Part::Cylinder", "Hole%02d" % index)
            cyl.Radius, cyl.Height = 0.8, 20.0
            cyl.Placement.Base = FoamApp.Vector(3.0 + (index % 10) * 3.4, 3.0 + (index // 10) * 4.0, 0.0)
            holes.append(cyl)
        fuse = doc.addObject("Part::MultiFuse", "Holes")
        fuse.Shapes = holes
        cut = doc.addObject("Part::Cut", "Plate")
        cut.Base, cut.Tool = box, fuse
    doc.recompute()
    return box


def _payload(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def run_fixture(kind):
    print(f"--- {kind}")
    doc = FoamApp.newDocument("p28ps1_" + kind)
    doc.UndoMode = 1
    box = _fixture(doc, kind)
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_param(facade)
    for op, handler in history.HANDLERS.items():  # DOC.HISTORY.UNDO, as the GUI session registers it
        facade.register(op, handler)
    keys = [0]

    def run(cid, **params):
        keys[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, idempotency_key=f"{kind}-{keys[0]}",
                                      params=params))

    result = run("PARAM.REGISTER", name="Span", type="continuous", dimension="length", unit="mm",
                 value=Quantity(40.0, "mm"), minimum=Quantity(0.0, "mm"), maximum=Quantity(60.0, "mm"))
    check(result.succeeded, f"{kind}: Span registered ({result.message})")
    export = next(r["export_name"] for r in facade.parameters() if r["display_name"] == "Span")
    result = run("PARAM.BIND.PROPERTY", parameter=export, object="Box", property="Length")
    check(result.succeeded, f"{kind}: Span bound to Box.Length ({result.message})")
    shape = doc.getObject({"box": "Box", "groove": "Grooved", "heavy": "Plate"}[kind])

    # one drag: TICKS ticks, one undo step
    undo = doc.UndoCount
    begin = run("PARAM.EDIT.BEGIN", parameters=[export])
    check(begin.succeeded, f"{kind}: PARAM.EDIT.BEGIN ({begin.message})")
    token = (_payload(begin, "parameter_edit") or {}).get("token", "")
    values = [41.0 + 18.0 * i / (TICKS - 1) for i in range(TICKS)]
    followed = True
    began = time.perf_counter()
    for value in values:
        tick = run("PARAM.REGENERATE", coalesce=token, values={export: Quantity(value, "mm")})
        followed &= tick.succeeded and abs(box.Length.Value - value) < 1e-9
    seconds = time.perf_counter() - began
    final_volume = shape.Shape.Volume
    commit = run("PARAM.EDIT.COMMIT", token=token)
    check(commit.succeeded, f"{kind}: PARAM.EDIT.COMMIT ({commit.message})")
    check(followed, f"{kind}: the model followed every one of {TICKS} ticks")
    if kind == "box":
        check(abs(final_volume - values[-1] * 30.0 * 20.0) < 1e-6, f"{kind}: V {final_volume} == L*30*20")
    check(doc.UndoCount == undo + 1, f"{kind}: the drag is one undo step ({undo} -> {doc.UndoCount})")
    rate = TICKS / seconds if seconds > 0 else float("inf")
    print(f"  TICKS/S {kind}: {rate:.1f} ({seconds * 1000.0 / TICKS:.1f} ms per tick, {TICKS} ticks)", flush=True)
    # Undo through the facade, as Ctrl+Z does (the GUI's history observer, or DOC.HISTORY.UNDO): a bare doc.undo()
    # would take the model back and leave the parameter table at 59 (sync_semantics_from_document not run).
    undone = run("DOC.HISTORY.UNDO")
    span = next(r["value"] for r in facade.parameters() if r["export_name"] == export)
    check(undone.succeeded and abs(box.Length.Value - 40.0) < 1e-9 and abs(float(span) - 40.0) < 1e-9,
          f"{kind}: Undo puts Length and Span back to 40 ({box.Length.Value}, {span}): {undone.message}")

    # Esc: CANCEL restores the start value, no undo step
    facade_values = {r["export_name"]: r["value"] for r in facade.parameters()}
    start = float(facade_values[export])
    undo = doc.UndoCount
    begin = run("PARAM.EDIT.BEGIN", parameters=[export])
    token = (_payload(begin, "parameter_edit") or {}).get("token", "")
    run("PARAM.REGENERATE", coalesce=token, values={export: Quantity(55.0, "mm")})
    cancel = run("PARAM.EDIT.CANCEL", token=token)
    span = next(r["value"] for r in facade.parameters() if r["export_name"] == export)
    check(cancel.succeeded and abs(box.Length.Value - start) < 1e-9 and abs(float(span) - start) < 1e-9
          and doc.UndoCount == undo,
          f"{kind}: CANCEL restores Length {box.Length.Value} and Span {span} == {start}, undo {undo} -> "
          f"{doc.UndoCount}")

    # a refused tick rolls back to the last good value and says why
    begin = run("PARAM.EDIT.BEGIN", parameters=[export])
    token = (_payload(begin, "parameter_edit") or {}).get("token", "")
    run("PARAM.REGENERATE", coalesce=token, values={export: Quantity(45.0, "mm")})
    refused = run("PARAM.REGENERATE", coalesce=token, values={export: Quantity(0.0, "mm")})
    reason = _payload(refused, "parameter_edit_refused")
    check(not refused.succeeded and reason is not None and abs(box.Length.Value - 45.0) < 1e-9,
          f"{kind}: Length 0 refused, back at the last good 45 ({box.Length.Value}): {refused.message}")
    run("PARAM.EDIT.CANCEL", token=token)
    FoamApp.closeDocument(doc.Name)
    return rate


def main():
    print("=" * 72)
    print("PLAN-028 PS-1 COALESCED EDIT / TICK RATE CHECK")
    rates = {}
    for kind in ("box", "groove", "heavy"):
        try:
            rates[kind] = run_fixture(kind)
        except Exception as exc:  # noqa: BLE001 - a check reports, it does not crash
            import traceback
            traceback.print_exc()
            check(False, f"{kind}: fixture ran without exception ({exc})")
    print("TICK RATES: " + ", ".join(f"{k} {v:.1f}/s" for k, v in rates.items()), flush=True)
    if _failures:
        print(f"P28 PS-1 TICK RATE CHECK: {len(_failures)} FAILED")
        return 1
    print("P28 PS-1 TICK RATE CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
