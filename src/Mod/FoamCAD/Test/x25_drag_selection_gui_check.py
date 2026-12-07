# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X25: BUG-2241 (sketch drag Esc and release) and BUG-3300 (selection lookup scaling), live GUI.

    python Distribution/gui_evidence.py --script Test/x25_drag_selection_gui_check.py --skip-build-check --json <out>
    X25_SKETCH_N=600 (lines in the staircase sketch)

BUG-2241, on the P5 staircase sketch (threaded drag, the default):
  - Esc while the left button is still down puts the geometry back exactly and makes no undo step; the release that
    follows changes nothing;
  - a plain drag commits one undo step and the release (the synchronous mouse-release event) takes <= 50 ms.
BUG-3300: n edges of one polyline are selected one native add at a time, for n = 200 and 800; then each selected
edge is looked up once (Selection.isSelected, NoResolve and OldStyleElement). The per-lookup cost at 800 must stay
within 2x of the cost at 200 (a list scan would be ~4x). The add bursts are timed and printed for the record only:
selection observers outside checkSelection also run per add.
"""

import importlib.util
import os
import time
from pathlib import Path

import FoamApp
import FoamGui
import Part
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


def _load(name, file_name):
    spec = importlib.util.spec_from_file_location(name, str(_THIS / file_name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sketch_session(p5, live, n, body):
    doc = FoamApp.newDocument("X25Drag%d" % n)
    try:
        sk = p5.build(doc, n)
        FoamGui.getDocument(doc.Name).setEdit(sk.Name)
        QtTest.QTest.qWait(800)
        view = FoamGui.activeDocument().activeView()
        view.fitAll()
        QtTest.QTest.qWait(800)
        _gv, vp = live.viewport()
        if check(vp is not None, "%d lines: 3D viewport is available in sketch edit" % n):
            body(doc, sk, view, vp)
    finally:
        FoamGui.getDocument(doc.Name).resetEdit()
        QtTest.QTest.qWait(300)
        FoamApp.closeDocument(doc.Name)
        QtTest.QTest.qWait(300)


def _grab(p5, live, sk, view, vp):
    ex, ey = p5.end_point(sk)
    start = live.to_qt(view, vp, (ex, ey, 0.0))
    live.send(vp, QtCore.QEvent.MouseMove, start, QtCore.Qt.NoButton)
    QtTest.QTest.qWait(150)
    live.press(vp, start)
    QtTest.QTest.qWait(100)
    for step in range(1, 12):
        live.move(vp, QtCore.QPoint(start.x(), start.y() + 4 * step))
        QtTest.QTest.qWait(30)
    QtTest.QTest.qWait(300)  # the worker's answer to the last target is on screen
    return start


def drag_checks(p5, live, n):
    def esc(doc, sk, view, vp):
        before, undo_before = p5.signature(sk), len(doc.UndoNames)
        start = _grab(p5, live, sk, view, vp)
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
        QtTest.QTest.qWait(200)
        change = max(abs(a - b) for a, b in zip(p5.signature(sk), before))
        check(change < 1e-6, "%d: Esc mid-drag (button still down) restores the geometry (largest change %g)"
              % (n, change))
        live.release(vp, QtCore.QPoint(start.x(), start.y() + 44))
        QtTest.QTest.qWait(400)
        change = max(abs(a - b) for a, b in zip(p5.signature(sk), before))
        check(change < 1e-6, "%d: the release after Esc changes nothing (largest change %g)" % (n, change))
        check(len(doc.UndoNames) == undo_before, "%d: Esc mid-drag makes no undo step (%d new)"
              % (n, len(doc.UndoNames) - undo_before))

    def release(doc, sk, view, vp):
        before, undo_before = p5.signature(sk), len(doc.UndoNames)
        start = _grab(p5, live, sk, view, vp)
        began = time.perf_counter()
        live.release(vp, QtCore.QPoint(start.x(), start.y() + 44))
        release_ms = (time.perf_counter() - began) * 1000.0
        QtTest.QTest.qWait(400)
        change = max(abs(a - b) for a, b in zip(p5.signature(sk), before))
        check(change > 1e-3, "%d: the drag moved the geometry (largest change %g)" % (n, change))
        check(len(doc.UndoNames) - undo_before == 1, "%d: the release made one undo step (%d)"
              % (n, len(doc.UndoNames) - undo_before))
        check(sk.solve() == 0, "%d: the committed sketch solves cleanly" % n)
        check(release_ms <= 50.0, "%d: release takes <= 50 ms (%.1f ms)" % (n, release_ms))

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher")
    saved = prefs.GetBool("DragSolveThread", True)
    prefs.SetBool("DragSolveThread", True)
    try:
        _sketch_session(p5, live, n, esc)  # a fresh sketch per drag: a second press in one session does not pick
        _sketch_session(p5, live, n, release)
    finally:
        prefs.SetBool("DragSolveThread", saved)


def selection_checks():
    doc = FoamApp.newDocument("X25Selection")
    try:
        sizes = (200, 800)
        wire = doc.addObject("Part::Feature", "Polyline")
        wire.Shape = Part.makePolygon([V(i, (i % 2) * 3.0, 0) for i in range(max(sizes) + 1)])
        doc.recompute()
        QtTest.QTest.qWait(300)
        per_lookup = {}
        for n in sizes:
            FoamGui.Selection.clearSelection()
            names = ["Edge%d" % (i + 1) for i in range(n)]
            began = time.perf_counter()
            for name in names:
                FoamGui.Selection.addSelection(wire, name)
            add_ms = (time.perf_counter() - began) * 1000.0
            QtTest.QTest.qWait(200)
            held = FoamGui.Selection.getSelectionEx("", 0)
            check(held and len(held[0].SubElementNames) == n, "selection holds the %d added edges" % n)
            began = time.perf_counter()
            found = sum(1 for name in names if FoamGui.Selection.isSelected(wire, name, 0))
            found += sum(1 for name in names if FoamGui.Selection.isSelected(wire, name, 1))
            per_lookup[n] = (time.perf_counter() - began) * 1e6 / (2 * n)
            check(found == 2 * n, "%d: every added edge is found selected (%d of %d)" % (n, found, 2 * n))
            print("  %d native adds: %.0f ms (%.2f ms per add), lookup %.1f us" % (n, add_ms, add_ms / n,
                                                                                 per_lookup[n]), flush=True)
        FoamGui.Selection.clearSelection()
        ratio = per_lookup[sizes[1]] / max(per_lookup[sizes[0]], 1e-9)
        check(ratio <= 2.0, "selection lookup does not grow with the selection (%d vs %d: x%.2f)"
              % (sizes[1], sizes[0], ratio))
    finally:
        FoamApp.closeDocument(doc.Name)
        QtTest.QTest.qWait(300)


def main():
    n = int(os.environ.get("X25_SKETCH_N", "600"))
    p5 = _load("x25_p5_sketch_drag", "p5_sketch_drag_gui_check.py")
    live = _load("x25_live_pointer", "live_pointer_drag_check.py")
    mw = FoamGui.getMainWindow()
    mw.resize(1920, 1080)
    QtTest.QTest.qWait(400)
    drag_checks(p5, live, n)
    selection_checks()
    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
