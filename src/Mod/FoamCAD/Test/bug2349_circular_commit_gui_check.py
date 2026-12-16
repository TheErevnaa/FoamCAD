# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2349 (D2 sweep, ERE-3, 2026-12-16): Circular Pattern committed right after its card opened waited on the GUI
thread for the solid's centroid (`LateCentroid.settle`): 2593 ms of a 2632 ms turn on the pavilion. The commit now
returns a pending Receipt and starts once the centroid is in (`LateCentroid.commit`).

The check makes the centroid slow on a plain box (`shapes_centroid` wrapped to sleep 1.5 s off the GUI thread and
return (1, 2, 3), away from the box centre), opens Circular Pattern on the box from the GUI, types a count and
presses Enter before the centroid lands, and checks: no GUI turn over 500 ms until the commit is in; one undo step;
the copies turn about the late centroid (the result spans more than 40 mm, the box is 10 mm); and Esc pressed before
the centroid lands leaves the model unchanged. Link Circular Array is checked the same way.

Run: python Distribution/gui_evidence.py --script Test/bug2349_circular_commit_gui_check.py
"""
import sys
import time
from pathlib import Path

SLOW_S = 1.5
BAR_MS = 500.0


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import commands  # noqa: PLC0415

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def pump(seconds, until=None):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.005)
        return until is None

    beats = []
    heart = QtCore.QTimer()
    heart.setInterval(10)
    heart.timeout.connect(lambda: beats.append(time.perf_counter()))
    heart.start()

    def longest_turn_ms(since):
        ticks = [t for t in beats if t >= since] + [time.perf_counter()]
        return max([(b - a) * 1000.0 for a, b in zip(ticks, ticks[1:])] or [0.0])

    original = commands.shapes_centroid
    landed_at = []

    def slow_centroid(shapes):
        time.sleep(SLOW_S)  # releases the GIL, as the volume integrals do
        original(shapes)
        landed_at.append(time.perf_counter())
        return (1.0, 2.0, 3.0)

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return found if found is not None and found.isVisible() and hasattr(found, "_foamcad_fields") else None

    doc = FoamApp.newDocument("BUG2349_Circular")
    FoamGui.setActiveDocument(doc.Name)
    commands.shapes_centroid = slow_centroid
    try:
        seed = doc.addObject("Part::Box", "Seed")
        seed.Length = seed.Width = seed.Height = 10
        seed.Placement.Base = FoamApp.Vector(20, 0, 0)
        doc.recompute()
        pump(0.5)
        for command, title in (("FoamCAD_PatternCircular", "Circular Pattern"),
                               ("FoamCAD_LinkCircularArray", "Link Circular Array")):
            for escape in (False, True):
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, seed.Name)
                pump(0.2)
                undo0, names0 = doc.UndoCount, {o.Name for o in doc.Objects}
                opened_at = time.perf_counter()
                FoamGui.runCommand(command, 0)
                card = dock() if pump(1.0, lambda: dock() is not None) else None
                what = "%s%s" % (title, ", Esc before the centroid" if escape else "")
                check("%s: the card opens before the centroid lands (%.2f s)" % (
                    what, time.perf_counter() - opened_at), card is not None
                    and time.perf_counter() - opened_at < SLOW_S)
                if card is None:
                    continue
                count = card._foamcad_fields["count"][0]
                count.setFocus()
                count.selectAll()
                QtTest.QTest.keyClicks(count, "4")
                entered = time.perf_counter()
                QtTest.QTest.keyClick(count, QtCore.Qt.Key_Return)
                if escape:
                    pump(0.2)
                    target = dock()
                    if target is not None:
                        QtTest.QTest.keyClick(target, QtCore.Qt.Key_Escape)
                    pump(SLOW_S + 2.0)
                    check("%s: no GUI turn over %.0f ms (%.1f ms)" % (what, BAR_MS, longest_turn_ms(entered)),
                          longest_turn_ms(entered) <= BAR_MS)
                    check("%s: nothing committed (undo %d -> %d, new %s)" % (
                        what, undo0, doc.UndoCount, sorted({o.Name for o in doc.Objects} - names0)),
                        doc.UndoCount == undo0 and {o.Name for o in doc.Objects} == names0)
                    while dock() is not None:  # an Esc that only left a field: close the card
                        dock().close()
                        pump(0.3)
                    continue
                landed = pump(SLOW_S + 30.0, lambda: doc.UndoCount != undo0)
                committed_at, turn = time.perf_counter(), longest_turn_ms(entered)
                check("%s: Enter came before the centroid and the commit after it (Enter %.2f s, centroid %.2f s, "
                      "commit %.2f s after the card was asked for)" % (
                          what, entered - opened_at, (landed_at[-1] if landed_at else -1.0) - opened_at,
                          committed_at - opened_at),
                      landed and bool(landed_at) and entered < landed_at[-1] <= committed_at)
                check("%s: no GUI turn over %.0f ms from Enter to the commit (%.1f ms)" % (what, BAR_MS, turn),
                      turn <= BAR_MS)
                pump(0.5)
                import Part  # noqa: PLC0415
                shapes = [Part.getShape(o) for o in doc.Objects if o.Name not in names0]
                span = max((sh.BoundBox.XLength for sh in shapes if not sh.isNull()), default=0.0)
                check("%s: one undo step (%d -> %d)" % (what, undo0, doc.UndoCount), doc.UndoCount == undo0 + 1)
                check("%s: the copies turn about the late centroid (result spans %.1f mm in X; about the box centre "
                      "it would be under 15)" % (what, span), span > 40.0)
                while dock() is not None:
                    dock().close()
                    pump(0.3)
                FoamGui.runCommand("Std_Undo", 0)
                pump(0.5)
    finally:
        commands.shapes_centroid = original
        heart.stop()
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)
    print("BUG-2349 CIRCULAR COMMIT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug2349_circular_commit_gui_check"):
    sys.exit(main())
