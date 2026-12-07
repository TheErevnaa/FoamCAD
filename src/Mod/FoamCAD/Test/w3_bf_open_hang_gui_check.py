# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3b B-F: is the hang inside FoamApp.openDocument (BUG-1710) caused by W3 code?

Run: ``run.sh B-F gui Test/w3_bf_open_hang_gui_check.py <name>`` with
  FOAMCAD_W3BF_CFG    label written to the record (a = all W3 changes, b = onboarding/face_hide/history reverted ...)
  FOAMCAD_W3BF_BISECT comma list of ``onb,fh,hist`` (the same pre-fix switches as the B-B check)
  FOAMCAD_W3BF_MODEL  ``real`` (Pavilion_Shell.FCStd, default), ``boxes400`` or ``small`` (12 boxes, ~1 s per cycle)
  FOAMCAD_W3BF_SPIN_MS  ``open,close`` event-loop spins after open and close (default ``300,200``; ``small``: ``150,100``)
  FOAMCAD_W3BF_PROFILE=1 / FOAMCAD_W3BF_HEARTBEAT=1  open under cProfile / with a 10 ms timer, as the B-B check did
  FOAMCAD_W3BF_N      number of open/spin/close cycles (default 10)
  FOAMCAD_W3BF_PROGRESS  progress log, one line per step, flushed (a hung session keeps its trail)
  FOAMCAD_W3BF_OUT    JSON record
The assertion is one thing: every cycle's openDocument returns. A hang ends at the runner timeout with no record; the
progress log then shows the last cycle started and never finished.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

MODEL_REAL = r"N:\FoamCAD\Pavilion_Shell.FCStd"


def main():
    import FoamApp
    from PySide6 import QtWidgets

    progress_path = os.environ.get("FOAMCAD_W3BF_PROGRESS", "")

    def progress(text):
        if progress_path:
            with open(progress_path, "a", encoding="utf-8") as handle:
                handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))

    last = [time.time()]
    _progress = progress

    def progress(text):  # noqa: F811 - stamps the hang watchdog
        last[0] = time.time()
        _progress(text)

    def watchdog():
        """No progress for 90 s: dump every thread's native stack from a separate process (read-only), once."""
        while time.time() - last[0] < 90:
            time.sleep(5)
        helper = os.environ.get("FOAMCAD_W3BF_NATIVE", "")
        if progress_path and helper:
            try:
                out = subprocess.run([sys.executable if False else "python", helper, str(os.getpid())], capture_output=True,
                                     text=True, timeout=120)
                with open(progress_path + ".hang-native.txt", "w", encoding="utf-8") as handle:
                    handle.write(out.stdout + out.stderr)
            except Exception as exc:  # noqa: BLE001 - diagnostics only
                _progress("native dump failed: %s" % exc)

    threading.Thread(target=watchdog, name="w3bf-watchdog", daemon=True).start()
    app = QtWidgets.QApplication.instance()

    def spin(ms):
        end = time.perf_counter() + ms / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.004)

    from Gui import face_hide, history_observer, onboarding

    cfg = os.environ.get("FOAMCAD_W3BF_CFG", "a")
    bisect = [v for v in os.environ.get("FOAMCAD_W3BF_BISECT", "").split(",") if v]
    if "onb" in bisect:
        onboarding._RESTORE_RETRIES = 0
    if "fh" in bisect:
        face_hide._Observer._inert = staticmethod(lambda obj: False)
    if "hist" in bisect:
        orig = history_observer._brep
        history_observer._brep = lambda cache, fresh, key, shape, digest, cold=False: orig(cache, fresh, key, shape, digest, False)
    count = int(os.environ.get("FOAMCAD_W3BF_N", "10"))
    which = os.environ.get("FOAMCAD_W3BF_MODEL", "real")
    report = {"cfg": cfg, "bisect": bisect, "model": which, "n": count, "env": {
        k: v for k, v in os.environ.items() if k.startswith("FOAMCAD_")}, "cycles": []}
    tmp = tempfile.mkdtemp(prefix="w3bf_")
    ok = False
    try:
        if which == "real":
            path = os.path.join(tmp, "model_open.FCStd")
            shutil.copy2(MODEL_REAL, path)
        else:
            boxes = 12 if which == "small" else 400
            path = os.path.join(tmp, "%s.FCStd" % which)
            doc = FoamApp.newDocument("W3bfBuild")
            for k in range(boxes):
                box = doc.addObject("Part::Box", "B%d" % k)
                box.Length = box.Width = box.Height = 10
                box.Placement.Base = FoamApp.Vector(20 * (k % 25), 20 * (k // 25), 0)
            doc.recompute()
            doc.saveAs(path)
            FoamApp.closeDocument(doc.Name)
            spin(200)
        spin_open, spin_close = (150, 100) if which == "small" else (300, 200)
        if os.environ.get("FOAMCAD_W3BF_SPIN_MS"):
            spin_open, spin_close = (int(v) for v in os.environ["FOAMCAD_W3BF_SPIN_MS"].split(","))
        prof = None
        if os.environ.get("FOAMCAD_W3BF_PROFILE") == "1":  # the B-B check opened under cProfile
            import cProfile
            prof = cProfile.Profile()
        if os.environ.get("FOAMCAD_W3BF_HEARTBEAT") == "1":  # and kept a 10 ms QTimer running
            from PySide6 import QtCore
            beat = QtCore.QTimer()
            beat.setInterval(10)
            beat.timeout.connect(lambda: None)
            beat.start()
        progress("cfg=%s model=%s n=%d bisect=%s start" % (cfg, which, count, bisect))
        for i in range(count):
            progress("cycle %d: openDocument" % i)
            t0 = time.perf_counter()
            if prof is not None:
                prof.enable()
            doc = FoamApp.openDocument(path)
            if prof is not None:
                prof.disable()
            opened = (time.perf_counter() - t0) * 1000
            progress("cycle %d: opened %.0f ms" % (i, opened))
            spin(spin_open)
            FoamApp.closeDocument(doc.Name)
            spin(spin_close)
            progress("cycle %d: closed" % i)
            report["cycles"].append({"cycle": i, "open_ms": round(opened, 1)})
            print("[PASS] cycle %d: openDocument returned in %.0f ms and the document closed" % (i, opened), flush=True)
        ok = len(report["cycles"]) == count
    except Exception:
        traceback.print_exc()
    finally:
        report["completed"] = len(report["cycles"])
        out = os.environ.get("FOAMCAD_W3BF_OUT", "")
        if out:
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1)
        shutil.rmtree(tmp, ignore_errors=True)
    if not ok:
        print("[FAIL] only %d of %d cycles returned" % (report["completed"], count), flush=True)
    print("W3BF OPEN HANG cfg=%s: %d/%d cycles returned" % (cfg, report["completed"], count), flush=True)
    return 0 if ok else 1


if __name__ in ("__main__", "w3_bf_open_hang_gui_check"):
    sys.exit(main())
