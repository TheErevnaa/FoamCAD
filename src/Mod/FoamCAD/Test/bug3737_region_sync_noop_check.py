# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3737/3971 (PLAN-027 R739): a region sync that changes nothing adds no undo step, headless.

Leaving a sketch with no edit runs CAD.SKETCH.REGION.SYNC (Gui/draw_session.py, BUG-3730). Its regions are as they
were, yet each leave committed a "FoamCAD: Sketch Regions" undo step. D20: such a sync is a quiet "no change" with
no revision and no undo step. A sync after a real edit still commits.

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/bug3737_region_sync_noop_check.py   (Distribution/run_checks.py --only bug3737_region_sync_noop_check.py)
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402,F401

_spec = importlib.util.spec_from_file_location("solid_ft1_check_for_3737", str(Path(__file__).with_name("solid_ft1_check.py")))
_ft1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ft1)

Env = _ft1.Env
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _kinds(result):
    return [a.kind for a in result.artifacts]


def surface_sync(env: Env) -> None:
    print("[1] a planar sketch region, synced again with no edit")
    env.doc.UndoMode = 1
    sk = env.rect("NoEdit", 20, 10, plane="XY")
    first = env.run("CAD.SKETCH.REGION.SYNC", source=sk)
    check(first.succeeded and "no_change" not in _kinds(first) and first.new_revision is not None,
          f"the first sync makes the region and commits ({first.message[:100]})")
    head, undos = env.graph.head, env.doc.UndoCount
    again = env.run("CAD.SKETCH.REGION.SYNC", source=sk)
    check(again.succeeded, f"a sync with no edit succeeds ({again.status})")
    check("no_change" in _kinds(again), f"it is a D20 no-change ({again.message[:120]})")
    check(env.doc.UndoCount == undos, f"it adds no undo step ({undos} -> {env.doc.UndoCount})")
    check(env.graph.head == head, "it makes no revision")
    check("sketch_region_sync" in _kinds(again), "it still names the region for the selection hand-over")
    sketch = env.doc.getObject(sk)
    import Part  # noqa: PLC0415
    centre = sketch.Shape.BoundBox.Center
    # an edit: a hole in the region. No document recompute: that would rebuild the derived surface outside any
    # command, and the sync would rightly find nothing left to change (in the GUI the edit's own transaction holds it)
    sketch.addGeometry(Part.Circle(centre, FoamApp.Vector(0, 0, 1), 2.0))
    sketch.recompute()   # the sketch alone, as the solver does in an edit
    edited = env.run("CAD.SKETCH.REGION.SYNC", source=sk)
    area = env.doc.getObject(f"{sk}_Surface").Shape.Area
    check(edited.succeeded and "no_change" not in _kinds(edited) and env.doc.UndoCount == undos + 1,
          f"a sync after an edit commits one step (area {area:g}, faces {len(env.doc.getObject(sk + '_Surface').Shape.Faces)}, "
          f"undo {env.doc.UndoCount}, {_kinds(edited)}, {edited.message[:160]})")


def open_profile(env: Env) -> None:
    print("[2] a sketch with no closed profile")
    import Part  # noqa: PLC0415
    env.doc.UndoMode = 1
    sketch = env.doc.addObject("Sketcher::SketchObject", "Open")
    sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 0, 0)))
    env.doc.recompute()
    undos = env.doc.UndoCount
    result = env.run("CAD.SKETCH.REGION.SYNC", source="Open")
    check(result.succeeded and env.doc.UndoCount == undos,
          f"a sync with nothing to make adds no undo step ({undos} -> {env.doc.UndoCount}, {result.message[:80]})")


def main() -> None:
    for fn, name in ((surface_sync, "b3737_surface"), (open_profile, "b3737_open")):
        try:
            fn(Env(name))
        except Exception as exc:  # noqa: BLE001 - a crash is a failed section, not a skipped one
            import traceback

            traceback.print_exc()
            check(False, f"{fn.__name__} raised {type(exc).__name__}: {exc}")
    print(f"\n{'FAILED' if _failures else 'OK'}: {len(_failures)} failure(s)", flush=True)
    for failure in _failures:
        print(f"  FAIL: {failure}", flush=True)
    if _failures:
        raise SystemExit(1)


main()
