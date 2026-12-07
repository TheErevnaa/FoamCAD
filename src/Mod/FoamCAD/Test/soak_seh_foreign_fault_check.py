# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1750 (PLAN-021 SOAK): an access violation inside a module that cannot unwind it must end the process.

The SE translator (src/App/Application.cpp) does not translate a fault in a /EHsc or C module (Qt, PySide,
Python): unwinding those frames skips their lock destructors and leaves a mutex held by nobody, the BUG-1750
hang.  Not translating was not enough: under /EHa every catch (...) in a FoamCAD frame above the fault
(GUIApplication::notify, Application::processFiles, PyCXX wrappers) still caught the raw SEH exception and
unwound the same frames.  Recorded as "not translated, the crash handler takes it" followed by "Unknown exception
while processing file" (headless) or "Unhandled unknown exception caught in GUIApplication::notify" (GUI).

This check runs two child FoamCADCmd processes:

  foreign  a script whose object's type pointer is broken, so ``del`` faults inside python314.dll
           (_Py_Dealloc) with no ctypes frame on the stack; a second script on the same command line prints
           SURVIVED if the fault was swallowed.  PASS: the child dies with the fault (0xC0000005 or the fail-fast
           code 0xC0000409), never prints SURVIVED, and stderr names python314.dll.
  thread   BUG-2528: the same fault inside a FeaturePython execute() recomputed on a Python worker thread, under
           Document::_recomputeFeature's catch (...).  The translator is per thread and was set on the main thread
           only, so the worker swallowed the fault ("Unknown exception in ... thrown", WORKER RETURNED, SURVIVED).
           PASS: the same as foreign.
  thread   BUG-2528: the same fault inside a FeaturePython execute() recomputed on a Python worker thread, under
           Document::_recomputeFeature's catch (...).  The translator is per thread and was set on the main thread
           only, so the worker swallowed the fault ("Unknown exception in ... thrown", WORKER RETURNED, SURVIVED).
           PASS: the same as foreign.
  control  the same command line without the fault prints SURVIVED and exits 0 (the harness works).

Run with FoamCADCmd (run_checks.py --filter soak_seh_foreign_fault).  Minimal repro outside FoamCAD:
Plan/artifacts/plan-021-20261111/SOAK/seh_repro/ (run_repro.py).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

FAULT = '''
import ctypes, sys
class Victim:
    pass
v = Victim()
print("FAULTING", flush=True)
ctypes.c_void_p.from_address(id(v) + 8).value = 0x10   # ob_type -> unmapped page
del v                                                  # _Py_Dealloc reads the type: access violation
print("NOT REACHED", flush=True)
'''
FAULT_THREAD = '''
import ctypes, threading
import FreeCAD as App
class Proxy:
    def __init__(self, obj):
        obj.Proxy = self
    def execute(self, obj):
        class Victim:
            pass
        v = Victim()
        print("FAULTING", flush=True)
        ctypes.c_void_p.from_address(id(v) + 8).value = 0x10   # ob_type -> unmapped page
        del v                                                  # access violation in python314.dll
        print("NOT REACHED", flush=True)
doc = App.newDocument("SehThread")
Proxy(doc.addObject("App::FeaturePython", "Faulty"))
def work():
    doc.recompute()                                            # Document::_recomputeFeature has a catch (...)
    print("WORKER RETURNED", flush=True)
worker = threading.Thread(target=work)
worker.start()
worker.join()
'''
# Merge 32's full run: the main-thread child faulted at once (Application Error event 13:51:30, python314.dll+0x60ee8)
# but Windows Error Reporting held it until its report at 13:55:18, queued behind another crash report it was
# sending, so the 180 s timeout raised out of the check (rc=1 with no [FAIL]). The fault children ask WER to queue
# their report (WER_FAULT_REPORTING_FLAG_QUEUE) instead of collecting and sending it before the process may end.
WER_QUEUE = 'import ctypes\nctypes.windll.kernel32.WerSetFlags(2)\n'
FAULT = WER_QUEUE + FAULT
FAULT_THREAD = WER_QUEUE + FAULT_THREAD
AFTER = 'print("SURVIVED", flush=True)\n'
TIMEOUT = 180
FAIL_CODES = {0xC0000005, 0xC0000409}

_failures: list[str] = []
_passes = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if ok:
        _passes[0] += 1
    else:
        _failures.append(name)


def _child(work: Path, script: str) -> tuple[int, str]:
    first = work / "first.py"
    first.write_text(script, encoding="utf-8")
    after = work / "after.py"
    after.write_text(AFTER, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONFAULTHANDLER"] = ""
    try:
        proc = subprocess.run([sys.executable, str(first), str(after)], capture_output=True, text=True,
                              errors="replace", timeout=TIMEOUT, env=env, cwd=str(work))
    except subprocess.TimeoutExpired as exc:  # a hung child is a failed case, not an exception out of the check
        out = "".join(v.decode("utf-8", "replace") if isinstance(v, bytes) else (v or "")
                      for v in (exc.stdout, exc.stderr))
        print(f"  child still running after {TIMEOUT} s (killed); its output: {out[-500:]}", flush=True)
        return 0xFFFFFFFF, out + "\nTIMED OUT"
    return proc.returncode & 0xFFFFFFFF, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="soak_seh_") as folder:
        work = Path(folder)
        rc, out = _child(work, 'print("PLAIN", flush=True)\n')
        check("control: a plain script then the second script runs (harness works)",
              rc == 0 and "SURVIVED" in out, f"exit 0x{rc:08x}")
        for label, script in (("main thread", FAULT), ("worker thread (BUG-2528)", FAULT_THREAD)):
            rc, out = _child(work, script)
            tail = " | ".join(line for line in out.splitlines()
                              if "SEH" in line or "exception" in line.lower()
                              or line in ("SURVIVED", "FAULTING", "WORKER RETURNED"))
            check(f"{label}: foreign fault reached (the fault script ran)", "FAULTING" in out, tail[:300])
            check(f"{label}: a fault in python314.dll is not swallowed by a catch (...) "
                  "(no SURVIVED, WORKER RETURNED or 'Unknown exception')",
                  "SURVIVED" not in out and "WORKER RETURNED" not in out and "Unknown exception" not in out,
                  tail[:300])
            check(f"{label}: the process ends with the fault", rc in FAIL_CODES and "TIMED OUT" not in out,
                  f"exit 0x{rc:08x}" + (f", still running after {TIMEOUT} s" if "TIMED OUT" in out else ""))
            check(f"{label}: stderr names the faulting module", "python314.dll+0x" in out.lower(), tail[:300])
    print(f"soak_seh_foreign_fault: {_passes[0]} passed, {len(_failures)} failed", flush=True)
    return 1 if _failures else 0


_rc = main()
if _failures:
    raise SystemExit(_rc)
