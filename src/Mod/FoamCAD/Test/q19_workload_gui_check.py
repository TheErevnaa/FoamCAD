# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 3000 s -- BUG-4492/4456: the counter verdict was proven on 60 airliner cycles in one
# process (33-41 s each on ERE-3); gui_evidence's watchdog then bounds the cycles (BUG-4345).
"""Q19 (CR-21) live-GUI half: main-thread stalls of the fixed workload, orbit-free.

Run with ``Distribution/gui_evidence.py --script Test/q19_workload_gui_check.py`` (hold GUI.lock).

The same steps as q19_workload_check.py -- open, direct edit, heal, save, STEP export, undo, close -- on the
airliner (a Porsche or quadcopter run is selected with Q19_GUI_FIXTURES), driven through the GUI entry point
Gui.commands.invoke (the path every button uses), with no orbit / pan / zoom.

Stalls come from the product's own GUI-thread stall monitor (Gui/stall_monitor.py: a 20 ms heartbeat QTimer on
the GUI thread, lateness above the threshold = a stall).  gui_evidence.py starts it for every run; when this
script runs outside it, it starts one itself.  The monitor's label is set per step so every stall event is
attributed to the step that caused it.  A synchronous call that blocks the event loop for its whole duration
IS the stall: nothing here hides it, and no pass bar is invented for it -- the numbers are recorded.

Pass/fail: the steps succeed with the headless correctness numbers (1 mm move, heal valid, saved file holds
the edit, undo restores), the monitor ran (ticks > 0), and the working set after closing does not grow by more
than 5 % per repetition once there are enough repetitions (>= 4).

Environment: Q19_GUI_FIXTURES (airliner), Q19_GUI_REPS (60 -- BUG-4492/4456: the full retention length as proven; a flagged series needs >= 2 warm-up + 42
before it can be judged a plateau; set it lower only for a quick smoke run), Q19_GUI_OUT (json path,
default temp).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import gc
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

failed = []


def check(label, ok, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + (' -- ' + str(detail)[:240] if detail else ''), flush=True)
    if not ok:
        failed.append(label)


def settle(ms=60):
    """Let the event loop run so a stall that just ended is seen by the heartbeat before we read the monitor."""
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def rss_mib():
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('pf', wintypes.DWORD), ('peak', ctypes.c_size_t), ('ws', ctypes.c_size_t),
                    ('a', ctypes.c_size_t), ('b', ctypes.c_size_t), ('c', ctypes.c_size_t), ('d', ctypes.c_size_t),
                    ('pagefile', ctypes.c_size_t), ('e', ctypes.c_size_t)]
    counters = PMC()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL('kernel32')
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL('psapi')
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.ws / 1048576.0


def private_mib():
    """Private (committed) bytes of this process, MiB -- what retention is judged on (PLAN-015 12.3)."""
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('pf', wintypes.DWORD), ('peak', ctypes.c_size_t), ('ws', ctypes.c_size_t),
                    ('a', ctypes.c_size_t), ('b', ctypes.c_size_t), ('c', ctypes.c_size_t), ('d', ctypes.c_size_t),
                    ('pagefile', ctypes.c_size_t), ('e', ctypes.c_size_t)]
    counters = PMC()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL('kernel32')
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL('psapi')
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.pagefile / 1048576.0


def os_counters():
    """GDI / USER objects, kernel handles, threads and direct child processes (workers) of this process."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    proc = kernel.GetCurrentProcess()
    user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    user.GetGuiResources.restype = wintypes.DWORD
    count = wintypes.DWORD(0)
    kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetProcessHandleCount(proc, ctypes.byref(count))
    out = {'gdi': int(user.GetGuiResources(proc, 0)), 'user': int(user.GetGuiResources(proc, 1)), 'handles': int(count.value)}

    class THREAD(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ThreadID', wintypes.DWORD),
                    ('th32OwnerProcessID', wintypes.DWORD), ('tpBasePri', ctypes.c_long), ('tpDeltaPri', ctypes.c_long),
                    ('dwFlags', wintypes.DWORD)]

    class PROC(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                    ('szExeFile', ctypes.c_char * 260)]
    pid = os.getpid()
    threads = children = 0
    tids = []
    snap = kernel.CreateToolhelp32Snapshot(0x4, 0)
    entry = THREAD()
    entry.dwSize = ctypes.sizeof(entry)
    ok = kernel.Thread32First(snap, ctypes.byref(entry))
    while ok:
        if entry.th32OwnerProcessID == pid:
            threads += 1
            tids.append(entry.th32ThreadID)
        ok = kernel.Thread32Next(snap, ctypes.byref(entry))
    kernel.CloseHandle(snap)
    out['com_workers'] = com_workers(tids)
    snap = kernel.CreateToolhelp32Snapshot(0x2, 0)
    pentry = PROC()
    pentry.dwSize = ctypes.sizeof(pentry)
    ok = kernel.Process32First(snap, ctypes.byref(pentry))
    while ok:
        children += pentry.th32ParentProcessID == pid
        ok = kernel.Process32Next(snap, ctypes.byref(pentry))
    kernel.CloseHandle(snap)
    out.update({'threads': threads, 'child_processes': children})
    return out


