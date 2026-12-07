# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2243: the status-bar frame-time chip reads the frames the 3D view really shows.

`Gui/frame_sampler.FrameProbe` counted every GL render pass, so the chip read about 1100 fps on a box drawn at
about 39 fps; it now merges passes closer than 4 ms. The quiet block of 2026-12-03 judged this row by
async_display_gui_check, which never reads the chip. This check compares the chip with an independent count: the
`frameSwapped` signals of the view's QOpenGLWidget (one per frame put on screen) while the camera turns 30 times a
second for 4 s.

Bar: the chip's fps is within 20 % of the swap rate (so it never reads several times the real rate). Run alone:

    python Distribution/gui_evidence.py --script Test/bug2243_frame_chip_gui_check.py
"""
import sys
import time

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtWidgets

TOLERANCE = 0.20
TURN_MS = 33
SECONDS = 4.0
FAILED = []


def check(label, condition, detail=""):
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (": %s" % detail) if detail else ""), flush=True)
    if not condition:
        FAILED.append(label)


def pump(seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.002)


def canvas_widget():
    """The visible QOpenGLWidget of the active 3D view, as a QOpenGLWidget (it has frameSwapped)."""
    for widget in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget):
        if not (widget.isVisible() and widget.inherits("QOpenGLWidget")):
            continue
        parent = widget.parentWidget()
        while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
            parent = parent.parentWidget()
        if parent is None:
            continue
        if hasattr(widget, "frameSwapped"):
            return widget
        import shiboken6
        from PySide6.QtOpenGLWidgets import QOpenGLWidget
        return shiboken6.wrapInstance(shiboken6.getCppPointer(widget)[0], QOpenGLWidget)
    return None


def swap_fps(stamps):
    if len(stamps) < 2 or stamps[-1] <= stamps[0]:
        return 0.0
    return (len(stamps) - 1) / (stamps[-1] - stamps[0])


def main():
    from Gui import frame_sampler as fs

    control = fs._CONTROL
    check("the status bar has the frame-time control", bool(control.get("action")))
    if not control.get("action"):
        return
    doc = FoamApp.newDocument("FrameChip")
    try:
        doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(40, 30, 20)
        doc.recompute()
        view = FoamGui.ActiveDocument.ActiveView
        view.viewIsometric()
        view.fitAll()
        pump(0.5)
        widget = canvas_widget()
        check("the 3D view's GL widget is found", widget is not None)
        if widget is None:
            return
        control["action"].setChecked(True)
        pump(0.3)
        control["refresh"]()
        sampler = control["probe"].sampler
        swaps = []
        widget.frameSwapped.connect(lambda: swaps.append(time.perf_counter()))
        base = view.getCameraOrientation()
        state = {"n": 0}

        def turn():
            state["n"] += 1
            view.setCameraOrientation(base * FoamApp.Rotation(FoamApp.Vector(0, 0, 1), state["n"] * 2.0))

        timer = QtCore.QTimer()
        timer.timeout.connect(turn)
        sampler.reset()
        timer.start(TURN_MS)
        pump(SECONDS)
        timer.stop()
        pump(0.1)
        control["refresh"]()
        reading = sampler.stats()
        chip = control["chip"].text()
        real = swap_fps(swaps)
        print("CHIP %r; sampler %s; swaps %d over %.2f s = %.1f fps; camera turns %d" % (
            chip, reading, len(swaps), (swaps[-1] - swaps[0]) if len(swaps) > 1 else 0.0, real, state["n"]),
            flush=True)
        check("the view put frames on screen while turning", len(swaps) >= 20, "%d swaps" % len(swaps))
        check("the chip shows a reading", "fps" in chip, chip)
        ratio = reading["fps"] / real if real else float("inf")
        check("chip fps %.1f is within %d %% of the swap rate %.1f fps" % (reading["fps"], TOLERANCE * 100, real),
              abs(ratio - 1.0) <= TOLERANCE, "ratio %.2f" % ratio)
    finally:
        try:
            control["action"].setChecked(False)
        except Exception:  # noqa: BLE001
            pass
        FoamApp.closeDocument(doc.Name)
        pump(0.5)


if __name__ in ("__main__", "bug2243_frame_chip_gui_check"):
    main()
    print("BUG-2243 FRAME CHIP: %s" % ("FAIL %s" % FAILED if FAILED else "PASS"), flush=True)
    sys.exit(1 if FAILED else 0)
