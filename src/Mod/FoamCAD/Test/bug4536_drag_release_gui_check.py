# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4536 (live GUI): a sketch point drag ends where the pointer is released, with and without the solver thread.

    [P5_TESTDIR=<dir with live_pointer_drag_check.py>] [P5_OUT=<dir>] [P4536_REPS=3]
    python Distribution/gui_evidence.py --script Test/bug4536_drag_release_gui_check.py --skip-build-check --json <out>

On the 600-line staircase it presses the free end point, sweeps for 2 s (the threaded drag hands over to the worker),
moves to a point and lets that frame settle, then moves 3 px further and releases there at once. With the solver
thread the frame on screen still shows the point 3 px back, inside the pick radius; the release used to take that
drawn vertex instead of the cursor and committed the drag 3 px short. Snapping is switched off for the run so the
expected end is the release pixel mapped to the sketch plane. Threaded P4536_REPS times, inline once.
"""
import importlib.util
import json
import math
import os
import time
from pathlib import Path

import FoamApp
import FoamGui
import Part
import Sketcher
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest

_THIS = Path(os.environ.get("P5_TESTDIR") or Path(__file__).resolve().parent)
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


def pump_events(ms):
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.setTimerType(QtCore.Qt.PreciseTimer)
    timer.timeout.connect(loop.quit)
    timer.start(ms)
    loop.exec()


def build(doc, n):
    """The p5 check's staircase: n lines, alternating H/V, coincident joints, one length dimension."""
    sk = doc.addObject("Sketcher::SketchObject", "S%d" % n)
    x = y = 0.0
    pts = [(0.0, 0.0)]
    for i in range(n):
        step = 10.0 if i < n - 1 else 800.0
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


def one(live, mode, index):
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher").SetBool("DragSolveThread", mode != "inline")
    doc = FoamApp.newDocument("Bug4536%s%d" % (mode, index))
    sk = build(doc, 600)
    FoamGui.getDocument(doc.Name).setEdit(sk.Name)
    QtTest.QTest.qWait(800)
    view = FoamGui.activeDocument().activeView()
    view.fitAll()
    QtTest.QTest.qWait(800)
    _gv, vp = live.viewport()
    try:
        ex, ey = end_point(sk)
        start = live.to_qt(view, vp, (ex, ey, 0.0))
        ref = live.to_qt(view, vp, (ex, ey + 300.0, 0.0))
        mm_per_px = 300.0 / (start.y() - ref.y())   # screen y runs down, sketch y up
        live.send(vp, QtCore.QEvent.MouseMove, start, QtCore.Qt.NoButton)
        QtTest.QTest.qWait(150)
        live.press(vp, start)
        QtTest.QTest.qWait(100)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.0:
            off = 40.0 * math.sin(2.0 * math.pi * (time.monotonic() - t0) / 1.7)
            live.move(vp, QtCore.QPoint(start.x(), int(start.y() + off)))
            pump_events(8)
        settled = QtCore.QPoint(start.x(), start.y() - 20)
        live.move(vp, settled)
        pump_events(250)   # that frame is on screen
        target = QtCore.QPoint(start.x(), start.y() - 23)
        undo0 = len(doc.UndoNames)
        live.move(vp, target)
        live.release(vp, target)   # at once: with the solver thread the point is still drawn 3 px back
        QtTest.QTest.qWait(400)
        ax, ay = end_point(sk)
        want = ey + (start.y() - target.y()) * mm_per_px
        drawn = ey + (start.y() - settled.y()) * mm_per_px
        r = {"mode": mode, "start_y": ey, "want_y": round(want, 3), "settled_frame_y": round(drawn, 3),
             "end_y": round(ay, 3), "end_x_change": round(ax - ex, 4), "error_mm": round(ay - want, 3),
             "error_px": round((ay - want) / mm_per_px, 2), "mm_per_px": round(mm_per_px, 4),
             "undo_steps": len(doc.UndoNames) - undo0}
        print("  %s %d: want %.3f (settled frame %.3f) end %.3f error %.2f px, %.4f mm/px, undo %d" % (
            mode, index, want, drawn, ay, r["error_px"], mm_per_px, r["undo_steps"]), flush=True)
        check(abs(r["error_px"]) <= 1.0, "%s %d: the drag ends at the release pixel (error %.2f px, 3 px = the "
              "frame on screen)" % (mode, index, r["error_px"]))
        check(r["undo_steps"] == 1, "%s %d: release made one undo step (%d)" % (mode, index, r["undo_steps"]))
        return r
    finally:
        FoamGui.getDocument(doc.Name).resetEdit()
        QtTest.QTest.qWait(300)
        FoamApp.closeDocument(doc.Name)
        QtTest.QTest.qWait(300)


class RealMouse(QtCore.QObject):
    """Keeps the desktop's own pointer out of the view while the check drags. A window that opens or closes above
    makes Windows send this one a move of the real pointer, without a button: the view then releases the drag
    there (BUG-2264, a release it missed). A user's own pointer carries the button, so only this check meets it."""

    kept = 0

    def eventFilter(self, _watched, event):
        kinds = (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease)
        if event.type() in kinds and event.spontaneous():
            self.kept += 1
            return True
        return False


def main():
    out = Path(os.environ.get("P5_OUT") or ".").resolve()
    out.mkdir(parents=True, exist_ok=True)
    live = _live()
    mw = FoamGui.getMainWindow()
    mw.resize(1920, 1080)
    QtTest.QTest.qWait(400)
    sketcher = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher")
    snap = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher/Snap")
    saved_thread, saved_snap = sketcher.GetBool("DragSolveThread", True), snap.GetBool("Snap", True)
    snap.SetBool("Snap", False)
    runs = []
    real = RealMouse()
    QtCore.QCoreApplication.instance().installEventFilter(real)
    try:
        reps = int(os.environ.get("P4536_REPS", "3"))
        for i in range(reps):
            runs.append(one(live, "threaded", i))
        runs.append(one(live, "inline", reps))
    finally:
        QtCore.QCoreApplication.instance().removeEventFilter(real)
        print("  [INFO] %d events of the desktop's own pointer kept out" % real.kept, flush=True)
        sketcher.SetBool("DragSolveThread", saved_thread)
        snap.SetBool("Snap", saved_snap)
    (out / "bug4536-release.json").write_text(json.dumps(runs, indent=1), encoding="utf-8")
    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
