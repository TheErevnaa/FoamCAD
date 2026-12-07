# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P5 W5-PREVHOOK: the scheduler's preview task on real subprocess workers (FoamCADCmd, no GUI).

    P5_FIXTURE=box|plate900 FoamCADCmd.exe Test/sched_preview_check.py     (P5_OUT=<dir> writes <fixture>-sched-preview.json)

Checks, against the same preview computed inline (`geometry_preview` on the master):
  - the worker's preview equals the inline one (artifact objects and volumes to 1e-9 relative, same scope);
  - a preview changes nothing on the master: document seq, objects, undo stack, journal, revision head;
  - latency: cold (first request, the replica snapshot) and warm (the next ones);
  - cancel: queued -> then(None, None); running -> then(None, None), no worker kill, the next preview still works.
"""
import json
import math
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402
from foamcad.facade.preview import geometry_preview  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402

fixture = os.environ.get("P5_FIXTURE", "box")
rig = Rig(workers=int(os.environ.get("P5_WORKERS", "2")))
record = {"fixture": fixture}


def build():
    if fixture == "box":
        obj = rig.doc.addObject("Part::Box", "Target")
        obj.Length, obj.Width, obj.Height = 30.0, 10.0, 10.0
    else:
        base = Part.makeBox(1200, 1200, 20)
        cyl = Part.makeCompound([Part.makeCylinder(4, 40, FoamApp.Vector(20 + 38 * i, 20 + 38 * j, -10))
                                 for i in range(30) for j in range(30)])
        obj = rig.doc.addObject("Part::Feature", "Target")
        obj.Shape = base.cut(cyl)
    rig.doc.recompute()
    best, name = None, None
    for index, face in enumerate(obj.Shape.Faces, 1):
        try:
            normal = face.normalAt(0, 0)
        except Exception:  # noqa: BLE001
            continue
        if type(face.Surface).__name__ != "Plane" or normal.z < 0.99:
            continue
        key = (face.CenterOfMass.z, face.Area)
        if best is None or key > best:
            best, name = key, index
    return obj, name


def pull(distance):
    return rig.cmd("DIRECT.PULL.PLANAR", base="Target", faces=[face], distance=mm(distance), result_policy="modify")


def volumes(result):
    return {a.payload["object"]: a.payload["volume"] for a in result.artifacts
            if a.kind == "geometry-preview" and not a.payload.get("unchanged")}


try:
    target, face = build()
    rig.facade.scheduler = rig.sched
    api = FoamAppApi(FoamApp)

    def state():
        return (api.seq(rig.doc), len(rig.doc.Objects), rig.doc.UndoCount, len(rig.facade.journal), str(rig.facade.head))

    before = state()
    landed = []

    def then(result, scope):
        landed.append((result, scope, time.perf_counter()))

    def ask(distance, wait=True):
        landed.clear()
        t = time.perf_counter()
        receipt = rig.sched.submit_preview(pull(distance), then=then)
        if wait:
            rig.pump(lambda: bool(landed), 300.0)
        return receipt, t

    receipt, t = ask(5.0)
    cold = (landed[0][2] - t) * 1000 if landed else None
    record["cold_ms"] = cold
    check(bool(landed) and landed[0][0] is not None and landed[0][0].status.value == "PLANNED",
          "the first preview (cold replica) arrives as a PLANNED result (%s ms)" % (round(cold) if cold else None))
    worker_result, scope = landed[0][0], landed[0][1]
    check(any(a.kind == "geometry-preview" for a in worker_result.artifacts), "it carries geometry-preview artifacts")
    check(state() == before, "the master (seq, objects, undo stack, journal, head) is unchanged: %s" % (state(),))
    check(rig.sched.history == [], "no history entry, no job")

    inline = geometry_preview(rig.facade, pull(5.0), **({} if scope is None else {"scope": set(scope)}))
    mine, theirs = volumes(worker_result), volumes(inline)
    check(set(mine) == set(theirs) and all(math.isclose(mine[k], theirs[k], rel_tol=1e-9) for k in mine),
          "worker preview equals the inline preview: %d objects, volumes within 1e-9 (%s)" % (len(mine), sorted(mine)[:3]))
    check(state() == before, "the inline preview changed nothing either")
    record.update(scope=sorted(scope) if scope else None, objects=len(mine))

    warm = []
    for d in (3.0, 4.0, 6.0, 7.0, 8.0, 2.0):
        receipt, t = ask(d)
        warm.append((landed[0][2] - t) * 1000)
    warm.sort()
    record["warm_ms"] = warm
    check(len(warm) == 6, "six warm previews arrived (p50 %.0f ms, max %.0f ms)" % (warm[len(warm) // 2], warm[-1]))
    log = rig.sched.preview_log
    record["worker_timings"] = log[-6:]
    check(state() == before, "still unchanged after seven previews")
    kinds = [row[1] for row in rig.executor.sync_log]
    check(kinds.count("snapshot") <= 1 + int(os.environ.get("P5_WORKERS", "2")) and "noop" in kinds,
          "after the first snapshot the replica is in step (sync log: %s)" % (kinds,))

    # cancel: queued (every worker busy) and running -------------------------------------------------------------
    landed.clear()
    first = rig.sched.submit_preview(pull(1.0), then=then)
    second = rig.sched.submit_preview(pull(1.5), then=then)
    queued = rig.sched.submit_preview(pull(2.5), then=then)      # 2 workers: the third waits
    check(queued.state == "queued", "the third preview waits for a free worker")
    queued.cancel()
    queued.cancel()
    check(queued.outcome == "cancelled" and [x[0] for x in landed] == [None],
          "cancelling a queued preview calls then(None, None) once")
    running = first
    killed_before = len(rig.executor.killed)
    running.cancel()
    check(running.outcome == "cancelled" and len(rig.executor.killed) == killed_before,
          "cancelling a running preview resolves it at once without killing the worker")
    rig.pump(lambda: second.done, 300.0)
    nones = [x for x in landed if x[0] is None]
    check(len(nones) == 2 and second.outcome == "PLANNED" and len(landed) == 3,
          "then() calls: two cancels (None, None) and one real result (%d calls)" % len(landed))
    check(state() == before, "cancels changed nothing on the master")
    receipt, t = ask(9.0)
    check(bool(landed) and landed[0][0] is not None, "the next preview works after the cancels")
    check(rig.sched.idle() and rig.sched.jobs() == [], "previews are not jobs (idle, no job rows)")

    # a real command afterwards still commits one undo step ------------------------------------------------------
    undo = rig.doc.UndoCount
    r = rig.sched.submit(rig.box("After"))
    rig.pump(lambda: r.done, 120.0)
    check(r.outcome == "COMMITTED" and rig.doc.UndoCount - undo == 1,
          "a real command after the previews commits exactly one undo step (%s, %d)" % (r.outcome, rig.doc.UndoCount - undo))
    out = os.environ.get("P5_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / ("%s-sched-preview.json" % fixture)).write_text(json.dumps(record, indent=1, default=str),
                                                                    encoding="utf-8")
    print("  cold %s ms, warm p50 %.0f ms; worker timings: %s" % (round(cold) if cold else None, warm[len(warm) // 2],
                                                               log[-1] if log else None), flush=True)
finally:
    rig.facade.scheduler = None
    rig.close()
finish("sched_preview_check")
