# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 section 9 budgets measured in the live GUI (N9-20).

    python Distribution/gui_evidence.py --script Test/w3_budget_gui_check.py --timeout 600

Budget (BUG-3041): measured 243-260 s alone on 2026-11-22 (the 10000-body scale phase alone is ~50 s).

Feeds ``Distribution/budget_harness.py``. Each metric uses real QTest input on the real canvas, ribbon
and editor; the route is named per metric in the record (``context.route``):

* click-to-highlight: ``QTest.mouseClick`` on the canvas at a face; time until the click handler returned,
  the event queue drained once and the selection was set (a GPU present is not included).
* context popup: ``QTest.mouseClick`` with the right button; a 1 ms precise timer inside the menu's nested
  loop stamps the moment the popup is active. Wrong target = the selection after the click does not hold
  the object under the cursor.
* frame time: camera rotation + ``QOpenGLWidget.repaint()`` on the canvas, per frame.
* preview: armed ribbon Pull, canvas click on a face, typing digits into the distance field with
  ``QTest.keyClicks``; time from the last key event to a new preview overlay.
* cancel: Esc in the editor with a live preview; acknowledged = the edit session closed, discarded = no
  background job and no overlay.
* autosave: ``Gui.autosave.checkpoint_modified_documents()`` GUI-thread cost, on a small and on every
  loaded large fixture.
* warm new document: ``Std_New`` to an active view, repeated, the first (cold) one excluded.
* scale: 1k exact / 1k lightweight / 10k lightweight fixtures opened, settled, orbited, clicked.
  BUG-4454: with FOAMCAD_W3B_ONLY=scale FOAMCAD_W3B_SIZES=2000:lightweight,2000:exact the clicks give
  BUG-1673's 2000-body click p95 (budgets scale.2000.light.select / scale.2000.exact.select, not gated).
* stalls: ``Gui.stall_monitor`` runs for the whole session; a stall above 250 ms in a routine phase counts.

A budget MISS does not fail this check: the check fails only when the harness itself could not measure
(no samples, popups that never appeared, ...). The verdicts are printed as INFO lines and written to the
record (FOAMCAD_W3B_OUT, default the N9-20 folder).

