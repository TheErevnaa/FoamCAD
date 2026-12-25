# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4809: a worker past its age limit finishes its edit, then is replaced; the next edit runs on the new process."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig  # noqa: E402

import FoamApp  # noqa: E402

rig = Rig(workers=2, extra_env={"FOAMCAD_TASK_DELAY_S": "3"})
try:
    rig.pool.WORN_SECONDS = 1.0          # both workers are older than this by now
    first = rig.sched.submit(rig.box("First"))
    rig.pump(lambda: bool(rig.pool.busy), 30)
    name = next(iter(rig.pool.busy))
    pids = {n: s.pid for n, s in rig.pool.slots.items()}
    replaced = []

    def turn():
        worn = rig.pool.replace_worn()
        if worn:
            replaced.append((worn, first.done))
        return first.done

    rig.pump(turn, 60)
    check(first.done and first.result is not None and first.result.succeeded, "the edit of the old worker finished")
    check(all(n != name for n, done in replaced if not done), "its worker was not replaced while it ran %s" % replaced)
    rig.pool.wait_ready(60, 2)
    rig.pump(lambda: turn() and any(n == name for n, _done in replaced), 30)
    check(any(n == name for n, _done in replaced), "it was replaced after the edit %s" % replaced)
    rig.pool.WORN_SECONDS = 1e9
    rig.pool.wait_ready(60, 2)
    check(rig.pool.slots[name].pid != pids[name], "a new process has its place")
    second = rig.sched.submit(rig.box("Second", 30))
    rig.pump(lambda: second.done, 60)
    check(second.done and second.result is not None and second.result.succeeded, "the next edit works")
    check(abs(rig.doc.getObject("Second").Shape.Volume - 1500.0) < 1e-6, "its result is right")
finally:
    rig.close()
    FoamApp.closeDocument(rig.doc.Name)
finish("bug4809_worn_worker_check")
