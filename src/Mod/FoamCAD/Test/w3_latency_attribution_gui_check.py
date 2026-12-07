# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3 N9-19: latency attribution (stage and owner) for the input -> display pipeline, live GUI.

Run in Distribution/gui_evidence.py (``run.sh N9-19 gui Test/w3_latency_attribution_gui_check.py <out>``).
It drives these scenarios with real input where the scenario is an input one (QTest mouse and key events on the
3D canvas) and records, per scenario, raw samples in milliseconds, p50/p95/p99, the stages that spent the time
(Gui/stall_monitor.py ``breakdown``: exclusive time per stage and owner), the stalls that fell inside it and
how much of the wall time no stage explains:

  new_document      FoamApp.newDocument + first show (sample 0 is cold, the rest warm)
  first_command     the first facade commands of a fresh document (Gui.commands.invoke)
  selection         real left clicks on bodies: click -> Selection observer, click -> idle
  context_popup     real right click: click -> menu shown
  preview_sync      repeated preview on the GUI thread (the small-model path)
  preview_background  repeated preview through the child process (submit blocks, then delivery)
  undo              Ctrl+Z after a facade command (key event), else Document.undo
  autosave          the checkpoint path: preview.clear_for_save + Document.saveCopy (the C++ timer is not driven)
  large_display     a document of FOAMCAD_W3_LAT_BODIES bodies (default 400): build, fit, orbit frames
  save_open         saveAs + close + open of that document (BUG-1483 event-loop cost)

FOAMCAD_W3_LAT_MODEL names a COPY of a model; after the generated scenarios it is opened (cProfile), saved to a
temporary file and closed as the model_open / model_save / model_close scenarios (BUG-1483). Results go to FOAMCAD_W3_LAT_OUT (default: the N9-19 evidence folder).

