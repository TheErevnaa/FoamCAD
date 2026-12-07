# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1653 / BUG-1750 / BUG-1674: warm newDocument phase timing plus per-cycle private-bytes, in one bounded loop.

Each cycle: App.newDocument (includes native view creation), first paint (processEvents until the view has drawn),
fitAll, closeDocument, settle.  Records per-phase wall ms, private bytes and handle count per cycle into
NATIVE_PROBE_OUT.  Environment: NATIVE_PROBE_CYCLES (30), NATIVE_PROBE_OUT, NATIVE_PROBE_SPARE (0/1: keep one hidden
spare document open for the whole run, to test whether a resident GL-sharing view lowers the creation cost).
"""
import ctypes
import gc
import json
import os
import statistics
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

failed = []


def check(label, ok, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + (' -- ' + str(detail)[:300] if detail else ''), flush=True)
    if not ok:
        failed.append(label)


class _PMC(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('pf', wintypes.DWORD), ('peak', ctypes.c_size_t), ('ws', ctypes.c_size_t),
                ('a', ctypes.c_size_t), ('b', ctypes.c_size_t), ('c', ctypes.c_size_t), ('d', ctypes.c_size_t),
                ('pagefile', ctypes.c_size_t), ('e', ctypes.c_size_t)]


_k = ctypes.WinDLL('kernel32')
_p = ctypes.WinDLL('psapi')
_k.GetCurrentProcess.restype = wintypes.HANDLE
_p.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
_k.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
# BUG-3042: a heap handle is 64-bit; without argtypes ctypes passes it as a C int (OverflowError)
_k.GetProcessHeaps.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_k.GetProcessHeaps.restype = wintypes.DWORD
_k.HeapSummary.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
_k.HeapSummary.restype = wintypes.BOOL


def private_mib():
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    _p.GetProcessMemoryInfo(_k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.pagefile / 1048576.0


def handles():
    n = wintypes.DWORD()
    _k.GetProcessHandleCount(_k.GetCurrentProcess(), ctypes.byref(n))
    return n.value


class _HeapSummary(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('allocated', ctypes.c_size_t), ('committed', ctypes.c_size_t),
                ('reserved', ctypes.c_size_t), ('max_reserve', ctypes.c_size_t)]


def heap_census():
    """(allocated MiB, committed MiB) summed over every Win32 process heap: committed growing while allocated is flat is
    allocator retention/fragmentation (BUG-1484/1674/1742), allocated growing is a live leak."""
    count = _k.GetProcessHeaps(0, None)
    handles_ = (wintypes.HANDLE * count)()
    count = _k.GetProcessHeaps(count, handles_)
    allocated = committed = 0
    for i in range(count):
        summary = _HeapSummary()
        summary.cb = ctypes.sizeof(summary)
        if _k.HeapSummary(handles_[i], 0, ctypes.byref(summary)):
            allocated += summary.allocated
            committed += summary.committed
    return allocated / 1048576.0, committed / 1048576.0


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def cycle():
    t0 = time.perf_counter()
    doc = App.newDocument('NativeProbe')
    t1 = time.perf_counter()
    App.setActiveDocument(doc.Name)
    Gui.ActiveDocument = Gui.getDocument(doc.Name)
    settle(0)
    t2 = time.perf_counter()
    view = Gui.ActiveDocument.ActiveView
    view.fitAll()
    settle(0)
    t3 = time.perf_counter()
    App.closeDocument(doc.Name)
    settle(0)
    t4 = time.perf_counter()
    return {'new_ms': (t1 - t0) * 1e3, 'paint_ms': (t2 - t1) * 1e3, 'fit_ms': (t3 - t2) * 1e3,
            'close_ms': (t4 - t3) * 1e3, 'total_ms': (t4 - t0) * 1e3}


def run():
    n = int(os.environ.get('NATIVE_PROBE_CYCLES', '30'))
    out = Path(os.environ.get('NATIVE_PROBE_OUT') or Path(tempfile.gettempdir()) / 'native_newdoc_profile.json')
    spare = os.environ.get('NATIVE_PROBE_SPARE') == '1'
    settle(300)
    keeper = None
    if spare:
        keeper = App.newDocument('NativeProbeKeeper')
        settle(200)
    rows = []
    for _ in range(3):
        cycle()  # warm-up
    gc.collect()
    base = (private_mib(), handles()) + heap_census()
    for i in range(n):
        row = cycle()
        gc.collect()
        alloc, commit = heap_census()
        row.update(private_mib=round(private_mib() - base[0], 2), handles=handles() - base[1],
                   heap_allocated_mib=round(alloc - base[2], 2), heap_committed_mib=round(commit - base[3], 2))
        rows.append(row)
        print('  cycle %d new=%.0f paint=%.0f fit=%.0f close=%.0f priv=%+.1f h=%+d' % (
            i, row['new_ms'], row['paint_ms'], row['fit_ms'], row['close_ms'], row['private_mib'], row['handles']),
            flush=True)
    if keeper is not None:
        App.closeDocument(keeper.Name)
    tot = sorted(r['total_ms'] for r in rows)
    new = sorted(r['new_ms'] for r in rows)
    half = len(rows) // 2
    slope = (statistics.mean(r['private_mib'] for r in rows[half:]) -
             statistics.mean(r['private_mib'] for r in rows[:half])) / max(half, 1) if half else 0.0
    summary = {'cycles': n, 'spare': spare, 'new_p50': statistics.median(new), 'new_p95': new[int(.95 * (n - 1))],
               'total_p50': statistics.median(tot), 'total_p95': tot[int(.95 * (n - 1))],
               'heap_allocated_end_mib': rows[-1]['heap_allocated_mib'], 'heap_committed_end_mib': rows[-1]['heap_committed_mib'],
               'private_slope_mib_per_cycle': round(slope, 3), 'handles_end': rows[-1]['handles']}
    print('SUMMARY ' + json.dumps(summary), flush=True)
    out.write_text(json.dumps({'summary': summary, 'rows': rows}, indent=1), encoding='utf-8')
    check('all %d cycles ran' % n, len(rows) == n)


try:
    run()
except Exception:
    import traceback
    traceback.print_exc()
    check('the profile ran to the end', False)
print('\nnative newdoc profile: %d failed' % len(failed), flush=True)
