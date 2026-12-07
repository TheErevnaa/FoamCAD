# SPDX-License-Identifier: LGPL-2.1-or-later
"""W3b B-E / BUG-1674: itemise the live-GUI retention growth of the Q19 open/edit/heal/save/close cycle.

q19_workload_gui_check.py reports 6 failing retention assertions on the airliner (private bytes +3.3 MiB/cycle
after the driver allowance, USER objects, kernel handles +4/cycle, threads +0.27/cycle, an orphan child process,
17 of 24 cycles).  It cannot say *which step* of the cycle owns the growth or *what kind* of handle grows.  This
probe runs the same cycle with per-step before/after counters and a handle census by object type (NtQueryObject),
plus a view-only control (open a one-box document, close it) that isolates the per-closed-view cost.

It asserts nothing about growth (that is the q19 check's job): it records the itemised series into the JSON named
by W3B_E_OUT and passes when every cycle completed.  Environment: W3B_E_REPS (6), W3B_E_CONTROL (12), W3B_E_OUT.
"""
import collections
import ctypes
import gc
import json
import os
import sys
import tempfile
import threading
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


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


class _PMC(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('pf', wintypes.DWORD), ('peak', ctypes.c_size_t), ('ws', ctypes.c_size_t),
                ('a', ctypes.c_size_t), ('b', ctypes.c_size_t), ('c', ctypes.c_size_t), ('d', ctypes.c_size_t),
                ('pagefile', ctypes.c_size_t), ('e', ctypes.c_size_t)]


_kernel = ctypes.WinDLL('kernel32', use_last_error=True)
_psapi = ctypes.WinDLL('psapi')
_ntdll = ctypes.WinDLL('ntdll')
_kernel.GetCurrentProcess.restype = wintypes.HANDLE
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
_ntdll.NtQueryObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]