def com_workers(tids):
    """BUG-4456 (lane Q): how many of these threads start in combase.dll -- the OS's COM worker, which comes and
    goes every few cycles with 1 thread and 4 handles; counter_growth takes it as a regressor."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    ntdll = ctypes.WinDLL('ntdll')
    kernel.OpenThread.restype = wintypes.HANDLE
    kernel.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetModuleHandleExW.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HMODULE)]
    ntdll.NtQueryInformationThread.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
                                               ctypes.c_void_p]
    combase = kernel.GetModuleHandleW('combase.dll')
    count = 0
    for tid in tids if combase else ():
        handle = kernel.OpenThread(0x0040, False, tid)  # THREAD_QUERY_INFORMATION
        if not handle:
            continue
        start = ctypes.c_void_p(0)
        ntdll.NtQueryInformationThread(handle, 9, ctypes.byref(start), ctypes.sizeof(start), None)  # Win32 start
        kernel.CloseHandle(handle)
        module = wintypes.HMODULE()
        # GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | UNCHANGED_REFCOUNT
        if start.value and kernel.GetModuleHandleExW(0x4 | 0x2, start, ctypes.byref(module)):
            count += module.value == combase
    return count


def qt_objects():
    """Qt-side retention: QObjects under the main window, all widgets, and the PLAN-016 per-session state sizes."""
    import q19_stats  # open-190 L-4: counted in C++; findChildren/allWidgets left a wrapper per deleted object
    window = Gui.getMainWindow()
    roots = [window] + [w for w in _qt_live.top_level_widgets() if w is not window and w.parent() is None]
    tree = q19_stats.qobject_tree(roots)
    info = {'qobjects': q19_stats.qobject_tree([window])['qobjects'] - 1, 'widgets': tree['widgets'],
            'mdi_views': tree['classes'].get('QMdiSubWindow', 0)}
    try:
        from Gui import face_hide
        view = face_hide._INSTANCE
        info['face_hide_saved'] = None if view is None else len(view._saved)
        info['face_hide_pending'] = None if view is None else len(view._pending)
    except Exception as exc:
        info['face_hide_saved'] = 'error: %r' % exc
    try:
        from Gui import face_focus
        info['face_focus_snaps'] = len(getattr(face_focus.state(), '_snaps', ()))
    except Exception as exc:
        info['face_focus_snaps'] = 'error: %r' % exc
    return info


def heap_profile():
    """Where the committed memory is, MiB: busy / free bytes of the process heaps (CRT and OCCT/Coin allocate there)
    and committed bytes by region type (VirtualAlloc: Python arenas, GPU-driver and Qt buffers).  Busy flat with
    private regions growing means the growth is not in any process heap the product allocates through."""
    sys.path.insert(0, str(Path(__file__).resolve().parent)) if '__file__' in globals() else None
    try:
        import _heapblocks
        regions = _heapblocks.regions()  # VirtualQuery only: HeapWalk takes the process-heap locks and wedged the live GUI (probes 2-7)
    except Exception as exc:
        return {'error': repr(exc)}
    return {'py_blocks': sys.getallocatedblocks(), 'committed_private_mib': regions.get('private'),
            'committed_mapped_mib': regions.get('mapped'), 'committed_image_mib': regions.get('image'),
            'committed_wc_mib': regions.get('write_combined')}


def fit_slope(ys):
    n = len(ys)
    if n < 2:
        return 0.0
    mx, my = (n - 1) / 2.0, sum(ys) / n
    return sum((i - mx) * (y - my) for i, y in enumerate(ys)) / sum((i - mx) ** 2 for i in range(n))


def percentile(values, q):
    ordered = sorted(values)
    return ordered[max(1, math.ceil(q / 100.0 * len(ordered))) - 1] if ordered else None


def mm(value):
    from foamcad.cad.units import Quantity
    return Quantity(float(value), 'mm')


def solids(doc):
    return sorted([o for o in doc.Objects if hasattr(o, 'Shape') and hasattr(o, 'Placement') and not o.Shape.isNull()
                   and o.Shape.Solids], key=lambda o: (-o.Shape.Volume, o.Name))


def chipped_copy(doc, candidates):
    import Part
    for source in candidates:
        shape = source.Shape
        for edge in shape.Edges:
            if type(edge.Curve).__name__ != 'Line' or not all(
                    type(f.Surface).__name__ == 'Plane' for f in shape.ancestorsOfType(edge, Part.Face)):
                continue
            try:
                chipped = shape.makeChamfer(5e-5, [edge])
            except Exception:
                continue
            obj = doc.addObject('Part::Feature', 'Q19Dirty')
            obj.Shape = chipped
            doc.recompute()
            return obj
    raise RuntimeError('no chamferable solid for the heal step')


class Stalls:
    """Per-step view of the product's stall monitor."""

    def __init__(self):
        from Gui import stall_monitor
        self.module = stall_monitor
        self.monitor = stall_monitor.active()
        self.own = self.monitor is None
        if self.own:
            self.monitor = stall_monitor.start(100.0)
        self.previous_label = self.monitor.label

    def step(self, label, fn):
        """Run fn on the GUI thread; return (result, wall_s, stalls attributed to `label`)."""
        self.monitor.label = label
        before = len(self.monitor.events)
        settle(40)
        start = time.perf_counter()
        try:
            result = fn()
        finally:
            wall = time.perf_counter() - start
            settle(80)
            settled = time.perf_counter() - start
        events = [e for e in self.monitor.events[before:]]
        blocked = [e['blocked_ms'] for e in events]
        info = {'wall_s': wall, 'wall_with_event_loop_s': settled, 'stalls': len(blocked), 'max_stall_ms': max(blocked) if blocked else 0.0,
                'total_stall_ms': round(sum(blocked), 1),
                'stall_stacks': [e.get('stack', '')[-600:] for e in events[:2]]}
        return result, info

    def finish(self):
        self.monitor.label = self.previous_label
        if self.own:
            return self.module.stop()
        return self.monitor.summary()


