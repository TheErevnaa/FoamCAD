# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 M4P-B diagnostic, click-to-highlight with 2,000 bulk bodies.

Builds the same document as Test/w3b_c_latency_gui_check.py (viewport fixture + FOAMCAD_M4PB_BODIES Part::Feature
boxes, a third hidden), then runs the same click cadence (clear, settle 80 ms, QTest click, one event-queue drain)
profiling EVERY click; the slowest profiles are saved.  A split phase separates the native pick/selection (updates
off) from the repaint it triggers.  Diagnostic only; the budget check is w3b_c_latency_gui_check.py.
Environment: FOAMCAD_M4PB_OUT, FOAMCAD_M4PB_TAG, FOAMCAD_M4PB_BODIES (2000), FOAMCAD_M4PB_CLICKS (40).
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
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from viewport_fixture import Fixture

    env = os.environ.get
    out = Path(env("FOAMCAD_M4PB_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4p_b_bulk_profile_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    tag = env("FOAMCAD_M4PB_TAG", time.strftime("%H%M%S"))
    n_bodies, n_clicks = int(env("FOAMCAD_M4PB_BODIES", "2000")), int(env("FOAMCAD_M4PB_CLICKS", "40"))
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    rec = {"tag": tag, "bodies": n_bodies}

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def prof_text(profile, limit=40, sort="cumulative"):
        buf = io.StringIO()
        pstats.Stats(profile, stream=buf).strip_dirs().sort_stats(sort).print_stats(limit)
        return buf.getvalue()

    fx = Fixture(name="m4pb_bulk")
    fx.wait(600)
    canvas, faces = fx.canvas, fx.visible_faces()
    keys = sorted(faces)
    settle(1200)
    import Part
    shape = Part.makeBox(5, 5, 5)
    for i in range(n_bodies):
        o = fx.doc.addObject("Part::Feature", "Bulk%d" % i)
        o.Shape = shape
        o.Placement = FoamApp.Placement(FoamApp.Vector(200 + 8 * (i % 50), 8 * (i // 50), 0), FoamApp.Rotation())
        if i % 3 == 0:
            o.ViewObject.Visibility = False
    fx.doc.recompute()
    settle(1500)

    # timeline of the expensive Python-side events (ribbon passes, tree state rebuilds) around each click
    from Gui import native_tree_states, ribbon
    timeline = []
    clock0 = time.perf_counter()
    trigger = ribbon._REFRESH_TRIGGER[0]
    real_refresh, real_states = trigger._refresh, native_tree_states.states_for

    def timed_refresh(*a, **k):
        t1 = time.perf_counter()
        try:
            return real_refresh(*a, **k)
        finally:
            timeline.append(("ribbon", (t1 - clock0) * 1000.0, ms(t1)))

    def timed_states(*a, **k):
        t1 = time.perf_counter()
        try:
            return real_states(*a, **k)
        finally:
            timeline.append(("tree_states", (t1 - clock0) * 1000.0, ms(t1)))

    trigger._refresh = timed_refresh
    native_tree_states.states_for = timed_states
    windows = []
    samples, profiles, selections = [], [], []
    for index in range(n_clicks):
        point = faces[keys[index % len(keys)]]
        FoamGui.Selection.clearSelection()
        settle(80)
        profile = cProfile.Profile()
        t0 = time.perf_counter()
        w_start = (t0 - clock0) * 1000.0
        profile.enable()
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
        t_click = ms(t0)
        app.processEvents()
        got = bool(FoamGui.Selection.getSelectionEx())
        while not got and ms(t0) < 500:
            app.processEvents()
            time.sleep(0.002)
            got = bool(FoamGui.Selection.getSelectionEx())
        profile.disable()
        total = ms(t0)
        samples.append(total)
        windows.append((w_start, w_start + total))
        profiles.append((total, index, profile))
        selections.append(sorted((s.ObjectName, tuple(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx()))
        print("[INFO] click %d: mouseClick returned %.1f ms, drained at %.1f ms" % (index, t_click, total), flush=True)
    trigger._refresh, native_tree_states.states_for = real_refresh, real_states
    rec["timeline_in_click"] = []
    for i, (a, b) in enumerate(windows):
        inside = [(k, round(at - a, 1), round(dur, 1)) for k, at, dur in timeline if a <= at + dur and at <= b]
        rec["timeline_in_click"].append({"click": i, "ms": round(samples[i], 1), "events": inside})
    rec["ribbon_pass_ms"] = [round(d, 1) for k, _, d in timeline if k == "ribbon"]
    rec["tree_states_ms"] = [round(d, 1) for k, _, d in timeline if k == "tree_states"]
    profiles.sort(key=lambda row: -row[0])
    for total, index, profile in profiles[:3]:
        (out / ("profile-bulk-slow-%d-%s.txt" % (index, tag))).write_text(
            "click %d total %.1f ms\n" % (index, total) + prof_text(profile) + "\n=== tottime\n" + prof_text(profile, 25, "tottime"),
            encoding="utf-8")
    for total, index, profile in profiles[-1:]:
        (out / ("profile-bulk-fast-%d-%s.txt" % (index, tag))).write_text(
            "click %d total %.1f ms\n" % (index, total) + prof_text(profile), encoding="utf-8")
    rec["click_ms"] = [round(v, 1) for v in samples]
    rec["click_summary"] = {"n": len(samples), "median": round(statistics.median(samples), 1),
                            "max": round(max(samples), 1)}
    rec["selection_after_click"] = selections

    split = []
    for index in range(4):
        point = faces[keys[index % len(keys)]]
        FoamGui.Selection.clearSelection()
        settle(1500)
        t0 = time.perf_counter()
        canvas.repaint()
        idle = ms(t0)
        canvas.setUpdatesEnabled(False)
        t0 = time.perf_counter()
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
        click_only = ms(t0)
        canvas.setUpdatesEnabled(True)
        t0 = time.perf_counter()
        canvas.repaint()
        repaint = ms(t0)
        t0 = time.perf_counter()
        app.processEvents()
        split.append({"idle_repaint": round(idle, 1), "click_updates_off": round(click_only, 1),
                      "repaint_after": round(repaint, 1), "drain_after": round(ms(t0), 1)})
    rec["split"] = split
    print("[INFO] split %s" % split, flush=True)
    FoamGui.Selection.clearSelection()
    fx.close()
    (out / ("record-bulk-%s.json" % tag)).write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    print("[INFO] click summary %s" % rec["click_summary"], flush=True)
    print("[PASS] bulk profile run recorded %d clicks" % len(samples), flush=True)
    return 0


if __name__ in ("__main__", "m4p_b_bulk_profile_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
