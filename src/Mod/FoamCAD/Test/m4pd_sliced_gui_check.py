# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 2400 s -- the editing load alone may take 450 s, the reload-and-compare stress and BUG-2586 follow
"""Run in Distribution/gui_evidence.py: sliced autosave in the live GUI (M4P-D, PLAN-015 W4).

Measures the metric as the owner re-stated it: the longest single GUI-thread stall of a checkpoint
(``begin`` call and every ``step`` slice), reported with the total GUI time, on the 10k-light fixture
over repeated checkpoints; then the behaviours the sliced path promises:

* the finished payload is validated against the manifest (done on the store's worker thread) and the
  10k payload is re-opened and compared with the live model;
* a Gui view-provider change aborts a running session;
* an editing load that outpaces the session leads to aborts; with no worker (``FOAMCAD_WORKER_SAVE=0``, the
  stated limit) one synchronous checkpoint follows ``_MAX_ABORTS`` consecutive aborts, and its stall is measured;
  abort rate and fallbacks are counted at several edit periods;
* a stress of save/edit cycles with ``FOAMCAD_AUTOSAVE_VERIFY=reload`` on a smaller fixture;
* BUG-2586, with the worker on (the default): under an edit every 150 ms a checkpoint completes, its file
  reopens through the recovery path (``RecoveryStore.restore`` + open, as the recovery dialog does) equal to a
  state of the model, and no checkpoint turn is over 500 ms; on the 1k fixture file and on a never-saved 1k
  document (an empty-document base, no ``saveCopy``).

The sliced-path sections run with ``FOAMCAD_WORKER_SAVE=0`` (they measure the sliced session itself).

Environment: M4PD_OUT (evidence folder), M4PD_REPS (default 6), M4PD_STRESS (default 40),
M4PD_SLICE_MS (default: the product default), FOAMCAD_Q20_DIR (fixtures).
A slice-budget MISS does not fail the check; only a harness that could not measure does.

Run: python Distribution/gui_evidence.py --script Test/m4pd_sliced_gui_check.py --timeout 2400
(BUG-3041: measured 745 s on 2026-11-22, W7-X34, beside other sessions: the 10k fixture opens in ~46 s and the
editing-load section gives each of three edit periods up to 150 s by design; it is not a hang. On 2026-12-23 it was
still in that section's stress when 870 s ran out, hence the long session.)
"""
import json
import os
import tempfile
import statistics
import sys
import threading
import time
import traceback
from pathlib import Path

