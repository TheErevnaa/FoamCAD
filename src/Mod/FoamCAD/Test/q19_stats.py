# SPDX-License-Identifier: LGPL-2.1-or-later
"""Slope statistics for the Q19 workload check (BUG-2183), plain CPython.

The deceleration bar compares the slope of the last third of a memory series with the slope of the first
third.  Both are least-squares slopes over ~6-10 noisy points; their ratio flipped a pass to a fail at
0.751 against a 0.75 bar although the series did not change.  ``decelerates`` compares the slopes with
their standard errors: a series passes when its slope can plausibly (one sigma) have fallen to the bar.
A linear leak (late == early) still fails because its slopes carry the same, small, noise.
"""
from __future__ import annotations

import math


def slope(ys):
    """Least-squares slope of ys against 0..n-1."""
    return slope_se(ys)[0]


def slope_se(ys):
    """(slope, standard error of the slope); the error is 0 for fewer than 3 points."""
    n = len(ys)
    if n < 2:
        return 0.0, 0.0
    mx, my = (n - 1) / 2.0, sum(ys) / n
    den = sum((i - mx) ** 2 for i in range(n))
    b = sum((i - mx) * (y - my) for i, y in enumerate(ys)) / den
    if n < 3:
        return b, 0.0
    resid = sum((y - my - b * (i - mx)) ** 2 for i, y in enumerate(ys))
    return b, math.sqrt(resid / (n - 2) / den)


def decelerates(early_ys, late_ys, bar):
    """True when the late slope is at most ``bar`` times the early slope, within one standard error each."""
    early, early_se = slope_se(early_ys)
    late, late_se = slope_se(late_ys)
    if early <= 0:
        return True
    return (late - late_se) <= bar * max(0.0, early - early_se)


# BUG-2482: the retention verdict of a soak.  A series flagged by the fitted-slope bar was let off as a 'plateau'
# whenever its late slope was below 0.75x its early slope, so a run that merely slowed down passed: the airliner's
# lean72 run grew 199 -> 401 MiB (early +4.77, late +1.63 MiB/cycle) and passed 27/0.  A plateau now also needs:
#
# * a late slope under LATE_SLOPE_MAX_MIB_PER_CYCLE.  The number is the fitted-slope bar itself (PLAN-015 12.3,
#   0.5 MiB/cycle): a plateau is a series whose tail, continued for the whole run, would not have been flagged.
#   Any looser bound lets a run keep growing at a rate the check fails when it is steady; any tighter one is below
#   what the bar accepts.  It is 1J's proposal, and lean72's late +1.63 is 3x over it.
# * at least PLATEAU_MIN_LATE_POINTS cycles in the late third.  On an 8-cycle run the thirds are 3 points; their
#   slopes swing by more than the bar from noise alone (the same build passed 27/0 and failed 23/4), so a short
#   run that is flagged cannot be let off: it fails, and a soak long enough to show the tail decides.
# * the pymalloc arenas (1 MiB reservations that hold Python objects, invisible to HeapWalk: on lean72 the busy
#   heap stayed flat while arenas went 48 -> 208) holding the same late bound, in MiB.
LATE_SLOPE_MAX_MIB_PER_CYCLE = 0.5
PLATEAU_MIN_LATE_POINTS = 8


