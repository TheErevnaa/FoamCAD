# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2299 native check (plain Python driver, NOT FoamCADCmd): FoamCAD.exe exits after a fatal access violation.

Starts FoamCAD.exe on an isolated profile (FOAMCAD_USER_HOME, BUG-2238) with a startup script that marks that it
ran and then reads address 0 natively from a worker thread, and requires (a) the startup script to have run, (b) the
process to be gone within 90 s, (c) its exit code to be 0xC0000005, (d) a crash dump and the native
"*** FoamCAD" fault.log line in the profile's Diagnostics folder.

The fault is faulthandler._read_null(), a plain C read of NULL. ctypes.string_at(0) is no crash on Windows: ctypes
wraps every foreign call in SEH and turns the access violation into OSError, so the process lived on (W7 X47).

A process still alive at the limit is a FAIL. It is then asked to close (WM_CLOSE, as CloseMainWindow does); only
if it is still alive 30 s later is it terminated, as a last resort so it does not hold GUI.lock for the next run.
That cleanup never turns the result into a pass.

Needs the pixi env of CLAUDE.md on PATH and no other GUI running (GUI.lock).
Run:  python Test/bug2299_crash_exit_check.py [--exe PATH]
      (default exe: $FOAMCAD_GUI_EXE, set by gui_slot for a lane runtime, else build/release/bin/FoamCAD.exe)
"""
import argparse
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_EXE = ROOT / "build" / "release" / "bin" / "FoamCAD.exe"
LIMIT_S = 90
CRASH = """\
import faulthandler, threading
open(MARKER, "w").write("ran")
threading.Timer(5.0, faulthandler._read_null).start()
"""


def close_politely(pid):
    """Post WM_CLOSE to the visible top-level windows of *pid* (what Process.CloseMainWindow does)."""
    user32 = ctypes.windll.user32
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return True

    user32.EnumWindows(proc(visit), 0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", default=os.environ.get("FOAMCAD_GUI_EXE") or str(DEFAULT_EXE))
    parser.add_argument("--diagnostics", default="",
                        help="ignored: the dump and fault.log are always checked in the run's isolated profile")
    args = parser.parse_args()
    results = []

    def check(ok, text):
        print(f"  [{'PASS' if ok else 'FAIL'}] {text}", flush=True)
        results.append(bool(ok))

    exe = Path(args.exe)
    if not exe.is_file():
        print(f"  [FAIL] {exe} not built")
        return 1
    work = Path(tempfile.mkdtemp(prefix="foamcad_bug2299_"))
    home = work / "profile"
    home.mkdir()
    marker = work / "script-ran.txt"
    script = work / "crash_later.py"
    script.write_text(f"MARKER = {str(marker)!r}\n" + CRASH, "utf-8")
    env = dict(os.environ, FOAMCAD_USER_HOME=str(home))
    env.pop("FOAMCAD_USER_DATA", None)
    env.pop("FOAMCAD_USER_TEMP", None)
    print(f"  exe {exe}\n  profile {home}", flush=True)
    started = time.time()
    process = subprocess.Popen([str(exe), str(script)], env=env)
    try:
        code = process.wait(timeout=LIMIT_S)
        gone = True
    except subprocess.TimeoutExpired:
        gone, code = False, None
    check(marker.is_file(), "the startup script ran")
    check(gone, f"the process ended {time.time() - started:.0f} s after start (limit {LIMIT_S} s)")
    check(code is not None and (code & 0xFFFFFFFF) == 0xC0000005,
          f"exit code {code if code is None else hex(code & 0xFFFFFFFF)}")
    diagnostics = home / "Diagnostics"
    dumps = sorted(diagnostics.glob("crash-*.dmp"))
    log = diagnostics / "fault.log"
    check(bool(dumps), f"a crash dump was written ({len(dumps)}) in {diagnostics}")
    check(log.is_file() and "*** FoamCAD" in log.read_text("utf-8", "replace"), "fault.log has the native crash line")
    if not gone:
        close_politely(process.pid)
        try:
            process.wait(timeout=30)
            print("  cleanup: the hung process closed on WM_CLOSE (still a FAIL)")
        except subprocess.TimeoutExpired:
            # Last resort only: a crashed process that ignores WM_CLOSE would hold GUI.lock for every later run.
            process.kill()
            print(f"  cleanup: LAST RESORT, pid {process.pid} ignored WM_CLOSE for 30 s and was terminated")
    print("BUG2299", "PASS" if all(results) else "FAIL")
    return 0 if all(results) else 1


sys.exit(main())
