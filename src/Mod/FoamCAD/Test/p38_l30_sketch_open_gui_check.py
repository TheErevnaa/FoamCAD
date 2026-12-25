# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-16-12, a sketch with a long text is opened and closed without the
window standing still for seconds (60 letters took 3.9 s to open and 7.4 s to close: the solver's diagnosis held one
full matrix for the whole sketch)."""
import os
import sys
import threading
import time
import traceback

WORDS = "The quick brown fox jumps over the lazy dog and runs away from it at once"
LIMIT = 2.0  # seconds the window may stand still


def _watch():
    time.sleep(240)
    print("WATCHDOG: 240 s are over; this check ends its own window", flush=True)
    os._exit(3)


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    from foamcad.cad.sketch_transform import write_text

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed, failed = passed + bool(condition), failed + (not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    beat = {"last": time.perf_counter(), "gap": 0.0}

    def tick():
        now = time.perf_counter()
        beat["gap"], beat["last"] = max(beat["gap"], now - beat["last"]), now

    timer = QtCore.QTimer()
    timer.setInterval(20)
    timer.timeout.connect(tick)
    timer.start()

    def stood_still(work):
        """The longest time the window did not come round while ``work`` ran and in the second after it."""
        app.processEvents()
        beat["gap"], beat["last"] = 0.0, time.perf_counter()
        work()
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.004)
        return beat["gap"]

    doc = FoamApp.newDocument("P38L30Open")
    try:
        for letters, limit in ((5, LIMIT), (60, LIMIT)):
            sketch = doc.addObject("Sketcher::SketchObject", "Text%d" % letters)
            write_text(sketch, {}, WORDS[:letters], 5.0, 0.0, FoamApp.Vector(), 0.0, None)
            doc.recompute()
            gui = FoamGui.getDocument(doc.Name)
            opened = stood_still(lambda: gui.setEdit(sketch.Name))
            check("%d letters: the sketch is open" % letters, gui.getInEdit() is not None)
            closed = stood_still(gui.resetEdit)
            check("%d letters: the sketch is closed again" % letters, gui.getInEdit() is None)
            check("F-16-12, %d letters: opening holds the window %.2f s, under %.0f s" % (letters, opened, limit), opened < limit)
            check("F-16-12, %d letters: closing holds the window %.2f s, under %.0f s" % (letters, closed, limit), closed < limit)
    except Exception:
        traceback.print_exc()
        check("the check runs to its end", False)
    finally:
        timer.stop()
        FoamApp.closeDocument(doc.Name)
    print("P38 L30 SKETCH OPEN GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p38_l30_sketch_open_gui_check"):
    threading.Thread(target=_watch, daemon=True).start()
    sys.exit(main())
