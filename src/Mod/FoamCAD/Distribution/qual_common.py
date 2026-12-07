# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared helpers for the PLAN-019 P9 measurement scripts (`qual_t3_*` .. `qual_t6_*`) and the T10 soak body.

Not a check itself. The scripts run under ``FoamCADCmd.exe`` (module name = file name, not ``__main__``); start them
through ``Distribution/qual_run.py`` or directly. Everything is configured by environment variables because FoamCADCmd
does not forward argv:

    QUAL_SMOKE=1      minutes-long smoke sizes (the target verdicts are then informational: ``verdict_valid`` false)
    QUAL_OUT=path     JSON result file (default: %TEMP%/<script>.json)
    QUAL_HOLES=n      heavy fixture = a box cut by an n x n grid of cylinders (default 40 full / 24 smoke)
    QUAL_WORKERS=n    pool size (T3/T6 default 4)
    QUAL_BUDGET=n     FOAMCAD_CORE_BUDGET for the run (default 8, the budget T4 is defined on)
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
for _p in (str(MODULE), str(MODULE / "Test")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_loaded = getattr(sys.modules.get("foamcad"), "__file__", None)
if _loaded and Path(_loaded).resolve().parents[1] != MODULE:   # run from the tree this file is in, not another one
    for _name in tuple(sys.modules):
        if _name == "foamcad" or _name.startswith("foamcad."):
            del sys.modules[_name]

SMOKE = os.environ.get("QUAL_SMOKE", "") not in ("", "0")
BUDGET = os.environ.get("QUAL_BUDGET", "8")
if os.environ.get("QUAL_BUDGET") or "FOAMCAD_CORE_BUDGET" not in os.environ:
    os.environ["FOAMCAD_CORE_BUDGET"] = BUDGET
os.environ.pop("FOAMCAD_EXECUTION", None)

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_QUERY_LIMITED = 0x1000
_STILL_ACTIVE = 259


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


_k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
_k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]


def _ft(ft) -> float:
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7


def cpu_seconds(pid=None):
    """Kernel + user CPU seconds of *pid* (default: this process); None when the process is gone."""
    handle = _k32.GetCurrentProcess() if pid is None else _k32.OpenProcess(_QUERY_LIMITED, False, int(pid))
    if not handle:
        return None
    try:
        c, e, k, u = (wintypes.FILETIME() for _ in range(4))
        if not _k32.GetProcessTimes(handle, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        return _ft(k) + _ft(u)
    finally:
        if pid is not None:
            _k32.CloseHandle(handle)


def is_alive(pid) -> bool:
    handle = _k32.OpenProcess(_QUERY_LIMITED, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(_k32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == _STILL_ACTIVE
    finally:
        _k32.CloseHandle(handle)


def private_bytes(pid=None):
    """Private bytes (commit charge) of *pid* (default: this process)."""
    handle = _k32.GetCurrentProcess() if pid is None else _k32.OpenProcess(_QUERY_LIMITED, False, int(pid))
    if not handle:
        return None
    try:
        counters = _PMC()
        counters.cb = ctypes.sizeof(counters)
        if not _psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return int(counters.PrivateUsage)
    finally:
        if pid is not None:
            _k32.CloseHandle(handle)


def processes():
    """{pid: (parent pid, exe name)} for every process."""
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)
    found = {}
    entry = _PE32()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            found[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return found


def descendants(pid=None):
    """Every live descendant process of *pid* (default: this one) -> exe name."""
    root = os.getpid() if pid is None else int(pid)
    table = processes()
    out = {}
    changed = True
    while changed:
        changed = False
        for child, (parent, name) in table.items():
            if child not in out and child != root and (parent == root or parent in out):
                out[child] = name
                changed = True
    return out


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] if ordered else float("nan")


def holes() -> int:
    return int(os.environ.get("QUAL_HOLES", "24" if SMOKE else "40"))


def add_heavy(doc, tag, n=None):
    """A box and a compound of n x n cylinders on *doc* (master-side set-up, not an operation under test).

    The cut of the two is the heavy Boolean used by T3/T4/T6/T10; returns (base name, tool name)."""
    import FoamApp
    import Part

    n = n or holes()
    side = n * 10 + 10
    box = doc.addObject("Part::Box", "Base" + tag)
    box.Length, box.Width, box.Height = side, side, 20
    grid = [Part.makeCylinder(3, 40, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, -10)) for i in range(n) for j in range(n)]
    tool = doc.addObject("Part::Feature", "Tool" + tag)
    tool.Shape = Part.makeCompound(grid)
    doc.recompute()
    return box.Name, tool.Name


def heavy_cut(rig, base, tool, name):
    return rig.cmd("CAD.BOOLEAN.CUT", base=base, tool=tool, name=name)


def submit_all(rig, commands, limit=900.0):
    """Submit every command at once; pump until all are done. Returns (wall seconds, [receipts])."""
    t0 = time.perf_counter()
    receipts = [rig.sched.submit(c) for c in commands]
    rig.pump(lambda: all(r.done for r in receipts), limit)
    return time.perf_counter() - t0, receipts


def warm(rig, workers):
    """One trivial op per worker at once, so every replica has its snapshot before anything is timed."""
    wall, receipts = submit_all(rig, [rig.box("Warm%d" % i) for i in range(workers)], 300)
    return wall, [r.outcome for r in receipts]


class Report:
    """PASS/FAIL lines in the `[PASS]` format plus one JSON result file."""

    def __init__(self, name):
        self.name = name
        self.data = {"script": name, "smoke": SMOKE, "verdict_valid": not SMOKE, "budget": BUDGET,
                     "logical_cpus": os.cpu_count(), "started": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": []}
        self.failed = 0

    def check(self, ok, label, **detail):
        suffix = "  (smoke: informational)" if SMOKE else ""
        print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label, suffix), flush=True)
        self.data["checks"].append({"ok": bool(ok), "label": label, **detail})
        self.failed += int(not ok)
        return ok

    def info(self, text):
        print("  [INFO] " + text, flush=True)

    def finish(self):
        self.data["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.data["failed"] = self.failed
        out = os.environ.get("QUAL_OUT") or str(Path(os.environ.get("TEMP", ".")) / (self.name + ".json"))
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(self.data, indent=2, default=str), encoding="utf-8")
        print("%s: %d check(s) failed; result %s" % (self.name, self.failed, out), flush=True)
