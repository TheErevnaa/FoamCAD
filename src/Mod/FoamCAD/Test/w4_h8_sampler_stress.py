# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1751/1632 stress: sampling another thread's Python stack while it runs (PLAN-015 W4 H-8).

The crash dumps of 2026-10-24 (03:44, 07:11, 17:31) all faulted inside the stall monitor's own
sampling: ``PyFrame_GetBack`` under ``traceback.format_stack(frame)``, ``_PyThread_CurrentFrames``
under ``sys._current_frames()``, and ``faulthandler``'s watchdog thread walking frames without the GIL.

Modes (child process, plain CPython; no FoamCAD):
    old     - the pre-fix sampler: sys._current_frames() then traceback.format_stack(frame)
    old_fh  - the pre-fix NativeHangWatchdog: faulthandler.dump_traceback_later re-armed to fire at once
    new     - the fixed sampler: stall_monitor.snapshot_thread_stack (faulthandler.dump_traceback under the GIL)

    python Test/w4_h8_sampler_stress.py <mode> [seconds]      -> child; exit 0 = survived
    python Test/w4_h8_sampler_stress.py --parent <mode> [seconds] [runs]
                                                              -> runs the child, reports return codes

Exit code of the parent is 0 only when every run survived, so ``--parent new`` is the green check and
``--parent old`` / ``old_fh`` document the red behaviour (an access violation, rc 3221225477, or a
silent exit with a Python error is the red evidence; a survived run proves nothing about 'old').
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def churn(stop):
    """A 'GUI thread': deep call churn, generators, exceptions -- frames created and freed constantly."""
    def gen(n):
        for i in range(n):
            yield i

    def rec(n):
        if n == 0:
            return sum(gen(5))
        try:
            return rec(n - 1) + 1
        except RuntimeError:  # pragma: no cover
            return 0

    while not stop.is_set():
        for depth in (3, 12, 40):
            rec(depth)
        try:
            raise ValueError("x")
        except ValueError:
            pass


def child(mode, seconds):
    import faulthandler  # noqa: PLC0415

    stop = threading.Event()
    gui = threading.Thread(target=churn, args=(stop,), name="gui")
    gui.start()
    deadline = time.time() + seconds
    n = 0
    sink = open(os.devnull, "w")
    if mode == "new":
        sys.path.insert(0, str(HERE.parent))
        import importlib.util  # noqa: PLC0415

        spec = importlib.util.spec_from_file_location("stall_monitor_under_test", HERE.parent / "Gui" / "stall_monitor.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["stall_monitor_under_test"] = module
        spec.loader.exec_module(module)
    while time.time() < deadline:
        if mode == "old":
            frame = sys._current_frames().get(gui.ident)
            if frame is not None:
                "".join(traceback.format_stack(frame))
        elif mode == "old_fh":
            faulthandler.dump_traceback_later(0.0005, repeat=False, file=sink, exit=False)
            time.sleep(0.001)
            faulthandler.cancel_dump_traceback_later()
        elif mode == "new":
            text = module.snapshot_thread_stack(gui.ident)
            assert text is None or "File" in text
        n += 1
    stop.set()
    gui.join()
    print("survived mode=%s samples=%d" % (mode, n), flush=True)
    return 0


def parent(mode, seconds, runs):
    codes = []
    for index in range(runs):
        proc = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), mode, str(seconds)],
                              capture_output=True, text=True, timeout=seconds + 120)
        codes.append(proc.returncode)
        print("run %d mode=%s rc=%s %s" % (index + 1, mode, proc.returncode,
                                            (proc.stdout or proc.stderr or "").strip().splitlines()[-1:] or ""), flush=True)
    print("%s: %d/%d survived" % (mode, sum(1 for c in codes if c == 0), len(codes)), flush=True)
    return 0 if all(c == 0 for c in codes) else 1


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--parent":
        sys.exit(parent(args[1], float(args[2]) if len(args) > 2 else 20.0, int(args[3]) if len(args) > 3 else 3))
    sys.exit(child(args[0], float(args[1]) if len(args) > 1 else 20.0))
