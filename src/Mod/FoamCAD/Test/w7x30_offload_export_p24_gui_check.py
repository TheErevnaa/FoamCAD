# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3299 / BUG-2226 / BUG-2243 (W7-X30): the background warmer's replica sync never blocks the GUI thread.

Run with ``Distribution/gui_evidence.py --script Test/w7x30_offload_export_p24_gui_check.py``
(``FOAMCAD_GUI_STALL_MS=16`` makes the stall monitor list the turns too; the gate does not need it).

Before the fix every keep-warm sync wrote its change set on the GUI thread (`Document.exportChangeSet`: the shapes'
binary BREP and the deflate), 0.3-1.5 s turns on the pavilion. Now the set's data is taken on the GUI thread and the
ZIP is written on a C++ thread (`Document.beginExportChangeSet`); the warmer sends it when it lands.

A saved document holding the pavilion cut result (2353 faces) is kept warm on the application pool. Then, G1c
pattern (X24 async_display), three edits in a row, each adding a hidden copy of the pavilion; after each the window
lasts until every worker copy has been sent the new revision. Gates, per window:

1. the async path ran: this build has `beginExportChangeSet` and the warmer used it (export jobs counted);
2. the longest keep-warm GUI turn (the warmer's `keep_warm` call and the turn that sends a landed export) <= 50 ms;
3. the longest GUI stall seen by a 5 ms heartbeat <= 50 ms;
4. every worker copy reached the new revision and its acknowledgement did not ask for a resync (the ZIP written
   off the thread is a valid change set).

A fourth edit adds a visible copy, so its display build hands triangulations to the document shape while exports
run (adoption waits for the writer, BUG-3299): it must be drawn and adopted, and the copies must still converge.
Last, for the record only, one edit synced the old way (`begin_export` switched off) shows what the gate measures.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

# beside the tree the check runs from: N:\FoamCAD on the lead PC, C:\N\FoamCAD on the test machines
FIXTURE = str(Path(__file__).resolve().parents[5] / "scratch" / "responsive_fixtures" / "pavilion.result.brep")
BLOCK_LIMIT_MS = 50.0
HEARTBEAT_MS = 5


def main():
    import FoamApp
    import FoamGui
    import Part
    import PartGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    FoamGui.activateWorkbench("FoamCADModel")
    from Gui import job_host, stall_monitor

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.002)
        return bool(condition())

    class Window:
        """GUI-thread turns between enter and exit: a 5 ms heartbeat's longest gap, the keep-warm turns (timed
        around the executor's calls), and the stall monitor's events when it runs."""

        def __init__(self, ex):
            self.ex = ex

        def __enter__(self):
            self.turns, self.gaps, self.threads = [], [], set()
            self.monitor = stall_monitor.active()
            self.events0 = len(self.monitor.events) if self.monitor else 0
            self.last = time.perf_counter()
            self.timer = QtCore.QTimer()
            self.timer.setTimerType(QtCore.Qt.PreciseTimer)
            self.timer.timeout.connect(self._beat)
            self.timer.start(HEARTBEAT_MS)
            ex = self.ex
            self.saved = ex.keep_warm, ex._export_done
            ex.keep_warm = self._timed("keep_warm", ex.keep_warm)
            ex._export_done = self._timed("export_done", ex._export_done)
            self.t0 = time.perf_counter()
            return self

        def _beat(self):
            now = time.perf_counter()
            self.gaps.append((now - self.last) * 1000.0 - HEARTBEAT_MS)
            self.last = now

        def _timed(self, label, fn):
            def run(*args, **kw):
                start = time.perf_counter()
                try:
                    return fn(*args, **kw)
                finally:
                    self.turns.append((label, (time.perf_counter() - start) * 1000.0))
                    self.threads.add(threading.get_ident())
            return run

        def __exit__(self, *exc):
            # a turn that ended the wait is closed by the next beat (and the monitor's next tick): pump a little
            end = time.perf_counter() + 0.15
            while time.perf_counter() < end:
                app.processEvents()
                time.sleep(0.002)
            self.t1 = time.perf_counter()
            self.timer.stop()
            self.ex.keep_warm, self.ex._export_done = self.saved
            events = self.monitor.events[self.events0:] if self.monitor else []
            self.events = [e for e in events if e.get("at_s", self.t0) >= self.t0 - 0.05]
            self.max_turn = max((ms for _l, ms in self.turns), default=0.0)
            self.max_gap = max(self.gaps, default=0.0)

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    autosave_was = params.GetBool("AutosaveEnabled", True)
    params.SetBool("AutosaveEnabled", False)      # no autosave turn of its own inside a window
    folder = Path(tempfile.mkdtemp(prefix="foamcad-w7x30-"))
    gui_thread = threading.get_ident()
    host = job_host.host()
    doc = None
    try:
        check("the pavilion fixture exists (%s)" % FIXTURE, os.path.isfile(FIXTURE))
        shape = Part.read(FIXTURE)
        copies = [shape.copy() for _ in range(5)]      # deep copies made before any window (400-600 ms each)
        host.start_pool()
        doc = FoamApp.newDocument("W7X30")
        check("this build has Document.beginExportChangeSet (the off-thread export)",
              hasattr(doc, "beginExportChangeSet") and hasattr(doc, "waitExportChangeSet"))
        base = doc.addObject("Part::Feature", "Base")
        base.ViewObject.Visibility = False
        base.Shape = shape
        doc.saveAs(str(folder / "w7x30 pavilion.foamcad"))

        def executor():
            entry = host.entries.get(doc.Name)
            return entry.scheduler.executor if entry is not None else None

        def holding():
            ex = executor()
            return [] if ex is None else [n for n in ex.pool.slots if ex._holding(n)]

        check("the document gets a scheduler and two worker copies (pool ready)",
              wait_for(lambda: len(holding()) >= min(2, len(executor().pool.slots) if executor() else 2)
                       and not executor().exporting, 300))
        ex = executor()
        jobs = []
        begin = ex.master.api.begin_export
        threads = set()

        def counted(d, s):
            threads.add(threading.get_ident())
            job = begin(d, s)
            if job is not None:
                jobs.append(s)
            return job

        ex.master.api.begin_export = counted

        def synced():
            seq = int(doc.ChangeSeq)
            names = holding()
            return (len(names) >= 2 and not ex.exporting and not ex.priming
                    and all(ex.master.replicas[n].acked_seq == seq for n in names))

        def acks_hold(seconds=3.0):
            """After the sends, no acknowledgement asked for a resync (a bad one clears the record)."""
            seq = int(doc.ChangeSeq)
            end = time.time() + seconds
            while time.time() < end:
                app.processEvents()
                time.sleep(0.01)
            return all(ex.master.replicas[n].acked_seq == seq for n in holding()) and len(holding()) >= 2

        def report(label, w):
            top = sorted(w.turns, key=lambda t: -t[1])[:4]
            print("[INFO] %s: %.2f s, %d keep-warm turns, slowest %s, heartbeat max stall %.1f ms, export jobs %d, "
                  "monitor stalls %s, turns on the script thread %s, heartbeats %d"
                  % (label, w.t1 - w.t0, len(w.turns), [(l, round(ms, 1)) for l, ms in top], w.max_gap, len(jobs),
                     [round(e["blocked_ms"], 1) for e in w.events][:6], w.threads <= {gui_thread}, len(w.gaps)),
                  flush=True)

        for index in range(3):
            jobs.clear()  # before the edit: the first export can start inside updateGui
            obj = doc.addObject("Part::Feature", "Run%d" % index)
            obj.ViewObject.Visibility = False
            obj.Shape = copies[index]
            FoamGui.updateGui()
            with Window(ex) as w:
                ok = wait_for(synced, 120)
            report("G1c edit %d" % (index + 1), w)
            check("G1c edit %d: every worker copy was sent revision %s" % (index + 1, doc.ChangeSeq), ok)
            check("G1c edit %d: the warmer exported off the GUI thread (%d export job(s))" % (index + 1, len(jobs)),
                  len(jobs) >= 1)
            check("G1c edit %d: longest keep-warm GUI turn %.1f ms <= %.0f ms" % (index + 1, w.max_turn, BLOCK_LIMIT_MS),
                  w.max_turn <= BLOCK_LIMIT_MS)
            check("G1c edit %d: longest GUI stall %.1f ms <= %.0f ms" % (index + 1, w.max_gap, BLOCK_LIMIT_MS),
                  w.max_gap <= BLOCK_LIMIT_MS)
            check("G1c edit %d: the copies acknowledged it (no resync)" % (index + 1), acks_hold())

        # adoption of a visible shape's triangulations while exports run (the writer hold)
        stats0 = PartGui.displayStats()
        obj = doc.addObject("Part::Feature", "Shown")
        obj.ViewObject.Visibility = False
        obj.Shape = copies[3]
        obj.ViewObject.Visibility = True
        FoamGui.updateGui()
        jobs.clear()
        idle = []
        with Window(ex) as w:
            ok = wait_for(synced, 120)
            PartGui.whenDisplayIdle(lambda: idle.append(True))
            drawn = wait_for(lambda: bool(idle), 180)
        stats1 = PartGui.displayStats()
        report("visible edit", w)
        check("visible edit: every worker copy was sent revision %s" % doc.ChangeSeq, ok)
        check("visible edit: the shape was drawn and its triangulations adopted (adopted %d -> %d)"
              % (stats0["adopted"], stats1["adopted"]), drawn and stats1["adopted"] > stats0["adopted"])
        check("visible edit: the copies acknowledged it (no resync)", acks_hold())
        print("[INFO] visible edit: longest keep-warm turn %.1f ms, heartbeat stall %.1f ms, max slice %.1f ms, "
              "slowest adopted face %.1f ms" % (w.max_turn, w.max_gap, stats1.get("max_slice_ms", -1),
                                                 stats1.get("max_adopt_face_ms", -1)), flush=True)

        # for the record: the same sync the old way
        ex.master.api.begin_export = None
        obj = doc.addObject("Part::Feature", "Legacy")
        obj.ViewObject.Visibility = False
        obj.Shape = copies[4]
        FoamGui.updateGui()
        with Window(ex) as w:
            wait_for(synced, 120)
        report("legacy sync (begin_export off, record only)", w)
        print("[INFO] export begun on the script thread only: %s" % (threads <= {gui_thread}), flush=True)
        ex.master.api.begin_export = begin
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        params.SetBool("AutosaveEnabled", autosave_was)
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    print("[INFO] script thread is the GUI thread's: %s" % (gui_thread == threading.get_ident()), flush=True)
    print("W7-X30 OFFLOAD EXPORT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w7x30_offload_export_p24_gui_check"):
    sys.exit(main())
