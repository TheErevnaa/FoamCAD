# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P5 L-C: Sketcher point drag on a large sketch, with and without the solver thread (live GUI).

    P5_SKETCH_N=600[,1200] P5_OUT=<dir> [P5_SECONDS=3]
    python Distribution/gui_evidence.py --script Test/p5_sketch_drag_gui_check.py --skip-build-check --json <out>

For each size it builds the staircase sketch of the L-B probe (n alternating horizontal/vertical lines, one length
dimension), enters edit mode, hovers and presses the free end point with real mouse events and sweeps the pointer for
P5_SECONDS (default 6: the threaded drag starts inline until the worker copy is ready, so the late half is the steady state) (a move about every 8 ms along a sine). It does that twice in the same session: with the solver thread
(DragSolveThread=true, the default) and inline (DragSolveThread=false), and records for each: fps, the p50/p95/max gap between
renders, the GUI-thread cost of one pointer event (the synchronous sendEvent) and how far the point moved.
Then it checks Esc (the point returns, no undo step) and release (the point stays moved, one undo step).

Gate G6: fps >= 30, gap p95 <= 33.3 ms, no event over 50 ms (threaded mode). Not measured here: solved-state age (no
hook reports it); the release solve is the one inline solve and its cost is the last event's `release_ms`.
"""

import importlib.util
import json
import math
import os
import tempfile
import time
from pathlib import Path

import FoamApp
import FoamGui
import Part
import Sketcher
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest

_THIS = Path(__file__).resolve().parent
_failures = []


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if not condition:
        _failures.append(text)
    return condition


def _live():
    spec = importlib.util.spec_from_file_location("p5_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RenderCounter:
    """One stamp per rendered frame: GL render actions; two closer than 4 ms (extra passes, the
    nav cube's own action) count once. `Gui.frame_sampler.FrameProbe` counts every pass and every action."""

    def __init__(self, frames):
        self.frames, self.node, self.root = frames, None, None

    def attach(self, view):
        from pivy import coin
        self.root = view.getSceneGraph()
        self.node = coin.SoCallback()
        self.node.setCallback(self._render)
        self.root.insertChild(self.node, 0)

    def detach(self):
        if self.node is not None:
            try:
                self.root.removeChild(self.node)
            except Exception:  # noqa: BLE001 - the view closed first
                pass
            self.node = None

    def _render(self, _data, action):
        from pivy import coin
        if action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
            now = time.monotonic()
            if not self.frames or now - self.frames[-1] > 0.004:
                self.frames.append(now)


def pct(values, fraction):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(fraction * (len(values) - 1))))] if values else 0.0


def stats(values):
    return {"n": len(values), "p50": round(pct(values, 0.5), 2), "p95": round(pct(values, 0.95), 2),
            "max": round(max(values), 2) if values else 0.0}


