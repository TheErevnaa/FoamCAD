# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T6: cancel of any running operation takes <= 1 s, leaves no orphan process and the document unchanged.

Run (headless, FoamCADCmd; QUAL_SMOKE=1 for the smoke): FoamCADCmd.exe Distribution/qual_t6_cancel.py

Per repetition: a heavy Boolean (CAD.BOOLEAN.CUT) is submitted, allowed to run for QUAL_RUN_S seconds, then cancelled.
Measured from the cancel call: seconds until the receipt resolves (cancelled), until the worker process that ran it is
gone, and until the pool has a ready replacement. Checked: the master document (object count, revision head, undo
count, journal length) is untouched, and afterwards every descendant process of this one is a current pool worker (the
supervisor's own helper processes, if any, are listed and counted as expected only when they are the workers' parents).
A queued (not yet running) op is cancelled too. Cancel latency is the worst of the repetitions.
"""
import os
import time

from qual_common import SMOKE, Report, add_heavy, descendants, heavy_cut, holes, is_alive, warm
from sched_pool_support import Rig

report = Report("qual_t6_cancel")
REPS = int(os.environ.get("QUAL_REPS", "3" if SMOKE else "10"))
RUN_S = float(os.environ.get("QUAL_RUN_S", "0.3"))
TARGET_S = 1.0
WORKERS = int(os.environ.get("QUAL_WORKERS", "2"))

rig = Rig(workers=WORKERS)
try:
    warm(rig, WORKERS)
    fixtures = [add_heavy(rig.doc, "%d" % i) for i in range(REPS + 1)]
    rows = []
    for rep in range(REPS):
        head, objects, undo, journal = rig.facade.head, len(rig.doc.Objects), rig.doc.UndoCount, len(rig.facade.journal)
        r = rig.sched.submit(heavy_cut(rig, *fixtures[rep], "Cx%d" % rep))
        rig.pump(lambda: r.state == "running", 60)
        slot = next((s for s in rig.pool.slots.values() if s.pid and rig.executor.busy.get(s.name) == r.task_id), None)
        pid = slot.pid if slot else None
        rig.pump(lambda: False, RUN_S)
        running = not r.done
        before = descendants()
        gen0 = slot.generation if slot else 0
        t0 = time.perf_counter()
        r.cancel()
        t_receipt = time.perf_counter() - t0 if r.done else None
        while not r.done and time.perf_counter() - t0 < 30:
            rig.pump(lambda: r.done, 0.001)
            t_receipt = time.perf_counter() - t0
        t_gone = None
        while pid and time.perf_counter() - t0 < 30:
            if not is_alive(pid):
                t_gone = time.perf_counter() - t0
                break
            time.sleep(0.002)
        unchanged = (rig.facade.head == head and len(rig.doc.Objects) == objects and rig.doc.UndoCount == undo
                     and len(rig.facade.journal) == journal)
        # the next op is submitted at once, without waiting for the replacement worker
        follow = rig.sched.submit(rig.box("Follow%d" % rep))
        rig.pump(lambda: follow.done, 120)
        rig.pump(lambda: all(sl.ready and sl.pid for sl in rig.pool.slots.values()) and
                 (slot is None or slot.generation > gen0), 60)
        ready = all(sl.ready and sl.pid for sl in rig.pool.slots.values())
        t_ready = time.perf_counter() - t0
        rig.pump(lambda: False, 0.3)
        live = {s.pid for s in rig.pool.slots.values() if s.pid}
        extra = {p: n for p, n in descendants().items() if p not in live}
        row = {"rep": rep, "was_running": running, "outcome": r.outcome, "receipt_s": t_receipt, "worker_gone_s": t_gone,
               "replacement_ready_s": t_ready if ready else None, "unchanged": unchanged, "follow_outcome": follow.outcome, "follow_detail": follow.detail, "old_pid": pid,
               "extra_processes": extra, "descendants_before": before}
        rows.append(row)
        report.info("rep %d: running=%s outcome=%s receipt %.3f s, worker gone %s s, replacement ready %.2f s, unchanged=%s, "
                    "follow-up op %s, other descendants=%s" % (rep, running, r.outcome, t_receipt or -1,
                                              "%.3f" % t_gone if t_gone is not None else "never", t_ready, unchanged, follow.outcome, extra))
    ran = [x for x in rows if x["was_running"]]
    report.data.update(rows=rows, holes=holes(), run_s=RUN_S)
    report.check(len(ran) == len(rows), "every cancel hit a running op (%d of %d; raise QUAL_HOLES if not)" % (len(ran), len(rows)))
    report.check(all(x["outcome"] == "cancelled" for x in ran), "every running op resolved 'cancelled'")
    worst = max([max(x["receipt_s"] or 0, x["worker_gone_s"] if x["worker_gone_s"] is not None else 99) for x in ran] or [99])
    report.data["worst_cancel_s"] = worst
    report.check(worst <= TARGET_S, "T6: worst cancel (receipt resolved AND worker process gone) %.3f s (target <= %.1f s)" % (
        worst, TARGET_S), worst_s=worst)
    report.check(all(x["unchanged"] for x in rows), "the master document, revision head, undo stack and journal were untouched")
    report.check(all(not x["extra_processes"] for x in rows), "no orphan process: every descendant is a current pool worker")
    report.check(all(x["follow_outcome"] == "COMMITTED" for x in rows),
                 "an op submitted right after a cancel commits on the replacement worker (%s)" % [
                     (x["follow_outcome"], x["follow_detail"]) for x in rows if x["follow_outcome"] != "COMMITTED"])
    report.check(all(x["replacement_ready_s"] is not None for x in rows), "the pool had a ready replacement after every cancel")
    # queued ops cancel with no worker involvement: every worker busy with a heavy op, trivial ops queued behind them
    busy = [rig.sched.submit(heavy_cut(rig, *fixtures[REPS], "Cq%d" % i)) for i in range(1)]
    rig.pump(lambda: all(r.state == "running" for r in busy), 60)
    rig.pump(lambda: False, 0.2)
    more = [rig.sched.submit(heavy_cut(rig, *fixtures[REPS], "Cr%d" % i)) for i in range(WORKERS - 1)]
    rig.pump(lambda: all(r.state == "running" for r in busy + more), 60)
    queued = [rig.sched.submit(rig.box("Q%d" % i)) for i in range(4)]
    t0 = time.perf_counter()
    for q in queued:
        q.cancel()
    cancelled = [q.outcome for q in queued]
    report.info("queued cancels resolved in %.3f s: %s" % (time.perf_counter() - t0, cancelled))
    report.check(cancelled == ["cancelled"] * 4, "queued ops cancel at once (%s)" % cancelled)
    # an op submitted right after a cancel must commit on the replacement worker, not 'crash'
    for r in busy + more:
        r.cancel()
    follow = rig.sched.submit(rig.box("Follow"))
    rig.pump(lambda: follow.done, 120)
    report.check(follow.outcome == "COMMITTED", "an op submitted right after cancels commits (%s %s)" % (
        follow.outcome, follow.detail))
finally:
    rig.close()
    report.finish()
    time.sleep(0.5)
