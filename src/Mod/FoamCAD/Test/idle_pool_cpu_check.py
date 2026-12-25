# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2483 native check: an idle worker pool costs (almost) no CPU, and the first job after idle starts at once.

A real `Host.worker_pool.WorkerPool` (supervised `Host/worker_pool_entry.py` children, job objects) is started,
left idle for IDLE seconds, and measured in process CPU time (kernel + user, `GetProcessTimes`), not wall:
each worker process, and this (master) process, whose only running threads while idle are the pool's reader and
the per-worker supervisors. Then one request per worker (`close_lane` of an unknown lane: answered without
work) measures submit-to-answer after idle, an upper bound on submit-to-start. Before BUG-2483 an idle worker
polled its spool every 10 ms (0.03-0.07 s CPU per second) and the master's supervisors every 10 ms.

Run: FoamCADCmd.exe Test/idle_pool_cpu_check.py  (foamcad from src; env FOAMCAD_IDLE_WORKERS, default 2;
FOAMCAD_IDLE_SECONDS, default 10)
Expected: "[PASS] worker pN idle CPU ... <= 0.050 s over 10 s" per worker, "[PASS] master idle CPU ... <= 0.100 s",
"[PASS] first request after idle answered in ... <= 0.050 s" per worker, "RESULT: PASS".
"""
import ctypes
import os
import sys
import tempfile
import threading
import time
from ctypes import wintypes

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the tree this check belongs to
sys.path.insert(0, SRC)
for _name in tuple(sys.modules):
    if _name in ("foamcad", "Host") or _name.startswith(("foamcad.", "Host.")):
        del sys.modules[_name]

import FoamApp  # noqa: E402
from Host.worker_pool import WorkerPool  # noqa: E402

WORKERS = int(os.environ.get("FOAMCAD_IDLE_WORKERS") or 2)
IDLE = float(os.environ.get("FOAMCAD_IDLE_SECONDS") or 10)
WORKER_BOUND = 0.005 * IDLE     # s of CPU per worker over the idle window (0.5 %)
MASTER_BOUND = 0.010 * IDLE     # s of CPU for the whole master process over the window (1 %)
FIRST_BOUND = 0.050             # s from submit to answer of the first request after idle

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4


def cpu_seconds(handle):
    times = [wintypes.FILETIME() for _ in range(4)]
    _k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])
    return sum(((t.dwHighDateTime << 32) | t.dwLowDateTime) / 1e7 for t in times[2:])


def main():
    fails = []

    def check(ok, what):
        print(("  [PASS] " if ok else "  [FAIL] ") + what, flush=True)
        if not ok:
            fails.append(what)

    exe = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
    pool = WorkerPool(tempfile.mkdtemp(prefix="foamcad-2483-"), exe, SRC, dict(os.environ), WORKERS)
    pool.start()
    try:
        check(pool.wait_ready(180), "%d workers ready" % WORKERS)
        handles = {n: _k32.OpenProcess(0x1000, False, int(s.pid)) for n, s in pool.slots.items()}  # QUERY_LIMITED
        time.sleep(2.0)   # the start-up's last replies and any short hot phase are over
        me = _k32.GetCurrentProcess()
        before = {n: cpu_seconds(h) for n, h in handles.items()}
        master0 = cpu_seconds(me)
        time.sleep(IDLE)
        master = cpu_seconds(me) - master0
        for name, handle in handles.items():
            used = cpu_seconds(handle) - before[name]
            check(used <= WORKER_BOUND, "worker %s idle CPU %.3f s <= %.3f s over %.0f s" % (name, used, WORKER_BOUND, IDLE))
        check(master <= MASTER_BOUND, "master idle CPU %.3f s <= %.3f s over %.0f s (reader + %d supervisors)"
              % (master, MASTER_BOUND, IDLE, WORKERS))
        for name in handles:
            done = threading.Event()
            started = time.perf_counter()
            pool.send(name, {"kind": "close_lane"}, lambda _reply: done.set(), lane="idle-probe")
            done.wait(10)
            took = time.perf_counter() - started
            check(done.is_set() and took <= FIRST_BOUND,
                  "first request after idle answered in %.4f s <= %.3f s (worker %s)" % (took, FIRST_BOUND, name))
    finally:
        pool.close()
    print("RESULT: %s" % ("PASS" if not fails else "FAIL (%d)" % len(fails)), flush=True)
    return 1 if fails else 0


if __name__ in ("__main__", "idle_pool_cpu_check"):
    code = main()
    if __name__ == "__main__":
        sys.exit(code)
