# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2611 live check: 2172 native selection adds cost under 500 ms of GUI time.

Run: python Distribution/gui_evidence.py --script Test/bug2611_native_adds_gui_check.py

A box selection, or a C++ command, adds its picks one native notification at a time (FoamCAD's own bulk selects go
through statusbar.select_refs, which batches). The status bar's Revert history re-read the whole selection at every
add, and the Drafting grip observer queued two whole-selection passes per add: 2172 pavilion faces took 5.2-7.4 s on
b8. Checks, on the pavilion (or a 2172-face grid of boxes when its STEP is absent): the adds plus the turns that
follow stay under 500 ms of GUI time (the call, plus the longest turn after it), the Revert history gets one step
holding every face, and Revert brings back the previous selection.
"""
import os
import time

STEP = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
BAR_MS = 500.0


def main():
    import FoamApp as App
    import FoamGui as Gui
    import Part
    from PySide6 import QtCore, QtWidgets

    from Gui import statusbar

    results = []

    def check(label, ok, detail=""):
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
        results.append(ok)

    app = QtWidgets.QApplication.instance()
    beats = []
    heart = QtCore.QTimer()
    heart.setInterval(10)
    heart.timeout.connect(lambda: beats.append(time.perf_counter()))
    heart.start()

    def pump(seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.005)

    doc = App.newDocument("Bug2611")
    if os.path.exists(STEP):
        shape = Part.read(STEP)
    else:
        print("[SKIP] pavilion STEP absent: a grid of boxes stands in", flush=True)
        shape = Part.makeCompound([Part.makeBox(1, 1, 1, App.Vector(2 * (i % 19), 2 * (i // 19), 0))
                                   for i in range(362)])
    body = doc.addObject("Part::Feature", "Pavilion")
    body.Shape = shape
    doc.recompute()
    Gui.SendMsgToActiveView("ViewFit")
    pump(1.5)
    faces = ["Face%d" % (i + 1) for i in range(shape.countElement("Face"))]
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(body, faces[:1])
    pump(1.0)

    t0 = time.perf_counter()
    Gui.Selection.addSelection(body, faces)  # one native notification per face
    t1 = time.perf_counter()
    pump(1.5)
    t2 = time.perf_counter()
    ticks = [t1] + [b for b in beats if t1 <= b <= t2] + [t2]
    after = max(b - a for a, b in zip(ticks, ticks[1:])) * 1000.0
    call = (t1 - t0) * 1000.0
    check("%d native adds: GUI time under %.0f ms" % (len(faces), BAR_MS), call + after <= BAR_MS,
          "call %.1f ms + longest turn after %.1f ms" % (call, after))
    picked = sum(len(item.SubElementNames) for item in Gui.Selection.getSelectionEx(doc.Name))
    check("every face is selected", picked == len(faces), "%d of %d" % (picked, len(faces)))
    history = statusbar._SELECTION_HISTORY
    check("the Revert history has one step holding every face", history and len(history[-1]) == len(faces)
          and len(history) >= 2 and len(history[-2]) == 1, str([len(step) for step in history[-3:]]))
    statusbar._revert_selection()
    pump(0.5)
    back = sum(len(item.SubElementNames) for item in Gui.Selection.getSelectionEx(doc.Name))
    check("Revert brings back the one-face selection", back == 1, "%d picks" % back)
    Gui.Selection.clearSelection()
    App.closeDocument(doc.Name)
    heart.stop()
    assert all(results), "BUG-2611 native adds check failed"


if __name__ in ("__main__", "bug2611_native_adds_gui_check"):
    main()
