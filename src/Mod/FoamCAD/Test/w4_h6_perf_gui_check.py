# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-6 (BUG-1721, BUG-1722): idle cost of history.bar() polling and of the ribbon sync timer.

1721: RollForward.IsActive() (polled by the ribbon) must not scan every object on every call: median of 200 polls
      on a 1500-object document must be < 1 ms (red: ~12 ms at 2000 bodies), the answer must still follow a
      rollback bar set and cleared through the facade (cache invalidation), and Undo of the bar must be seen.
1722: with the document open and nothing happening, the 350 ms timer must not run the full _sync_active_tab refresh
      more than once per 10 s window after the first (red: every 8th tick, i.e. every 2.8 s forever); the call
      count and mean cost are recorded.
Run: bash Plan/artifacts/plan015-W4-20261024/run.sh H-6 gui Test/w4_h6_perf_gui_check.py h6_perf
"""
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import statistics
import time
from pathlib import Path

import FoamApp
import FoamGui

import w4_n9_22_lib as L
from w4_n9_22_lib import close, mm, record, run_step, wait

L.OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h6_perf_gui_check"))
ROUTE = "live GUI, timing around the real command class / real ribbon timer; facade ops for the bar"
N = 1500


def main():
    from Gui import ribbon
    from Gui.commands_history import RollForward

    doc = L.new_doc("H6Perf")
    body = doc.addObject("PartDesign::Body", "Body")
    box = body.newObject("PartDesign::AdditiveBox", "Box")
    box.Length = box.Width = box.Height = 10
    cyl = body.newObject("PartDesign::AdditiveCylinder", "Cyl")
    cyl.Radius, cyl.Height = 3, 20
    for i in range(N):
        doc.addObject("Part::Feature", "P%d" % i)
    doc.recompute()
    cmd = RollForward()

    def poll_cost():
        times = []
        for _ in range(200):
            t = time.perf_counter()
            cmd.IsActive()
            times.append((time.perf_counter() - t) * 1000)
        return statistics.median(times), max(times)

    def p1721():
        from foamcad.cad import history
        scan = []
        for _ in range(40):
            t = time.perf_counter()
            history._scan_bar(doc)
            scan.append((time.perf_counter() - t) * 1000)
        record("P0 baseline: the old full scan (history._scan_bar)", ROUTE, "informational: the pre-fix per-poll cost",
               True, "median %.3f ms over %d objects" % (statistics.median(scan), len(doc.Objects)))
        med, mx = poll_cost()
        record("P1 IsActive poll cost, %d objects, no bar" % len(doc.Objects), ROUTE, "median < 1 ms",
               med < 1.0, "median %.3f ms, max %.3f ms" % (med, mx))
        inactive = not cmd.IsActive()
        r = _settled(L.invoke("CAD.HISTORY.ROLLBACK", to="Box", on_failure="mark"))
        active = bool(cmd.IsActive())
        med2, _ = poll_cost()
        record("P2 cache follows a rollback set through the facade", ROUTE, "inactive -> active, median < 1 ms",
               inactive and active and med2 < 1.0, "inactive %s active %s median %.3f ms (%s)" % (
                   inactive, active, med2, getattr(r, "message", "")))
        r = L.invoke("CAD.HISTORY.ROLLBACK", roll_forward=True, on_failure="mark")
        after = bool(cmd.IsActive())
        record("P3 cache follows roll forward", ROUTE, "inactive again", not after, "active %s" % after)
        FoamGui.runCommand("Std_Undo", 0)
        wait(300)
        undone = bool(cmd.IsActive())
        FoamGui.runCommand("Std_Redo", 0)
        wait(300)
        redone = bool(cmd.IsActive())
        record("P4 cache follows Undo/Redo of roll forward", ROUTE, "Undo -> active, Redo -> inactive",
               undone and not redone, "after undo %s after redo %s" % (undone, redone))

    run_step("P1", p1721)

    def p1722():
        old = ribbon._IDLE_REFRESH_TICKS
        ribbon._IDLE_REFRESH_TICKS = 8  # the pre-fix cadence, as a baseline
        base = []
        orig = ribbon._sync_active_tab
        ribbon._sync_active_tab = lambda w: (base.append(1), orig(w))[1]
        try:
            wait(1500)
            base.clear()
            wait(11000)
        finally:
            ribbon._sync_active_tab = orig
            ribbon._IDLE_REFRESH_TICKS = old
        record("P4b baseline: idle refreshes at the old every-8th-tick cadence", ROUTE, "informational (red: >= 3)",
               len(base) >= 3, "%d calls in 11 s" % len(base))
        calls = []
        original = ribbon._sync_active_tab

        def counted(widget):
            t = time.perf_counter()
            try:
                return original(widget)
            finally:
                calls.append((time.perf_counter() - t) * 1000)

        ribbon._sync_active_tab = counted
        try:
            wait(1500)
            calls.clear()
            wait(11000)
        finally:
            ribbon._sync_active_tab = original
        mean = statistics.mean(calls) if calls else 0.0
        record("P5 idle full-refresh calls in an 11 s idle window", ROUTE, "<= 1 call (red: ~3-4 at 2.8 s)",
               len(calls) <= 1, "%d calls, mean %.2f ms, max %.2f ms" % (len(calls), mean, max(calls or [0])))

    run_step("P5", p1722)

    def p1722b():
        # a real event must still refresh at once: select an object and the ribbon sync runs
        calls = []
        original = ribbon._sync_active_tab
        ribbon._sync_active_tab = lambda w: (calls.append(1), original(w))[1]
        try:
            L.select(doc, "Box")
            wait(900)
        finally:
            ribbon._sync_active_tab = original
        record("P6 a selection change still triggers the refresh", ROUTE, ">= 1 call", len(calls) >= 1,
               "%d calls" % len(calls))

    run_step("P6", p1722b)
    L.finish("w4_h6_perf")


main()
