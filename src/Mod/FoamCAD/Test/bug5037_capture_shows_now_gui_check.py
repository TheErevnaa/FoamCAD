# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-5037: a capture of a view with shadows shows the view as it is now.

With effects on (the scene of a new document) and no anti-aliasing a capture reads the view's own frame. The paint it
asked for before that was only queued by Qt, so a capture right after a camera or display change (an agent's
view_capture, each step of a turntable) could hold the frame of before.
Run: Distribution/gui_evidence.py --script Test/bug5037_capture_shows_now_gui_check.py --json <out>
"""
import os
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui
from PySide6 import QtGui, QtWidgets

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from Gui import commands_views  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from Gui.scene_fx import rig  # noqa: E402

OUT = Path(os.environ["P24_CHECK_EVIDENCE"])
OUT.mkdir(parents=True, exist_ok=True)
FAILED = []


def check(ok, label, detail=""):
    print("[%s] %s -- %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
    if not ok:
        FAILED.append(label)


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def apart(one, two):
    """Percent of the pixels that differ."""
    a, b = (QtGui.QImage(str(p)).convertToFormat(QtGui.QImage.Format_RGB32) for p in (one, two))
    if a.size() != b.size() or a.isNull():
        return 100.0
    total = differ = 0
    for y in range(0, a.height(), 3):
        for x in range(0, a.width(), 3):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            total += 1
            differ += max(abs(p.red() - q.red()), abs(p.green() - q.green()), abs(p.blue() - q.blue())) > 24
    return round(100.0 * differ / total, 2)


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    doc = App.newDocument("Capture5037")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 60, 30, 15
    doc.recompute()
    invoke("CAD.SCENE.ENSURE", populate=True)
    view = FoamGui.getDocument(doc.Name).activeView()
    view.setAnimationEnabled(False)
    view.viewIsometric()
    view.fitAll()
    wait(4)
    check("shadows" in rig.effects_in(view), "fixture: the view shows shadows", rig.effects_in(view))
    camera = view.getCameraNode()

    def save(name):
        path = OUT / (name + ".png")
        commands_views.save_image(str(path), (640, 480), "Current", view)
        return path
    try:
        before = save("before")
        rounds = []
        for number in range(5):
            height = camera.height.getValue()
            camera.height.setValue(height * (0.6 if number % 2 == 0 else 1 / 0.6))
            now = save("now-%d" % number)  # no turn of the event loop since the camera changed
            wait(1)
            later = save("later-%d" % number)
            rounds.append((apart(before, now), apart(now, later)))
            before = later
        check(all(changed > 1 and same < 0.5 for changed, same in rounds),
              "a capture right after a camera change shows the new camera",
              "(%% other than before, %% other than at rest) %s" % rounds)
        frames = commands_views.run_turntable(str(OUT), "turn", 4, 360.0, (640, 480), "Current", view)
        steps = [apart(a, b) for a, b in zip(frames, frames[1:])]
        check(len(frames) == 4 and min(steps) > 1, "every picture of a turntable is another one", steps)
    finally:
        App.closeDocument(doc.Name)
    print("SUMMARY: %d failed" % len(FAILED), flush=True)


main()