def retention(ys, fit_bar=0.5, total_bar=0.05, deceleration_bar=0.75, arenas_mib=None):
    """Verdict on one post-warm-up memory series in MiB per cycle (and the arena series in MiB, when recorded).

    Returns a dict: fit, total, early, late, flagged, disposition ('not flagged', 'plateau' or ''), ok, reason."""
    fit = slope(ys)
    total = fit * (len(ys) - 1) / ys[0] if ys and ys[0] else 0.0
    third = max(3, len(ys) // 3)
    early, late = slope(ys[:third]), slope(ys[-third:])
    arena_late = slope(arenas_mib[-third:]) if arenas_mib and len(arenas_mib) >= 3 else None
    flagged = fit > fit_bar or (total_bar is not None and total > total_bar)
    out = {"fit": fit, "total": total, "early": early, "late": late, "arena_late": arena_late, "flagged": flagged}
    if not flagged:
        return out | {"disposition": "not flagged", "ok": True, "reason": ""}
    if third < PLATEAU_MIN_LATE_POINTS:
        reason = "%d cycles cannot show a plateau (needs >= %d after warm-up)" % (len(ys), PLATEAU_MIN_CYCLES)
    elif late > LATE_SLOPE_MAX_MIB_PER_CYCLE:
        reason = "late slope %+.2f MiB/cycle is over the plateau bound %.2f" % (late, LATE_SLOPE_MAX_MIB_PER_CYCLE)
    elif not decelerates(ys[:third], ys[-third:], deceleration_bar):
        reason = "the series does not decelerate"
    elif arena_late is not None and arena_late > LATE_SLOPE_MAX_MIB_PER_CYCLE:
        reason = "pymalloc arenas still grow %+.2f MiB/cycle late" % arena_late
    else:
        return out | {"disposition": "plateau", "ok": True, "reason": ""}
    return out | {"disposition": "", "ok": False, "reason": reason}


def driver_fill(private_mib, wc_mib, fit_bar=0.5):
    """BUG-4506: separate the GPU driver's fill from FoamCAD's own growth (lead ruling 2026-12-04).

    `private_mib` and `wc_mib` are cumulative post-warm-up series in MiB: private bytes, and the part of them that is
    committed PAGE_WRITECOMBINE (`_heapblocks.regions()['write_combined']`). In this process only the GPU driver
    commits write-combined private memory: the 4-5.6 MiB buffers it creates for the SoShadowGroup shadow maps of
    each 3D view (none with shadows off, on AMD and NVIDIA alike). The stated rule:

      * FoamCAD's own series is private minus write-combined. The caller judges it against its usual bar, still
        after the 1.2 MiB per closed view allowance: that cost was measured with shadows off, where write-combined
        memory does not grow, so nothing is subtracted twice.
      * The write-combined series is judged on its own with `retention` (fit bar `fit_bar` MiB per cycle, no
        total bar). Bounded -- not flagged, or a plateau over at least PLATEAU_MIN_CYCLES -- is a fixed cost per
        process and passes. Still growing at the end is a per-view driver leak (BUG-4506) and fails, named as such.

    Returns (own series, verdict of the write-combined series)."""
    own = [p - w for p, w in zip(private_mib, wc_mib)]
    return own, retention(list(wc_mib), fit_bar=fit_bar, total_bar=None)


#: BUG-4526: seconds of idle event loop before the soak's first and after its last write-combined sample. On the
#: NVIDIA lead PC the driver keeps the write-combined pages of retired work and returns them only once the GPU has
#: been idle for a while: 40 views of new documents took the fill from 104 to 179-201 MiB with a sample after a
#: 60 ms settle, and 20 s of idle took it to 64 MiB, below where it started (lane N p1_newbox_40).
DRIVER_IDLE_S = 20.0


def driver_fill_after_idle(fill, idle_start, idle_end, rounds, fit_bar=0.5):
    """BUG-4526: the verdict of `driver_fill` once the driver has had its idle time.

    `idle_start` and `idle_end` are the write-combined MiB after DRIVER_IDLE_S of idle before the first and after the
    last cycle. A series that grows during the run but comes back down after the idle is memory the driver had not
    yet reclaimed, not memory the closed views still hold: it passes, named as such. What remains after the idle is
    judged per round against the same bar as the in-run fit; above it the row still fails as a per-view leak.
    Returns `fill` unchanged when it passed already or an idle reading is missing."""
    if fill is None or fill.get("ok") or idle_start is None or idle_end is None or rounds <= 0:
        return fill
    per_round = (idle_end - idle_start) / float(rounds)
    out = dict(fill, idle_start=idle_start, idle_end=idle_end, idle_per_round=per_round)
    if per_round <= fit_bar:
        out.update(ok=True, disposition="returned after idle",
                   reason="after %.0f s idle %.0f -> %.0f MiB (%+.3f MiB/round, bar %s)"
                   % (DRIVER_IDLE_S, idle_start, idle_end, per_round, fit_bar))
    else:
        out["reason"] = "%s; after %.0f s idle still %.0f -> %.0f MiB (%+.3f MiB/round, bar %s)" % (
            fill.get("reason", ""), DRIVER_IDLE_S, idle_start, idle_end, per_round, fit_bar)
    return out


#: Post-warm-up cycles a flagged series needs before its late third can show a plateau (BUG-1591: a 24-cycle GUI
#: run with 2 warm-up cycles has 22, so it could never be let off; request warm-up + this many).
PLATEAU_MIN_CYCLES = 3 * PLATEAU_MIN_LATE_POINTS

#: BUG-4456/4491 (lane Q): post-warm-up cycles a flagged kernel-counter series needs before it can be let off as a
#: plateau.  The q19 airliner fills on-demand pools for its first ~12 minutes: on the lead PC (60 cycles, own-process
#: probe, STEP11-20261130/LANE-Q) Windows thread-pool workers went 7 -> 8 -> 9 at cycles 13 and 22, the recovery
#: executor's single worker started with the first checkpoint at cycle 27, and a COM worker comes and goes; then
#: threads 86/87 and handles 1928/1932 for 33 cycles.  A 24-cycle window ends inside that fill, so its late third
#: still climbs (merge 35: handles late +0.62/cycle) although the series is bounded.  The late third must start
#: after the fill: 42 cycles put it at cycles 31-44.  This only asks for more evidence; the bars are unchanged.
COUNTER_PLATEAU_MIN_CYCLES = 42


def slope_se_given(ys, transient):
    """(slope, standard error) of ys against 0..n-1 with a 0/1 ``transient`` column as a second regressor.
    The slope is the per-cycle change with the transient's own offset taken out; a transient that does not vary
    over ys leaves the plain slope_se."""
    n = len(ys)
    if transient is None or len(set(transient)) < 2 or n < 4:
        return slope_se(ys)

    def residual(vs):  # vs less its least-squares fit on [1, transient]: the mean of its own group
        on = [v for v, t in zip(vs, transient) if t]
        off = [v for v, t in zip(vs, transient) if not t]
        m_on, m_off = sum(on) / len(on), sum(off) / len(off)
        return [v - (m_on if t else m_off) for v, t in zip(vs, transient)]

    rx, ry = residual([float(i) for i in range(n)]), residual([float(y) for y in ys])
    den = sum(x * x for x in rx)
    if den == 0:
        return slope_se(ys)
    b = sum(x * y for x, y in zip(rx, ry)) / den
    resid = sum((y - b * x) ** 2 for x, y in zip(rx, ry))
    return b, math.sqrt(resid / (n - 3) / den)


def counter_growth(ys, fit_bar=0.1, step_bar=5, transient=None):
    """BUG-4456: verdict on one post-warm-up kernel-counter series (handles, threads, USER/GDI objects per cycle).

    A leak adds the same amount every cycle, so its slope stays up to the end. A pool that starts one more worker
    on demand (Windows' thread pool, a ThreadPoolExecutor, a COM worker) is a step: on idle ERE-3 the q19 airliner
    series rose once around cycle 12 (handles 1623 -> 1633, threads 50 -> 53, USER 95 -> 98) and stayed flat for the
    next 12 cycles, yet its whole-run fit (+0.74 handles/cycle) failed the 0.1 bar. As in `retention`, a series the
    fit flags is let off only when the series has COUNTER_PLATEAU_MIN_CYCLES cycles and its late third is flat: its slope less
    one standard error is within the bar. The total step bar `step_bar` always holds. The step runs from the median
    of the first three cycles to the median of the last three, so one transient sample at either end is not a step:
    on ERE-3 the third q19 cycle dipped to USER 84 against 89 before and after, and 84 -> 92 failed the bar of 5
    for a series that ended 3 above where it began.
    ``transient`` (lane Q): per cycle, 1 when the OS's COM worker (start address in combase.dll) was alive at the
    sample.  It lives a few cycles at a time and adds 1 thread and 4 handles (Timer 2, Semaphore 1, Event 1) to
    those samples only (two 60-cycle lead-PC probes, LANE-Q/probe60*), so the late slope is fitted with it as a
    second regressor: a toggle near the end of the window is no slope, and a per-cycle leak still is.
    Returns a dict: fit, step, late, late_se, ok, disposition ('not flagged', 'plateau' or ''), reason."""
    fit = slope(ys)
    step = sorted(ys[-3:])[len(ys[-3:]) // 2] - sorted(ys[:3])[len(ys[:3]) // 2] if ys else 0
    third = max(3, len(ys) // 3)
    late, late_se = slope_se_given(ys[-third:], transient[-third:] if transient else None)
    out = {"fit": fit, "step": step, "late": late, "late_se": late_se}
    if step > step_bar:
        reason = "grew by %s (bar %s)" % (step, step_bar)
    elif fit <= fit_bar:
        return out | {"ok": True, "disposition": "not flagged", "reason": ""}
    elif len(ys) < COUNTER_PLATEAU_MIN_CYCLES:
        reason = "%d cycles cannot show a plateau (needs >= %d after warm-up)" % (len(ys), COUNTER_PLATEAU_MIN_CYCLES)
    elif late - late_se > fit_bar:
        reason = "late slope %+.3f +- %.3f/cycle still grows" % (late, late_se)
    else:
        return out | {"ok": True, "disposition": "plateau", "reason": ""}
    return out | {"ok": False, "disposition": "", "reason": reason}


#: BUG-4345: seconds kept free before gui_evidence's watchdog, for the verdict, the report and the close.
WATCHDOG_MARGIN_S = 45.0
#: Factor on the longest cycle so far when judging whether one more fits (a loaded machine varies 23-37 s).
CYCLE_SLACK = 1.3


def wall_limit_s(budget_s, watchdog_ms):
    """BUG-4345: the wall time a series may use, from Q19_GUI_BUDGET_S and gui_evidence's FOAMCAD_GUI_WATCHDOG_MS
    (each 0/empty = none): the smaller of the budget and the watchdog less WATCHDOG_MARGIN_S; None = unlimited."""
    limits = [float(budget_s)] if budget_s and float(budget_s) > 0 else []
    if watchdog_ms and float(watchdog_ms) > 0:
        limits.append(max(0.0, float(watchdog_ms) / 1000.0 - WATCHDOG_MARGIN_S))
    return min(limits) if limits else None


def next_cycle_fits(elapsed_s, cycle_s, limit_s):
    """BUG-4345: whether one more cycle can end inside *limit_s*, judged before it starts from the longest cycle so
    far (*cycle_s*). Checking only that the budget was not yet used let a 37 s cycle start just under 840 s and
    the watchdog (870 s) end the run before its verdict."""
    if limit_s is None or not cycle_s:
        return True
    return elapsed_s + CYCLE_SLACK * max(cycle_s) <= limit_s


def late_round_net(deltas, width):
    """BUG-4527: net change of a counter over the late half of the rounds (*width* cycles each), from per-cycle
    deltas; None with fewer than 2 rounds. A widget one cycle closes with deleteLater leaves in the next cycle,
    whichever mode that is, so it is judged per round, not per mode, and the end is the lower of the last two round
    ends (the last cycle's late leaver has no next cycle)."""
    rounds = [sum(deltas[i:i + width]) for i in range(0, len(deltas) - width + 1, width)]
    if len(rounds) < 2:
        return None
    level = [0]
    for value in rounds:
        level.append(level[-1] + value)
    return min(level[-1], level[-2]) - level[len(rounds) // 2]


def sample_delta(now, prev):
    """Per-cycle change of every numeric field of a sample. Labels such as 'py_allocator' (BUG-4524), which may be
    None, are not deltas, so they are skipped."""
    return {k: round(v - prev[k], 3) for k, v in now.items()
            if isinstance(v, (int, float)) and isinstance(prev.get(k), (int, float))}


def _mallocstats_to_file():
    """The text of _PyObject_DebugMallocStats written to a C FILE of our own, or None where that cannot be done.

    BUG-4455: in the GUI the fd-2 redirect below worked once and then read nothing (the R29 soak's py_arena_mib was 0
    after its first sample), so 'arenas flat' was a measurement artefact. A FILE opened by the same C runtime the
    interpreter uses needs no redirect."""
    import ctypes  # noqa: PLC0415
    import os  # noqa: PLC0415
    import sys  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    if sys.platform != "win32":
        return None
    try:
        stats = ctypes.pythonapi._PyObject_DebugMallocStats
        crt = ctypes.CDLL("ucrtbase")
    except (AttributeError, OSError):
        return None
    stats.argtypes, stats.restype = [ctypes.c_void_p], ctypes.c_int
    crt._wfopen.argtypes, crt._wfopen.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], ctypes.c_void_p
    crt.fclose.argtypes = [ctypes.c_void_p]
    fd, name = tempfile.mkstemp()
    os.close(fd)
    try:
        handle = crt._wfopen(name, "w")
        if not handle:
            return None
        try:
            stats(handle)
        finally:
            crt.fclose(handle)
        with open(name, errors="replace") as text:
            return text.read()
    finally:
        os.unlink(name)


def pymalloc_arenas():
    """(count, MiB, kind) of the Python allocator's own memory from sys._debugmallocstats (BUG-2482; 1J's b2475
    method), or None: see parse_mallocstats.

    Written to a C FILE of our own where possible (BUG-4455); otherwise fd 2 is pointed at a temporary file."""
    import os  # noqa: PLC0415
    import sys  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    text = _mallocstats_to_file()
    if text:
        parsed = parse_mallocstats(text)
        if parsed is not None:
            return parsed
    if not hasattr(sys, "_debugmallocstats"):
        return None
    sys.stderr.flush()
    fd, name = tempfile.mkstemp()
    saved = os.dup(2)
    try:
        os.dup2(fd, 2)
        sys._debugmallocstats()
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(fd)
    try:
        with open(name, errors="replace") as handle:
            text = handle.read()
    finally:
        os.unlink(name)
    return parse_mallocstats(text)


def qobject_tree(roots):
    """Count the QObjects and widgets under ``roots`` without creating Python wrappers (open-190 L-4).

    ``findChildren`` / ``allWidgets`` made a PySide wrapper for every C++ object; shiboken kept the wrappers of
    objects C++ later deleted, so the check itself grew QAction by ~3 a cycle.  ``dumpObjectTree`` walks the tree in
    C++ and prints one line per object ("Class::name V" - the V/H/I flag only on widgets), caught here through the
    Qt message handler.  Returns {'qobjects', 'widgets', 'classes': {class name: count}}; each root counts itself.

    PySide returns None for a C++ handler (the app's, routing Qt messages to its console), so restoring through it
    would drop that handler; the raw Qt entry point saves and puts it back."""
    from collections import Counter  # noqa: PLC0415

    from PySide6 import QtCore  # noqa: PLC0415

    raw = _raw_install_message_handler()
    saved = raw(None) if raw else None
    lines = []
    previous = QtCore.qInstallMessageHandler(lambda _kind, _context, message: lines.append(message))
    try:
        for root in roots:
            root.dumpObjectTree()
    finally:
        QtCore.qInstallMessageHandler(previous)
        if raw:
            raw(saved)
    rows = [line for line in lines if "::" in line]  # "<indent>Class::objectName <flag>", flag empty off widgets
    return {"qobjects": len(rows), "widgets": sum(1 for line in rows if line.rsplit(" ", 1)[-1]),
            "classes": dict(Counter(line.strip().split("::")[0] for line in rows))}


_MSVC_INSTALL = "?qInstallMessageHandler@@YAP6AXW4QtMsgType@@AEBVQMessageLogContext@@AEBVQString@@@ZP6AX012@Z@Z"


def _raw_install_message_handler():
    """Qt's own qInstallMessageHandler (handler pointer in, previous pointer out), or None off Windows/MSVC."""
    import ctypes  # noqa: PLC0415

    try:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        handle = kernel32.GetModuleHandleW("Qt6Core.dll")  # the copy PySide loaded, never a second one
        function = getattr(ctypes.CDLL("Qt6Core.dll", handle=handle), _MSVC_INSTALL) if handle else None
    except (OSError, AttributeError):
        return None
    if function is None:
        return None
    function.restype, function.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    return function


#: the two allocators sys._debugmallocstats can describe, as the judge labels their series (BUG-4524)
PYMALLOC = "pymalloc arenas"
MIMALLOC = "mimalloc committed bytes"


def parse_mallocstats(text):
    """(count, MiB, kind) from the text of sys._debugmallocstats, or None when it carries neither table.

    pymalloc: the arenas allocated now and the MiB they reserve. mimalloc, the default since BUG-1591, prints no
    arena table; its 'Bytes Committed' (the calling thread's heap, where FoamCAD's Python work runs) is the same
    quantity, the memory the Python allocator holds from the system, and its count is None (BUG-4524)."""
    count, size, committed = None, 1 << 20, None
    for line in text.splitlines():
        if line.startswith("# arenas allocated current"):
            count = int(line.split("=")[1].replace(",", "").split()[0])
        elif "bytes/arena" in line:  # "64 arenas * 1048576 bytes/arena = 67,108,864"
            size = int(line.split("*")[1].split("bytes/arena")[0].replace(",", "").strip())
        elif line.strip().startswith("Bytes Committed:"):  # mimalloc: "    Bytes Committed: 6602544"
            committed = int(line.split(":")[1].replace(",", "").strip())
    if count is not None:
        return count, count * size / 1048576.0, PYMALLOC
    return None if committed is None else (None, committed / 1048576.0, MIMALLOC)


def allocator_series(heaps):
    """(MiB per record, label) of the Python allocator's own memory for the retention judge, from records carrying
    'py_arena_mib' and 'py_allocator' (records from before BUG-4524 carry pymalloc arenas); (None, None) when a
    record has no reading or the series mixes allocators."""
    mib = [heap.get("py_arena_mib") for heap in heaps]
    kinds = {heap.get("py_allocator") or PYMALLOC for heap in heaps}
    if not mib or any(value is None for value in mib) or len(kinds) != 1:
        return None, None
    return mib, kinds.pop()
