# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 T8: a worker that dies mid-task: the task is retried on a fresh worker and commits once."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig  # noqa: E402

rig = Rig(workers=1, extra_env={"FOAMCAD_TASK_DELAY_S": "3"})
try:
    objects = len(rig.doc.Objects)
    r = rig.sched.submit(rig.box("F"))
    rig.pump(lambda: r.state == "running", 10)
    pid = rig.pool.slots["p0"].pid
    rig.pool.kill("p0")   # the process dies under the task; the executor is not told (a crash, not a cancel)
    ok = rig.pump(lambda: r.done, 120)
    check(ok, "the task finished after the worker died")
    check(r.outcome == "COMMITTED", "it committed on the replacement worker (%s %s)" % (r.outcome, r.detail))
    check(rig.pool.slots["p0"].pid != pid, "a new worker process serves the slot")
    check(len(rig.doc.Objects) == objects + 1, "exactly one object was added (no duplicate from the retry)")
    check(len(rig.facade.journal) == 1, "exactly one journal entry")
finally:
    rig.close()
finish("sched_fault_check")
