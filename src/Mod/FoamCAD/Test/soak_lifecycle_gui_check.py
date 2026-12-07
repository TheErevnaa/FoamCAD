# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 1800 s -- BUG-4492: the retention verdict needs SOAK_N=135 (45 rounds) in one
# process (about 8-9 s a cycle on ERE-3); a run the watchdog would cut ends early with its verdict.
"""PLAN-021 SOAK: live document life-cycle soak for BUG-1536 / 1662 / 1750 (native hang / access violation) and
BUG-1674 (live airliner open/close retention), with per-mode memory attribution.

Cycles rotate through the modes in SOAK_MODES (default ``stdnew,newdoc,airliner``):

  stdnew    Gui.runCommand("Std_New"), a box, recompute, first paint, fitAll, closeDocument   (BUG-1662)
  newdoc    App.newDocument, first paint, fitAll, closeDocument                              (BUG-1536)
  airliner  App.openDocument(copy of the airliner benchmark), paint, fitAll, closeDocument   (BUG-1674 / 1750)

``newdoc`` creates and closes one 3D view and nothing else, so its private-bytes cost per cycle is the per-closed-view
cost (the AMD driver's ~1.2 MB, PLAN-015 1.2; not re-hunted here).  ``airliner`` minus ``newdoc`` is what the
airliner itself leaves behind.  Per cycle it records, after gc and a settle, private bytes, Win32 heap allocated /
committed (HeapSummary: allocated growing is a live native leak, committed-only is allocator retention), Python
blocks and gc objects, open documents, top-level widgets, handles and GDI/USER objects.

The verdicts:
  * every cycle returns (a hang never passes: it ends at the runner timeout, the progress log keeps the trail and
    the out-of-process watcher, FOAMCAD_STALL_NATIVE=1 + FOAMCAD_GUI_STALL_LOG, writes all-thread native stacks);
  * no access violation was swallowed: the session stderr has no "Unhandled unknown exception" (checked by the
    runner record) and, with SOAK_VEH=<dir of x1_veh.py>, the first-chance AV log is written to SOAK_VEH_OUT;
  * retention, judged per round (one cycle of each mode; SOAK round 2): the late-half mean private-bytes growth per
    round <= views per round x 1.2 MiB (the AMD driver's per-closed-view cost, subtracted, not re-hunted) + 0.5 MiB,
    counted without the write-combined private memory (the GPU driver's shadow-map buffers, BUG-4506), which is
    judged on its own: it must stay bounded per process (q19_stats.driver_fill), or come back down after
    SOAK_DRIVER_IDLE_S (default 20) seconds of idle before the first and after the last sample (BUG-4526: the NVIDIA
    driver returns retired write-combined pages only once the GPU has been idle; q19_stats.driver_fill_after_idle).
    Per-mode deltas are reported but not judged: with the modes interleaved, memory one cycle frees shows up in the
    next mode's delta (round 1: airliner +30.6 / newdoc -8.8 MiB).

With SOAK_CENSUS=<json> the committed private memory is walked (VirtualQuery) after the warm-up and after the last
cycle, grouped by allocation base.  Allocations that grew are tagged (NT heap segment, segment heap, stack, other) and
their contents get a pointer census: every 8-byte value that points into a loaded module's image is counted for that
module, so memory owned by a module's allocator (vtables, callbacks, its own statics) is attributed to that module.

Environment: SOAK_N (cycles, default 135 = 45 rounds of the 3 default modes, BUG-4492), SOAK_MODES, SOAK_OUT (JSON), SOAK_PROGRESS (one flushed line per step),
SOAK_AIRLINER (fixture path), SOAK_STOP (a path: when that file exists, the run ends at the next cycle boundary and
reports on the cycles done, so a cut run still closes FoamCAD itself), SOAK_VEH / SOAK_VEH_OUT (diagnostic AV logger, optional), SOAK_CENSUS (JSON),
SOAK_TRACEMALLOC=<frames> (Python allocations still live at the end that were made after the warm-up, by traceback),
SOAK_GCTYPES=1 (gc-tracked objects by type, end minus start, with a referrer chain for the top types),
SOAK_HEAPWALK=1 (BUG-2534: per Win32 heap, a HeapWalk of busy/free blocks and committed/uncommitted ranges at start
and end, then HeapCompact on every heap and a resample: committed memory that HeapCompact returns was free blocks the
heap kept committed, not fragmentation that pins it).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import ctypes
import gc
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import traceback
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _heapblocks  # noqa: E402
from q19_stats import (  # noqa: E402
    DRIVER_IDLE_S, driver_fill, driver_fill_after_idle, late_round_net, next_cycle_fits, pymalloc_arenas,
    sample_delta, wall_limit_s)

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

AIRLINER = os.environ.get("SOAK_AIRLINER") or str(
    Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS", r"N:\FoamCAD\Plan\artifacts"))
    / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd")
BAR_MIB = 0.5
DRIVER_VIEW_MIB = 1.2  # per closed 3D view, the AMD driver (owner note; subtracted, not re-hunted)
failed = []


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + str(detail)[:300] if detail else ""), flush=True)
    if not ok:
        failed.append(label)


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("pf", wintypes.DWORD), ("peak", ctypes.c_size_t), ("ws", ctypes.c_size_t),
                ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t), ("e", ctypes.c_size_t)]


class _HeapSummary(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("allocated", ctypes.c_size_t), ("committed", ctypes.c_size_t),
                ("reserved", ctypes.c_size_t), ("max_reserve", ctypes.c_size_t)]


_k = ctypes.WinDLL("kernel32")
_p = ctypes.WinDLL("psapi")
_u = ctypes.WinDLL("user32")
_k.GetCurrentProcess.restype = wintypes.HANDLE
_p.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
_k.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k.GetProcessHeaps.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_k.HeapSummary.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_HeapSummary)]
_u.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]


def sample():
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    me = _k.GetCurrentProcess()
    _p.GetProcessMemoryInfo(me, ctypes.byref(pmc), pmc.cb)
    count = _k.GetProcessHeaps(0, None)
    heaps = (wintypes.HANDLE * max(count, 1))()
    count = min(_k.GetProcessHeaps(count, heaps), len(heaps))
    alloc = commit = 0
    for i in range(count):
        s = _HeapSummary()
        s.cb = ctypes.sizeof(s)
        if _k.HeapSummary(heaps[i], 0, ctypes.byref(s)):
            alloc += s.allocated
            commit += s.committed
    n = wintypes.DWORD()
    _k.GetProcessHandleCount(me, ctypes.byref(n))
    mib = 1048576.0
    arenas = pymalloc_arenas()
    return {"private": pmc.pagefile / mib, "wc": float(_heapblocks.regions()["write_combined"]),
            "heap_alloc": alloc / mib, "heap_commit": commit / mib,
            "py_arena_mib": arenas[1] if arenas else 0.0, "py_allocator": arenas[2] if arenas else None,
            "py_blocks": sys.getallocatedblocks(), "gc_objects": len(gc.get_objects()),
            "docs": len(App.listDocuments()), "top_widgets": len(_qt_live.top_level_widgets()),
            "handles": n.value, "gdi": _u.GetGuiResources(me, 0), "user": _u.GetGuiResources(me, 1)}


class _MBI(ctypes.Structure):
    _fields_ = [("base", ctypes.c_uint64), ("alloc_base", ctypes.c_uint64), ("alloc_protect", wintypes.DWORD),
                ("partition", wintypes.WORD), ("size", ctypes.c_uint64), ("state", wintypes.DWORD),
                ("protect", wintypes.DWORD), ("type", wintypes.DWORD)]


class _ModInfo(ctypes.Structure):
    _fields_ = [("base", ctypes.c_void_p), ("size", wintypes.DWORD), ("entry", ctypes.c_void_p)]


_k.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t]
_k.VirtualQuery.restype = ctypes.c_size_t
_k.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                 ctypes.POINTER(ctypes.c_size_t)]
_p.EnumProcessModulesEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD,
                                    ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
_p.GetModuleInformation.argtypes = [wintypes.HANDLE, wintypes.HMODULE, ctypes.POINTER(_ModInfo), wintypes.DWORD]
_p.GetModuleBaseNameW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
_READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
_TAGS = {0xFFEEFFEE: "nt_heap_segment", 0xDDEEDDEE: "segment_heap"}


def _read(addr, size):
    """ReadProcessMemory on this process: fails cleanly on a page freed meanwhile, where a direct read would fault."""
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t()
    if not _k.ReadProcessMemory(_k.GetCurrentProcess(), addr, buf, size, ctypes.byref(got)):
        return b""
    return buf.raw[:got.value]


def census():
    """Committed private memory by allocation base, plus mapped and image totals."""
    allocs, mapped, image = {}, 0, 0
    mbi, addr = _MBI(), 0
    while addr < 0x7FFFFFFF0000 and _k.VirtualQuery(addr, ctypes.byref(mbi), ctypes.sizeof(mbi)):
        if mbi.state == 0x1000:
            if mbi.type == 0x20000:
                a = allocs.setdefault(mbi.alloc_base, {"commit": 0, "regions": [], "guard": False})
                a["commit"] += mbi.size
                a["regions"].append((mbi.base, mbi.size, mbi.protect))
                a["guard"] = a["guard"] or bool(mbi.protect & 0x100)
            elif mbi.type == 0x40000:
                mapped += mbi.size
            elif mbi.type == 0x1000000:
                image += mbi.size
        addr = mbi.base + mbi.size
    return {"allocs": allocs, "mapped": mapped, "image": image}


def _modules():
    me = _k.GetCurrentProcess()
    need = wintypes.DWORD()
    mods = (wintypes.HMODULE * 4096)()
    _p.EnumProcessModulesEx(me, mods, ctypes.sizeof(mods), ctypes.byref(need), 3)
    out = []
    for h in mods[:need.value // ctypes.sizeof(wintypes.HMODULE)]:
        info, name = _ModInfo(), ctypes.create_unicode_buffer(260)
        if _p.GetModuleInformation(me, h, ctypes.byref(info), ctypes.sizeof(info)):
            _p.GetModuleBaseNameW(me, h, name, 260)
            out.append((info.base, info.base + info.size, name.value))
    return sorted(out)


def census_diff(before, after):
    """Grown committed private memory between two censuses, tagged and pointer-attributed to modules."""
    import numpy as np  # noqa: PLC0415 - diagnostic only

    mods = _modules()
    starts = np.array([m[0] for m in mods], dtype=np.uint64)
    ends = np.array([m[1] for m in mods], dtype=np.uint64)
    hits = np.zeros(len(mods), dtype=np.int64)
    by_tag, by_owner, sizes, zero_q, total_q = {}, {}, {}, 0, 0
    for base, a in after["allocs"].items():
        grown = a["commit"] - before["allocs"].get(base, {"commit": 0})["commit"]
        if grown <= 0:
            continue
        head = _read(base + 0x10, 4)
        tag = "stack" if a["guard"] else _TAGS.get(int.from_bytes(head, "little") if len(head) == 4 else 0, "other")
        by_tag[tag] = by_tag.get(tag, 0) + grown
        bucket = 1 << max(a["commit"] - 1, 1).bit_length()
        sizes[bucket] = sizes.get(bucket, 0) + grown
        own = np.zeros(len(mods), dtype=np.int64)
        for addr, size, protect in a["regions"]:
            if protect & 0x100 or (protect & 0xFF) not in _READABLE:
                continue
            for off in range(0, size, 16 << 20):
                raw = _read(addr + off, min(16 << 20, size - off))
                vals = np.frombuffer(raw[:len(raw) // 8 * 8], dtype=np.uint64)
                total_q += vals.size
                zero_q += int(np.count_nonzero(vals == 0))
                idx = np.searchsorted(starts, vals, side="right").astype(np.int64) - 1
                ok = (idx >= 0) & (vals < ends[np.clip(idx, 0, None)])
                own += np.bincount(idx[ok], minlength=len(mods))
        hits += own
        owner = mods[int(own.argmax())][2] if own.any() else "(no module pointers)"
        by_owner.setdefault(owner, [0, 0])
        by_owner[owner][0] += grown
        by_owner[owner][1] += 1
    mib = 1048576.0
    top = sorted(((int(h), mods[i][2]) for i, h in enumerate(hits) if h), reverse=True)[:15]
    return {"grown_mib_by_tag": {k: round(v / mib, 2) for k, v in sorted(by_tag.items(), key=lambda kv: -kv[1])},
            "grown_mib_by_allocation_size": {"<=%d KiB" % (k // 1024): round(v / mib, 2)
                                             for k, v in sorted(sizes.items())},
            "grown_mib_by_dominant_module": {k: {"mib": round(v[0] / mib, 2), "allocations": v[1]}
                                             for k, v in sorted(by_owner.items(), key=lambda kv: -kv[1][0])[:15]},
            "module_pointer_hits": top,
            "zero_qword_fraction": round(zero_q / total_q, 3) if total_q else None,
            "private_commit_mib": [round(sum(a["commit"] for a in c["allocs"].values()) / mib, 1)
                                   for c in (before, after)],
            "mapped_mib": [round(c["mapped"] / mib, 1) for c in (before, after)]}


class _HeapEntry(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("cbData", wintypes.DWORD), ("overhead", ctypes.c_ubyte),
                ("region_index", ctypes.c_ubyte), ("flags", wintypes.WORD),
                ("committed", wintypes.DWORD), ("uncommitted", wintypes.DWORD), ("first", ctypes.c_void_p),
                ("last", ctypes.c_void_p)]


_k.HeapWalk.argtypes = [wintypes.HANDLE, ctypes.POINTER(_HeapEntry)]
_k.HeapLock.argtypes = [wintypes.HANDLE]
_k.HeapUnlock.argtypes = [wintypes.HANDLE]
_k.HeapCompact.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k.HeapCompact.restype = ctypes.c_size_t
_k.GetProcessHeap.restype = wintypes.HANDLE


def _heaps():
    count = _k.GetProcessHeaps(0, None)
    heaps = (wintypes.HANDLE * max(count, 1))()
    count = min(_k.GetProcessHeaps(count, heaps), len(heaps))
    return [heaps[i] for i in range(count)]


def heapwalk():
    """Per heap: busy/free block totals, free-block size histogram, committed/uncommitted range bytes."""
    out, main = {}, _k.GetProcessHeap()
    for h in _heaps():
        row = {"busy_mib": 0.0, "busy_n": 0, "free_mib": 0.0, "free_n": 0, "region_commit_mib": 0.0,
               "uncommitted_mib": 0.0, "free_hist_mib": {}, "process_heap": h == main}
        e = _HeapEntry()
        if not _k.HeapLock(h):
            continue
        try:
            while _k.HeapWalk(h, ctypes.byref(e)):
                size = e.cbData / 1048576.0
                if e.flags & 0x0004:  # BUSY
                    row["busy_mib"] += size
                    row["busy_n"] += 1
                elif e.flags & 0x0001:  # REGION
                    row["region_commit_mib"] += e.committed / 1048576.0
                    row["uncommitted_mib"] += e.uncommitted / 1048576.0
                elif e.flags & 0x0002:  # UNCOMMITTED_RANGE
                    pass
                else:
                    row["free_mib"] += size
                    row["free_n"] += 1
                    b = "<=%d KiB" % ((1 << max(e.cbData - 1, 1).bit_length()) // 1024)
                    row["free_hist_mib"][b] = row["free_hist_mib"].get(b, 0.0) + size
        finally:
            _k.HeapUnlock(h)
        if row["busy_mib"] + row["free_mib"] < 1:
            continue
        row = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in row.items()}
        row["free_hist_mib"] = {k: round(v, 2) for k, v in sorted(row["free_hist_mib"].items(),
                                                                  key=lambda kv: int(kv[0][2:-4]))}
        out["0x%x" % h] = row
    return out


def _type_key(obj):
    t = type(obj)
    return "%s.%s" % (t.__module__, t.__qualname__)


def _gc_types():
    counts = {}
    for o in gc.get_objects():
        k = _type_key(o)
        counts[k] = counts.get(k, 0) + 1
    return counts


def _referrer_chain(obj, depth=6):
    """A short chain of referrers (type and a repr hint) from obj outward, skipping frames and this module's lists."""
    out, cur, seen = [], obj, {id(obj)}
    for _ in range(depth):
        refs = [r for r in gc.get_referrers(cur)
                if id(r) not in seen and not isinstance(r, type(sys._getframe())) and r is not out
                and not (isinstance(r, list) and len(r) > 5000)]  # gc.get_objects() results
        if not refs:
            break
        cur = refs[0]
        seen.add(id(cur))
        hint = ""
        if isinstance(cur, dict):
            hint = "keys=%s" % list(cur)[:4]
        elif hasattr(cur, "__qualname__"):
            hint = cur.__qualname__
        out.append("%s(%s)" % (_type_key(cur), hint[:80]))
    return " <- ".join(out)


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def quiesce(limit_s=30.0):
    """Wait (event loop running) until the worker pool has no reply in flight: a closed document's facade lives until
    its last replica sync is acknowledged (seconds for the airliner), which is a delayed release, not retention.
    Returns the seconds waited."""
    t0 = time.perf_counter()
    try:
        from Gui import job_host  # noqa: PLC0415
        host = job_host._HOST[0]
    except Exception:  # noqa: BLE001 - no scheduler in this session
        host = None
    while host is not None and host.pool is not None and time.perf_counter() - t0 < limit_s:
        if not any(slot.pending or slot.outbox for slot in host.pool.slots.values()):
            break
        settle(100)
    return time.perf_counter() - t0