def build(doc, n):
    """The L-B probe's staircase: n lines, alternating H/V, coincident joints, one length dimension."""
    sk = doc.addObject("Sketcher::SketchObject", "S%d" % n)
    x = y = 0.0
    pts = [(0.0, 0.0)]
    for i in range(n):
        step = 10.0 if i < n - 1 else 800.0   # a long last line: its free end is far from every other point, so the press cannot pick a neighbour
        if i % 2 == 0:
            x += step
        else:
            y += step
        pts.append((x, y))
    sk.addGeometry([Part.LineSegment(V(pts[i][0], pts[i][1], 0), V(pts[i + 1][0], pts[i + 1][1], 0))
                    for i in range(n)], False)
    cons = []
    for i in range(n):
        cons.append(Sketcher.Constraint("Horizontal" if i % 2 == 0 else "Vertical", i))
        if i:
            cons.append(Sketcher.Constraint("Coincident", i - 1, 2, i, 1))
    cons.append(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    sk.addConstraint(cons)
    sk.addConstraint(Sketcher.Constraint("Distance", 0, 25.0))
    doc.recompute()
    return sk


def end_point(sk):
    p = sk.Geometry[sk.GeometryCount - 1].EndPoint
    return p.x, p.y


def signature(sk):
    out = []
    for g in sk.Geometry:
        out += [g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y]
    return out


def pump_events(ms):
    """BUG-4457: wait `ms` in a real event loop, which wakes on every posted event as the application's own loop does.
    QTest.qWait handles events in passes with sleeps between them, so a queued solver result, a scene redraw or an
    update request posted during a sleep waits for it: on ERE-3 that alone put the threaded drag's gap p95 at 34.9-36.1
    ms (inline 31.0-31.3); paced by this loop the same build gives 31.0-32.8 (inline 18.7-19.6)."""
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.setTimerType(QtCore.Qt.PreciseTimer)
    timer.timeout.connect(loop.quit)
    timer.start(ms)
    loop.exec()


def drag_phase(live, view, vp, sk, frames, seconds, label):
    """Hover, press, sweep, release. Returns the measured numbers."""
    n = sk.GeometryCount
    ex, ey = end_point(sk)
    sig_before = signature(sk)
    start = live.to_qt(view, vp, (ex, ey, 0.0))
    live.send(vp, live.QtCore.QEvent.MouseMove, start, live.QtCore.Qt.NoButton)
    QtTest.QTest.qWait(150)
    live.press(vp, start)
    QtTest.QTest.qWait(100)
    event_ms, iter_ms = [], []
    amplitude = 60.0
    t0 = time.monotonic()
    frames_before = len(frames)
    while True:
        now = time.monotonic()
        if now - t0 >= seconds:
            break
        offset = amplitude * math.sin(2.0 * math.pi * (now - t0) / 1.7)
        pos = QtCore.QPoint(start.x(), int(start.y() + offset))
        began = time.perf_counter()
        live.move(vp, pos)
        event_ms.append((time.perf_counter() - began) * 1000.0)
        pump_events(8)
        iter_ms.append((time.perf_counter() - began) * 1000.0)
    t1 = time.monotonic()
    window = [f for f in frames[frames_before:] if t0 <= f <= t1]
    gaps = [(b - a) * 1000.0 for a, b in zip(window, window[1:])]
    began = time.perf_counter()
    live.release(vp, QtCore.QPoint(start.x(), int(start.y() + amplitude * math.sin(2.0 * math.pi * seconds / 1.7))))
    release_ms = (time.perf_counter() - began) * 1000.0
    QtTest.QTest.qWait(400)
    after = end_point(sk)
    result = {"label": label, "n": n, "frames": len(window), "fps": round(len(window) / max(t1 - t0, 1e-9), 1),
              "gap_ms": stats(gaps), "event_ms": stats(event_ms), "event_ms_late_half": stats(event_ms[len(event_ms) // 2:]), "iteration_ms": stats(iter_ms),
              "release_ms": round(release_ms, 1), "moved": [round(after[0] - ex, 3), round(after[1] - ey, 3)],
              "max_geometry_change": round(max(abs(a - b) for a, b in zip(signature(sk), sig_before)), 3)}
    print("  %s: %.1f fps, gap p95 %.1f max %.1f ms, event p50 %.1f p95 %.1f max %.1f ms, release %.0f ms, moved %s" % (
        label, result["fps"], result["gap_ms"]["p95"], result["gap_ms"]["max"], result["event_ms"]["p50"],
        result["event_ms"]["p95"], result["event_ms"]["max"], release_ms, result["moved"]), flush=True)
    return result


def main():
    sizes = [int(v) for v in os.environ.get("P5_SKETCH_N", "600").split(",")]
    out = Path(os.environ.get("P5_OUT") or tempfile.mkdtemp()).resolve()
    out.mkdir(parents=True, exist_ok=True)
    seconds = float(os.environ.get("P5_SECONDS", "6"))
    live = _live()
    mw = FoamGui.getMainWindow()
    mw.resize(1920, 1080)
    QtTest.QTest.qWait(400)
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher")
    saved = prefs.GetBool("DragSolveThread", True)
    record = {"cpu_count": os.cpu_count(), "runs": []}
    try:
        for n in sizes:
            for mode in ("threaded", "inline", "esc"):   # a fresh sketch per drag: a second press in one edit session does not pick again
                prefs.SetBool("DragSolveThread", mode != "inline")
                doc = FoamApp.newDocument("P5SketchDrag%d%s" % (n, mode))
                t0 = time.perf_counter()
                sk = build(doc, n)
                print("  built %d lines in %.1f s, DoF %s" % (n, time.perf_counter() - t0, sk.solve()), flush=True)
                FoamGui.getDocument(doc.Name).setEdit(sk.Name)
                QtTest.QTest.qWait(800)
                view = FoamGui.activeDocument().activeView()
                view.fitAll()
                QtTest.QTest.qWait(800)
                _gv, vp = live.viewport()
                if not check(vp is not None, "%d %s: 3D viewport is available in sketch edit" % (n, mode)):
                    return 1
                frames = []
                probe = RenderCounter(frames)
                probe.attach(view)
                try:
                    if mode != "esc":
                        undo_before = len(doc.UndoNames)
                        result = drag_phase(live, view, vp, sk, frames, seconds, "%d lines %s" % (n, mode))
                        result["undo_steps"] = len(doc.UndoNames) - undo_before
                        record["runs"].append(result)
                        check(result["max_geometry_change"] > 1e-3,
                              "%s: the drag changed the geometry (end point %s, largest change %s)"
                              % (result["label"], result["moved"], result["max_geometry_change"]))
                        check(result["undo_steps"] == 1, "%s: release made one undo step (%d)"
                              % (result["label"], result["undo_steps"]))
                        if mode == "threaded":
                            check(result["fps"] >= 30.0, "%s: G6 fps >= 30 (%.1f)" % (result["label"], result["fps"]))
                            check(result["gap_ms"]["p95"] <= 33.3, "%s: G6 gap p95 <= 33.3 ms (%.1f)"
                                  % (result["label"], result["gap_ms"]["p95"]))
                            check(result["event_ms"]["max"] <= 50.0, "%s: G6 no pointer event over 50 ms (max %.1f)"
                                  % (result["label"], result["event_ms"]["max"]))
                    else:   # Esc mid-drag: the point returns and no undo step is made
                        before, sig_before = end_point(sk), signature(sk)
                        undo_before = len(doc.UndoNames)
                        start = live.to_qt(view, vp, (before[0], before[1], 0.0))
                        live.send(vp, QtCore.QEvent.MouseMove, start, QtCore.Qt.NoButton)
                        QtTest.QTest.qWait(150)
                        live.press(vp, start)
                        QtTest.QTest.qWait(100)
                        for step in range(1, 12):
                            live.move(vp, QtCore.QPoint(start.x(), start.y() + 4 * step))
                            QtTest.QTest.qWait(30)
                        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
                        QtTest.QTest.qWait(200)
                        live.release(vp, QtCore.QPoint(start.x(), start.y() + 44))
                        QtTest.QTest.qWait(400)
                        change = max(abs(a - b) for a, b in zip(signature(sk), sig_before))
                        check(change < 1e-6, "%d: Esc mid-drag left the geometry as it was (largest change %s)" % (n, change))
                        check(len(doc.UndoNames) == undo_before, "%d: Esc mid-drag made no undo step" % n)
                finally:
                    probe.detach()
                    FoamGui.getDocument(doc.Name).resetEdit()
                    QtTest.QTest.qWait(300)
                    FoamApp.closeDocument(doc.Name)
                    QtTest.QTest.qWait(300)
    finally:
        prefs.SetBool("DragSolveThread", saved)
    (out / "sketch-drag.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
