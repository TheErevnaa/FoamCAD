# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 T5: scheduler round trip on a warm subprocess pool, against the same ops run inline."""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig  # noqa: E402

N = 25


def pct(values, q):
    return sorted(values)[min(len(values) - 1, int(q * len(values)))]


rig = Rig(workers=2)
try:
    rig.facade.scheduler = rig.sched
    t_pool = []
    steps = []
    for i in range(N):
        undo = rig.doc.UndoCount
        t = time.perf_counter()
        r = rig.sched.submit(rig.box("P%d" % i))
        ok = rig.pump(lambda: r.done)
        t_pool.append((time.perf_counter() - t) * 1000)
        steps.append(rig.doc.UndoCount - undo)
        if not ok or r.outcome != "COMMITTED":
            check(False, "task %d committed (%s %s)" % (i, r.outcome, r.detail))
            break
    rig.facade.scheduler = None
    t_inline = []
    for i in range(N):
        t = time.perf_counter()
        rig.facade.execute(rig.box("I%d" % i))
        t_inline.append((time.perf_counter() - t) * 1000)
    print("inline ms p50=%.1f p95=%.1f | pool round trip ms p50=%.1f p95=%.1f" % (
        statistics.median(t_inline), pct(t_inline, .95), statistics.median(t_pool), pct(t_pool, .95)), flush=True)
    check(len(t_pool) == N, "all %d pool tasks completed" % N)
    over = statistics.median(t_pool) - statistics.median(t_inline)
    check(over < 60.0, "pool p50 overhead over inline under 60 ms (%.1f ms)" % over)
    check(pct(t_pool, .95) < 250.0, "pool p95 under 250 ms (%.1f ms)" % pct(t_pool, .95))
    # the undo stack is capped (20 here), so only the first tasks are counted
    check(steps[:10] == [1] * 10, "one undo step per command (first 10 tasks: %s)" % steps[:10])
finally:
    rig.close()
finish("sched_latency_check")
