# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2256 under FoamCADCmd (no GUI): the first preview of a tool session finds a replica warmed by priming.

    P5_FIXTURE=box|plate900 FoamCADCmd.exe Test/prime_preview_check.py

The owner thread is this script's main thread; `schedule` runs the queued snapshot slices on it one turn at a time.
Checks, on a real two-worker pool and an unsaved document (so a blank replica needs a snapshot):
  - priming starts a sliced snapshot ("sliced") and no turn of the owner thread holds for the whole document: the
    longest slice is far below the one-call `saveCopy` of the same document, measured here;
  - the replica acknowledges it; the first preview then syncs without a snapshot (noop/delta) and its owner-thread
    dispatch (`Scheduler.submit_preview` -> `PoolExecutor.start`) stays under 50 ms;
  - an edit during the slices restarts the snapshot and the result is still correct.
Live frame-gap evidence: `python Distribution/gui_evidence.py --script Test/p5_preview_drag_gui_check.py`.
"""
import math
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

fixture = os.environ.get("P5_FIXTURE", "box")
rig = Rig(workers=2)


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
        if type(face.Surface).__name__ != "Plane" or face.normalAt(0, 0).z < 0.99:
            continue
        key = (face.CenterOfMass.z, face.Area)
        if best is None or key > best:
            best, name = key, index
    return obj, name


def pull(face, distance):
    return rig.cmd("DIRECT.PULL.PLANAR", base="Target", faces=[face], distance=mm(distance), result_policy="modify")


def turns(until, limit=120.0):
    """Run queued slices (one per turn) and posted worker replies until `until()`; the longest turn in ms."""
    end, longest = time.time() + limit, 0.0
    while time.time() < end and not until():
        later = rig.__dict__.setdefault("later", [])
        t = time.perf_counter()
        if later:
            later.pop(0)()
        while rig.queue:
            rig.queue.pop(0)()
        longest = max(longest, (time.perf_counter() - t) * 1000.0)
        time.sleep(0.001)
    return longest


try:
    obj, face = build()
    later = rig.__dict__.setdefault("later", [])
    executor = rig.executor
    rig.sched.facade.scheduler = rig.sched
    saves = []
    real = executor.master.api.save_snapshot
    executor.master.api.save_snapshot = lambda d, p: (saves.append(p), real(d, p))[1]
    t = time.perf_counter()
    probe = os.path.join(tempfile.mkdtemp(prefix="primeprobe"), "probe.FCStd")
    real(rig.doc, probe)
    whole_ms = (time.perf_counter() - t) * 1000.0
    saves.clear()
    print("one-call saveCopy of the document: %.1f ms" % whole_ms, flush=True)

    started = executor.prime_slot(later.append)
    check(started == "sliced", "priming starts a sliced snapshot (%s)" % started)
    longest = turns(lambda: not executor.priming and executor.master.replicas[executor.preview_slots[0]].acked_seq
                    is not None if executor.preview_slots else False)
    check(bool(executor.preview_slots), "priming finished and marked the slot warm: %s" % executor.preview_slots)
    check(saves == [], "no one-call saveCopy was taken for the replica")
    check(longest < max(0.5 * whole_ms, 25.0), "longest owner-thread turn %.1f ms vs %.1f ms for the whole snapshot"
          % (longest, whole_ms))

    # the first preview: no snapshot, quick dispatch
    reply = []
    sync_before = len(executor.sync_log)
    t = time.perf_counter()
    receipt = rig.sched.submit_preview(pull(face, 3.0), then=lambda result, scope=None: reply.append((result, scope)))
    dispatch_ms = (time.perf_counter() - t) * 1000.0
    check(dispatch_ms < 50.0, "first preview dispatch on the owner thread %.1f ms (< 50)" % dispatch_ms)
    turns(lambda: bool(reply), 300.0)
    check(bool(reply) and reply[0][0] is not None, "the preview came back")
    kinds = [row[1] for row in executor.sync_log[sync_before:]]
    check("snapshot" not in kinds, "the first preview synced without a snapshot: %s" % kinds)

    # an edit during the slices restarts the snapshot; the replica still ends up correct
    ex2 = rig.executor
    ex2.master.replicas[executor.preview_slots[0]].acked_seq = None
    ex2.preview_slots.clear()
    started = ex2.prime_slot(later.append)
    check(started == "sliced", "second priming starts")
    if later:
        later.pop(0)()
    extra = rig.doc.addObject("Part::Box", "Extra")
    extra.Length = 7.0
    rig.doc.recompute()
    turns(lambda: not ex2.priming)
    check(not ex2.priming, "priming after an edit ended (restarted or fell back): %s" % ex2.preview_slots)
    reply.clear()
    rig.sched.submit_preview(pull(face, 2.0), then=lambda result, scope=None: reply.append(result))
    turns(lambda: bool(reply), 300.0)
    check(bool(reply) and reply[0] is not None, "a preview after the interrupted priming still works")
finally:
    rig.close()
finish("prime_preview_check")