def retention_verdict(name, records, warmup=2):
    """PLAN-015 12.3: fitted private-bytes growth per cycle after the AMD driver allowance (1.2 MB per closed 3D
    view, subtracted per cycle and reported separately), plus handle / Qt-object / worker series.  A fitted slope above
    0.5 MiB/cycle or total growth above 5 % is flagged; it stands as a failure unless the series plateaus."""
    verdict = {'cycles': len(records), 'warmup': warmup}
    if len(records) < warmup + 3:
        check('%s: retention: not judged (too short) -- this run is insufficient, which says nothing about a leak either way'
              % name, False, '%d cycle(s) after %d warm-up; a verdict needs >= 3' % (max(0, len(records) - warmup), warmup))
        verdict['note'] = 'too few cycles'
        return verdict
    views = [r['closed_views_total'] for r in records]
    allowance = [1.2 * v / 1.048576 for v in views]
    raw = [r['private_mib'] for r in records]
    adj = [x - a for x, a in zip(raw, allowance)]
    here = Path(__file__).resolve().parent if '__file__' in globals() else Path(App.getHomePath()) / 'Mod' / 'FoamCAD' / 'Test'
    sys.path.insert(0, str(here))
    import q19_stats  # BUG-2482: a plateau needs enough cycles and a late slope under the bar, not merely a slowdown

    wc = [r.get('heap', {}).get('committed_wc_mib') for r in records]
    fill = None
    if all(isinstance(v, (int, float)) for v in wc):
        # BUG-4506: the GPU driver's write-combined fill is judged on its own, FoamCAD's growth without it
        own, fill = q19_stats.driver_fill(adj[warmup:], wc[warmup:])
        adj = [a - w for a, w in zip(adj[:warmup], wc[:warmup])] + own
    ys = adj[warmup:]
    fit = fit_slope(ys)
    total = fit * (len(ys) - 1) / ys[0] if ys[0] else 0.0

    judged = q19_stats.retention(ys)
    early, late, flagged, plateau = judged['early'], judged['late'], judged['flagged'], judged['ok']
    verdict.update({'private_raw_mib': raw, 'driver_allowance_mib': allowance, 'private_adjusted_mib': adj,
                    'fit_mib_per_cycle': fit, 'raw_fit_mib_per_cycle': fit_slope(raw[warmup:]), 'total_growth': total,
                    'early_slope': early, 'late_slope': late, 'flagged': flagged,
                    'disposition': ('plateau' if plateau else '') if flagged else 'not flagged',
                    'closed_views': views[-1]})
    check('%s: retention: private bytes fit %+.3f MiB/cycle (bar 0.5), total %+.1f %% (bar 5 %%) after %.1f MiB driver allowance (%d closed views); raw fit %+.3f'
          % (name, fit, total * 100, allowance[-1], views[-1], verdict['raw_fit_mib_per_cycle']),
          (not flagged) or plateau, 'disposition=%s early %+.2f late %+.2f %s' % (verdict['disposition'] or 'NONE', early, late, judged['reason']))
    if fill is not None:
        verdict['driver_fill'] = {'wc_mib': wc, 'fit': fill['fit'], 'late': fill['late'],
                                  'disposition': fill['disposition']}
        check('%s: GPU driver fill (write-combined, BUG-4506) is bounded per process: %s -> %s MiB, fit %+.3f MiB/cycle (bar 0.5)'
              % (name, wc[warmup], wc[-1], fill['fit']), fill['ok'],
              'disposition=%s late %+.2f %s' % (fill['disposition'] or 'NONE: grows per view', fill['late'], fill['reason']))
    for key in ('gdi', 'user', 'handles', 'threads'):
        series = [r['os'][key] for r in records][warmup:]
        com = [r['os'].get('com_workers') for r in records][warmup:]  # lane Q: the COM worker's 0/1 toggle
        counted = q19_stats.counter_growth(series, 0.1, max(5, 0.02 * series[0]),  # BUG-4456: a pool's step is not a leak
                                           com if key in ('handles', 'threads') and None not in com else None)
        f = counted['fit']
        verdict[key] = {'first': series[0], 'last': series[-1], 'fit_per_cycle': f, 'late_per_cycle': counted['late'],
                        'disposition': counted['disposition']}
        check('%s: %s count does not grow (%s -> %s, fit %+.3f/cycle)' % (name, key, series[0], series[-1], f),
              counted['ok'], '%s late %+.3f %s %s' % (counted['disposition'] or 'NONE', counted['late'],
                                                     counted['reason'], series[-6:]))
    children = [r['os']['child_processes'] for r in records]
    verdict['child_processes'] = {'first': children[0], 'last': children[-1], 'max': max(children)}
    check('%s: no orphan worker/child process at the end (%s -> %s)' % (name, children[0], children[-1]), children[-1] <= children[0], children[-6:])
    for key in ('qobjects', 'widgets'):
        series = [r['qt'][key] for r in records][warmup:]
        f = fit_slope(series)
        verdict[key] = {'first': series[0], 'last': series[-1], 'fit_per_cycle': f}
        check('%s: Qt %s do not grow (%s -> %s, fit %+.3f/cycle)' % (name, key, series[0], series[-1], f),
              f <= 1.0 and series[-1] - series[0] <= max(20, 0.02 * series[0]), series[-6:])
    heaps = [r.get('heap', {}) for r in records]
    if heaps and all('committed_private_mib' in h for h in heaps):
        out = {}
        for key in ('committed_private_mib', 'committed_mapped_mib', 'committed_image_mib', 'py_blocks'):
            ys2 = [h[key] for h in heaps][warmup:]
            out[key] = {'first': ys2[0], 'last': ys2[-1], 'fit_per_cycle': fit_slope(ys2)}
        verdict['heap'] = out
        print('  [INFO] %s: attribution per cycle (fit): committed private regions %+.2f MiB, mapped %+.2f MiB, image %+.2f MiB, python blocks %+.0f' % (
            name, out['committed_private_mib']['fit_per_cycle'], out['committed_mapped_mib']['fit_per_cycle'],
            out['committed_image_mib']['fit_per_cycle'], out['py_blocks']['fit_per_cycle']), flush=True)
    saved = [r['qt'].get('face_hide_saved') for r in records]
    verdict['face_hide_saved'] = saved
    if all(isinstance(v, int) for v in saved):
        check('%s: face_hide keeps no per-object state after the document closes (_saved %s)' % (name, saved[-6:]),
              saved[-1] <= saved[0], saved[-6:])
    else:
        print('  [INFO] %s: face_hide not installed or unreadable (%s): the PLAN-016 face-hide state was not exercised' % (name, saved[:2]), flush=True)
    verdict['face_focus_snaps'] = [r['qt'].get('face_focus_snaps') for r in records]
    return verdict