def driver_idle_wc(seconds):
    """BUG-4526: write-combined MiB after `seconds` of idle event loop (the driver returns retired pages only once
    the GPU has been idle); None when disabled (SOAK_DRIVER_IDLE_S=0)."""
    if seconds <= 0:
        return None
    QtTest.QTest.qWait(int(seconds * 1000))
    return float(_heapblocks.regions()["write_combined"])


def _fit_and_close(doc):
    App.setActiveDocument(doc.Name)
    Gui.ActiveDocument = Gui.getDocument(doc.Name)
    settle(0)
    Gui.ActiveDocument.ActiveView.fitAll()
    settle(0)
    App.closeDocument(doc.Name)
    settle(0)


def run_mode(mode, airliner_copy):
    if mode == "stdnew":
        before = set(App.listDocuments())
        Gui.runCommand("Std_New")
        settle(0)
        doc = App.getDocument([n for n in App.listDocuments() if n not in before][0])
        box = doc.addObject("Part::Box", "SoakBox")
        box.Length = 10
        doc.recompute()
    elif mode == "newdoc":
        doc = App.newDocument("SoakNew")
    elif mode == "airliner":
        doc = App.openDocument(airliner_copy)
    else:
        raise ValueError(mode)
    _fit_and_close(doc)


def main():
    n = int(os.environ.get("SOAK_N", "135"))  # BUG-4492: the full-length run is the default
    modes = [m for m in os.environ.get("SOAK_MODES", "stdnew,newdoc,airliner").split(",") if m]
    out = Path(os.environ.get("SOAK_OUT") or Path(tempfile.gettempdir()) / "soak_lifecycle.json")
    progress_path = os.environ.get("SOAK_PROGRESS", "")

    def progress(text):
        if progress_path:
            with open(progress_path, "a", encoding="utf-8") as handle:
                handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))

    if os.environ.get("SOAK_VEH"):
        sys.path.insert(0, os.environ["SOAK_VEH"])
        import x1_veh  # noqa: PLC0415 - diagnostic only

        veh_out = open(os.environ.get("SOAK_VEH_OUT") or str(out) + ".veh.txt", "a", encoding="utf-8")

        def veh_log(lines):
            veh_out.write("\n".join(lines) + "\n")
            veh_out.flush()

        x1_veh.install(veh_log)
        progress("veh installed")
    tmp = tempfile.mkdtemp(prefix="soak_life_")
    airliner_copy = ""
    if "airliner" in modes:
        airliner_copy = os.path.join(tmp, "airliner.FCStd")
        shutil.copy2(AIRLINER, airliner_copy)
    rows = []
    start = prev = None
    idle_s = float(os.environ.get("SOAK_DRIVER_IDLE_S", DRIVER_IDLE_S))
    wc_idle = {"start": None, "end": None}
    try:
        settle(300)
        for m in modes:  # warm-up: one of each
            run_mode(m, airliner_copy)
        quiesce()
        gc.collect()
        settle(100)
        wc_idle["start"] = driver_idle_wc(idle_s)
        prev = sample()
        start = dict(prev)
        census_path = os.environ.get("SOAK_CENSUS", "")
        first_census = census() if census_path else None
        first_walk = heapwalk() if os.environ.get("SOAK_HEAPWALK") else None
        first_types = _gc_types() if os.environ.get("SOAK_GCTYPES") else None
        frames = int(os.environ.get("SOAK_TRACEMALLOC", "0") or 0)
        if frames:
            import tracemalloc  # noqa: PLC0415 - diagnostic only

            tracemalloc.start(frames)
        progress("start n=%d modes=%s" % (n, modes))
        stop_path = os.environ.get("SOAK_STOP", "")
        # BUG-4492: like q19 (BUG-4345), a cycle starts only when it ends inside gui_evidence's watchdog, so a run
        # too long for its session still writes its verdict ("all N cycles returned" then fails)
        limit_s = wall_limit_s(None, os.environ.get("FOAMCAD_GUI_WATCHDOG_MS"))
        if limit_s is not None:
            limit_s = max(0.0, limit_s - 2 * idle_s)  # BUG-4526: both idle holds end inside the watchdog too
        run_started = time.perf_counter()
        cycle_s = []
        for i in range(n):
            if stop_path and os.path.exists(stop_path):
                progress("stop file seen before cycle %d" % i)
                print("  stop file seen: ending after %d cycles" % i)
                break
            if not next_cycle_fits(time.perf_counter() - run_started, cycle_s, limit_s):
                progress("wall limit %.0f s reached before cycle %d" % (limit_s, i))
                print("  wall limit %.0f s (gui_evidence watchdog): ending after %d cycles" % (limit_s, i))
                break
            cycle_started = time.perf_counter()
            mode = modes[i % len(modes)]
            progress("cycle %d %s begin" % (i, mode))
            t0 = time.perf_counter()
            run_mode(mode, airliner_copy)
            ms = (time.perf_counter() - t0) * 1e3
            waited = quiesce()
            gc.collect()
            settle(60)
            now = sample()
            row = {"cycle": i, "mode": mode, "ms": round(ms, 1), "quiesce_s": round(waited, 2)}
            row.update(sample_delta(now, prev))
            row["private_total"] = round(now["private"], 2)
            rows.append(row)
            cycle_s.append(time.perf_counter() - cycle_started)
            prev = now
            progress("cycle %d %s end %.0f ms priv %+.2f" % (i, mode, ms, row["private"]))
            print("  cycle %3d %-8s %6.0f ms  priv %+7.2f  heap_alloc %+7.2f  commit %+7.2f  blocks %+6d  docs %+d  "
                  "widgets %+d  handles %+d" % (i, mode, ms, row["private"], row["heap_alloc"], row["heap_commit"],
                                                row["py_blocks"], row["docs"], row["top_widgets"], row["handles"]),
                  flush=True)
        if rows:
            progress("driver idle %.0f s" % idle_s)
            wc_idle["end"] = driver_idle_wc(idle_s)
        if frames:
            gc.collect()
            snap = tracemalloc.take_snapshot().filter_traces([tracemalloc.Filter(False, tracemalloc.__file__)])
            tracemalloc.stop()
            stats = snap.statistics("traceback")
            print("TRACEMALLOC live after warm-up: %d blocks, %.2f MiB in %d tracebacks" % (
                sum(st.count for st in stats), sum(st.size for st in stats) / 1048576.0, len(stats)), flush=True)
            for st in stats[:25]:
                print("TM %7d blocks %9.1f KiB" % (st.count, st.size / 1024.0), flush=True)
                for line in st.traceback.format(limit=frames, most_recent_first=True):
                    print("TM    " + line.strip(), flush=True)
        if first_types is not None:
            gc.collect()
            now_types = _gc_types()
            grown = sorted(((now_types[t] - first_types.get(t, 0), t) for t in now_types), reverse=True)[:20]
            print("GCTYPES grown: " + ", ".join("%s %+d" % (t, n) for n, t in grown), flush=True)
            # the top types plus the per-document owners (one per cycle): their referrers name the holder
            wanted = [t for _, t in grown[:3]] + [t for c, t in grown if 0 < c <= 2 * n and "." in t][:6]
            for t in wanted:
                obj = next((o for o in reversed(gc.get_objects()) if _type_key(o) == t), None)
                if obj is not None:
                    print("GCREF %s: %s" % (t, _referrer_chain(obj)), flush=True)
                del obj
        if os.environ.get("SOAK_HEAPWALK"):
            progress("heapwalk")
            walk = {"start": first_walk, "end": heapwalk()}
            before = sample()
            walk["heapcompact_largest_free"] = [_k.HeapCompact(h, 0) for h in _heaps()]
            after = sample()
            walk["after_heapcompact"] = {k: round(after[k] - before[k], 2)
                                         for k in ("private", "heap_alloc", "heap_commit")}
            Path(str(out) + ".heapwalk.json").write_text(json.dumps(walk, indent=1), encoding="utf-8")
            print("HEAPWALK " + json.dumps(walk), flush=True)
        if first_census is not None:
            progress("census")
            diff = census_diff(first_census, census())
            Path(census_path).write_text(json.dumps(diff, indent=1), encoding="utf-8")
            print("CENSUS " + json.dumps(diff), flush=True)
    except Exception:
        traceback.print_exc()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    summary = {"cycles": len(rows), "modes": modes, "start": start if rows else None, "end": prev if rows else None}
    per_mode = {}
    for m in modes:
        late = [r for r in rows if r["mode"] == m][len([r for r in rows if r["mode"] == m]) // 2:]
        if late:
            per_mode[m] = {k: round(statistics.mean(r[k] for r in late), 3)
                           for k in ("private", "heap_alloc", "heap_commit", "py_blocks", "gc_objects", "docs",
                                     "top_widgets", "handles", "gdi", "user", "ms")}
            per_mode[m]["late_cycles"] = len(late)
    summary["late_half_mean_delta_per_cycle"] = per_mode  # reported only: interleaving moves frees between modes
    width = len(modes)
    rounds = [sum(r["private"] for r in rows[i:i + width]) for i in range(0, len(rows) - width + 1, width)]
    # BUG-4506: the GPU driver's write-combined fill is judged on its own (q19_stats.driver_fill), the round bar on
    # private bytes without it
    wc_rounds = [sum(r["wc"] for r in rows[i:i + width]) for i in range(0, len(rows) - width + 1, width)]
    fill = None
    if wc_rounds:
        cum_private, cum_wc, cp, cw = [], [], 0.0, 0.0
        for pr, wr in zip(rounds, wc_rounds):
            cp, cw = cp + pr, cw + wr
            cum_private.append(cp)
            cum_wc.append(cw)
        own, fill = driver_fill(cum_private, cum_wc)
        fill = driver_fill_after_idle(fill, wc_idle["start"], wc_idle["end"], len(wc_rounds))  # BUG-4526
        rounds = [b - a for a, b in zip([0.0] + own[:-1], own)]
        summary["driver_fill"] = {"wc_mib_per_round": [round(x, 2) for x in wc_rounds], "fit": round(fill["fit"], 3),
                                  "late": round(fill["late"], 3), "disposition": fill["disposition"],
                                  "idle_s": idle_s, "wc_after_idle": wc_idle}
    late_rounds = rounds[len(rounds) // 2:]
    if late_rounds:
        summary["private_mib_per_round"] = [round(x, 2) for x in rounds]
        summary["late_half_mean_private_mib_per_round"] = round(statistics.mean(late_rounds), 3)
    print("SUMMARY " + json.dumps(summary), flush=True)
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")
    check("all %d cycles returned" % n, len(rows) == n, "%d done" % len(rows))
    for m, d in per_mode.items():
        check("%s: documents return to baseline" % m, d["docs"] == 0, d)
    # BUG-4527: a top-level widget closed with deleteLater leaves in the next cycle, often another mode's, so the
    # widgets are judged per round (USER objects are reported the same way: stdnew +10 / airliner -9 per cycle)
    widgets = late_round_net([r["top_widgets"] for r in rows], width)
    user = late_round_net([r["user"] for r in rows], width)
    if widgets is not None:
        check("top-level widgets return to baseline over the late rounds", widgets <= 0,
              "net %+d widgets, USER objects %+d, over the late %d rounds" % (widgets, user, len(rows) // width
                                                                              - len(rows) // width // 2))
    if "late_half_mean_private_mib_per_round" in summary:
        value = summary["late_half_mean_private_mib_per_round"]
        bar = width * DRIVER_VIEW_MIB + BAR_MIB
        check("a round (%s) retains <= %.1f MiB of private bytes (%d views x %.1f MiB driver + %.1f)"
              % ("+".join(modes), bar, width, DRIVER_VIEW_MIB, BAR_MIB),
              value <= bar, "late-half mean %+.3f MiB/round over %d rounds, write-combined driver fill excluded"
              % (value, len(late_rounds)))
    if fill is not None:
        check("the GPU driver fill (write-combined, BUG-4506) is bounded per process: %+.1f MiB over %d rounds, fit "
              "%+.3f MiB/round (bar 0.5)" % (sum(wc_rounds), len(wc_rounds), fill["fit"]), fill["ok"],
              "disposition=%s late %+.2f %s" % (fill["disposition"] or "NONE: grows per view", fill["late"],
                                                fill["reason"]))
    print("SOAK LIFECYCLE: %d cycles, %d failed" % (len(rows), len(failed)), flush=True)
    return 0 if not failed else 1


if __name__ in ("__main__", "soak_lifecycle_gui_check"):
    sys.exit(main())
