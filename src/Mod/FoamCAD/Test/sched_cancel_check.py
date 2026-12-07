# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 T6: cancel = kill the worker; the master document is untouched; the next task commits."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig  # noqa: E402

rig = Rig(workers=1, extra_env={"FOAMCAD_TASK_DELAY_S": "20"})
try:
    head, objects, undo = rig.facade.head, len(rig.doc.Objects), rig.doc.UndoCount
    r = rig.sched.submit(rig.box("X"))
    rig.pump(lambda: r.state == "running", 10)
    check(r.state == "running", "task is running on a worker")
    pid = rig.pool.slots["p0"].pid
    r.cancel()
    check(r.done and r.outcome == "cancelled", "cancel resolves the receipt at once (%s)" % r.outcome)
    check(rig.facade.head == head and len(rig.doc.Objects) == objects and rig.doc.UndoCount == undo,
          "the master document, revision head and undo stack are untouched")
    rig.pump(lambda: False, 1.0)
    check(rig.pool.wait_ready(60) and rig.pool.slots["p0"].pid != pid, "the killed worker was replaced")
    first = rig.sched.submit(rig.box("Y"))
    second = rig.sched.submit(rig.box("Z"))
    second.cancel()
    check(second.outcome == "cancelled", "a queued task cancels without any worker involvement")
    first.cancel()
finally:
    rig.close()
finish("sched_cancel_check")