Environment: FOAMCAD_W3B_OUT, FOAMCAD_W3B_TAG, FOAMCAD_W3B_CLICKS (40), _POPUPS (12), _FRAMES (60),
_PREVIEWS (12), _CANCELS (6), _NEWDOCS (9), _AUTOSAVES (6), _SIZES ("1000:lightweight,1000:exact,
10000:lightweight"), _SKIP (comma list of phases: newdoc,click,popup,frame,preview,cancel,autosave,scale),
FOAMCAD_W3B_ONLY (run only these phases), FOAMCAD_W3B_MERGE (comma list of ``partial-*.json`` files from earlier
sessions to add to this run's samples; each run writes its own ``partial-<tag>.json``), FOAMCAD_Q20_DIR (fixtures).
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import tempfile
import statistics
import subprocess
import sys
import time
import traceback
from pathlib import Path

DEFAULT_OUT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w3_budget_gui_check")
#: Scale fixture -> its click-to-select budget (BUG-4454: FOAMCAD_W3B_SIZES=2000:lightweight,2000:exact measures
#: BUG-1673's 2000-body click p95; the 10k row keeps its own recording below).
SELECT_BUDGETS = {"2000.lightweight": "scale.2000.light.select", "2000.exact": "scale.2000.exact.select",
                  "10000.lightweight": "scale.10000.select"}
ROUTINE = {"newdoc", "click", "popup", "frame", "preview", "cancel", "autosave", "scale-click", "scale-frame",
           "scale-autosave"}


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test"), str(module / "Distribution")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import budget_harness as bh
    import q20_scale_fixture as q20
    from Gui import stall_monitor

    env = os.environ.get
    out_dir = Path(env("FOAMCAD_W3B_OUT", DEFAULT_OUT))
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = env("FOAMCAD_W3B_TAG", time.strftime("%Y%m%d-%H%M%S"))
    skip = {s for s in env("FOAMCAD_W3B_SKIP", "").split(",") if s}
    only = {s for s in env("FOAMCAD_W3B_ONLY", "").split(",") if s}
    if only:
        skip |= {"newdoc", "click", "popup", "frame", "preview", "cancel", "autosave", "scale"} - only
    n_clicks, n_popups = int(env("FOAMCAD_W3B_CLICKS", "40")), int(env("FOAMCAD_W3B_POPUPS", "12"))
    n_frames, n_previews = int(env("FOAMCAD_W3B_FRAMES", "60")), int(env("FOAMCAD_W3B_PREVIEWS", "12"))
    n_cancels, n_newdocs = int(env("FOAMCAD_W3B_CANCELS", "6")), int(env("FOAMCAD_W3B_NEWDOCS", "9"))
    n_autosaves = int(env("FOAMCAD_W3B_AUTOSAVES", "6"))
    sizes = [(int(a), b) for a, b in (s.split(":") for s in
             env("FOAMCAD_W3B_SIZES", "1000:lightweight,1000:exact,10000:lightweight").split(",") if s)]

    passed = failed = 0
    progress = out_dir / ("progress-%s.log" % tag)

    def log(line):
        print(line, flush=True)
        try:  # a hard crash of the app loses stdout; this file keeps the last step reached
            with open(progress, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        log("[%s] %s" % ("PASS" if condition else "FAIL", label))

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    Q = QtCore.Qt
    rec = bh.Recorder()
    for carried in [c for c in env("FOAMCAD_W3B_MERGE", "").split(",") if c]:
        rec.merge_state(json.loads(Path(carried).read_text(encoding="utf-8")))
        log("[INFO] merged earlier partial %s" % carried)
    phases_done = []
    phase_notes = {}

    def settle(ms=60):
        end = time.perf_counter() + ms / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def ms_since(t0):
        return (time.perf_counter() - t0) * 1000.0

    def gl_renderer(canvas):
        """GL_RENDERER of the context the canvas draws with (the adapter that actually renders)."""
        try:
            import ctypes
            canvas.makeCurrent()
            gl = ctypes.windll.opengl32
            gl.glGetString.restype = ctypes.c_char_p
            gl.glGetString.argtypes = [ctypes.c_uint]
            value = gl.glGetString(0x1F01)  # GL_RENDERER
            vendor = gl.glGetString(0x1F00)
            canvas.doneCurrent()
            return "%s | %s" % (value.decode("ascii", "replace"), vendor.decode("ascii", "replace")) if value else ""
        except Exception:  # noqa: BLE001
            return ""

    def render_gpu_evidence():
        """Which adapter the process's GPU memory sits on (counter instance names carry the LUID)."""
        pid = os.getpid()
        script = ("$p=Get-Counter '\\GPU Process Memory(pid_%d*)\\Dedicated Usage' -ErrorAction SilentlyContinue;"
                  "$a=Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage' -ErrorAction SilentlyContinue;"
                  "@{process=@($p.CounterSamples|%%{@{n=$_.InstanceName;mb=[math]::Round($_.CookedValue/1MB,1)}});"
                  "adapters=@($a.CounterSamples|%%{@{n=$_.InstanceName;mb=[math]::Round($_.CookedValue/1MB,1)}})}"
                  "|ConvertTo-Json -Depth 4 -Compress" % pid)
        text = bh._powershell(script)
        try:
            return json.loads(text)
        except Exception:  # noqa: BLE001
            return {"raw": text[:600]}

    monitor_owned = False
    monitor = stall_monitor.active()
    if monitor is None:
        monitor = stall_monitor.start(threshold_ms=100.0, log_path=str(out_dir / ("stalls-%s.jsonl" % tag)))
        monitor_owned = True

    def save_partial():
        """Raw samples so far: a session that hits gui_evidence's 900 s limit still leaves its numbers."""
        try:
            (out_dir / ("partial-%s.json" % tag)).write_text(json.dumps(rec.to_state()), encoding="utf-8")
        except OSError:
            pass

    def phase(name):
        monitor.label = name
        phases_done.append(name)

    environment = {}
    gl_renderer_text = ""
    extras = rec.extras
    cleanup_docs = []

    def run_phase(name, function):
        if name in skip:
            rec.extras.setdefault("skipped_phases", []).append(name)
            log("[INFO] phase %s skipped by FOAMCAD_W3B_SKIP" % name)
            return
        phase(name)
        log("[INFO] phase %s start" % name)
        started = time.perf_counter()
        try:
            function()
            log("[INFO] phase %s done in %.1f s" % (name, time.perf_counter() - started))
            save_partial()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            phase_notes[name] = traceback.format_exc()[-800:]
            check("phase %s completes without exception" % name, False)

    # ------------------------------------------------------------------ warm new document
    def newdoc():
        times = []
        for index in range(n_newdocs):
            before = set(FoamApp.listDocuments())
            log("[INFO] newdoc cycle %d start" % index)
            t0 = time.perf_counter()
            FoamGui.runCommand("Std_New", 0)
            deadline = time.perf_counter() + 15
            while time.perf_counter() < deadline:
                gdoc = FoamGui.activeDocument()
                if gdoc is not None and gdoc.ActiveView is not None and canvas_widget() is not None:
                    break
                app.processEvents()
            app.processEvents()
            times.append(ms_since(t0))
            log("[INFO] newdoc cycle %d: %.0f ms" % (index, times[-1]))
            created = [n for n in FoamApp.listDocuments() if n not in before]
            settle(400)
            for name in created:
                FoamApp.closeDocument(name)
            settle(500)
        extras["newdoc_cold_ms"] = round(times[0], 1)
        rec.add("newdoc.warm", times[1:], route="runCommand(Std_New) until an active 3D view exists; first (cold) "
                "sample excluded and kept in extras.newdoc_cold_ms")
        check("warm new document: %d samples (cold first %.0f ms)" % (len(times) - 1, times[0]), len(times) > 5)

    # ------------------------------------------------------------------ fixture document phases
    fx = None
    try:
        run_phase("newdoc", newdoc)
        phase("setup")
        from viewport_fixture import TARGETS, Fixture
        fx = Fixture(name="w3_budget")
        fx.wait(500)
        canvas = fx.canvas or canvas_widget()
        roots = {label: root for label, root, _ in TARGETS}
        faces = fx.visible_faces()
        keys = sorted(faces)
        log("[INFO] fixture: %d visible faces over %s" % (len(keys), sorted({k[0] for k in keys})))
        check("fixture exposes enough visible faces to click (%d)" % len(keys), len(keys) >= 8)
        screen = app.primaryScreen()
        environment_screen = {
            "geometry": [screen.geometry().width(), screen.geometry().height()],
            "device_pixel_ratio": screen.devicePixelRatio(), "canvas_device_pixel_ratio": canvas.devicePixelRatioF(),
            "logical_dpi": screen.logicalDotsPerInch(), "physical_dpi": screen.physicalDotsPerInch(),
            "canvas_px": [canvas.width(), canvas.height()], "window_px": [window.width(), window.height()],
            "qt_scale_factor_env": {k: os.environ.get(k) for k in
                                    ("QT_SCALE_FACTOR", "QT_ENABLE_HIGHDPI_SCALING", "QT_AUTO_SCREEN_SCALE_FACTOR")}}
        renderer = gl_renderer_text = gl_renderer(canvas)
        log("[INFO] GL_RENDERER=%r screen=%s" % (renderer, environment_screen))

        # ------------------------------------------------------------ click-to-highlight
        def click():
            samples, misses = [], 0
            for index in range(n_clicks):
                key = keys[index % len(keys)]
                point = faces[key]
                FoamGui.Selection.clearSelection()
                settle(80)
                t0 = time.perf_counter()
                QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
                app.processEvents()
                got = bool(FoamGui.Selection.getSelectionEx())
                waited = 0
                while not got and waited < 500:
                    app.processEvents()
                    time.sleep(0.002)
                    waited = ms_since(t0)
                    got = bool(FoamGui.Selection.getSelectionEx())
                samples.append(ms_since(t0))
                if not got:
                    misses += 1
            rec.add("click.p95", samples, route="QTest.mouseClick on the canvas, left button, cleared selection before "
                    "each; time to handler return + one event-queue drain with the selection set; GPU present not included",
                    unselected=misses)
            rec.add("click.p99", samples)
            check("click-to-highlight: %d clicks, %d without a selection, median %.1f ms, max %.1f ms"
                  % (len(samples), misses, statistics.median(samples), max(samples)),
                  len(samples) >= 30 and misses <= len(samples) // 10)
            FoamGui.Selection.clearSelection()

        run_phase("click", click)

        # ------------------------------------------------------------ context popup
        def popup():
            samples, wrong, seen_popup, detail = [], [], 0, []
            for index in range(n_popups):
                key = keys[(index * 3) % len(keys)]
                point = faces[key]
                expected = roots[key[0]]
                FoamGui.Selection.clearSelection()
                settle(40)
                state = {"t": None, "sel": None}
                t0 = time.perf_counter()
                timer = QtCore.QTimer()
                timer.setTimerType(Q.PreciseTimer)
                timer.setInterval(1)

                def poll():
                    pop = app.activePopupWidget()
                    if pop is not None and state["t"] is None:
                        state["t"] = ms_since(t0)
                        state["sel"] = fx.selection_items()
                        pop.close()

                timer.timeout.connect(poll)
                timer.start()
                QtTest.QTest.mouseClick(canvas, Q.RightButton, Q.NoModifier, point)
                # the menu can open from the event loop after the click returned (as in Fixture.capture_menu),
                # so the timer keeps running until the popup was stamped or 3 s passed
                give_up = time.perf_counter() + 3.0
                while state["t"] is None and time.perf_counter() < give_up:
                    app.processEvents()
                    time.sleep(0.001)
                timer.stop()
                settle(40)
                if state["t"] is None:
                    detail.append((key, "no popup"))
                    continue
                seen_popup += 1
                samples.append(state["t"])
                held = {name for name, _ in (state["sel"] or [])}
                bad = int(expected not in held)
                wrong.append(float(bad))
                if bad:
                    detail.append((key, "expected %s, selection %s" % (expected, sorted(held))))
            rec.add("popup.p95", samples, route="QTest.mouseClick right button on the canvas; 1 ms PreciseTimer inside the "
                    "menu's nested loop stamps the first active popup", no_popup=n_popups - seen_popup)
            rec.add("popup.wrong_target", wrong, wrong_detail=detail,
                    route="selection after the right-click must hold the object under the cursor")
            check("context popup: %d of %d clicks opened a popup, median %.1f ms"
                  % (seen_popup, n_popups, statistics.median(samples) if samples else -1), seen_popup >= 10)
            FoamGui.Selection.clearSelection()

        run_phase("popup", popup)

        # ------------------------------------------------------------ frame time
        def orbit(view, canvas_w, frames):
            from pivy import coin
            camera = view.getCameraNode()
            start = camera.orientation.getValue()
            times = []
            for index in range(frames):
                angle = 2 * 3.141592653589793 * (index + 1) / frames
                turned = coin.SbRotation(coin.SbVec3f(0, 0, 1), angle) * start
                t0 = time.perf_counter()
                camera.orientation.setValue(turned)
                canvas_w.repaint()
                app.processEvents()
                times.append(ms_since(t0))
            camera.orientation.setValue(start)
            action = coin.SoGetPrimitiveCountAction()
            action.apply(view.getSceneGraph())
            return times, int(action.getTriangleCount()), int(action.getLineCount())

        def frame():
            view = fx.view
            fx.wait(200)
            times, triangles, lines = orbit(view, canvas, n_frames)
            rec.add("frame.p95", times, route="camera rotation + QOpenGLWidget.repaint() + processEvents per frame",
                    p99=round(bh.percentile(times, 0.99), 2), max=round(max(times), 2), median=round(statistics.median(times), 2),
                    triangles=triangles, lines=lines, visible_objects=sum(1 for o in fx.doc.Objects
                                                                          if getattr(o, "Visibility", False)))
            keep = monitor.label
            monitor.label = "env-capture"  # PowerShell blocks this thread for seconds: not a product stall
            evidence = render_gpu_evidence()
            evidence["nvidia_smi"] = bh.nvidia_smi()
            evidence["attribution"] = bh.attribute_render_gpu(evidence, evidence["nvidia_smi"])
            settle(120)  # the heartbeat only ticks once events run again; it must still read 'env-capture'
            monitor.label = keep
            extras["render_gpu_evidence"] = evidence
            check("frame time: median %.1f ms, p95 %.1f ms, %d triangles" % (
                statistics.median(times), bh.percentile(times, 0.95), triangles),
                  len(times) >= 30 and statistics.median(times) > 0.05)

        run_phase("frame", frame)

        # ------------------------------------------------------------ autosave (small document)
        def autosave_small():
            from Gui import autosave
            name = fx.doc.Name
            samples, skipped = [], 0
            for index in range(n_autosaves):
                fx.box.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, index + 1), FoamApp.Rotation())
                tracker = autosave._TRACKER[0]
                if tracker is not None:
                    tracker.mark_changed(fx.doc)
                autosave._LAST.pop(name, None)  # the 2% GUI-time throttle would skip back-to-back samples
                t0 = time.perf_counter()
                started = autosave.checkpoint_modified_documents()
                dt = ms_since(t0)
                if started:
                    samples.append(dt)
                else:
                    skipped += 1
                settle(900)  # the store's worker finishes digest and metadata
            rec.add("autosave.main_thread", samples, route="Gui.autosave.checkpoint_modified_documents() wall time on the "
                    "GUI thread (saveCopy); throttle reset between samples", not_started=skipped)
            age = autosave.worst_case_age_seconds()
            rec.add("autosave.age", [age], route="configured bound: autosave interval + longest hold-off (not an observed "
                    "age); the status-bar warning when held off is not driven here")
            extras["autosave_age_after_checkpoint"] = autosave.max_unprotected_age(fx.doc)
            check("autosave: %d checkpoints started (%d skipped), median %.1f ms" % (
                len(samples), skipped, statistics.median(samples) if samples else -1), len(samples) >= 5)

        run_phase("autosave", autosave_small)
        phase("setup")
        fx.close()
        fx = None
        settle(500)

        # ------------------------------------------------------------ preview and cancel (armed Pull)
        def pull_session():
            """Fresh document, armed ribbon Pull, canvas click on the top face. Returns a context dict or None."""
            from Gui import preview
            from Gui import preview_jobs
            from Gui.commands import invoke, session
            from Gui.history_observer import install as install_history
            from Gui import options_host
            from foamcad.facade import Quantity

            doc = FoamApp.newDocument("w3_budget_pull")
            cleanup_docs.append(doc.Name)
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)
            view = FoamGui.activeDocument().activeView()
            view.viewAxonometric()
            session(doc)
            install_history().reconcile(doc, "budget pull")
            mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
            name = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(20))).created[0].identifier
            body = doc.getObject(name)
            view.fitAll()
            settle(800)
            canv = canvas_widget()
            top = next(i for i, f in enumerate(body.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)

            def face_point():
                cx, cy = view.getPointOnScreen(body.Shape.Faces[top - 1].CenterOfMass)
                ratio = canv.devicePixelRatioF()
                return QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))

            point = face_point()
            ctx = {"doc": doc, "canvas": canv, "point": point, "preview": preview, "jobs": preview_jobs,
                   "options": options_host}

            def dock():
                return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

            def ensure_idle():
                for _ in range(3):
                    if options_host.lifecycle_snapshot().get("phase") == "idle":
                        return True
                    form = dock()
                    if form is not None and form.isVisible() and hasattr(form, "_foamcad_close"):
                        form._foamcad_close()
                    else:
                        QtTest.QTest.keyClick(canv, Q.Key_Escape)
                    settle(400)
                return options_host.lifecycle_snapshot().get("phase") == "idle"

            ctx["ensure_idle"] = ensure_idle

            def arm():
                ensure_idle()
                FoamGui.Selection.clearSelection()
                settle(150)
                button = next(w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pull")
                              if w.isVisible())
                QtTest.QTest.mouseClick(button, Q.LeftButton)
                settle(300)
                # BUG-4161: arming opens the options dock (Keep tool open), which narrows the view; map the face again
                point = face_point()
                QtTest.QTest.mouseMove(canv, point)
                settle(150)
                QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, point)
                settle(1500)
                form = dock()
                if form is not None and "distance" not in getattr(form, "_foamcad_fields", {}):
                    # run F3: after a closed session the first pick left the tool in 'targeting'; pick once more
                    # (kept visible in the record as arm_retries)
                    ctx["arm_retries"] = ctx.get("arm_retries", 0) + 1
                    QtTest.QTest.mouseMove(canv, point)
                    settle(200)
                    QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, point)
                    settle(1500)
                    form = dock()
                if form is None or not form.isVisible() or "distance" not in getattr(form, "_foamcad_fields", {}):
                    ctx["arm_failure"] = "dock=%s visible=%s fields=%s phase=%s" % (
                        form is not None, form is not None and form.isVisible(),
                        sorted(getattr(form, "_foamcad_fields", {})) if form is not None else None,
                        options_host.lifecycle_snapshot().get("phase"))
                    return None
                field = form._foamcad_fields["distance"][0]
                editor = field.lineEdit()
                QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
                settle(150)
                return field, editor

            ctx["arm"], ctx["dock"] = arm, dock
            return ctx

        def type_and_wait(ctx, editor, text, timeout_ms=8000):
            """Replace the field text; ms from the last key event to a new overlay (timeout value on failure)."""
            preview, jobs = ctx["preview"], ctx["jobs"]
            QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
            settle(60)
            previous = preview._OVERLAY[0]
            t0 = time.perf_counter()
            QtTest.QTest.keyClicks(editor, text)
            while ms_since(t0) < timeout_ms:
                app.processEvents()
                current = preview._OVERLAY[0]
                if current is not None and current is not previous and not jobs.busy():
                    return ms_since(t0), True
                time.sleep(0.001)
            return ms_since(t0), False

        pull_ctx = {}

        def preview_phase():
            monitor.label = "setup"  # the document and body creation are not the measured preview
            ctx = pull_session()
            monitor.label = "preview"
            pull_ctx["ctx"] = ctx
            armed = ctx["arm"]()
            check("armed Pull opens its form on the face pick", armed is not None)
            if armed is None:
                rec.not_measured("preview.light.p95", "armed Pull form did not open")
                return
            field, editor = armed
            digits = ["3", "6", "9", "4", "8", "2", "7", "5", "1", "6", "9", "3", "8", "4", "7", "2"]
            samples, timeouts = [], 0
            for text in (digits * 3)[:n_previews + 1]:
                elapsed, ok = type_and_wait(ctx, editor, text)
                samples.append(elapsed)
                timeouts += int(not ok)
                settle(150)
            first, samples = samples[0], samples[1:]
            rec.add("preview.light.p95", samples, route="armed ribbon Pull, canvas click on the top face, QTest.keyClicks "
                    "into the distance field (Ctrl+A first); last key event to a new preview overlay with no background "
                    "job busy; a timeout (8 s) is kept as a sample", timeouts=timeouts, first_sample_ms=round(first, 1),
                    debounce_included=True)
            rec.not_measured("preview.heavy.pending", "not measured by this lightweight-preview slice; "
                             "the original six-round pending/UI oracle is Test/w3_pending_cancel_gui_check.py. "
                             "Merge only a fully successful same-candidate specialized session.")
            check("lightweight preview: %d samples, %d timeouts, median %.1f ms" % (
                len(samples), timeouts, statistics.median(samples)), len(samples) >= 10 and timeouts <= 2)

        run_phase("preview", preview_phase)

        def cancel_phase():
            acks, discards, phases = [], [], []
            old = pull_ctx.pop("ctx", None)
            if old is not None:
                try:
                    old["ensure_idle"]()
                    FoamApp.closeDocument(old["doc"].Name)
                except Exception:  # noqa: BLE001
                    pass
            ctx = None
            for index in range(n_cancels):
                # run C: re-arming in one document worked for 2 of 6 rounds; every round gets a fresh document now
                monitor.label = "setup"
                if ctx is not None:
                    try:
                        ctx["ensure_idle"]()
                        FoamApp.closeDocument(ctx["doc"].Name)
                    except Exception:  # noqa: BLE001
                        pass
                    settle(300)
                ctx = pull_ctx["ctx"] = pull_session()
                monitor.label = "cancel"
                preview, jobs, options = ctx["preview"], ctx["jobs"], ctx["options"]
                armed = ctx["arm"]()
                if armed is None:
                    phases.append("arm failed: " + ctx.get("arm_failure", "?"))
                    continue
                field, editor = armed
                elapsed, ok = type_and_wait(ctx, editor, str(3 + index))
                if not ok:
                    phases.append("no preview before cancel")
                    continue
                t0 = time.perf_counter()
                QtTest.QTest.keyClick(editor, Q.Key_Escape)
                ack = discard = None
                while ms_since(t0) < 6000:
                    app.processEvents()
                    snap = options.lifecycle_snapshot()
                    if ack is None and snap.get("phase") != "editing":
                        ack = ms_since(t0)
                        phases.append(snap.get("phase"))
                    if ack is not None and discard is None and not jobs.busy() and preview._OVERLAY[0] is None:
                        discard = ms_since(t0)
                        break
                    time.sleep(0.001)
                if ack is not None:
                    acks.append(ack)
                if discard is not None:
                    discards.append(discard)
                settle(200)
            rec.add("cancel.ack", acks, route="Esc keyClick in the distance editor with a live preview; acknowledged = "
                    "options_host.lifecycle_snapshot phase leaves 'editing'", phases=phases,
                    arm_retries=ctx.get("arm_retries", 0) if ctx else 0)
            rec.add("cancel.discard", discards, route="same Esc; discarded = no background preview job busy and no "
                    "overlay installed")
            check("cancel: %d acknowledged, %d discarded of %d rounds" % (len(acks), len(discards), n_cancels),
                  len(acks) >= 5 and len(discards) >= 5)

        run_phase("cancel", cancel_phase)
        phase("setup")
        ctx = pull_ctx.get("ctx")
        if ctx is not None:
            try:
                ctx["ensure_idle"]()
                FoamApp.closeDocument(ctx["doc"].Name)
            except Exception:  # noqa: BLE001
                pass
            settle(400)

        # ------------------------------------------------------------ scale
        def scale():
            from pivy import coin
            from Gui import autosave
            directory = Path(env("FOAMCAD_Q20_DIR", str(q20.default_dir())))
            rows = {}
            largest = None
            for total, mode in sizes:
                path = q20.fixture_path(total, mode, directory)
                key = "%d.%s" % (total, mode)
                row = rows[key] = {"path": str(path)}
                if not path.is_file():
                    phase("setup")
                    log("[INFO] fixture %s missing; generating (setup, not measured)" % path.name)
                    t0 = time.perf_counter()
                    q20.write_fixtures(total, directory)
                    row["generated_s"] = round(time.perf_counter() - t0, 1)
                if not path.is_file():
                    row["error"] = "fixture could not be generated"
                    continue
                row["bytes"] = path.stat().st_size
                phase("load:" + key)
                settle(300)
                row["memory_before"] = q20.process_memory_mb()
                t0 = time.perf_counter()
                opened = FoamApp.openDocument(str(path))
                FoamApp.setActiveDocument(opened.Name)
                row["open_call_ms"] = round(ms_since(t0), 1)
                gdoc = FoamGui.getDocument(opened.Name)
                view = gdoc.ActiveView
                FoamGui.SendMsgToActiveView("ViewFit")
                view.viewIsometric()
                samples_t = []
                deadline = time.perf_counter() + float(env("FOAMCAD_W3B_SETTLE_S", "180"))
                while time.perf_counter() < deadline:
                    action = coin.SoGetPrimitiveCountAction()
                    action.apply(view.getSceneGraph())
                    samples_t.append((int(action.getTriangleCount()), int(action.getLineCount())))
                    if len(samples_t) >= 4 and len(set(samples_t[-4:])) == 1:
                        break
                    settle(250)
                ready_ms = ms_since(t0)
                settled = len(samples_t) >= 4 and len(set(samples_t[-4:])) == 1
                row.update(ready_ms=round(ready_ms, 1), settled=settled, coin_triangles=samples_t[-1][0],
                           coin_lines=samples_t[-1][1], memory_open=q20.process_memory_mb())
                settle(300)
                budget_id = {"1000.exact": "scale.1000.exact", "1000.lightweight": "scale.1000.light",
                             "10000.lightweight": "scale.10000.light"}.get(key)
                if budget_id:
                    rec.add(budget_id, [ready_ms], route="FoamApp.openDocument + ViewFit until the Coin triangle count "
                            "holds still for 4 samples 250 ms apart (resolution about 1 s); no progress/cancel UI driven",
                            settled=settled, open_call_ms=row["open_call_ms"], triangles=samples_t[-1][0])
                check("%s opened and scene settled=%s in %.1f s (%d Coin triangles)" % (
                    key, settled, ready_ms / 1000.0, samples_t[-1][0]), samples_t[-1][0] > 0)

                # frames
                phase("scale-frame")
                canv = canvas_widget()
                times, triangles, lines = orbit(view, canv, 24)
                row["frame_ms"] = {"median": round(statistics.median(times), 2), "p95": round(bh.percentile(times, 0.95), 2),
                                   "p99": round(bh.percentile(times, 0.99), 2), "max": round(max(times), 2), "n": len(times)}
                if (total, mode) == max(sizes, key=lambda s: (s[0], s[1] == "lightweight")):
                    largest = key
                    rec.add("frame.large.p95", times, route="camera rotation + repaint on the %s fixture" % key,
                            triangles=triangles, fixture=key)

                # selection with real clicks at pick points found by a grid scan
                phase("scale-click")
                ratio = canv.devicePixelRatioF()
                height = view.getSize()[1]
                points = []
                for gy in range(1, 14):
                    for gx in range(1, 20):
                        qp = QtCore.QPoint(int(canv.width() * gx / 20.0), int(canv.height() * gy / 14.0))
                        info = view.getObjectInfo((int(qp.x() * ratio), int(height - qp.y() * ratio - 1)), 4.0)
                        if info:
                            points.append(qp)
                clicks, unsel = [], 0
                step = max(1, len(points) // 24)
                for qp in points[::step][:24]:
                    FoamGui.Selection.clearSelection()
                    settle(80)
                    t0 = time.perf_counter()
                    QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
                    app.processEvents()
                    got = bool(FoamGui.Selection.getSelectionEx())
                    waited = 0
                    while not got and waited < 2000:
                        app.processEvents()
                        time.sleep(0.002)
                        waited = ms_since(t0)
                        got = bool(FoamGui.Selection.getSelectionEx())
                    clicks.append(ms_since(t0))
                    unsel += int(not got)
                FoamGui.Selection.clearSelection()
                row["hit_points_found"] = len(points)
                row["click_ms"] = {"median": round(statistics.median(clicks), 1) if clicks else None,
                                   "p95": round(bh.percentile(clicks, 0.95), 1) if clicks else None,
                                   "n": len(clicks), "unselected": unsel}
                select_id = SELECT_BUDGETS.get(key)
                if select_id and key != "10000.lightweight":  # BUG-4454: BUG-1673's 2000-body click p95
                    rec.add(select_id, clicks, route="QTest.mouseClick on pick points found by a grid scan of the "
                            "loaded %s fixture, selection cleared before each click" % key, unselected=unsel,
                            hit_points=len(points))
                if key == "10000.lightweight":
                    rec.add("scale.10000.select", clicks, route="QTest.mouseClick on pick points found by a grid scan "
                            "of the loaded 10k lightweight assembly", unselected=unsel, hit_points=len(points))
                    rec.add("scale.10000.memory", [row["memory_open"]["working_set_mb"] or 0.0], unit_note="working set MB "
                            "after open; no numeric 'bounded' limit in the plan", baseline_mb=row["memory_before"],
                            peak=row["memory_open"])

                # autosave main-thread cost on the large document
                phase("scale-autosave")
                tracker = autosave._TRACKER[0]
                if tracker is not None:
                    tracker.mark_changed(opened)
                autosave._LAST.pop(opened.Name, None)
                t0 = time.perf_counter()
                started = autosave.checkpoint_modified_documents()
                dt = ms_since(t0)
                row["autosave_main_thread_ms"] = round(dt, 1)
                row["autosave_started"] = started
                if started:
                    rec.add("autosave.main_thread.large", [dt], route="checkpoint_modified_documents() on the %s fixture "
                            "(max over fixtures)" % key)
                settle(1500)

                # close and look at memory
                phase("close:" + key)
                t0 = time.perf_counter()
                FoamApp.closeDocument(opened.Name)
                settle(500)
                row["close_ms"] = round(ms_since(t0), 1)
                settle(1500)
                row["memory_after_close"] = q20.process_memory_mb()
                extras["scale"] = rows
                save_partial()
            extras["scale"] = rows
            if largest:
                extras["scale_largest"] = largest
            rec.not_measured("scale.progress_cancel", "this scale slice calls FoamApp.openDocument without driving cancel; "
                             "native interruption and real Esc/Cancel are measured separately by w3_pending_cancel_gui_check")

        run_phase("scale", scale)
    except Exception:
        traceback.print_exc()
        check("budget harness completes without exception", False)
    finally:
        try:
            if fx is not None:
                fx.close()
            for name in cleanup_docs:
                if name in FoamApp.listDocuments():
                    FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------------- stalls, record
    phase("done")
    stalls_summary = monitor.summary()
    events = list(monitor.events)
    if monitor_owned:
        stall_monitor.stop()
    routine_events = [e for e in events if e["blocked_ms"] > 250.0 and e["label"] in ROUTINE]
    other_events = [e for e in events if e["blocked_ms"] > 250.0 and e["label"] not in ROUTINE]
    rec.add("stall.routine", [float(len(routine_events))],
            route="Gui.stall_monitor heartbeat (20 ms) for the whole session; routine phases: %s" % sorted(ROUTINE),
            events=[{k: e[k] for k in ("blocked_ms", "label", "at_s")} | {"stack": e["stack"][-600:]}
                    for e in routine_events])
    extras["stall_events_over_250ms_not_routine"] = [{k: e[k] for k in ("blocked_ms", "label", "at_s")} | {"stack": e["stack"][-600:]}
                                                      for e in other_events]
    extras["stall_summary"] = stalls_summary
    extras["phases"] = phases_done
    extras["phase_errors"] = phase_notes
    evidence = extras.get("render_gpu_evidence", {})
    environment = bh.capture_environment(gl_renderer_text, locals().get("environment_screen"),
                                         evidence.get("attribution"))
    environment["cpu_load_percent_after"] = bh.cpu_load_percent(1.0)
    environment["script_pid"] = os.getpid()
    (out_dir / ("partial-%s.json" % tag)).write_text(json.dumps(rec.to_state()), encoding="utf-8")
    record = rec.record(environment)
    (out_dir / ("budget-record-%s.json" % tag)).write_text(json.dumps(record, indent=1), encoding="utf-8")
    (out_dir / ("budget-record-%s.md" % tag)).write_text(bh.render_markdown(record), encoding="utf-8")
    for key, row in record["metrics"].items():
        log("[INFO] budget %-30s %-12s value=%s limit=%s n=%d" % (key, row["verdict"], row["value"], row["limit"], row["n"]))
    check("every budget metric has a verdict row (%d)" % len(record["metrics"]), len(record["metrics"]) == len(bh.BUDGETS))
    measured = [k for k, r in record["metrics"].items() if r["n"] > 0]
    if not skip:
        check("at least 12 metrics produced samples (%d)" % len(measured), len(measured) >= 12)
    else:
        log("[INFO] %d metrics produced samples in this partial run (skipped phases: %s)" % (len(measured), sorted(skip)))
    log("[INFO] M4 BUDGET GATE: %s %s" % ("MET" if record["gate"]["met"] else "NOT MET", record["gate"]["counts"]))
    log("W3 BUDGET GUI: %d pass, %d fail (record: %s)" % (passed, failed, out_dir / ("budget-record-%s.json" % tag)))
    return 1 if failed else 0


# gui_evidence.py execs the script with ``__name__`` = its stem and no ``__spec__``; an importer
# (importlib, even under the stem name) gets a ``__spec__`` and must not run the measurement (BUG-2202).
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