def run():
    from Gui import commands
    sys.path.insert(0, str(Path(__file__).resolve().parent)) if '__file__' in globals() else None
    from job_wait import resolve

    def invoke(*args, **kwargs):  # scheduled commands return a pending Receipt: settle it (pumping Qt) before reading
        return resolve(commands.invoke(*args, **kwargs))
    root = 'N:' if os.path.isdir('N:/FoamCAD') else 'C:/N'  # C:/N is the copy of N: on the test machines
    artifacts = Path(os.environ.get('FOAMCAD_PLAN_ARTIFACTS') or root + '/FoamCAD/Plan/artifacts')
    fixtures = {
        'airliner': artifacts / 'airliner-benchmark-20260930' / 'output' / 'FoamCAD_Airliner_Benchmark.FCStd',
        'porsche': artifacts / 'porsche911-benchmark-20260930' / 'output' / 'P911_normalized.FCStd',
        'quadcopter': artifacts / 'quadcopter-benchmark-20260930' / 'output' / 'quadcopter_assembly.step',
    }
    names = [n.strip() for n in os.environ.get('Q19_GUI_FIXTURES', 'airliner').split(',') if n.strip()]
    reps = int(os.environ.get('Q19_GUI_REPS', '60'))  # BUG-4492/4456: the full-length run (as proven) is the default
    out = Path(os.environ.get('Q19_GUI_OUT') or Path(tempfile.gettempdir()) / 'q19_workload_gui.json')
    work = Path(tempfile.mkdtemp(prefix='foamcad-q19-gui-'))
    window = Gui.getMainWindow()
    settle()
    stalls = Stalls()
    check('the GUI stall monitor is running', stalls.monitor is not None,
          'threshold %s ms, interval %s ms' % (stalls.monitor.threshold_ms, stalls.monitor.interval_ms))
    report = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'threshold_ms': stalls.monitor.threshold_ms,
              'interval_ms': stalls.monitor.interval_ms, 'fixtures': {}, 'orbit': False}

    import q19_stats
    # BUG-4345: Q19_GUI_BUDGET_S (0 = none) and gui_evidence's watchdog both bound the whole run; a cycle starts
    # only when, at the longest cycle so far, it ends inside the limit, so the verdict is always written.
    run_started = time.perf_counter()
    limit_s = q19_stats.wall_limit_s(os.environ.get('Q19_GUI_BUDGET_S'), os.environ.get('FOAMCAD_GUI_WATCHDOG_MS'))
    plateau_reps = 2 + max(q19_stats.PLATEAU_MIN_CYCLES, q19_stats.COUNTER_PLATEAU_MIN_CYCLES)  # 2 warm-up cycles
    if 5 <= reps < plateau_reps:  # BUG-1591: the quiet run asked for 24 and its flattened tail could not count
        print('  [INFO] Q19_GUI_REPS=%d: a flagged memory or counter series needs >= %d cycles to be judged a plateau'
              % (reps, plateau_reps), flush=True)
    for name in names:
        path = fixtures[name]
        check('%s: fixture exists' % name, path.is_file(), path)
        if not path.is_file():
            continue
        records = []
        closed_views = [0]
        trace_base = [None]
        cycle_s = []
        for rep in range(1, reps + 1):
            cycle_started = time.perf_counter()
            rec = {'rep': rep, 'steps': {}}

            def record(step, fn):
                result, info = stalls.step('%s:%s:%d' % (name, step, rep), fn)
                rec['steps'][step] = info
                return result

            if path.suffix.lower() == '.step':
                App.setActiveDocument(App.newDocument('Q19Step').Name)
                record('open', lambda: commands_import(path))
                doc = App.ActiveDocument
            else:
                doc = record('open', lambda: App.openDocument(str(path)))
                App.setActiveDocument(doc.Name)
                Gui.ActiveDocument = Gui.getDocument(doc.Name)
            settle()
            def setup():
                ranked = solids(doc)
                edit = ranked[0]
                return (edit.Name, edit.Shape.BoundBox.XMin, edit.Placement.Base,
                        chipped_copy(doc, [o for o in ranked[1:] if 6 <= len(o.Shape.Faces) <= 150]))
            edit_name, x0, base, dirty = record('setup', setup)
            moved = record('edit', lambda: invoke(
                'DIRECT.MOVE.BODY', base=edit_name, position=[mm(base.x + 1), mm(base.y), mm(base.z)]))
            rec['edit_ok'] = bool(moved is not None and moved.succeeded)
            rec['edit_dx_mm'] = doc.getObject(edit_name).Shape.BoundBox.XMin - x0
            healed = record('heal', lambda: invoke('PREP.HEAL', target=dirty.Name, policy='declared_tolerance',
                                                            tolerance=mm(0.01)))
            rec['heal_ok'] = bool(healed is not None and healed.succeeded)
            healed_name = healed.created[0].identifier if rec['heal_ok'] and healed.created else ''
            rec['healed_valid'] = bool(healed_name and doc.getObject(healed_name).Shape.isValid())
            saved = work / ('%s_rep%d.FCStd' % (name, rep))
            r = record('save', lambda: invoke('DOC.SAVE_AS', path=str(saved), overwrite=True))
            rec['save_ok'] = bool(r is not None and r.succeeded)
            step = work / ('%s_rep%d.step' % (name, rep))
            r = record('export_step', lambda: invoke('DOC.EXPORT.STEP', path=str(step), overwrite=True))
            rec['export_ok'] = bool(r is not None and r.succeeded)
            rec['step_bytes'] = step.stat().st_size if step.is_file() else 0

            hidden_ok = None
            if os.environ.get('Q19_GUI_HIDE_FACES', '1') == '1':
                r = record('hide_faces', lambda: invoke('CAD.VISIBILITY.FACES', targets=[{'object': edit_name, 'faces': [1, 2]}], visible=False))
                hidden_ok = bool(r is not None and r.succeeded)
                settle(150)  # the view mirror is deferred (QTimer 0, retries at 100 ms)
            rec['hide_faces_ok'] = hidden_ok

            def undo_twice():
                for _ in range(2 + (1 if hidden_ok else 0)):  # hide_faces, heal, edit
                    Gui.runCommand('Std_Undo', 0)
                return True
            record('undo', undo_twice)
            doc = App.ActiveDocument
            rec['undo_dx_mm'] = doc.getObject(edit_name).Shape.BoundBox.XMin - x0
            rec['undo_healed_removed'] = bool(healed_name) and doc.getObject(healed_name) is None

            rec['views_before_close'] = qt_objects()['mdi_views']
            closed_views[0] += rec['views_before_close']

            def close():
                for doc_name in list(App.listDocuments()):
                    App.closeDocument(doc_name)
                gc.collect()
            record('close', close)
            settle(400)
            rec['rss_mib'] = rss_mib()
            rec['private_mib'] = private_mib()
            rec['os'] = os_counters()
            rec['qt'] = qt_objects()
            if os.environ.get('Q19_GUI_HEAP', '1') == '1':
                rec['heap'] = heap_profile()
            rec['closed_views_total'] = closed_views[0]
            if os.environ.get('Q19_GUI_CENSUS', '0') == '1':
                # what the extra Python blocks are: container objects by type, and the dict/list that hold the most
                import collections
                gc.collect()
                objs = gc.get_objects()
                counts = collections.Counter(type(o).__name__ for o in objs)
                rec['census'] = dict(counts.most_common(40))
                rec['census_total'] = len(objs)
                rec['census_qaction'] = counts.get('QAction', 0)  # open-190 L-4: even when out of the top 40
                del objs
            cycle_s.append(time.perf_counter() - cycle_started)
            last = rep == reps or not q19_stats.next_cycle_fits(time.perf_counter() - run_started, cycle_s, limit_s)
            if os.environ.get('Q19_GUI_TRACE', '0') == '1':
                import tracemalloc
                if rep == 1:
                    tracemalloc.start(10)
                    trace_base[0] = tracemalloc.take_snapshot()
                elif last:  # BUG-4345: the attribution comes from the last cycle that runs, not only the requested one
                    gc.collect()
                    diff = tracemalloc.take_snapshot().compare_to(trace_base[0], 'traceback')
                    rec['trace_top'] = [{'count_diff': dd.count_diff, 'size_diff_mib': round(dd.size_diff / 1048576.0, 2),
                                         'where': [str(x) for x in dd.traceback.format()[-10:]]} for dd in diff[:15]]
                    tracemalloc.stop()
            records.append(rec)
            try:  # incremental: the session record is lost when the 900 s wrapper kills a slow run, this file is not
                out.with_name(out.stem + '-partial.json').write_text(json.dumps({'fixture': name, 'records': records, 'closed_views': closed_views[0]}, indent=1, default=str), encoding='utf-8')
            except OSError:
                pass
            total = sum(s['wall_s'] for s in rec['steps'].values())
            print('  %s rep %d: %.1fs wall, rss %.0f MiB; max stalls ms: %s' % (
                name, rep, total, rec['rss_mib'],
                {k: round(v['max_stall_ms']) for k, v in rec['steps'].items()}), flush=True)
            if last and rep < reps:
                print('  [INFO] %s: the next cycle (longest so far %.0f s) would not end inside the %.0f s wall limit '
                      '(Q19_GUI_BUDGET_S / gui_evidence watchdog): stopped after %d of %d cycles, the series is PARTIAL'
                      % (name, max(cycle_s), limit_s, len(records), reps), flush=True)
                break

        first = records[0]
        check('%s: edit through the GUI path moves the body 1 mm' % name,
              first['edit_ok'] and abs(first['edit_dx_mm'] - 1.0) < 1e-6, first['edit_dx_mm'])
        check('%s: heal succeeds with a valid result' % name, first['heal_ok'] and first['healed_valid'])
        check('%s: save and STEP export succeed' % name, first['save_ok'] and first['export_ok'] and first['step_bytes'] > 0)
        check('%s: native undo x2 restores the position and removes the heal result' % name,
              abs(first['undo_dx_mm']) < 1e-6 and first['undo_healed_removed'], first['undo_dx_mm'])
        series = [r['rss_mib'] for r in records]
        growth = None
        if len(series) >= 4:
            warm = series[1:]
            n = len(warm)
            mx, my = (n - 1) / 2.0, sum(warm) / n
            slope = sum((i - mx) * (y - my) for i, y in enumerate(warm)) / sum((i - mx) ** 2 for i in range(n))
            growth = slope / series[0]
            check('%s: RSS growth per repetition after warm-up < 5%%' % name, growth < 0.05, '%+.2f%%/rep %s' % (growth * 100, [round(s) for s in series]))
        else:
            print('  [INFO] %s: %d repetition(s): RSS growth bar needs >= 4, series %s MiB' % (name, len(series), [round(s) for s in series]), flush=True)
        verdict = retention_verdict(name, records)
        verdict['cycles_requested'] = reps
        verdict['complete'] = len(records) >= reps
        check('%s: all %d requested cycles ran (no wall-budget stop)' % (name, reps), len(records) >= reps, '%d of %d' % (len(records), reps))
        per_step = {}
        for step in ('open', 'setup', 'edit', 'heal', 'hide_faces', 'save', 'export_step', 'undo', 'close'):
            if any(step not in r['steps'] for r in records):
                continue
            walls = [r['steps'][step]['wall_s'] for r in records]
            maxes = [r['steps'][step]['max_stall_ms'] for r in records]
            per_step[step] = {'wall_p50_s': percentile(walls, 50), 'wall_p95_s': percentile(walls, 95), 'wall_max_s': max(walls),
                              'wall_with_event_loop_p50_s': percentile([r['steps'][step]['wall_with_event_loop_s'] for r in records], 50),
                              'max_stall_ms_p50': percentile(maxes, 50), 'max_stall_ms_max': max(maxes),
                              'stall_events': sum(r['steps'][step]['stalls'] for r in records)}
        report['fixtures'][name] = {'records': records, 'per_step': per_step, 'rss_series_mib': series,
                                    'rss_growth_per_rep_rel': growth, 'retention_verdict': verdict}

    summary = stalls.finish()
    report['monitor'] = {'ticks': summary.get('ticks'), 'stalls': summary.get('stalls'), 'max_ms': summary.get('max_ms'),
                         'total_ms': summary.get('total_ms')}
    check('the stall monitor kept ticking through the run', (summary.get('ticks') or 0) > 0, report['monitor'])
    out.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
    print('result written to %s' % out, flush=True)


def commands_import(path):
    from Gui import commands
    return commands.invoke('DOC.IMPORT.STEP', path=str(path))


try:
    run()
except Exception:
    import traceback
    traceback.print_exc()
    check('the GUI workload ran to the end', False)

print('\nQ19 GUI workload: %d failed' % len(failed), flush=True)
if failed:
    print('FAILED: ' + '; '.join(failed), flush=True)