def private_mib():
    counters = _PMC()
    counters.cb = ctypes.sizeof(counters)
    _psapi.GetProcessMemoryInfo(_kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.pagefile / 1048576.0


def handle_census(limit=60000):
    """{object type name: count} of this process's kernel handles (File, Event, Thread, Section, Key, ...)."""
    counts = collections.Counter()
    buf = ctypes.create_string_buffer(1024)
    for value in range(4, limit, 4):
        ret = wintypes.ULONG(0)
        status = _ntdll.NtQueryObject(wintypes.HANDLE(value), 2, buf, 1024, ctypes.byref(ret))
        if status != 0:
            continue
        length = int.from_bytes(buf.raw[0:2], 'little')
        pointer = int.from_bytes(buf.raw[8:16], 'little')
        if length and pointer:
            counts[ctypes.wstring_at(pointer, length // 2)] += 1
    return dict(counts)


def thread_names():
    return sorted(collections.Counter(t.name.split('-')[0] + '-' + t.name.split('-')[1] if t.name.count('-') > 1 else t.name
                                      for t in threading.enumerate()).items())


def snapshot():
    gc.collect()
    census = handle_census()
    return {'private_mib': private_mib(), 'handles': sum(census.values()), 'handle_types': census,
            'py_threads': len(threading.enumerate()), 'py_blocks': sys.getallocatedblocks(),
            'documents': len(App.listDocuments())}


def delta(after, before):
    types = {k: after['handle_types'].get(k, 0) - before['handle_types'].get(k, 0)
             for k in set(after['handle_types']) | set(before['handle_types'])}
    return {'private_mib': round(after['private_mib'] - before['private_mib'], 2),
            'handles': after['handles'] - before['handles'], 'py_threads': after['py_threads'] - before['py_threads'],
            'py_blocks': after['py_blocks'] - before['py_blocks'], 'handle_types': {k: v for k, v in types.items() if v}}


def mm(value):
    from foamcad.cad.units import Quantity
    return Quantity(float(value), 'mm')


def solids(doc):
    return sorted([o for o in doc.Objects if hasattr(o, 'Shape') and hasattr(o, 'Placement') and not o.Shape.isNull()
                   and o.Shape.Solids], key=lambda o: (-o.Shape.Volume, o.Name))


def control_cycles(count):
    """View-only control: open one box, show a 3D view, close.  The per-cycle cost here is the closed-view cost."""
    rows = []
    previous = snapshot()
    for rep in range(1, count + 1):
        doc = App.newDocument('W3bERetentionControl')
        doc.addObject('Part::Box', 'Box')
        doc.recompute()
        App.setActiveDocument(doc.Name)
        Gui.ActiveDocument = Gui.getDocument(doc.Name)
        settle(150)
        Gui.SendMsgToActiveView('ViewFit')
        settle(100)
        App.closeDocument(doc.Name)
        settle(300)
        now = snapshot()
        rows.append({'rep': rep, **delta(now, previous), 'absolute_private_mib': round(now['private_mib'], 1)})
        previous = now
    return rows


def model_cycles(path, count, work):
    from Gui import commands
    rows = []
    previous = snapshot()
    for rep in range(1, count + 1):
        steps = {}

        def step(name, fn):
            before = snapshot()
            started = time.perf_counter()
            result = fn()
            settle(150)
            after = snapshot()
            steps[name] = {**delta(after, before), 'wall_s': round(time.perf_counter() - started, 2)}
            return result

        doc = step('open', lambda: App.openDocument(str(path)))
        App.setActiveDocument(doc.Name)
        Gui.ActiveDocument = Gui.getDocument(doc.Name)
        edit = solids(doc)[0]
        base = edit.Placement.Base
        step('edit', lambda: commands.invoke('DIRECT.MOVE.BODY', base=edit.Name,
                                              position=[mm(base.x + 1), mm(base.y), mm(base.z)]))
        saved = work / ('rep%d.FCStd' % rep)
        step('save', lambda: commands.invoke('DOC.SAVE_AS', path=str(saved), overwrite=True))
        step('export_step', lambda: commands.invoke('DOC.EXPORT.STEP', path=str(work / ('rep%d.step' % rep)),
                                                    overwrite=True))
        step('undo', lambda: Gui.runCommand('Std_Undo', 0))

        def close():
            for name in list(App.listDocuments()):
                App.closeDocument(name)
            gc.collect()
        step('close', close)
        settle(300)
        now = snapshot()
        rows.append({'rep': rep, 'steps': steps, 'cycle': delta(now, previous),
                     'absolute_private_mib': round(now['private_mib'], 1), 'threads': thread_names()})
        previous = now
        print('  rep %d: cycle %s' % (rep, {k: v for k, v in rows[-1]['cycle'].items() if k != 'handle_types'}), flush=True)
    return rows


def run():
    out = Path(os.environ.get('W3B_E_OUT') or Path(tempfile.gettempdir()) / 'w3b_e_retention.json')
    reps = int(os.environ.get('W3B_E_REPS', '6'))
    control = int(os.environ.get('W3B_E_CONTROL', '12'))
    settle(300)
    artifacts = Path(os.environ.get('FOAMCAD_PLAN_ARTIFACTS', r'N:\FoamCAD\Plan\artifacts'))
    model = artifacts / 'airliner-benchmark-20260930' / 'output' / 'FoamCAD_Airliner_Benchmark.FCStd'
    work = Path(tempfile.mkdtemp(prefix='foamcad-w3b-e-'))
    report = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'reps': reps, 'control_reps': control}
    snapshot()  # warm the imports and handle census
    report['control'] = control_cycles(control)
    rows = report['control']
    check('control: all %d view-only cycles ran' % control, len(rows) == control)
    tail = rows[3:]
    if tail:
        report['control_mean'] = {
            'private_mib_per_cycle': round(sum(r['private_mib'] for r in tail) / len(tail), 2),
            'handles_per_cycle': round(sum(r['handles'] for r in tail) / len(tail), 2),
            'py_threads_per_cycle': round(sum(r['py_threads'] for r in tail) / len(tail), 2)}
        print('  control mean after warm-up: %s' % report['control_mean'], flush=True)
    check('the airliner fixture exists', model.is_file(), model)
    if model.is_file():
        report['airliner'] = model_cycles(model, reps, work)
        check('airliner: all %d cycles ran' % reps, len(report['airliner']) == reps)
        later = report['airliner'][2:]
        for step_name in ('open', 'edit', 'save', 'export_step', 'undo', 'close'):
            series = [r['steps'][step_name] for r in later]
            report.setdefault('airliner_step_mean', {})[step_name] = {
                'private_mib': round(sum(s['private_mib'] for s in series) / len(series), 2),
                'handles': round(sum(s['handles'] for s in series) / len(series), 2),
                'py_blocks': round(sum(s['py_blocks'] for s in series) / len(series))}
        print('  airliner mean per step after warm-up: %s' % report['airliner_step_mean'], flush=True)
    out.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
    print('result written to %s' % out, flush=True)


try:
    run()
except Exception:
    import traceback
    traceback.print_exc()
    check('the retention probe ran to the end', False)

print('\nW3b-E retention probe: %d failed' % len(failed), flush=True)
if failed:
    print('FAILED: ' + '; '.join(failed), flush=True)
