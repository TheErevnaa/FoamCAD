# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T3: two independent heavy operations finish in <= 1.2 x the longer one, four in <= 1.5 x.

Run (headless, FoamCADCmd; see qual_common.py for the environment variables):
    FoamCADCmd.exe Distribution/qual_t3_independent.py          # QUAL_SMOKE=1 for the minutes-long smoke

Fixture: K independent Part::Box + cylinder-grid tools (K = 4). Each heavy op is CAD.BOOLEAN.CUT of one pair through the
scheduler and a pool of QUAL_WORKERS warm workers. For K in (2, 4): the solo time of each of the K ops is measured one
at a time (QUAL_REPS repetitions, median), L = the longest solo time; then the same K ops (new result names) are
submitted at once and the wall time to the last commit is compared with L. Every receipt must be COMMITTED.
"""
import os
import statistics

from qual_common import (SMOKE, Report, add_heavy, heavy_cut, holes, submit_all, warm)
from sched_pool_support import Rig

report = Report("qual_t3_independent")
WORKERS = int(os.environ.get("QUAL_WORKERS", "4"))
REPS = int(os.environ.get("QUAL_REPS", "1" if SMOKE else "3"))
TARGETS = {2: 1.2, 4: 1.5}

rig = Rig(workers=WORKERS)
try:
    # BUG-2244: fixtures first, then warm: every replica then holds the fixtures before anything is timed (warmed
    # first, the idle workers' first fixture sync fell inside the concurrent phase, a cost no solo op paid)
    fixtures = [add_heavy(rig.doc, "%d" % i) for i in range(4)]
    warm_wall, warm_outcomes = warm(rig, WORKERS)
    report.info("workers %d warm in %.2f s (%s); fixture %dx%d holes" % (WORKERS, warm_wall, set(warm_outcomes), holes(), holes()))
    results = {}
    for k in (2, 4):
        solo = []
        for i in range(k):
            times = []
            for rep in range(REPS):
                wall, (r,) = submit_all(rig, [heavy_cut(rig, *fixtures[i], "S%d_%d_%d" % (k, i, rep))])
                report.check(r.outcome == "COMMITTED", "solo op %d/%d rep %d committed (%s %s)" % (i, k, rep, r.outcome, r.detail))
                times.append(wall)
            solo.append(statistics.median(times))
        longest = max(solo)
        walls = []
        for rep in range(REPS):
            wall, receipts = submit_all(rig, [heavy_cut(rig, *fixtures[i], "C%d_%d_%d" % (k, i, rep)) for i in range(k)])
            report.check(all(r.outcome == "COMMITTED" for r in receipts),
                         "%d concurrent ops rep %d all committed (%s)" % (k, rep, [r.outcome for r in receipts]))
            walls.append(wall)
        concurrent = statistics.median(walls)
        ratio = concurrent / longest
        serial = sum(solo) / longest
        results[k] = {"solo_s": solo, "longest_solo_s": longest, "concurrent_wall_s": walls, "ratio": ratio,
                      "serial_ratio": serial, "target": TARGETS[k]}
        report.info("K=%d solo %s s | longest %.2f s | concurrent median %.2f s | ratio %.2f (serial would be %.2f)" % (
            k, ", ".join("%.2f" % s for s in solo), longest, concurrent, ratio, serial))
        report.check(ratio <= TARGETS[k], "T3: %d independent heavy ops in %.2f x the longer one (target <= %.1f)" % (
            k, ratio, TARGETS[k]), ratio=ratio, target=TARGETS[k])
    report.data["results"] = results
    report.data["workers"] = WORKERS
    report.data["holes"] = holes()
finally:
    rig.close()
    report.finish()
