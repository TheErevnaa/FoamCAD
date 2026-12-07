# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 W3-SAVE live GUI check (Distribution/gui_evidence.py): stepped open by drop, worker save, autosave.

    python Distribution/gui_evidence.py --script Test/worker_save_gui_check.py --timeout 900

Budget (BUG-3041): measured 636-659 s alone on 2026-11-22. The waits total ~51 s; the rest is six
changeset_canon.canon calls on the Pavilion document at ~95 s each (W7/X34/live/diag_canon_time.txt).

Works on COPIES of N:\\FoamCAD\\Pavilion_Shell.FCStd in a temp directory (the original is never opened or written).

1. A file drop on the main window opens the FoamCAD document through the stepped open (Gui/open_session.py):
   canon equal to a stock open of the same bytes, document clean, longest event-loop gap reported.
2. Std_Save: the first save waits for the starting worker (BUG-4468); the second is written by the worker replica:
   the file re-opens with a canon equal to the live document, and the document is clean.
3. An edit made while the worker writes leaves the document dirty (the file is valid at the saved revision).
4. FOAMCAD_EXECUTION=inline: Std_Save runs no worker job and still saves.
5. Autosave: a worker-written checkpoint is recorded, restores, and re-opens with an equal canon.
"""
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

SRC = Path(r"N:\FoamCAD\Pavilion_Shell.FCStd")


_PROGRESS = os.path.join(tempfile.gettempdir(), "wsgui_progress.log")
_print = print


def print(*args, **kwargs):  # noqa: A001 - a flushed side log survives a hung session
    _print(*args, **kwargs)
    if _PROGRESS:
        with open(_PROGRESS, "a", encoding="utf-8") as handle:
            handle.write(" ".join(str(a) for a in args) + chr(10))


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import changeset_canon as cc
    from Gui import save_driver
    from foamcad.release.recovery_store import RecoveryStore

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()
    gaps = [0.0]
    last = [time.perf_counter()]

    gap_at = [0.0]  # perf_counter at the end of the longest gap (where it fell in the open)

    def tick():
        now = time.perf_counter()
        gap = (now - last[0]) * 1000.0
        if gap > gaps[0]:
            gaps[0], gap_at[0] = gap, now
        last[0] = now

    # BUG-3157 diagnostic: a watcher thread notes the GUI thread's Python stack while a gap is open (past 700 ms);
    # a stack that ends in this check's processEvents means the time is in native code (paint, C++ timers).
    import threading
    gui_thread = threading.get_ident()
    stalls = []
    watching = [True]

    def watch():
        noted = 0.0
        while watching[0]:
            time.sleep(0.05)
            started = last[0]
            if time.perf_counter() - started > 0.7 and noted != started and len(stalls) < 6:
                noted = started
                frame = sys._current_frames().get(gui_thread)
                stack = []
                while frame is not None and len(stack) < 12:
                    stack.append("%s:%d %s" % (Path(frame.f_code.co_filename).name, frame.f_lineno,
                                               frame.f_code.co_name))
                    frame = frame.f_back
                stalls.append((started, stack))
    threading.Thread(target=watch, daemon=True).start()

    ticker = QtCore.QTimer()
    ticker.setInterval(5)
    ticker.timeout.connect(tick)
    ticker.start()

    def pump(until, timeout=600.0, what=""):
        print("   waiting for %s" % what, flush=True)
        start = time.time()
        end = start + timeout
        while time.time() < end:
            app.processEvents()
            if until():
                print("   ... %s after %.1f s" % (what, time.time() - start), flush=True)  # BUG-3041 budget
                return True
            time.sleep(0.005)
        print("   timeout waiting for %s" % what, flush=True)
        return False

    work = Path(tempfile.mkdtemp(prefix="wsgui"))
    copy_a, copy_b = work / "Pav_A.foamcad", work / "Pav_B.FCStd"
    if not SRC.exists():
        print("[PASS] pavilion absent, skipped")
        return
    shutil.copy2(SRC, copy_a)
    shutil.copy2(SRC, copy_b)

    # -- 1. drop -> stepped open --------------------------------------------------------------------------------
    main_window = FoamGui.getMainWindow()
    mime = QtCore.QMimeData()
    mime.setUrls([QtCore.QUrl.fromLocalFile(str(copy_a))])
    enter = QtGui.QDragEnterEvent(QtCore.QPoint(20, 20), QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton,
                                  QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(main_window, enter)     # Qt routes a Drop to the target a DragEnter set
    event = QtGui.QDropEvent(QtCore.QPointF(20, 20), QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton,
                             QtCore.Qt.NoModifier)
    before = set(FoamApp.listDocuments())
    from Gui import open_session
    sessions = []
    stock_open_document = open_session.open_document

    called = []

    def recording_open_document(*args, **kwargs):
        called.append(time.perf_counter())
        sessions.append(stock_open_document(*args, **kwargs))
        called.append(time.perf_counter())
        return sessions[-1]
    open_session.open_document = recording_open_document
    del stalls[:]
    gaps[0] = 0.0
    last[0] = time.perf_counter()
    t0 = time.perf_counter()
    QtWidgets.QApplication.sendEvent(main_window, event)
    sync_ms = (time.perf_counter() - t0) * 1000.0
    check("drop returns promptly (stepped, %.0f ms in the event itself)" % sync_ms, sync_ms < 1500)

    def same(a, b):
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))

    def find():
        return [d for n, d in FoamApp.listDocuments().items() if n not in before and same(d.FileName, str(copy_a))]

    def opened():
        new = find()
        return bool(new) and not new[0].Restoring and not new[0].isRestoringStepped()

    ok = pump(opened, 600, "stepped open")
    check("dropped pavilion opened", ok)
    if not ok:
        print("   documents: %s" % [(n, d.FileName, d.Restoring) for n, d in FoamApp.listDocuments().items()], flush=True)
        from Gui import open_session
        print("   open_session state: %s" % open_session.request_state(str(copy_a)), flush=True)
        return
    pump(lambda: False, 1.0, "the open to settle")
    tick()  # BUG-3157: a turn still running when the settle pump ran out is a gap too (it went unmeasured)
    open_session.open_document = stock_open_document
    doc = find()[0]
    print("   longest event-loop gap during the open: %.0f ms" % gaps[0], flush=True)
    for s_ in sessions[:1]:  # BUG-3157: where the longest gap fell, relative to the drop
        print("   open timeline (ms after the drop): open_document %.0f-%.0f, session started %.0f, finished %.0f, %d slices, longest slice "
              "%.0f ms; longest gap ended at %.0f" % (
                  (called[0] - t0) * 1000.0, (called[1] - t0) * 1000.0, (s_.started - t0) * 1000.0, ((s_.finished or t0) - t0) * 1000.0, s_.slices,
                  s_.longest_slice_ms, (gap_at[0] - t0) * 1000.0), flush=True)
    for started, stack in stalls:
        print("   stall from %.0f ms after the drop, GUI thread at: %s" % ((started - t0) * 1000.0, " < ".join(stack)),
              flush=True)
    watching[0] = False
    check("event-loop gap during the open under 1000 ms (%.0f)" % gaps[0], gaps[0] < 1000)
    gdoc = FoamGui.getDocument(doc.Name)
    check("opened document is clean", not gdoc.Modified)
    stock = FoamApp.openDocument(str(copy_b))
    check("stepped open canon == stock open canon", cc.canon(doc) == cc.canon(stock))
    FoamApp.closeDocument(stock.Name)
    FoamApp.setActiveDocument(doc.Name)

    driver = save_driver.driver()
    check("save driver installed", driver.observer is not None)

    def edit(tag):
        o = doc.addObject("Part::Feature", tag)
        o.Shape = Part.makeBox(5, 5, 5)
        doc.recompute()

    # -- 2. first save, then worker -------------------------------------------------------------------------------
    edit("W1")
    n_hist = len(driver.history)
    FoamGui.runCommand("Std_Save")
    first_job = driver.jobs.get(doc.Name)
    pump(lambda: not gdoc.Modified and doc.Name not in driver.jobs, 300, "first save")
    check("first save finished", not gdoc.Modified)
    # BUG-4468: the first save waits for the starting worker (or a pool slot, BUG-2253); it is never written inline
    check("first save written by a worker (%s)" % (driver.history[-1]["state"] if len(driver.history) > n_hist
                                                   else "inline"),
          first_job is not None and len(driver.history) > n_hist and driver.history[-1]["state"] == "finished")
    backend = driver.backends.get(doc.Name)
    check("worker backend created by the first save", backend is not None)
    ready = pump(lambda: backend is not None and backend.usable(), 180, "worker ready")
    check("worker ready", ready)
    if not ready:
        return

    edit("W2")
    gaps[0] = 0.0
    last[0] = time.perf_counter()
    FoamGui.runCommand("Std_Save")
    job = driver.jobs.get(doc.Name)
    check("second save handed to a worker job", job is not None)
    if job is None:
        return
    # -- 3. edit while the worker writes ----------------------------------------------------------------------------
    pump(lambda: job.state in ("waiting", "finished", "fallback", "dropped"), 300, "sidecar")
    in_waiting = job.state == "waiting"
    check("job reached the worker wait (edit window exists)", in_waiting)
    if in_waiting:
        edit("W3_during_save")
    pump(lambda: job.state in ("finished", "fallback", "dropped"), 600, "worker save")
    print("   worker save summary: %s" % (driver.history[-1] if driver.history else None), flush=True)
    print("   longest event-loop gap during the save: %.0f ms" % gaps[0], flush=True)
    check("worker save finished (not a fallback: %s)" % job.reason, job.state == "finished")
    check("edit during the save leaves the document dirty", gdoc.Modified)
    check("event-loop gap during the save under 1000 ms (%.0f)" % gaps[0], gaps[0] < 1000)
    snap = work / "worker_written_copy.foamcad"
    shutil.copy2(copy_a, snap)
    saved = FoamApp.openDocument(str(snap))
    names = {o.Name for o in saved.Objects}
    check("worker-written file holds W1 and W2 but not the edit made during the save",
          {"W1", "W2"} <= names and "W3_during_save" not in names)
    FoamApp.closeDocument(saved.Name)

    # -- clean worker save, then canon equality -------------------------------------------------------------------
    FoamGui.runCommand("Std_Save")
    job2 = driver.jobs.get(doc.Name)
    check("third save handed to a worker job", job2 is not None)
    if job2 is not None:
        pump(lambda: job2.state in ("finished", "fallback", "dropped"), 600, "worker save 2")
        check("third save finished clean", job2.state == "finished" and job2.clean and not gdoc.Modified)
    snap2 = work / "worker_written_copy2.foamcad"
    shutil.copy2(copy_a, snap2)
    again = FoamApp.openDocument(str(snap2))
    ca, cb = cc.canon(again), cc.canon(doc)
    if ca != cb:
        print("   canon diff: %s" % "; ".join(map(str, cc.diff(cb, ca, 6))), flush=True)
    check("worker-written file re-opens with canon == live document (no property differences)", not cc.diff(cb, ca, 6))
    FoamApp.closeDocument(again.Name)

    # -- 4. inline mode ----------------------------------------------------------------------------------------------
    keep = os.environ.get("FOAMCAD_EXECUTION")
    os.environ["FOAMCAD_EXECUTION"] = "inline"
    try:
        edit("W4")
        n_hist = len(driver.history)
        mtime = copy_a.stat().st_mtime_ns
        FoamGui.runCommand("Std_Save")
        pump(lambda: not gdoc.Modified, 120, "inline save")
        check("FOAMCAD_EXECUTION=inline: no worker job, file saved",
              doc.Name not in driver.jobs and len(driver.history) == n_hist and copy_a.stat().st_mtime_ns != mtime
              and not gdoc.Modified)
    finally:
        if keep is None:
            os.environ.pop("FOAMCAD_EXECUTION", None)
        else:
            os.environ["FOAMCAD_EXECUTION"] = keep

    # -- 5. autosave round trip ---------------------------------------------------------------------------------------
    store = RecoveryStore(work / "recovery")
    edit("W5")
    done = []
    started = driver.checkpoint(store, doc, lambda record, error: done.append((record, error)))
    check("worker checkpoint started", started)
    if started:
        pump(lambda: done, 600, "checkpoint record")
        store.flush(30)
        record, error = done[0] if done else (None, "no callback")
        check("checkpoint recorded (%s)" % error, record is not None and error is None)
        if record is not None:
            out = store.restore(record, work / "recovered.foamcad")
            recovered = FoamApp.openDocument(str(out))
            ca, cb = cc.canon(recovered), cc.canon(doc)
            if ca != cb:
                print("   canon diff: %s" % "; ".join(map(str, cc.diff(cb, ca, 6))), flush=True)
            check("recovered checkpoint canon == live document (no property differences)", not cc.diff(cb, ca, 6))
            FoamApp.closeDocument(recovered.Name)

    ticker.stop()
    print("== W3-SAVE GUI check: %d passed, %d failed" % (passed, failed), flush=True)


try:
    main()
except Exception:
    print("[FAIL] exception:\n" + traceback.format_exc(), flush=True)
