# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T5: a trivial operation through the pool is <= 30 ms slower than inline (warm workers).

Run (headless, FoamCADCmd; QUAL_SMOKE=1 for the smoke): FoamCADCmd.exe Distribution/qual_t5_overhead.py

N trivial ops (CAD.PRIMITIVE.CREATE of a small box) are executed alternately through the scheduler on a warm pool and
inline on the same facade (pool round trip: submit to commit, pumping the owner queue like the GUI's queued signal;
inline: facade.execute). The overhead is the pool time minus the inline time; the verdict is on the median (p95 is
reported too). Complements Test/sched_latency_check.py, which reports the same ratio without a target.
"""
import os
import statistics
import time

from qual_common import SMOKE, Report, percentile, warm
from sched_pool_support import Rig

report = Report("qual_t5_overhead")
N = int(os.environ.get("QUAL_N", "15" if SMOKE else "100"))
TARGET_MS = 30.0

rig = Rig(workers=int(os.environ.get("QUAL_WORKERS", "2")))
try:
    warm(rig, 2)
    for i in range(3):   # settle the warm path: first deltas, first journal entries
        r = rig.sched.submit(rig.box("Settle%d" % i))
        rig.pump(lambda: r.done, 60)
    pool_ms, inline_ms = [], []
    for i in range(N):
        t = time.perf_counter()
        r = rig.sched.submit(rig.box("P%d" % i))
        rig.pump(lambda: r.done, 60)
        pool_ms.append((time.perf_counter() - t) * 1000)
        if r.outcome != "COMMITTED":
            report.check(False, "pool op %d committed (%s %s)" % (i, r.outcome, r.detail))
            break
        t = time.perf_counter()
        rig.facade.execute(rig.box("I%d" % i))
        inline_ms.append((time.perf_counter() - t) * 1000)
    n = min(len(pool_ms), len(inline_ms))
    deltas = [pool_ms[i] - inline_ms[i] for i in range(n)]
    p50 = statistics.median(deltas) if deltas else float("nan")
    report.info("n=%d | inline ms p50 %.1f p95 %.1f | pool ms p50 %.1f p95 %.1f | overhead ms p50 %.1f p95 %.1f max %.1f" % (
        n, statistics.median(inline_ms), percentile(inline_ms, 0.95), statistics.median(pool_ms),
        percentile(pool_ms, 0.95), p50, percentile(deltas, 0.95), max(deltas or [float("nan")])))
    report.data.update(n=n, pool_ms=pool_ms, inline_ms=inline_ms, overhead_p50_ms=p50,
                       overhead_p95_ms=percentile(deltas, 0.95))
    report.check(n == N, "all %d trivial ops completed" % N)
    report.check(p50 <= TARGET_MS, "T5: trivial op through the pool is %.1f ms slower than inline at the median "
                 "(target <= %.0f ms)" % (p50, TARGET_MS), overhead_p50_ms=p50, target_ms=TARGET_MS)
finally:
    rig.close()
    report.finish()
