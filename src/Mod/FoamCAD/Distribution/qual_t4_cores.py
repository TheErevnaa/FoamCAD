# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T4: one heavy operation uses >= 3.5 cores on average on an 8-core budget.

Run (headless, FoamCADCmd; QUAL_SMOKE=1 for the smoke): FoamCADCmd.exe Distribution/qual_t4_cores.py

The core budget is fixed at QUAL_BUDGET (default 8). One heavy Boolean (CAD.BOOLEAN.CUT of a box by an n x n cylinder
grid) runs alone through the scheduler on one worker; the cores used are the worker process's CPU seconds (kernel +
user, all its threads, from GetProcessTimes) over the op's wall time, from submit to commit. Also run inline
(FOAMCAD_EXECUTION=inline equivalent: the facade executes in this process) with this process's CPU seconds, for
reference. The Boolean is the only operation implemented here; validation, meshing and multi-body import are not
measured by this script (see REPORT).
"""
import os
import statistics
import time
from uuid import uuid4

from qual_common import SMOKE, Report, add_heavy, cpu_seconds, heavy_cut, holes, warm
from foamcad.facade import Actor, Command, Source
from sched_pool_support import Rig

report = Report("qual_t4_cores")
REPS = int(os.environ.get("QUAL_REPS", "2" if SMOKE else "3"))
TARGET = 3.5

rig = Rig(workers=1)
try:
    warm(rig, 1)
    pid = rig.pool.slots["p0"].pid
    fixtures = [add_heavy(rig.doc, "%d" % i) for i in range(REPS + 1)]
    pool_cores, pool_walls, inline_cores, inline_walls = [], [], [], []
    for rep in range(REPS):
        c0, t0 = cpu_seconds(pid), time.perf_counter()
        r = rig.sched.submit(heavy_cut(rig, *fixtures[rep], "P%d" % rep))
        rig.pump(lambda: r.done, 900)
        wall, c1 = time.perf_counter() - t0, cpu_seconds(pid)
        report.check(r.outcome == "COMMITTED", "pool op %d committed (%s %s)" % (rep, r.outcome, r.detail))
        pool_walls.append(wall)
        pool_cores.append((c1 - c0) / wall if c0 is not None and c1 is not None else float("nan"))
    for rep in range(REPS):
        c0, t0 = cpu_seconds(), time.perf_counter()
        # facade.scheduler is not set on the rig, so execute() runs inline in this process
        result = rig.facade.execute(Command("CAD.BOOLEAN.CUT", Actor.USER, Source.GUI, rig.facade.head, uuid4().hex,
                                            {"base": fixtures[rep][0], "tool": fixtures[rep][1], "name": "I%d" % rep}))
        wall, c1 = time.perf_counter() - t0, cpu_seconds()
        report.check(getattr(result, "succeeded", False), "inline op %d succeeded" % rep)
        inline_walls.append(wall)
        inline_cores.append((c1 - c0) / wall)
    cores = statistics.median(pool_cores)
    report.info("pool worker: wall %s s, cores %s | inline (reference): wall %s s, cores %s" % (
        ["%.2f" % w for w in pool_walls], ["%.2f" % c for c in pool_cores],
        ["%.2f" % w for w in inline_walls], ["%.2f" % c for c in inline_cores]))
    report.data.update(pool_cores=pool_cores, pool_walls=pool_walls, inline_cores=inline_cores,
                       inline_walls=inline_walls, holes=holes())
    report.check(cores >= TARGET, "T4: one heavy Boolean used %.2f cores on average (median of %d; target >= %.1f)" % (
        cores, REPS, TARGET), cores=cores, target=TARGET)
finally:
    rig.close()
    report.finish()
