# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-415 live check: autosave checkpoint of the airliner, GUI hold and completion, on every route.

Run: python Distribution/gui_evidence.py --script Test/bug415_autosave_timing_gui_check.py
Env: SOAK_AIRLINER (the airliner FCStd; default the Plan airliner benchmark), Q415_REPS (default 3),
     Q415_WAIT_S (seconds to wait for each checkpoint to finish, default 120).

Opens a COPY of the airliner, then Q415_REPS times: move one object, call
``Gui.autosave.checkpoint_modified_documents()`` as the timer does, and pump until that checkpoint has finished.
A 5 ms heartbeat records the longest GUI turn. Row history: 5.9-7.7 s (BUG-415), later 1.3-1.9 s, QRUN-20261201
52-658 ms; numbers are recorded, no bar is invented for them.

BUG-4453: the QRUN-20261201 script waited on the sliced-checkpoint counters, which a checkpoint written by a worker
replica (save_driver, the default route for a saved document) never moves, so completion was never seen. Every
route ends in the recovery store's ``on_done(record, error)``, which ``autosave._report`` receives: this check
wraps ``_report`` and waits for the report of its own document, then names the route (worker / sliced / async),
the checkpoint file and its size. A checkpoint that does not finish in Q415_WAIT_S, or finishes with an error or
an empty file, is a [FAIL]; the exit code is 1 when any [FAIL] was printed.
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

AIRLINER = os.environ.get("SOAK_AIRLINER") or str(
    Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS", r"N:\FoamCAD\Plan\artifacts"))
    / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd")
REPS = int(os.environ.get("Q415_REPS", "3"))
WAIT_S = float(os.environ.get("Q415_WAIT_S", "120"))
FAILED = []


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
    if not ok:
        FAILED.append(label)


def watch_reports(autosave):
    """Wrap ``autosave._report`` (every checkpoint route's completion); returns (reports, restore).

    Each report is ``{"document", "record", "error", "at"}``; the original ``_report`` still runs."""
    original = autosave._report
    reports = []

    def wrapper(document, record, error):
        reports.append({"document": getattr(document, "Name", None), "record": record, "error": error,
                        "at": time.perf_counter()})
        return original(document, record, error)

    autosave._report = wrapper
    return reports, lambda: setattr(autosave, "_report", original)


def finished(reports, name, since):
    """The first report for document *name* that arrived at or after *since* (perf_counter), or None."""
    return next((r for r in list(reports) if r["document"] == name and r["at"] >= since), None)


def route(autosave, name):
    """Which path the checkpoint just started took: a worker replica, slices on the GUI thread, or the store's
    asynchronous file work after an inline saveCopy."""
    try:
        from Gui import save_driver
        driver = save_driver._DRIVER[0]
        if driver is not None and name in driver.jobs:
            return "worker"
    except Exception:  # noqa: BLE001 - no driver: not the worker route
        pass
    return "sliced" if autosave.sliced_job_active() else "async"


def main():
    import FoamApp as App
    import FoamGui as Gui
    from PySide6 import QtCore
    from Gui import autosave

    def pump(seconds, until=None):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            Gui.updateGui()
            if until is not None and until():
                return True
            time.sleep(0.002)
        return until is None

    if not os.path.isfile(AIRLINER):
        check("airliner fixture present", False, "%s is missing; set SOAK_AIRLINER" % AIRLINER)
        return
    work = tempfile.mkdtemp(prefix="q415-")
    copy = os.path.join(work, "airliner_copy.FCStd")
    shutil.copy2(AIRLINER, copy)
    started_open = time.perf_counter()
    doc = App.openDocument(copy)
    pump(3.0)
    print("[INFO] opened %s (%d objects) in %.1f s; sliced=%s" % (
        os.path.getsize(copy), len(doc.Objects), time.perf_counter() - started_open, autosave.sliced_enabled()),
        flush=True)
    target = next(o for o in doc.Objects if hasattr(o, "Placement") and getattr(o, "Shape", None) is not None)
    gaps = {"max": 0.0, "last": time.perf_counter()}

    def beat():
        now = time.perf_counter()
        gaps["max"] = max(gaps["max"], (now - gaps["last"]) * 1000.0)
        gaps["last"] = now

    reports, restore = watch_reports(autosave)
    timer = QtCore.QTimer()
    timer.timeout.connect(beat)
    timer.start(5)
    results = []
    try:
        for rep in range(REPS):
            placement = target.Placement
            placement.Base.x += 1.0
            target.Placement = placement
            pump(1.0)
            autosave._LAST.clear()
            gaps["max"], gaps["last"] = 0.0, time.perf_counter()
            t0 = time.perf_counter()
            started = autosave.checkpoint_modified_documents()
            call_ms = (time.perf_counter() - t0) * 1000.0
            way = route(autosave, doc.Name)
            pump(WAIT_S, until=lambda: finished(reports, doc.Name, t0) is not None)
            report = finished(reports, doc.Name, t0)
            beat()
            record = report and report["record"]
            total = (report["at"] - t0) if report else None
            results.append((call_ms, total, gaps["max"], way))
            print("[INFO] rep %d: started %d by the %s route, call %.1f ms, finished after %s, longest GUI turn "
                  "%.1f ms; file %s (%s bytes)" % (
                      rep, started, way, call_ms, "%.2f s" % total if total is not None else "NOT within %.0f s" % WAIT_S,
                      gaps["max"], getattr(record, "file", None), getattr(record, "size", None)), flush=True)
            check("rep %d: the checkpoint started" % rep, started >= 1, "started %d" % started)
            check("rep %d: the checkpoint finished within %.0f s (%s route)" % (rep, WAIT_S, way),
                  report is not None, "" if report is None else "%.2f s" % total)
            if report is not None:
                check("rep %d: the checkpoint wrote a non-empty file without error" % rep,
                      report["error"] is None and record is not None and (getattr(record, "size", 0) or 0) > 0,
                      "error %r, size %s" % (report["error"], getattr(record, "size", None)))
    finally:
        timer.stop()
        restore()
    print("[INFO] BUG-415 summary: longest GUI turn per checkpoint %s ms, call %s ms, finished after %s s, routes %s"
          % ([round(r[2]) for r in results], [round(r[0]) for r in results],
             [None if r[1] is None else round(r[1], 2) for r in results], [r[3] for r in results]), flush=True)
    App.closeDocument(doc.Name)
    shutil.rmtree(work, ignore_errors=True)


if __name__ in ("__main__", "bug415_autosave_timing_gui_check"):
    main()
    sys.exit(1 if FAILED else 0)