DEFAULT_OUT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4pd_sliced_gui_check")


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import q20_scale_fixture as q20
    from Gui import autosave, autosave_verify

    env = os.environ.get
    out_dir = Path(env("M4PD_OUT", DEFAULT_OUT))
    out_dir.mkdir(parents=True, exist_ok=True)
    reps, stress_cycles = int(env("M4PD_REPS", "6")), int(env("M4PD_STRESS", "40"))
    os.environ["FOAMCAD_AUTOSAVE_SLICED"] = "1"
    worker_save_env = os.environ.get("FOAMCAD_WORKER_SAVE")
    os.environ["FOAMCAD_WORKER_SAVE"] = "0"     # the sliced sections measure the sliced session; BUG-2586 turns it on
    if env("M4PD_SLICE_MS"):
        os.environ["FOAMCAD_AUTOSAVE_SLICE_MS"] = env("M4PD_SLICE_MS")
    progress = out_dir / "m4pd_sliced_gui_progress.log"
    progress.write_text("", encoding="utf-8")
    result = {"slice_ms_setting": autosave._slice_ms(), "slice_gap_ms": autosave._slice_gap_ms()}
    counts = {"pass": 0, "fail": 0}
    app = QtWidgets.QApplication.instance()

    def log(line):
        print(line, flush=True)
        with progress.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def check(label, ok, detail=""):
        counts["pass" if ok else "fail"] += 1
        log("[%s] %s %s" % ("PASS" if ok else "FAIL", label, "" if ok else detail))

    def settle(ms=60):
        end = time.perf_counter() + ms / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def begin_copy(document, path):
        # G-M4PD (b9): the job host's warmer writes a worker copy of every open document in a save-copy session
        # of its own (BUG-2661); a document has one session, so take it over the way autosave does (BUG-2597)
        from Gui import job_host
        job_host.yield_priming(document.Name, "m4pd check opens its own save-copy session")
        document.beginSaveCopy(str(path), True)

    def pump_until(predicate, timeout_s):
        end = time.perf_counter() + timeout_s
        while time.perf_counter() < end:
            app.processEvents()
            if predicate():
                return True
            time.sleep(0.002)
        return False

    def ptile(values, fraction):
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))] if ordered else None

    # An independent probe of the event loop: the largest gap between two 4 ms timer ticks.
    probe = {"last": None, "gaps": []}

    def tick():
        now = time.perf_counter()
        if probe["last"] is not None:
            probe["gaps"].append((now - probe["last"]) * 1000.0)
            probe["peak"] = max(probe.get("peak", 0.0), probe["gaps"][-1])
        probe["last"] = now

    timer = QtCore.QTimer()
    timer.setInterval(4)
    timer.timeout.connect(tick)

    def write_fixture(total, mode):  # as BUG-3042: written when no earlier run left it, in a child so this window lives on
        path = q20.fixture_path(total, mode, Path(env("FOAMCAD_Q20_DIR", str(q20.default_dir()))))
        if not path.is_file():
            writer = threading.Thread(target=lambda: log("[INFO] %s written %s" % (path.name, q20.write_in_child(total, path))))
            writer.start()
            pump_until(lambda: not writer.is_alive(), 1000)

    def open_fixture(total, mode):
        write_fixture(total, mode)
        directory = Path(env("FOAMCAD_Q20_DIR", str(q20.default_dir())))
        path = q20.fixture_path(total, mode, directory)
        if not path.is_file():
            check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % path, False)
            return None
        t0 = time.perf_counter()
        document = FoamApp.openDocument(str(path))
        FoamApp.setActiveDocument(document.Name)
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(500)
        log("[INFO] opened %s in %.1f s" % (path.name, time.perf_counter() - t0))
        return document

    def checkpoint_once(document, timeout_s=float(env("M4PD_JOB_TIMEOUT", "180"))):
        """One autosave-driver checkpoint; returns the job record (or None)."""
        # the app's own autosave timer may have a session open (it fires after a long open): let it end
        pump_until(lambda: not autosave.sliced_job_active(), timeout_s)
        settle(200)
        tracker = autosave._TRACKER[0]
        if tracker is not None:
            tracker.mark_changed(document)
        autosave._LAST.pop(document.Name, None)
        before = len(autosave.sliced_stats()["jobs"])
        probe.update(last=None, gaps=[])
        # M4P-D2: profile the start of every checkpoint; keep the text of any call over 100 ms
        import cProfile
        import gc
        import io
        import pstats
        gc_ms = []
        gc_t = {}

        def gc_cb(phase, info):
            if phase == "start":
                gc_t["t"] = time.perf_counter()
            elif "t" in gc_t:
                gc_ms.append(((time.perf_counter() - gc_t["t"]) * 1000.0, info.get("generation")))

        gc.callbacks.append(gc_cb)
        profiler = cProfile.Profile()
        t0 = time.perf_counter()
        profiler.enable()
        started = autosave.checkpoint_modified_documents()
        profiler.disable()
        call_ms = (time.perf_counter() - t0) * 1000.0
        gc.callbacks.remove(gc_cb)
        if call_ms > 100.0:
            text = io.StringIO()
            pstats.Stats(profiler, stream=text).sort_stats("tottime").print_stats(18)
            log("[INFO] SLOW START %.1f ms; gc collections (ms, generation): %s\n%s" % (
                call_ms, [(round(a, 1), g) for a, g in gc_ms if a > 5], text.getvalue()[:6000]))
        if not started:
            log("[INFO] checkpoint not started (modified=%s throttled=%s active=%s)" % (
                autosave._is_modified(document), autosave._throttled(document.Name), autosave.sliced_job_active()))
            return None, call_ms
        pump_until(lambda: not autosave.sliced_job_active() and len(autosave.sliced_stats()["jobs"]) > before,
                   timeout_s)
        jobs = autosave.sliced_stats()["jobs"]
        if len(jobs) <= before:
            tr = autosave._TRACKER[0]
            log("[INFO] job did not finish: active=%s job=%s interacting=%s mouse=%s modal=%s stats=%s" % (
                autosave.sliced_job_active(), (autosave._JOB[0] or {}).get("job") and autosave._JOB[0]["job"].state,
                tr.interacting() if tr is not None else None, autosave._mouse_down(), autosave._modal_open(),
                {k: v for k, v in autosave.sliced_stats().items() if k != "jobs"}))
        record = dict(jobs[-1]) if len(jobs) > before else None
        if record is not None:
            record["probe_max_gap_ms"] = round(max(probe["gaps"]), 1) if probe["gaps"] else None
            record["call_ms"] = round(call_ms, 2)
            # the worker thread validates the payload after the last slice: time it, and watch the loop
            probe.update(last=None, gaps=[])
            t1 = time.perf_counter()
            store = autosave.recovery_store()
            pump_until(lambda: not store.worker_busy(document), 600)
            record["validate_wall_ms"] = round((time.perf_counter() - t1) * 1000.0, 0)
            record["validate_probe_max_gap_ms"] = round(max(probe["gaps"]), 1) if probe["gaps"] else None
            record["validate_gaps_over_100ms"] = sum(1 for g in probe["gaps"] if g > 100)
        return record, call_ms

    def continuous_editing(doc, tag, period_ms=150):
        """BUG-2586: under an edit every `period_ms` a checkpoint completes, reopens through the recovery path equal
        to the model at the revision it was written at, and no GUI turn is over 500 ms."""
        from Gui import save_driver

        driver = save_driver.driver()
        store = autosave.recovery_store()
        tracker = autosave._TRACKER[0]
        links = [o for o in doc.Objects if o.TypeId == "App::Link"]

        def due():
            if tracker is not None:
                tracker.mark_changed(doc)
            autosave._LAST.pop(doc.Name, None)

        def finished_since(n0):
            return [h for h in driver.history[n0:] if h.get("document") == doc.Name and h.get("state") == "finished"]

        # warm-up, no edits: the first worker call only starts the worker. A never-saved document's worker needs a copy
        # first, which the job host makes in the same one save-copy session, and a checkpoint goes before it: forced
        # every 200 ms (the product: minutes apart), checkpoints ended that copy again and again, up to the 180 s
        # (2026-12-23, r3m5; loop r4n1). So a copy being made is left to end, and its timer (250 ms) gets a turn.
        n0, deadline = len(driver.history), time.perf_counter() + 180
        while time.perf_counter() < deadline and not finished_since(n0):
            if not autosave.sliced_job_active() and doc.Name not in driver.jobs and not doc.isSavingCopy():
                due()
                autosave.checkpoint_modified_documents()
            settle(600)
        warm = bool(finished_since(n0))
        check("BUG-2586 [%s]: the worker writes a checkpoint (warm-up, no edits)" % tag, warm,
              str(driver.history[-3:]))
        initial = {o.Name: o.Placement.Base.x for o in links}
        edits = []
        counter = {"n": 0}

        def edit():
            counter["n"] += 1
            link = links[counter["n"] % len(links)]
            p = link.Placement
            link.Placement = FoamApp.Placement(FoamApp.Vector(p.Base.x + 0.001, p.Base.y, p.Base.z), p.Rotation)
            edits.append((int(doc.ChangeSeq), link.Name, link.Placement.Base.x))

        autosave.reset_sliced_stats()
        editor = QtCore.QTimer()
        editor.setInterval(period_ms)
        editor.timeout.connect(edit)
        started_ns = time.time_ns()
        n0 = len(driver.history)
        probe["peak"] = 0.0
        t0 = time.perf_counter()
        editor.start()
        done = []
        while time.perf_counter() - t0 < 120 and not done:
            if not autosave.sliced_job_active() and doc.Name not in driver.jobs:
                due()
                autosave.checkpoint_modified_documents()
            settle(50)
            done = finished_since(n0)
        took = time.perf_counter() - t0
        store.flush(60)
        settle(200)
        editor.stop()
        peak = round(probe["peak"], 1)
        stats = autosave.sliced_stats()
        entry = done[0] if done else {}
        out = {"edits": counter["n"], "seconds_to_checkpoint": round(took, 1), "checkpoint": entry,
               "fell_back": [h for h in driver.history[n0:] if h.get("document") == doc.Name
                             and h.get("state") != "finished"],
               "sliced": {k: stats[k] for k in ("started", "done", "aborted", "sync_fallbacks")},
               "event_loop_gap_max_ms": peak}
        backend = driver.backends.get(doc.Name)
        masters = [getattr(backend, "master", None), getattr(getattr(backend, "executor", None), "master", None),
                   getattr(getattr(backend, "private", None), "master", None)]
        out["blank_base_events"] = sum(1 for m in masters if m is not None
                                       for e in m.events if e.get("kind") == "blank-base")
        log("[INFO] BUG-2586 [%s]: %s" % (tag, out))
        check("BUG-2586 [%s]: under %d ms editing a checkpoint completes" % (tag, period_ms), bool(done), str(out))
        check("BUG-2586 [%s]: no blocking checkpoint ran" % tag, stats["sync_fallbacks"] == 0, str(out["sliced"]))
        check("BUG-2586 [%s]: no checkpoint turn is over 500 ms" % tag, peak <= 500.0, "%s ms" % peak)
        if not done:
            return out
        label = store._document_label(doc)
        newest = store.list(label)[0] if store.list(label) else None
        check("BUG-2586 [%s]: the checkpoint is recorded" % tag, newest is not None and newest.created_ns >= started_ns,
              str(getattr(newest, "created_ns", None)))
        if newest is None:
            return out
        # the stock Report view's objectName (MainWindow::setupReportView); "ReportOutput" is the tabbed ReportView's
        report = window.findChild(QtWidgets.QTextEdit, "Report view") if window is not None else None
        before_text = report.toPlainText() if report is not None else ""
        target = out_dir / ("b2586_%s_%d.FCStd" % (tag, time.time_ns()))
        restored = store.restore(newest, target)            # the recovery dialog's path: verify, copy, open
        reopened = FoamApp.openDocument(str(restored))
        settle(800)
        try:
            new_text = (report.toPlainText()[len(before_text):] if report is not None else "")
            complaints = [line for line in new_text.splitlines()
                          if "GuiDocument" in line or "rror" in line or "xception" in line]
            gui_doc = FoamGui.getDocument(reopened.Name)
            views = sum(1 for o in reopened.Objects if getattr(o, "ViewObject", None) is not None)
            seq = int(entry.get("seq", -1))
            expected = dict(initial)
            for at, name, x in edits:
                if at <= seq:
                    expected[name] = x
            wrong = [name for name, x in expected.items()
                     if reopened.getObject(name) is None or abs(reopened.getObject(name).Placement.Base.x - x) > 1e-9]
            out["recovery"] = {"file": str(restored), "model_only": bool(entry.get("model_only")), "seq": seq,
                               "edits_in_file": sum(1 for at, _n, _x in edits if at <= seq),
                               "edits_after": sum(1 for at, _n, _x in edits if at > seq),
                               "objects": [len(reopened.Objects), len(doc.Objects)], "wrong_links": wrong[:5],
                               "report_view_found": report is not None, "complaints": complaints[:5],
                               "view_objects": views}
            log("[INFO] BUG-2586 [%s] recovery: %s" % (tag, out["recovery"]))
            check("BUG-2586 [%s]: the recovered file equals the model at the revision it was written at (%d edits "
                  "in it, %d after it)" % (tag, out["recovery"]["edits_in_file"], out["recovery"]["edits_after"]),
                  seq >= 0 and not wrong and len(reopened.Objects) == len(doc.Objects), str(out["recovery"]))
            check("BUG-2586 [%s]: it reopens in the GUI with every view object and no error in the report view"
                  % tag, gui_doc is not None and views == len(reopened.Objects) and not complaints
                  and report is not None, str(out["recovery"]))
        finally:
            FoamApp.closeDocument(reopened.Name)
            settle(200)
            try:
                os.remove(str(restored))
            except OSError:
                pass
        return out

    try:
        window = FoamGui.getMainWindow()
        check("main window is up", window is not None)
        timer.start()

        # ------------------------------------------------------------------ 10k-light measurement
        big = int(env("M4PD_BIG", "10000"))
        document = open_fixture(big, "lightweight")
        check("10k lightweight fixture opened", document is not None)
        if document is not None:
            objects = len(document.Objects)
            result["objects_10k"] = objects
            pump_until(lambda: not autosave.sliced_job_active(), 300)
            settle(2000)
            probe.update(last=None, gaps=[])
            settle(6000)
            result["idle_event_loop_gap_max_ms"] = round(max(probe["gaps"]), 1) if probe["gaps"] else None
            log("[INFO] idle event-loop gap max over 6 s: %s ms" % result["idle_event_loop_gap_max_ms"])
            autosave.reset_sliced_stats()
            runs = []
            for index in range(reps):
                record, _ = checkpoint_once(document)
                check("rep %d: checkpoint ran to a result" % (index + 1), record is not None)
                if record is not None:
                    runs.append(record)
                    log("[INFO] rep %d: %s begin %.1f ms, %d slices, max slice %.1f ms, total GUI %.1f ms, "
                        "wall %.0f ms, event-loop gap max %s; worker validation %s ms, loop gap during it %s" % (
                            index + 1, record["state"], record["begin_ms"], record["slices"],
                            record["max_slice_ms"], record["total_gui_ms"], record["wall_ms"],
                            record.get("probe_max_gap_ms"), record.get("validate_wall_ms"),
                            record.get("validate_probe_max_gap_ms")))
                settle(300)
            done = [r for r in runs if r["state"] == "done"]
            check("at least %d of %d repetitions finished (not aborted)" % (reps - 1, reps),
                  len(done) >= reps - 1, str([r.get("abort_reason") for r in runs]))
            every = [value for r in done for value in ([r["begin_ms"]] + r["slice_ms"])]
            result["tenk"] = {
                "repetitions": len(runs), "finished": len(done),
                "stalls_count": len(every),
                "max_single_stall_ms": round(max(every), 2) if every else None,
                "p95_stall_ms": round(ptile(every, 0.95), 2) if every else None,
                "median_stall_ms": round(statistics.median(every), 2) if every else None,
                "max_begin_ms": round(max(r["begin_ms"] for r in done), 2) if done else None,
                "max_step_slice_ms": round(max(max(r["slice_ms"]) for r in done), 2) if done else None,
                "total_gui_ms_median": round(statistics.median(r["total_gui_ms"] for r in done), 1) if done else None,
                "total_gui_ms_max": round(max(r["total_gui_ms"] for r in done), 1) if done else None,
                "slices_per_checkpoint": [r["slices"] for r in done],
                "wall_ms": [r["wall_ms"] for r in done],
                "event_loop_gap_max_ms": [r.get("probe_max_gap_ms") for r in done],
                "validate_wall_ms": [r.get("validate_wall_ms") for r in done],
                "validate_event_loop_gap_max_ms": [r.get("validate_probe_max_gap_ms") for r in done],
                "per_rep": [{k: v for k, v in r.items() if k != "slice_ms"} for r in runs],
                "slice_ms_all_reps": [r["slice_ms"] for r in done],
            }
            log("[INFO] 10k: max single stall %.1f ms, p95 %.1f ms over %d stalls; total GUI median %.0f ms" % (
                result["tenk"]["max_single_stall_ms"] or -1, result["tenk"]["p95_stall_ms"] or -1, len(every),
                result["tenk"]["total_gui_ms_median"] or -1))
            check("max single GUI stall <= 100 ms on the 10k fixture (informational against the budget)",
                  bool(every) and max(every) <= 100.0, "%s" % (max(every) if every else None))
            result["budget_met_ms"] = bool(every) and max(every) <= 100.0

            # the recovered file equals the live model on the 10k fixture
            started_ns = time.time_ns()
            record, _ = checkpoint_once(document)
            if record is not None and record["state"] == "done":
                store = autosave.recovery_store()
                store.flush(60)
                label = store._document_label(document)
                newest = store.list(label)[0] if store.list(label) else None  # newest first
                check("10k checkpoint is recorded after validation", newest is not None)
                # M4P-D2: the label directory also holds older checkpoints of other fixture builds that
                # share the label (random per-build ids); comparing one of those looked like a writer bug
                check("the compared record is the one just written, for this very file",
                      newest is not None and newest.created_ns >= started_ns
                      and os.path.normcase(os.path.normpath(newest.source_path))
                      == os.path.normcase(os.path.normpath(document.FileName)),
                      "%s source=%s started=%s" % (getattr(newest, "created_ns", None),
                                                   getattr(newest, "source_path", None), started_ns))
                if newest is not None:
                    payload = store.verify(newest)
                    t0 = time.perf_counter()
                    problems = autosave_verify.reload_and_compare(document, payload)
                    result["tenk_reload_compare"] = {"problems": problems[:10], "seconds": round(time.perf_counter() - t0, 1)}
                    check("recovered 10k autosave == live model (%d objects)" % objects, not problems, str(problems[:3]))
                    if problems:
                        # M4P-D2: record which file was compared and what is really inside it
                        import re
                        import zipfile
                        def raw_ids(path):
                            xml = zipfile.ZipFile(str(path)).read("Document.xml").decode("utf8", "replace")
                            at = xml.find('name="FoamCADConnector1"')
                            return re.findall(r"occurrence_id&quot;: &quot;(\w{8})", xml[at:at + 900])[:1]
                        live_j = document.getObject("J001")
                        log("[INFO] mismatch detail: newest=%s source=%s payload=%s payload_raw=%s live=%s fixture=%s" % (
                            newest.created_ns, newest.source_path, payload, raw_ids(payload),
                            live_j.FoamCADConnector1.split('occurrence_id": "')[1][:8] if live_j is not None else None,
                            raw_ids(document.FileName)))
                        log("[INFO] store order: %s" % [(r.created_ns, r.source_path[-40:]) for r in store.list(label)[:4]])

            # a Gui view-provider change aborts a running session
            link = next((o for o in document.Objects if getattr(o, "ViewObject", None) is not None
                         and o.TypeId == "App::Link"), None)
            tracker = autosave._TRACKER[0]
            sample = FoamGui.getDocument(document.Name)
            if link is not None:
                path = out_dir / "vp_probe.FCStd"
                begin_copy(document, path)
                state = document.stepSaveCopy(5.0)
                link.ViewObject.Visibility = not link.ViewObject.Visibility
                state2 = document.stepSaveCopy(200.0)
                check("a view-provider change aborts the running session", state == "running" and state2 == "aborted",
                      "%s/%s %s" % (state, state2, document.saveCopyAbortReason()))
                result["viewprovider_abort_reason"] = document.saveCopyAbortReason()
                link.ViewObject.Visibility = not link.ViewObject.Visibility
                check("aborted session left no file", not path.exists() and not list(out_dir.glob("vp_probe.FCStd*")))
                # selection and camera movement do not abort (they are not part of what is saved)
                begin_copy(document, path)
                document.stepSaveCopy(5.0)
                FoamGui.Selection.addSelection(link)
                sample.ActiveView.viewIsometric()
                state3 = document.stepSaveCopy(5.0)
                result["selection_and_camera_do_not_abort"] = state3 == "running"
                document.abortSaveCopy("probe done")
                for leftover in out_dir.glob("vp_probe.FCStd*"):
                    leftover.unlink()
                FoamGui.Selection.clearSelection()
            FoamApp.closeDocument(document.Name)
            settle(500)

        # ------------------------------------------------------------------ M4P-D2 core-review fixes
        cdoc = FoamApp.newDocument("M4pdCoreFixes")
        try:
            # BUG-2215: creating bodies in a fresh GUI session must not raise "View provider detached"
            try:
                cdoc.addObject("Part::Feature", "F")
                box = cdoc.addObject("Part::Box", "B")
                cdoc.addObject("App::Part", "P")
                cdoc.recompute()
                check("addObject of Part::Feature / Part::Box / App::Part works in the GUI session", True)
            except Exception:  # noqa: BLE001
                check("addObject of Part::Feature / Part::Box / App::Part works in the GUI session", False,
                      traceback.format_exc())
                box = None
            settle(200)
            if box is not None:
                # a copy (Std_Copy -> exportObjects) resets the shared StringHasher table: the session must stop
                target = out_dir / "copy_probe.FCStd"
                begin_copy(cdoc, target)
                first = cdoc.stepSaveCopy(0.001)
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(box)
                FoamGui.runCommand("Std_Copy")
                second = cdoc.stepSaveCopy(200.0)
                check("Std_Copy between slices aborts the session", first == "running" and second == "aborted",
                      "%s/%s %s" % (first, second, cdoc.saveCopyAbortReason()))
                result["std_copy_abort_reason"] = cdoc.saveCopyAbortReason()
                check("Std_Copy abort left no file", not list(out_dir.glob("copy_probe.FCStd*")))
                FoamGui.Selection.clearSelection()
                # a full session on the same document still equals the live model afterwards
                payload = out_dir / "core_fixes_ok.FCStd"
                begin_copy(cdoc, payload)
                state = "running"
                while state == "running":
                    state = cdoc.stepSaveCopy(20.0)
                    app.processEvents()
                check("a session after the copy completes", state == "done", state)
                check("and its file equals the live model", not autosave_verify.reload_and_compare(cdoc, payload))
        except Exception:  # noqa: BLE001
            check("core-review fixes block ran", False, traceback.format_exc())
        finally:
            FoamApp.closeDocument(cdoc.Name)
            settle(200)

        # ------------------------------------------------------------------ editing load and fallback
        small = open_fixture(1000, "lightweight")
        check("1k lightweight fixture opened", small is not None)
        if small is not None:
            links = [o for o in small.Objects if o.TypeId == "App::Link"]
            check("fixture has links to edit", len(links) > 20)
            load = {}
            sync_ms = []
            real_sync = autosave._checkpoint_document_sync

            def timed_sync(store, document):
                t = time.perf_counter()
                try:
                    return real_sync(store, document)
                finally:
                    sync_ms.append(round((time.perf_counter() - t) * 1000.0, 1))
            autosave._checkpoint_document_sync = timed_sync
            for period_ms in (150, 600, 2500):
                autosave.reset_sliced_stats()
                del sync_ms[:]
                probe["peak"] = 0.0
                editor = QtCore.QTimer()
                editor.setInterval(period_ms)
                counter = {"n": 0}

                def edit(counter=counter):
                    counter["n"] += 1
                    link = links[counter["n"] % len(links)]
                    p = link.Placement
                    link.Placement = FoamApp.Placement(
                        FoamApp.Vector(p.Base.x + 0.001, p.Base.y, p.Base.z), p.Rotation)

                editor.timeout.connect(edit)
                editor.start()
                attempts = 0
                deadline = time.perf_counter() + 150
                while time.perf_counter() < deadline and attempts < 10:
                    record, _ = checkpoint_once(small, timeout_s=60) if not autosave.sliced_job_active() else (None, 0)
                    attempts += 1
                    settle(40)
                    if record is None:
                        # started == 0 means the synchronous fallback ran (or nothing was due)
                        pass
                editor.stop()
                settle(1200)
                stats = autosave.sliced_stats()
                load[str(period_ms)] = {
                    "edits": counter["n"], "started": stats["started"], "done": stats["done"],
                    "aborted": stats["aborted"], "abort_rate": round(stats["abort_rate"], 2),
                    "sync_fallbacks": stats["sync_fallbacks"], "aborts_by_reason": stats["aborts_by_reason"],
                    "max_slice_ms": round(max([j["max_slice_ms"] for j in stats["jobs"]] or [0.0]), 2),
                    "sync_checkpoint_ms": list(sync_ms), "event_loop_gap_max_ms": round(probe["peak"], 1),
                }
                log("[INFO] edit period %d ms (no worker): %s" % (period_ms, load[str(period_ms)]))
            autosave._checkpoint_document_sync = real_sync
            result["editing_load"] = load
            check("fast editing aborts sessions", load["150"]["aborted"] > 0, str(load["150"]))
            check("with no worker, repeated aborts end in one blocking checkpoint (the stated limit)",
                  load["150"]["sync_fallbacks"] >= 1, str(load["150"]))
            check("slow editing lets sessions finish", load["2500"]["done"] >= 1, str(load["2500"]))

            # ---------------------------------------------------------------- reload-and-compare stress
            os.environ["FOAMCAD_AUTOSAVE_VERIFY"] = "reload"
            autosave.reset_sliced_stats()
            outcomes = {"done": 0, "aborted": 0}
            import random
            rng = random.Random(7)
            for cycle in range(stress_cycles):
                if rng.random() < 0.5:
                    link = links[rng.randrange(len(links))]
                    link.Placement = FoamApp.Placement(FoamApp.Vector(rng.randint(0, 500), 0, 0), FoamApp.Rotation())
                record, _ = checkpoint_once(small, timeout_s=60)
                if record is not None:
                    outcomes[record["state"] if record["state"] in outcomes else "aborted"] += 1
                settle(20)
            stats = autosave.sliced_stats()
            os.environ.pop("FOAMCAD_AUTOSAVE_VERIFY", None)
            result["gui_stress"] = {"cycles": stress_cycles, "outcomes": outcomes, "verified": stats["verified"],
                                    "verify_failures": stats["verify_failures"],
                                    "sync_fallbacks": stats["sync_fallbacks"]}
            check("GUI stress: no reload-and-compare failure (%d verified)" % stats["verified"],
                  stats["verify_failures"] == 0 and stats["verified"] == outcomes["done"], str(result["gui_stress"]))
            FoamApp.closeDocument(small.Name)
            settle(300)

        # ------------------------------------------------------------------ BUG-2586: continuous editing, worker on
        result["bug2586"] = {}
        if worker_save_env is None:
            os.environ.pop("FOAMCAD_WORKER_SAVE", None)
        else:
            os.environ["FOAMCAD_WORKER_SAVE"] = worker_save_env
        for tag in ("file", "never_saved"):
            if tag == "file":
                doc = open_fixture(1000, "lightweight")
            else:
                doc = FoamApp.newDocument("M4pdNeverSaved")
                FoamApp.setActiveDocument(doc.Name)
                q20.build_assembly(doc, 1000)
                doc.recompute()
                settle(500)
            if doc is None:
                check("BUG-2586 [%s]: fixture" % tag, False, "missing")
                continue
            try:
                result["bug2586"][tag] = continuous_editing(doc, tag)
            except Exception:  # noqa: BLE001
                check("BUG-2586 [%s]: section ran" % tag, False, traceback.format_exc())
            finally:
                FoamApp.closeDocument(doc.Name)
                settle(300)
    except Exception:  # noqa: BLE001
        check("harness ran to the end", False, traceback.format_exc())
    finally:
        timer.stop()
        if worker_save_env is None:
            os.environ.pop("FOAMCAD_WORKER_SAVE", None)
        else:
            os.environ["FOAMCAD_WORKER_SAVE"] = worker_save_env
        result["counts"] = counts
        (out_dir / "m4pd_sliced_gui_result.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    log("M4P-D GUI CHECK: %d passed, %d failed" % (counts["pass"], counts["fail"]))
    return 0 if not counts["fail"] else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
