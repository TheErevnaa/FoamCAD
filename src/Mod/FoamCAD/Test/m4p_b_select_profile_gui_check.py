# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 M4P-B diagnostic, selection cost at 10,000 occurrences.

Opens the q20 10k lightweight fixture, finds pick points by a grid scan (as w3_budget_gui_check does), then times
a real QTest click, the raw pick, a scripted addSelection and clearSelection, and profiles individual clicks.
Environment: FOAMCAD_M4PB_OUT (record folder), FOAMCAD_M4PB_SIZE (10000), FOAMCAD_M4PB_CLICKS (12),
FOAMCAD_M4PB_MODE (lightweight), FOAMCAD_M4PB_TAG, FOAMCAD_M4PB_PROFILE_EVERY (4, 0 = never).
Diagnostic only: asserts nothing about budgets.
"""
import cProfile
import io
import json
import os
import tempfile
import pstats
import statistics
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test"), str(module / "Distribution")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import q20_scale_fixture as q20

    env = os.environ.get
    out = Path(env("FOAMCAD_M4PB_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4p_b_select_profile_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    tag = env("FOAMCAD_M4PB_TAG", time.strftime("%H%M%S"))
    size, mode = int(env("FOAMCAD_M4PB_SIZE", "10000")), env("FOAMCAD_M4PB_MODE", "lightweight")
    n_clicks = int(env("FOAMCAD_M4PB_CLICKS", "12"))
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    Q = QtCore.Qt
    rec = {"tag": tag, "size": size, "mode": mode}

    def log(line):
        print(line, flush=True)
        try:
            with open(out / ("progress-%s.log" % tag), "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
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

    def prof_text(profile, limit=45, sort="cumulative"):
        buf = io.StringIO()
        pstats.Stats(profile, stream=buf).strip_dirs().sort_stats(sort).print_stats(limit)
        return buf.getvalue()

    path = q20.fixture_path(size, mode, Path(env("FOAMCAD_Q20_DIR", str(q20.default_dir()))))
    t0 = time.perf_counter()
    doc = FoamApp.openDocument(str(path))
    FoamApp.setActiveDocument(doc.Name)
    gdoc = FoamGui.getDocument(doc.Name)
    view = gdoc.ActiveView
    FoamGui.SendMsgToActiveView("ViewFit")
    view.viewIsometric()
    settle(400)
    from pivy import coin
    last, same, deadline = None, 0, time.perf_counter() + 240
    while time.perf_counter() < deadline and same < 4:
        action = coin.SoGetPrimitiveCountAction()
        action.apply(view.getSceneGraph())
        cur = (int(action.getTriangleCount()), int(action.getLineCount()))
        same = same + 1 if cur == last else 0
        last = cur
        settle(250)
    rec["open_settle_s"] = round(time.perf_counter() - t0, 1)
    log("[INFO] opened %s settled in %.1f s" % (path.name, rec["open_settle_s"]))
    settle(500)

    canv = canvas_widget()
    ratio = canv.devicePixelRatioF()
    height = view.getSize()[1]
    points, infos, pick_ms = [], [], []
    t0 = time.perf_counter()
    for gy in range(1, 14):
        for gx in range(1, 20):
            qp = QtCore.QPoint(int(canv.width() * gx / 20.0), int(canv.height() * gy / 14.0))
            t1 = time.perf_counter()
            info = view.getObjectInfo((int(qp.x() * ratio), int(height - qp.y() * ratio - 1)), 4.0)
            pick_ms.append(ms(t1))
            if info:
                points.append(qp)
                infos.append(info)
    rec["grid_scan_ms"] = round(ms(t0), 1)
    rec["pick_ms"] = {"median": round(statistics.median(pick_ms), 1), "max": round(max(pick_ms), 1), "n": len(pick_ms)}
    rec["hit_points"] = len(points)
    log("[INFO] grid scan %d points, %d hits, getObjectInfo median %.1f max %.1f ms"
        % (len(pick_ms), len(points), rec["pick_ms"]["median"], rec["pick_ms"]["max"]))
    if infos:
        log("[INFO] first hit info %s" % ({k: infos[0][k] for k in ("Object", "SubName") if k in infos[0]},))

    add_ms, clear_ms = [], []
    for info in infos[:6]:
        FoamGui.Selection.clearSelection()
        settle(100)
        t1 = time.perf_counter()
        FoamGui.Selection.addSelection(info["Document"], info["Object"], info.get("SubName", ""))
        app.processEvents()
        add_ms.append(ms(t1))
        t1 = time.perf_counter()
        FoamGui.Selection.clearSelection()
        clear_ms.append(ms(t1))
        settle(100)
    rec["scripted_add_ms"] = [round(v, 1) for v in add_ms]
    rec["scripted_clear_ms"] = [round(v, 1) for v in clear_ms]
    log("[INFO] scripted addSelection+drain ms %s; clearSelection ms %s" % (rec["scripted_add_ms"], rec["scripted_clear_ms"]))

    # the ray pick the handle-event action runs on every mouse event: how many hits, apply vs destroy cost
    raypick = []
    for qp in points[::max(1, len(points) // 6)][:6]:
        act = coin.SoRayPickAction(coin.SbViewportRegion(int(canv.width() * ratio), int(canv.height() * ratio)))
        act.setPoint(coin.SbVec2s(int(qp.x() * ratio), int(height - qp.y() * ratio - 1)))
        act.setRadius(4.0)
        act.setPickAll(True)
        t1 = time.perf_counter()
        act.apply(view.getSceneGraph())
        t_apply = ms(t1)
        n_hits = act.getPickedPointList().getLength()
        t1 = time.perf_counter()
        act.reset()
        raypick.append({"hits": n_hits, "apply_ms": round(t_apply, 1), "reset_ms": round(ms(t1), 1)})
    rec["raypick_all"] = raypick
    log("[INFO] ray pick (pickAll) %s" % raypick)
    infos_all = []
    for qp in points[::max(1, len(points) // 6)][:6]:
        t1 = time.perf_counter()
        got_all = view.getObjectsInfo((int(qp.x() * ratio), int(height - qp.y() * ratio - 1))) or []
        infos_all.append({"objects": len(got_all), "ms": round(ms(t1), 1)})
    rec["getObjectsInfo"] = infos_all
    log("[INFO] getObjectsInfo %s" % infos_all)

    # which mouse event pays: move (preselection pick), press, release (selection pick), each alone
    events = []
    for qp in points[::max(1, len(points) // 5)][:5]:
        FoamGui.Selection.clearSelection()
        settle(1500)
        canv.setUpdatesEnabled(False)
        row = {}
        for name, fn in (("move", lambda: QtTest.QTest.mouseMove(canv, qp)),
                         ("press", lambda: QtTest.QTest.mousePress(canv, Q.LeftButton, Q.NoModifier, qp)),
                         ("release", lambda: QtTest.QTest.mouseRelease(canv, Q.LeftButton, Q.NoModifier, qp)),
                         ("move2", lambda: QtTest.QTest.mouseMove(canv, qp + QtCore.QPoint(3, 0)))):
            t1 = time.perf_counter()
            fn()
            row[name] = round(ms(t1), 1)
        canv.setUpdatesEnabled(True)
        row["selected"] = bool(FoamGui.Selection.getSelectionEx())
        events.append(row)
        settle(800)
    if env("FOAMCAD_M4PB_SAMPLE_MOVE", "0") == "1":  # native samples of the slow move after a selection
        import subprocess
        go = out / ("sampler-go-%s" % tag)
        sample_file = out / ("native-move-samples-%s.txt" % tag)
        proc = subprocess.Popen([os.path.join(sys.exec_prefix, "python.exe"), "-I", str(out / "native_sampler.py"),
                                 str(os.getpid()), str(go), str(sample_file)])
        settle(1500)
        move_ms = []
        for qp in points[::max(1, len(points) // 4)][:4]:
            FoamGui.Selection.clearSelection()
            settle(1000)
            canv.setUpdatesEnabled(False)
            QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
            go.write_text("go")
            t1 = time.perf_counter()
            QtTest.QTest.mouseMove(canv, qp + QtCore.QPoint(3, 0))
            move_ms.append(round(ms(t1), 1))
            go.unlink()
            canv.setUpdatesEnabled(True)
            settle(500)
        proc.terminate()
        rec["sampled_move_ms"] = move_ms
        log("[INFO] sampled moves ms %s" % move_ms)
    rec["events_ms"] = events
    log("[INFO] mouse events ms %s" % events)
    FoamGui.Selection.clearSelection()
    settle(800)

    # Qt event trace on the canvas during a click: input events and repaints with timestamps
    wanted = {QtCore.QEvent.Paint: "Paint", QtCore.QEvent.UpdateRequest: "UpdateRequest",
              QtCore.QEvent.MouseMove: "MouseMove", QtCore.QEvent.MouseButtonPress: "Press",
              QtCore.QEvent.MouseButtonRelease: "Release", QtCore.QEvent.Timer: "Timer"}
    trace = []

    class Tracer(QtCore.QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            name = wanted.get(event.type())
            if name:
                trace.append((time.perf_counter(), name, obj.metaObject().className()))
            return False

    tracer = Tracer(canv)
    canv.installEventFilter(tracer)
    traces = []
    for qp in points[::max(1, len(points) // 5)][:5]:
        FoamGui.Selection.clearSelection()
        settle(1500)
        trace.clear()
        t0 = time.perf_counter()
        QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
        t_click = ms(t0)
        app.processEvents()
        t_total = ms(t0)
        events_ = [(n, c, round((at - t0) * 1000, 1)) for at, n, c in trace if n != "Timer"]
        traces.append({"mouseClick_ms": round(t_click, 1), "drained_ms": round(t_total, 1), "events": events_})
    canv.removeEventFilter(tracer)
    rec["event_trace"] = traces
    log("[INFO] event trace %s" % traces)
    FoamGui.Selection.clearSelection()
    settle(800)

    clicks, unsel, sel_after = [], 0, []
    step = max(1, len(points) // max(1, n_clicks))
    prof_every = int(env("FOAMCAD_M4PB_PROFILE_EVERY", "4"))
    for i, qp in enumerate(points[::step][:n_clicks]):
        FoamGui.Selection.clearSelection()
        settle(120)
        profile = cProfile.Profile() if prof_every and i % prof_every == 1 else None
        t0 = time.perf_counter()
        if profile:
            profile.enable()
        QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
        t_click = ms(t0)
        app.processEvents()
        got = bool(FoamGui.Selection.getSelectionEx())
        waited = 0
        while not got and waited < 5000:
            app.processEvents()
            time.sleep(0.002)
            waited = ms(t0)
            got = bool(FoamGui.Selection.getSelectionEx())
        if profile:
            profile.disable()
        total = ms(t0)
        clicks.append(total)
        unsel += int(not got)
        sel_after.append([(s.ObjectName, tuple(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx()])
        log("[INFO] click %d: mouseClick returned %.1f ms, selection visible at %.1f ms" % (i, t_click, total))
        if profile:
            text = prof_text(profile) + "\n=== tottime\n" + prof_text(profile, 30, "tottime")
            (out / ("profile-click-%s-%d-%s.txt" % (size, i, tag))).write_text(text, encoding="utf-8")
    # native stack samples of the GUI process while clicks run (external sampler: reads nothing of our Python state)
    if env("FOAMCAD_M4PB_SAMPLE", "0") == "1":
        import subprocess
        go = out / ("sampler-go-%s" % tag)
        sample_file = out / ("native-samples-%s.txt" % tag)
        python = os.path.join(sys.exec_prefix, "python.exe")
        proc = subprocess.Popen([python, "-I", str(out / "native_sampler.py"), str(os.getpid()), str(go), str(sample_file)])
        settle(1500)
        sample_clicks = []
        for qp in points[::step][:int(env("FOAMCAD_M4PB_SAMPLE_CLICKS", "6"))]:
            FoamGui.Selection.clearSelection()
            settle(1500)
            go.write_text("go")
            t0 = time.perf_counter()
            QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
            app.processEvents()
            sample_clicks.append(ms(t0))
            go.unlink()
            settle(300)
        proc.terminate()
        rec["sampled_click_ms"] = [round(v, 1) for v in sample_clicks]
        log("[INFO] sampled clicks ms %s" % rec["sampled_click_ms"])
    # split a click into native pick+selection (updates off), the repaint it triggers, and an idle repaint
    split = []
    for qp in points[::step][:4]:
        FoamGui.Selection.clearSelection()
        settle(1500)  # the ribbon's passes for the clear are over
        t0 = time.perf_counter()
        canv.repaint()
        idle = ms(t0)
        canv.setUpdatesEnabled(False)
        t0 = time.perf_counter()
        QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
        click_only = ms(t0)
        selected = bool(FoamGui.Selection.getSelectionEx())
        canv.setUpdatesEnabled(True)
        t0 = time.perf_counter()
        canv.repaint()
        repaint = ms(t0)
        t0 = time.perf_counter()
        app.processEvents()
        drain = ms(t0)
        split.append({"idle_repaint": round(idle, 1), "click_updates_off": round(click_only, 1), "selected": selected,
                      "repaint_after": round(repaint, 1), "drain_after": round(drain, 1)})
    rec["split"] = split
    log("[INFO] split %s" % split)
    FoamGui.Selection.clearSelection()
    rec["click_ms"] = [round(v, 1) for v in clicks]
    rec["click_summary"] = {"n": len(clicks), "median": round(statistics.median(clicks), 1) if clicks else None,
                            "max": round(max(clicks), 1) if clicks else None, "unselected": unsel}
    rec["selection_after_click"] = sel_after
    log("[INFO] click summary %s" % rec["click_summary"])
    FoamGui.Selection.clearSelection()
    FoamApp.closeDocument(doc.Name)
    (out / ("record-%s.json" % tag)).write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    log("M4PB SELECT PROFILE: done, %d clicks" % len(clicks))
    print("[PASS] profile run recorded %d clicks, %d without a selection" % (len(clicks), unsel), flush=True)
    return 0 if clicks else 1


if __name__ in ("__main__", "m4p_b_select_profile_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
