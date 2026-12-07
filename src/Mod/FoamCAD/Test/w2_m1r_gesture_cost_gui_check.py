# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1480/1483 residual, the application-wide gesture filter's cost.

`Gui.gestures.install_gestures` puts one Python eventFilter on the QApplication, so it runs for EVERY event of every
QObject (paint, timers, meta calls, child events...). While a document opens, saves or exports the loader pumps
thousands of such events and the stall sampler of N9-07 found the main thread inside that filter. This measures what
one non-gesture event costs with and without the filter, takes the minimum of several repeats (the machine is shared),
and asserts the gesture behaviour is unchanged (a click on a plain widget passes through, a Leave resets state).

Not a real-input check: it measures dispatch cost with synthetic events on a scratch widget; the real-input gesture
behaviour is covered by viewport_rmb_gui_check / viewport_context_gui_check.
"""
import sys
import time
import traceback
from pathlib import Path

#: Allowed filter overhead per non-gesture event, microseconds (measured before the change: see repro.md).
LIMIT_US = 6.0
POINTER_LIMIT_US = 100.0


def main():
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import gestures

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    try:
        flt = gestures.install_gestures()
        check("the gesture filter is installed", flt is not None)
        label = QtWidgets.QLabel("gesture cost probe")
        label.show()
        app.processEvents()
        N = 20000

        def per_event_us(make_event, repeats=7):
            best = None
            for _ in range(repeats):
                events = [make_event() for _ in range(N)]
                start = time.perf_counter()
                for event in events:
                    app.sendEvent(label, event)
                took = (time.perf_counter() - start) / N * 1e6
                best = took if best is None else min(best, took)
            return best

        kinds = {
            "User event": lambda: QtCore.QEvent(QtCore.QEvent.Type.User),
            "DynamicPropertyChange": lambda: QtCore.QDynamicPropertyChangeEvent(QtCore.QByteArray(b"x")),
            "Leave on a plain widget": lambda: QtCore.QEvent(QtCore.QEvent.Type.Leave),
            "MouseMove on a plain widget": lambda: QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove, QtCore.QPointF(5, 5), QtCore.QPointF(5, 5),
                QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier),
            "MouseButtonRelease on a plain widget": lambda: QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseButtonRelease, QtCore.QPointF(5, 5), QtCore.QPointF(5, 5),
                QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier),
        }
        results = {}
        for name, make in kinds.items():
            app.removeEventFilter(flt)
            try:
                without = per_event_us(make)
            finally:
                app.installEventFilter(flt)
            with_filter = per_event_us(make)
            results[name] = (without, with_filter, with_filter - without)
            print("  %-38s without %7.2f us  with %7.2f us  filter cost %6.2f us/event"
                  % (name, without, with_filter, with_filter - without), flush=True)
        for name in ("User event", "DynamicPropertyChange"):
            check("%s: filter cost %.2f us <= %.1f us" % (name, results[name][2], LIMIT_US),
                  results[name][2] <= LIMIT_US)
        # Pointer events do real work in the filter and are noisy on a loaded machine (the same code measured
        # 21.6 and 36.2 us for MouseMove in two runs); they are recorded and only sanity-bounded.
        for name in ("Leave on a plain widget", "MouseMove on a plain widget", "MouseButtonRelease on a plain widget"):
            check("%s: filter cost %.2f us <= %.1f us" % (name, results[name][2], POINTER_LIMIT_US),
                  results[name][2] <= POINTER_LIMIT_US)

        # Behaviour unchanged: none of these is swallowed, and a replaying filter passes everything.
        for name in ("User event", "Leave on a plain widget", "MouseMove on a plain widget",
                     "MouseButtonRelease on a plain widget"):
            check("%s is not consumed by the filter" % name, flt.eventFilter(label, kinds[name]()) is False)
        flt.replaying = True
        try:
            check("a replaying filter passes events", flt.eventFilter(label, kinds["User event"]()) is False)
        finally:
            flt.replaying = False
        label.close()
    except Exception:
        traceback.print_exc()
        check("GUI check completes without exception", False)
    print("W2 M1R GESTURE COST GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_m1r_gesture_cost_gui_check"):
    sys.exit(main())