The assertions are about the instrument, not about budgets (budgets are N9-20's): every scenario produced its
samples, the preview pipeline reports its stages, no stall inside a scenario is both unstaged and stackless, and
a deliberate native-style block is captured as a hang record with its stack and open stage (BUG-1536 path).
"""
import cProfile
import json
import os
import pstats
import re
import sys
import tempfile
import time
import traceback

OUT_DEFAULT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w3_latency_attribution_gui_check-w3_latency_attribution.json")


def pct(values, p):
    values = sorted(values)
    if not values:
        return None
    return round(values[min(len(values) - 1, int(round((len(values) - 1) * p / 100.0)))], 1)


def leaf_frames(stack, count=2):
    """The innermost FoamCAD frames of a sampled stack, as 'file.py:line function' (the harness itself excluded)."""
    frames = re.findall(r'File "([^"]+)", line (\d+), in (\S+)', stack or "")
    keep = [(p, n, f) for p, n, f in frames if "FoamCAD" in p and "w3_latency" not in p and "stall_monitor" not in p]
    return ["%s:%s %s" % (os.path.basename(p), n, f) for p, n, f in keep[-count:]]


def canvas_point(px, py, height, ratio):
    """BUG-4458: ``View.getPointOnScreen`` gives Coin viewport pixels (device pixels, origin bottom-left; height =
    ``View.getSize()[1]``); a QTest click wants the widget's logical pixels from the top-left. Same mapping as
    ``View3DInventorViewer::toQPoint``. Returns (x, y)."""
    return int(round(px / ratio)), int(round((height - py - 1) / ratio))


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    from Gui import preview, preview_jobs, stall_monitor
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    from job_wait import resolve

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    monitor = stall_monitor.active() or stall_monitor.start(100.0)
    has_stages = hasattr(monitor, "breakdown")
    check("the stall monitor is running and can attribute stages", monitor is not None and has_stages)
    if not has_stages:
        print("W3 LATENCY: stale build, no stage attribution", flush=True)
        return 1

    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "threshold_ms": monitor.threshold_ms,
              "scenarios": {}, "notes": [], "environment": {"cpu_count": os.cpu_count()}}
    try:
        import psutil  # noqa: PLC0415 - optional

        me = psutil.Process()
        report["environment"].update({
            "cpu_percent_system_0.5s": psutil.cpu_percent(interval=0.5),
            "ram_total_gb": round(psutil.virtual_memory().total / 2 ** 30, 1),
            "ram_free_gb": round(psutil.virtual_memory().available / 2 ** 30, 1),
            "python_processes": sum(1 for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower().startswith("python")),
            "foamcad_processes": sum(1 for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower().startswith("foamcad")),
            "this_rss_mib": round(me.memory_info().rss / 2 ** 20)})
    except Exception as exc:  # noqa: BLE001 - psutil is optional
        report["environment"]["psutil"] = "unavailable: %s" % exc
    report["environment"]["native_watchdog_armed_for_run"] = monitor.native is not None
    clock = time.perf_counter  # the stall monitor's clock (time.monotonic ticks at 15.6 ms on Windows)

    def drain():
        # Queued events (paint, tree and observer updates) are not a pipeline stage of their own;
        # naming them keeps a stall in the loop from reading as 'no owner'.
        with stall_monitor.stage('display', 'Qt event loop', 'queued events after the call'):
            app.processEvents()

    def settle(ms=0):
        end = clock() + ms / 1000.0
        drain()
        while clock() < end:
            drain()
            time.sleep(0.005)

    def run_sample(fn):
        """One timed sample: fn's wall, the event-loop drain after it, the stage breakdown and stalls of the window."""
        monitor.label = "sample"
        t0 = clock()
        value = fn()
        t1 = clock()
        drain()
        t2 = clock()
        rows = monitor.breakdown(t0, t2)
        gui_rows = [r for r in rows if not r["off_gui"]]
        explained = sum(r["ms"] for r in gui_rows)
        stalls = [e for e in monitor.events if e["at_s"] >= t0 - 0.05]
        return value, {"wall_ms": round((t1 - t0) * 1000, 1), "drain_ms": round((t2 - t1) * 1000, 1),
                       "total_ms": round((t2 - t0) * 1000, 1), "stages": rows[:6],
                       "unexplained_ms": round(max(0.0, (t2 - t0) * 1000 - explained), 1),
                       "stalls": [{"blocked_ms": e["blocked_ms"], "stages": e["stages"][:3],
                                   "leaf": leaf_frames(e["stack"]), "stack_tail": e["stack"][-300:]} for e in stalls]}

    def profile(label, fn, rows=22):
        """cProfile one call: cumulative and self-time leaders (native calls show as built-ins)."""
        prof = cProfile.Profile()
        prof.enable()
        try:
            fn()
        finally:
            prof.disable()
        stats = pstats.Stats(prof).stats
        def row(item):
            (path, line, func), (_cc, calls, own, cum, _callers) = item
            return {'where': '%s:%d %s' % (os.path.basename(path), line, func), 'calls': calls,
                    'self_ms': round(own * 1000, 1), 'cum_ms': round(cum * 1000, 1)}
        items = [i for i in stats.items() if 'w3_latency' not in i[0][0]]
        report.setdefault('profiles', {})[label] = {
            'by_cumulative': [row(i) for i in sorted(items, key=lambda i: -i[1][3])[:rows]],
            'by_self_time': [row(i) for i in sorted(items, key=lambda i: -i[1][2])[:rows]]}

    def scenario(name, note=""):
        record = report["scenarios"].setdefault(name, {"samples": [], "note": note})
        return record

    def finish(name, key="total_ms"):
        record = report["scenarios"][name]
        values = [s[key] for s in record["samples"]]
        record.update({"metric": key, "n": len(values), "p50": pct(values, 50), "p95": pct(values, 95),
                       "p99": pct(values, 99), "max": max(values) if values else None})
        dom = {}
        for s in record["samples"]:
            for r in s["stages"]:
                if not r["off_gui"]:
                    k = "%s | %s" % (r["stage"], r["owner"])
                    dom[k] = dom.get(k, 0.0) + r["ms"]
        record["stage_totals_ms"] = {k: round(v, 1) for k, v in sorted(dom.items(), key=lambda kv: -kv[1])[:8]}
        record["unexplained_ms_total"] = round(sum(s["unexplained_ms"] for s in record["samples"]), 1)
        leaves = {}
        for s in record["samples"]:
            for e in s["stalls"]:
                where = " <- ".join(reversed(e["leaf"])) or "(no Python frame sampled: native code held the GIL)"
                leaves[where] = round(leaves.get(where, 0.0) + e["blocked_ms"], 1)
        record["stall_leaf_frames_ms"] = dict(sorted(leaves.items(), key=lambda kv: -kv[1])[:6])
        print("LAT %-20s n=%d p50=%s p95=%s p99=%s max=%s (%s) unexplained=%s ms; top: %s"
              % (name, len(values), record["p50"], record["p95"], record["p99"], record["max"], key,
                 record["unexplained_ms_total"], list(record["stage_totals_ms"].items())[:2]), flush=True)

    def stamp(stage_name, owner, fn, detail=""):
        with stall_monitor.stage(stage_name, owner, detail):
            return fn()

    def make_boxes(doc, count, per_row):
        for k in range(count):
            box = doc.addObject("Part::Box", "B%d" % k)
            box.Length = box.Width = box.Height = 10
            box.Placement.Base = FoamApp.Vector(20 * (k % per_row), 20 * (k // per_row), 0)
        doc.recompute()

    def find_canvas():
        for w in window.findChildren(QtWidgets.QWidget):
            if w.isVisible() and (w.inherits("QOpenGLWidget") or w.inherits("QGLWidget")):
                p = w.parentWidget()
                while p is not None and not p.inherits("Gui::View3DInventorViewer"):
                    p = p.parentWidget()
                if p is not None:
                    return w
        return None

    docs = []
    threshold_pref = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    saved_threshold = threshold_pref.GetInt("BackgroundFaceThreshold", 120)
    tmp = tempfile.mkdtemp(prefix="w3_lat_")
    try:
        # -- new_document -------------------------------------------------------------------------------------
        scenario("new_document", "sample 0 is the first new document of the session (cold)")
        for k in range(6):
            def new_doc(k=k):
                doc = stamp("input", "FoamApp.newDocument", lambda: FoamApp.newDocument("Lat%d" % k))
                FoamApp.setActiveDocument(doc.Name)
                settle(0)
                return doc
            doc, sample = run_sample(new_doc)
            report["scenarios"]["new_document"]["samples"].append(sample)
            if k < 5:
                stamp("commit", "FoamApp.closeDocument", lambda d=doc: FoamApp.closeDocument(d.Name))
            else:
                docs.append(doc)
            settle(150)
        finish("new_document")
        scenario("new_document_no_view", "FoamApp.newDocument(hidden=True): the document without a 3D view")
        for k in range(4):
            def hidden(k=k):
                return stamp("input", "FoamApp.newDocument(hidden)", lambda: FoamApp.newDocument("LatHid%d" % k, "LatHid%d" % k, True, True))
            hdoc, sample = run_sample(hidden)
            report["scenarios"]["new_document_no_view"]["samples"].append(sample)
            FoamApp.closeDocument(hdoc.Name)
        finish("new_document_no_view")
        # Where the warm newDocument time goes: native work and the Python observers it fires (cProfile).
        for k in range(2):
            name = "LatProf%d" % k
            profile("newDocument_warm_%d" % k, lambda name=name: FoamApp.newDocument(name))
            settle(150)
            FoamApp.closeDocument(name)
            settle(150)

        # -- first_command ------------------------------------------------------------------------------------
        doc = docs[0]
        FoamGui.setActiveDocument(doc.Name)
        scenario("first_command", "facade commands of a fresh document; sample 0 is the first FoamCAD command of this document")
        for k in range(4):
            def command(k=k):
                return stamp("commit", "Gui.commands.invoke", lambda: invoke(
                    "CAD.PRIMITIVE.CREATE", kind="box", name="First%d" % k, length=mm(10), width=mm(10), height=mm(10),
                    position=(mm(30 * k), mm(-40), mm(0))), "CAD.PRIMITIVE.CREATE")
            result, sample = run_sample(command)
            result = resolve(result)  # PLAN-019: invoke returns a Receipt; its status is read once the worker ends
            status = getattr(getattr(result, "status", None), "value", str(getattr(result, "status", result)))
            sample["status"] = status
            sample["ok"] = bool(getattr(result, "created", None)) or status in ("COMMITTED", "SUCCEEDED", "OK")
            report["scenarios"]["first_command"]["samples"].append(sample)
            settle(100)
        finish("first_command")
        check("first_command: every facade command committed (%s)"
              % [s["status"] for s in report["scenarios"]["first_command"]["samples"]],
              all(s["ok"] for s in report["scenarios"]["first_command"]["samples"]))

        # -- selection and context popup: real input on a grid of bodies --------------------------------------
        make_boxes(doc, 30, 6)
        view = FoamGui.activeView()
        view.viewTop()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(600)
        canvas = find_canvas()
        check("selection: the 3D canvas was found", canvas is not None)
        ratio = canvas.devicePixelRatioF() if canvas is not None else 1.0
        height = view.getSize()[1]
        targets, on_body = [], 0
        for k in range(30):
            px, py = view.getPointOnScreen(20 * (k % 6) + 5, 20 * (k // 6) + 5, 10)
            point = QtCore.QPoint(*canvas_point(px, py, height, ratio))  # BUG-4458: y was not flipped
            if canvas is not None and canvas.rect().contains(point):
                targets.append(point)
                info = view.getObjectInfo((int(px), int(py)), 4.0)
                on_body += int(bool(info) and str(info.get("Object", "")).startswith("B"))
        print("LAT selection targets %d on the canvas, %d on a body by the view's pick (device pixel ratio %.2f, "
              "viewport height %d)" % (len(targets), on_body, ratio, height), flush=True)

        class Observer:
            def __init__(self):
                self.at = None

            def addSelection(self, *args):  # noqa: N802 - FoamCAD API
                if self.at is None:
                    self.at = clock()

        observer = Observer()
        FoamGui.Selection.addObserver(observer)
        scenario("selection", "click -> idle; select_ms is click -> Selection observer (hit only)")
        hits = 0
        try:
            for point in targets:
                stamp("input", "Selection.clearSelection (setup)", FoamGui.Selection.clearSelection)  # BUG-4458
                settle(30)
                observer.at = None

                def click(point=point):
                    return stamp("input", "QTest.mouseClick(canvas)", lambda: QtTest.QTest.mouseClick(
                        canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point))
                t0 = clock()
                _value, sample = run_sample(click)
                sample["hit"] = observer.at is not None
                sample["select_ms"] = round((observer.at - t0) * 1000, 1) if observer.at else None
                hits += int(sample["hit"])
                report["scenarios"]["selection"]["samples"].append(sample)
        finally:
            FoamGui.Selection.removeObserver(observer)
        finish("selection")
        record = report["scenarios"]["selection"]
        hit_values = [s["select_ms"] for s in record["samples"] if s["hit"]]
        record.update({"hits": hits, "select_p50": pct(hit_values, 50), "select_p95": pct(hit_values, 95),
                       "select_p99": pct(hit_values, 99)})
        print("LAT selection hits %d/%d, click->observer p50=%s p95=%s p99=%s"
              % (hits, len(targets), record["select_p50"], record["select_p95"], record["select_p99"]), flush=True)
        check("selection: real clicks hit bodies (%d of %d)" % (hits, len(targets)), hits >= max(1, len(targets) // 2))

        scenario("context_popup", "right click -> first QMenu shown; popup closed by a timer")
        shown = {}

        class MenuWatch(QtCore.QObject):
            def eventFilter(self, obj, event):  # noqa: N802 - Qt API
                if event.type() == QtCore.QEvent.Show and obj.inherits("QMenu") and "at" not in shown:
                    shown["at"] = clock()
                return False

        watch = MenuWatch()
        app.installEventFilter(watch)
        try:
            for point in targets[:10]:
                shown.clear()
                # BUG-4458: the right click selected the body; clearing it runs the selection observers (an
                # unstaged 102 ms stall on ERE-3 sat here)
                stamp("input", "Selection.clearSelection (setup)", FoamGui.Selection.clearSelection)

                def close_popup():
                    popup = app.activePopupWidget()
                    if popup is not None:
                        popup.close()
                QtCore.QTimer.singleShot(400, close_popup)

                def right_click(point=point):
                    return stamp("input", "QTest.mouseClick(canvas, right)", lambda: QtTest.QTest.mouseClick(
                        canvas, QtCore.Qt.RightButton, QtCore.Qt.NoModifier, point))
                t0 = clock()
                _value, sample = run_sample(right_click)
                sample["shown"] = "at" in shown
                sample["popup_ms"] = round((shown["at"] - t0) * 1000, 1) if shown else None
                report["scenarios"]["context_popup"]["samples"].append(sample)
                settle(100)
        finally:
            app.removeEventFilter(watch)
        record = report["scenarios"]["context_popup"]
        for sample in record["samples"]:
            sample["total_ms"] = sample["popup_ms"] if sample["popup_ms"] is not None else sample["total_ms"]
        finish("context_popup")
        check("context_popup: a menu was shown by real right clicks",
              any(s["shown"] for s in record["samples"]), "%d of %d shown" % (
                  sum(s["shown"] for s in record["samples"]), len(record["samples"])))

        # -- repeated preview: GUI-thread path and the background child ---------------------------------------
        def preview_once(k):
            params = {"kind": "box", "name": "Prev", "length": mm(10 + k), "width": mm(10), "height": mm(10),
                      "position": (mm(0), mm(0), mm(40))}
            return preview.show("CAD.PRIMITIVE.CREATE", params)

        threshold_pref.SetInt("BackgroundFaceThreshold", 100000)
        scenario("preview_sync", "preview.show on the GUI thread; sample 0 also pays one-time imports")
        for k in range(8):
            _value, sample = run_sample(lambda k=k: preview_once(k))
            report["scenarios"]["preview_sync"]["samples"].append(sample)
            settle(60)
        profile("preview_sync_warm", lambda: preview_once(9))
        settle(60)
        preview.clear()
        finish("preview_sync")
        sync_stages = {r["stage"] for s in report["scenarios"]["preview_sync"]["samples"] for r in s["stages"]}
        check("preview_sync: the sync pipeline reports compute and display stages (%s)" % sorted(sync_stages),
              "compute" in sync_stages and "reconcile" in sync_stages)

        threshold_pref.SetInt("BackgroundFaceThreshold", 0)
        scenario("preview_background",
                 "submit = GUI-thread cost of queueing the child job; delivery = callback arrives and display() runs")
        done = {}

        def finished_cb(result):
            done["status"] = getattr(getattr(result, "status", None), "value", str(result))
            done["at"] = clock()

        try:
            for k in range(8):
                done.clear()

                def submit(k=k):
                    with preview_jobs.asynchronous(finished_cb):
                        return preview_once(k)
                t0 = clock()
                _value, sample = run_sample(submit)
                sample["submit_ms"] = sample["total_ms"]
                end = clock() + 60
                while "at" not in done and clock() < end:
                    app.processEvents()
                    time.sleep(0.005)
                sample["delivered"] = "at" in done
                sample["latency_ms"] = round((done["at"] - t0) * 1000, 1) if done else None
                t_after = clock()
                sample["delivery_stages"] = monitor.breakdown(t0, t_after)
                report["scenarios"]["preview_background"]["samples"].append(sample)
                settle(60)
        finally:
            preview.clear()
            threshold_pref.SetInt("BackgroundFaceThreshold", saved_threshold)
        finish("preview_background", "submit_ms")
        record = report["scenarios"]["preview_background"]
        latencies = [s["latency_ms"] for s in record["samples"] if s["delivered"]]
        record.update({"delivered": len(latencies), "latency_p50": pct(latencies, 50),
                       "latency_p95": pct(latencies, 95), "latency_max": max(latencies) if latencies else None})
        bg_stages = {r["stage"] for s in record["samples"] for r in s["delivery_stages"]
                     if r["owner"] == "preview.display"}
        check("preview_background: %d of 8 previews delivered" % len(latencies), len(latencies) >= 6, record["latency_p50"])
        # D7: a background preview runs in the PLAN-019 preview lane (preview.show_in_lane -> scheduler worker), not
        # the old preview_jobs child, so the GUI thread only stages the delivery (tessellate + display); the queue,
        # worker compute and display times are the lane telemetry and the scheduler's preview_log.
        lane_rows = [r for r in preview.lane_telemetry(FoamApp.ActiveDocument.Name) if r["action"] == "display"]
        try:
            from Gui import job_host
            entry = job_host.host().entries.get(FoamApp.ActiveDocument.Name)
            worker_rows = list(entry.scheduler.preview_log) if entry is not None else []
        except Exception as exc:  # noqa: BLE001 - reported as a failed check below
            worker_rows, record["preview_log_error"] = [], repr(exc)
        record["lane_rows"], record["worker_rows"] = lane_rows[-8:], worker_rows[-8:]
        check("preview_background: the GUI thread stages the delivery as tessellate and display (%s)"
              % sorted(bg_stages), {"tessellate", "display"} <= bg_stages)
        check("preview_background: the lane reports queue, compute and display time per delivered preview (%d rows)"
              % len(lane_rows), lane_rows and all({"queue_ms", "compute_ms", "display_ms"} <= set(r) for r in lane_rows))
        check("preview_background: the worker reports its preview and total compute time (%d rows)" % len(worker_rows),
              worker_rows and all({"preview_s", "worker_s"} <= set(r) for r in worker_rows))

        # -- undo -----------------------------------------------------------------------------------------------
        scenario("undo", "Ctrl+Z key event to the main window after one facade command; falls back to Document.undo")
        for k in range(6):
            result = resolve(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="U%d" % k, length=mm(8), width=mm(8),
                                    height=mm(8), position=(mm(30 * k), mm(80), mm(0))))
            settle(100)
            before = doc.UndoCount

            def undo():
                canvas.setFocus()
                return stamp("input", "QTest.keyClick(Ctrl+Z)", lambda: QtTest.QTest.keyClick(
                    window, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier))
            _value, sample = run_sample(undo)
            sample["via"] = "key"
            if doc.UndoCount == before:
                _v2, sample2 = run_sample(lambda: stamp("commit", "Document.undo", doc.undo))
                sample = sample2
                sample["via"] = "Document.undo (key did not reach the undo command)"
            sample["undone"] = doc.UndoCount < before
            report["scenarios"]["undo"]["samples"].append(sample)
            settle(100)
        finish("undo")
        check("undo: every sample undid one step", all(s["undone"] for s in report["scenarios"]["undo"]["samples"]))
        report["scenarios"]["undo"]["via_key"] = sum(1 for s in report["scenarios"]["undo"]["samples"] if s["via"] == "key")

        # -- large display ----------------------------------------------------------------------------------------
        model = os.environ.get("FOAMCAD_W3_LAT_MODEL", "")
        bodies = int(os.environ.get("FOAMCAD_W3_LAT_BODIES", "400"))
        FoamApp.closeDocument(doc.Name)
        scenario("large_display", "%d Part::Box bodies: build+recompute, fit, then orbit frames" % bodies)
        big = FoamApp.newDocument("LatLarge")
        FoamApp.setActiveDocument(big.Name)
        _v, sample = run_sample(lambda: stamp("commit", "make_boxes+recompute", lambda: make_boxes(big, bodies, 25), "build"))
        sample["objects"] = len(big.Objects)
        sample["phase"] = "build"
        report["scenarios"]["large_display"]["samples"].append(sample)
        FoamGui.setActiveDocument(big.Name)
        view = FoamGui.activeView()
        _v, sample = run_sample(lambda: stamp("display", "ViewFit", lambda: FoamGui.SendMsgToActiveView("ViewFit")))
        sample["phase"] = "fit"
        report["scenarios"]["large_display"]["samples"].append(sample)
        from pivy import coin
        frames = []
        for k in range(30):
            def frame(k=k):
                camera = view.getCameraNode()
                camera.orientation = coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.05) * camera.orientation.getValue()
                return stamp("display", "camera set + updateGui", FoamGui.updateGui)
            _v, sample = run_sample(frame)
            sample["phase"] = "orbit_frame"
            frames.append(sample["total_ms"])
            report["scenarios"]["large_display"]["samples"].append(sample)
        record = report["scenarios"]["large_display"]
        finish("large_display")
        record["frame_ms_p50"], record["frame_ms_p95"], record["frame_ms_p99"] = pct(frames, 50), pct(frames, 95), pct(frames, 99)
        record["bodies"] = len(big.Objects)
        print("LAT large_display frame ms p50=%s p95=%s p99=%s over %d frames, %d objects"
              % (record["frame_ms_p50"], record["frame_ms_p95"], record["frame_ms_p99"], len(frames), len(big.Objects)), flush=True)

        # -- autosave stand-in and save/open ---------------------------------------------------------------------------
        scenario("autosave", "preview.clear_for_save + Document.saveCopy; the C++ autosave timer itself is not driven")
        for k in range(3):
            path = os.path.join(tmp, "auto%d.FCStd" % k)

            def checkpoint(path=path):
                preview.clear_for_save()
                return stamp("serialize", "Document.saveCopy", lambda: big.saveCopy(path), "checkpoint")
            _v, sample = run_sample(checkpoint)
            sample["bytes"] = os.path.getsize(path)
            report["scenarios"]["autosave"]["samples"].append(sample)
            settle(100)
        finish("autosave")

        scenario("save_open", "Document.saveAs, closeDocument, openDocument of the large document, event loop not serviced")
        path = os.path.join(tmp, "large.FCStd")
        name = big.Name
        _v, sample = run_sample(lambda: stamp("serialize", "Document.saveAs", lambda: big.saveAs(path)))
        sample["phase"] = "save"
        report["scenarios"]["save_open"]["samples"].append(sample)
        _v, sample = run_sample(lambda: stamp("commit", "FoamApp.closeDocument", lambda: FoamApp.closeDocument(name)))
        sample["phase"] = "close"
        report["scenarios"]["save_open"]["samples"].append(sample)
        _v, sample = run_sample(lambda: stamp("commit", "FoamApp.openDocument", lambda: profile(
            "openDocument_large", lambda: FoamApp.openDocument(path))))
        sample["phase"] = "open"
        report["scenarios"]["save_open"]["samples"].append(sample)
        finish("save_open")
        FoamApp.closeDocument(FoamApp.ActiveDocument.Name)

        if model:
            label = os.path.basename(model)
            scenario("model_open", "FoamApp.openDocument of %s (a copy), cProfile on" % label)
            _v, sample = run_sample(lambda: stamp("commit", "FoamApp.openDocument", lambda: profile(
                "openDocument_model", lambda: FoamApp.openDocument(model), rows=30)))
            mdoc = FoamApp.ActiveDocument
            sample["objects"] = len(mdoc.Objects)
            report["scenarios"]["model_open"]["samples"].append(sample)
            finish("model_open")
            scenario("model_fit", "ViewFit of the opened model")
            _v, sample = run_sample(lambda: stamp("display", "ViewFit", lambda: FoamGui.SendMsgToActiveView("ViewFit")))
            report["scenarios"]["model_fit"]["samples"].append(sample)
            finish("model_fit")
            scenario("model_save", "Document.saveAs of the opened model to a temporary file")
            _v, sample = run_sample(lambda: stamp("serialize", "Document.saveAs", lambda: profile(
                "saveAs_model", lambda: mdoc.saveAs(os.path.join(tmp, "model-copy.FCStd")), rows=30)))
            report["scenarios"]["model_save"]["samples"].append(sample)
            finish("model_save")
            scenario("model_close", "FoamApp.closeDocument of the model")
            _v, sample = run_sample(lambda: stamp("commit", "FoamApp.closeDocument", lambda: FoamApp.closeDocument(mdoc.Name)))
            report["scenarios"]["model_close"]["samples"].append(sample)
            finish("model_close")

        # -- instrument checks --------------------------------------------------------------------------------------------
        stalls_in_run = [e for e in monitor.events]
        silent = [e for e in stalls_in_run if not e.get("stages") and not e.get("stack")]
        report["stalls_total"] = len(stalls_in_run)
        report["stalls_unattributed_to_stage"] = sum(1 for e in stalls_in_run if not e.get("stages"))
        report["stalls_without_owner"] = len(silent)
        check("every stall of the run names a stage or a stack frame (%d stalls, %d without a stage, %d with neither)"
              % (len(stalls_in_run), report["stalls_unattributed_to_stage"], len(silent)), not silent)

        # BUG-1536 path: a long GUI-thread block is captured as a hang record with the stack and the open stage.
        saved = monitor.hang_ms
        monitor.hang_ms = 1200.0
        before = len(monitor.hangs)

        def deliberate_block():
            with stall_monitor.stage("compute", "w3_latency deliberate native-style block"):
                time.sleep(2.0)
        monitor.label = "deliberate_hang"
        deliberate_block()
        settle(300)
        monitor.hang_ms = saved
        hang = monitor.hangs[-1] if len(monitor.hangs) > before else None
        check("hang capture: a 2 s block with hang_ms=1.2 s is recorded", hang is not None)
        if hang is not None:
            report["hang_example"] = {k: hang[k] for k in ("blocked_ms", "label", "open_stages")}
            report["hang_example"]["gui_stack_tail"] = hang["gui_stack"][-400:]
            report["hang_example"]["thread_names"] = sorted(hang["threads"])
            check("hang capture: the open stage is in the record",
                  any(s["stage"] == "compute" for s in hang["open_stages"]))
            # D7: the in-process stack sampler is opt-in (FOAMCAD_STALL_STACKS=1, BUG-1751); without it the record
            # carries no Python stacks and the native watchdog below is what writes them.
            report["hang_example"]["in_process_stacks"] = monitor.stacks
            if monitor.stacks:
                check("hang capture: the GUI stack names the blocked function", "deliberate_block" in hang["gui_stack"])
                check("hang capture: every thread's stack is in the record", len(hang["threads"]) >= 2)
            else:
                check("hang capture: with the sampler off the record holds no in-process stack (BUG-1751)",
                      not hang["gui_stack"] and not hang["threads"])

        # BUG-1536: native calls such as newDocument hold the GIL, so no Python thread can run during the hang.
        # The C watchdog still writes every thread's stack; the Python record follows once the call returns.
        if sys.platform == "win32":
            import ctypes

            native_path = os.path.join(tmp, "native-hang.txt")
            previous = monitor.native
            dog = stall_monitor.NativeHangWatchdog(native_path, timeout_s=1.2)
            monitor.hang_ms = 1200.0
            before = len(monitor.hangs)
            monitor.label = "deliberate_gil_hang"
            dog.arm()

            def deliberate_gil_hold():
                with stall_monitor.stage("compute", "w3_latency deliberate GIL-holding native block"):
                    ctypes.PyDLL("kernel32").Sleep(2200)

            deliberate_gil_hold()
            dog.close()
            if previous is not None:
                previous.arm()
            settle(400)
            monitor.hang_ms = saved
            with open(native_path, encoding="utf-8") as handle:
                native_text = handle.read()
            report["native_hang_example"] = native_text[-1500:]
            check("native hang capture: the C watchdog wrote the GUI stack while the GIL was held",
                  "deliberate_gil_hold" in native_text)
            late = monitor.hangs[-1] if len(monitor.hangs) > before else None
            check("native hang capture: the Python record followed and says the watcher was starved",
                  late is not None and late["watcher_starved_ms"] > 500, late and late["watcher_starved_ms"])
    except Exception:
        traceback.print_exc()
        check("the latency scenarios complete without exception", False)
    finally:
        threshold_pref.SetInt("BackgroundFaceThreshold", saved_threshold)
        out = os.environ.get("FOAMCAD_W3_LAT_OUT", OUT_DEFAULT)
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1, default=str)
            print("LAT record written: %s" % out, flush=True)
        except OSError as exc:
            print("LAT record not written: %s" % exc, flush=True)
        for name in list(FoamApp.listDocuments()):
            if name.startswith("Lat"):
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001 - already closed
                    pass
    print("W3 LATENCY ATTRIBUTION GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_latency_attribution_gui_check"):
    sys.exit(main())
