# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1594: the outward closed Porsche shell must stay within 3x its idle time while every core is busy.

Run with build/release/bin/FoamCADCmd.exe on this file (native; not a unit test). It times CAD.SHELL outward on
BODY_OML_Arched once idle and once with one CPU-burning process per logical core, with `closed_shell.build` running
under `occt_threads.load_limited` (the pool is capped when the machine is busy). Before the cap the loaded run took
910-967 s against ~110 s idle. Needs `python` on PATH for the load generators (the pixi env of CLAUDE.md section 4).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
for path in (str(HERE), str(HERE / "Test")):
    if path not in sys.path:
        sys.path.insert(0, path)

import FoamApp  # noqa: E402

import shell_benchmark_native_check as base  # noqa: E402  (its main() is guarded; importing runs it only as a module)

LIMIT = 3.0
passed = failed = 0


def check(label, ok):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)


def timed_shell(folder):
    doc = base.open_copy(base.PORSCHE, folder)
    try:
        run = base.facade_for(doc)
        from foamcad.facade.envelope import Quantity
        started = time.perf_counter()
        result = run("CAD.SHELL", base="BODY_OML_Arched", thickness=Quantity(2.0, "mm"), inward=False, name="SkinOut")
        return time.perf_counter() - started, result.succeeded
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    if not base.PORSCHE.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % base.PORSCHE, False)
        return 1
    python = shutil.which("python")
    if python is None:
        print("[FAIL] no python on PATH to generate load", flush=True)
        return 1
    folder = tempfile.mkdtemp(prefix="foamcad-bug1594-")
    idle, ok_idle = timed_shell(folder)
    print("[INFO] idle outward shell %.1f s" % idle, flush=True)
    if os.environ.get("FOAMCAD_SYNTHETIC_LOAD_PAUSED", "1").strip() != "0":
        # BUG-4098: one busy-loop process per core loads a shared machine; the owner forbids it by default.
        check("idle shell commits", ok_idle)
        print("[KNOWN-GAP] loaded half not run: synthetic CPU load is paused by the owner (BUG-4098); run it with "
              "FOAMCAD_SYNTHETIC_LOAD_PAUSED=0 on a dedicated machine", flush=True)
        print("SHELL LOAD: %d pass, %d fail" % (passed, failed), flush=True)
        return 1 if failed else 0
    burners = [subprocess.Popen([python, "-c", "while True: pass"]) for _ in range(os.cpu_count() or 4)]
    try:
        time.sleep(3)
        loaded, ok_loaded = timed_shell(folder)
    finally:
        for burner in burners:
            burner.kill()
    print("[INFO] loaded outward shell %.1f s (%.2fx idle)" % (loaded, loaded / max(idle, 1e-9)), flush=True)
    check("idle and loaded shells both commit", ok_idle and ok_loaded)
    check("loaded shell within %.0fx of idle" % LIMIT, loaded <= LIMIT * idle)
    print("SHELL LOAD: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
