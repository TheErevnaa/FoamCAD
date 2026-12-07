# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 17 (live GUI): BUG-4438, drawing Export PDF pairs with console commands typed between them.

R26 (ERE-3) crashed with 0xC0000005 in Qt6Gui: a 906-face plate's drawing had been exported to PDF twice, then a
console line moved the plate and recomputed. The log showed "QWidget::repaint: Recursive repaint detected",
"QBackingStore::endPaint() called with active painter", "QPainter::begin: Paint device returned engine == 0" and
"Painter not active" before the fault. The dump's GUI thread: console Return -> Document::recompute ->
SequencerBar::setValue -> QProgressBar::setValue (a synchronous repaint) / processEvents -> UpdateRequest -> a main
window paint that crashed in QRasterPaintEngine.

This check repeats the R26 sequence ``PAIRS`` times on the same plate sheet: two exports of the sheet (overwrite),
and console lines typed into the real Python console widget (key clicks, Return pressed from a timer, as the MCP
input tools do) that move the plate and recompute, so every view draws again. Three orders alternate: the console
line while the exports are still queued or running, after both finished, and before the pair (the exports then wait
for the views). A Qt message handler collects every paint warning. Pass: every export wrote its PDF, every console
line ran, no paint warning, and the process is alive at the end (a crash leaves no session record). S4 provokes
the mechanism directly (traced Python in a paint during a console line) and passes when no event is pumped inside it.

Run with ``Distribution/gui_evidence.py --script Test/p27s11b_r17_export_console_stress_check.py``.
"""
from job_wait import resolve as _settled  # noqa: E402
import os
import sys
import time
import traceback
from pathlib import Path

PAIRS = int(os.environ.get("R17_PAIRS", "21"))
PAINT_WARNINGS = ("Recursive repaint", "endPaint", "Painter not active", "engine == 0", "paintEngine: Should no",
                  "Painter must be active")


def main():
    import __main__
    import FoamApp
    import Part

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from w4_n923_common import EVIDENCE, Kit, Recorder
    from Gui import job_host
    from Gui.commands import invoke
    from Gui.drawing_ready import views_busy

    rec = Recorder("r17stress")
    g = Kit()
    QtCore, QtTest, QtWidgets = g.QtCore, g.QtTest, g.QtWidgets
    out = EVIDENCE / "r17"
    out.mkdir(parents=True, exist_ok=True)

    warnings = []

    def handler(mode, context, message):
        text = str(message)
        if any(w in text for w in PAINT_WARNINGS):
            warnings.append((round(time.monotonic() - t0, 3), text[:160]))
        try:
            FoamApp.Console.PrintLog("Qt: %s\n" % text)
        except Exception:  # noqa: BLE001
            pass
    t0 = time.monotonic()
    QtCore.qInstallMessageHandler(handler)

    def option_dock():
        return g.window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def views(doc):
        return [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart"]

    def idle(doc):
        return job_host.host().jobs() == [] and not views_busy(doc)

    # ------------------------------------------------------------------ fixture: the R26 plate and its sheet
    doc = FoamApp.newDocument("R17Plate")
    FoamApp.setActiveDocument(doc.Name)
    g.FoamGui.setActiveDocument(doc.Name)
    n = 30
    plate = Part.makeBox(10.0 * n + 10, 10.0 * n + 10, 8)
    holes = [Part.makeCylinder(3, 8, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, 0)) for i in range(n) for j in range(n)]
    part = doc.addObject("Part::Feature", "Plate")
    part.Shape = plate.cut(Part.makeCompound(holes))
    doc.recompute()
    g.settle()
    g.FoamGui.Selection.clearSelection()
    how = g.press_ribbon("FoamCAD_DrawingMake")
    g.pump(300)
    made = False
    if how is not None and option_dock() is not None and option_dock().isVisible():
        g.click(option_dock()._foamcad_apply_button, 300)
        made = g.wait(lambda: doc.getObject("Drawing") is not None and len(views(doc)) >= 4, 300.0)
    g.wait(lambda: idle(doc), 300.0)
    if option_dock() is not None and option_dock().isVisible():
        option_dock()._foamcad_close()
    g.pump(300)
    rec.step("S0 fixture: 906-face plate, Make Drawing (four views)", "SETUP + GUI ribbon Make Drawing + Done",
             "four drawing views, all drawn", made and len(part.Shape.Faces) > 900 and idle(doc),
             "faces=%d views=%d" % (len(part.Shape.Faces), len(views(doc))))

    # ------------------------------------------------------------------ the real Python console
    dock = g.window.findChild(QtWidgets.QDockWidget, "Python console")
    if dock is not None:
        dock.show()
    console = next((w for w in g.window.findChildren(QtWidgets.QPlainTextEdit)
                    if w.metaObject().className() == "Gui::PythonConsole"), None)
    __main__._r17_ran = 0
    g.pump(300)

    def console_line(x):
        """Type a line that moves the plate and recomputes; Return is pressed from a timer (the MCP input path)."""
        before = __main__._r17_ran
        g.activate()
        console.setFocus()
        g.pump(30)
        QtTest.QTest.keyClicks(console, "App.ActiveDocument.Plate.Placement.Base.x = %d; "
                                        "App.ActiveDocument.recompute(); _r17_ran += 1" % x)
        QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.keyClick(console, g.Q.Key_Return))
        return lambda: __main__._r17_ran > before

    def export(path):
        if path.exists():
            path.unlink()
        return invoke("DRAWING.EXPORT.PDF", sheet="Drawing", path=str(path), overwrite=True)

    rec.step("S1 the Python console widget is shown", "READ Gui::PythonConsole", "found", console is not None, "")
    rows = []
    if console is not None:
        for i in range(PAIRS):
            order = ("during", "after", "before")[i % 3]
            first, second = out / ("p%02d_a.pdf" % i), out / ("p%02d_b.pdf" % i)
            ran = []
            start = time.monotonic()
            if order == "before":
                ran.append(console_line(i + 1))  # the views draw again; the pair waits for them
                g.pump(150)
            r1 = export(first)
            r2 = export(second)
            if order == "during":
                g.pump(50)
                ran.append(console_line(i + 1))  # typed while the exports are queued or rendering
            _settled(r1)
            _settled(r2)
            if order == "after":
                ran.append(console_line(i + 1))
            for cond in ran:
                g.wait(cond, 120.0)
            g.wait(lambda: idle(doc), 300.0)
            g.pump(100)
            f1 = getattr(_settled(r1), "succeeded", None)
            f2 = getattr(_settled(r2), "succeeded", None)
            row = (i, order, f1, f2, first.exists(), second.exists(), all(c() for c in ran),
                   round(time.monotonic() - start, 1), len(warnings))
            rows.append(row)
            rec.note("pair %d %s: export1=%s export2=%s pdf=%s/%s console_ran=%s %.1fs paint_warnings=%d" % row)
    (out / "pairs.txt").write_text("\n".join(str(r) for r in rows) + "\nwarnings %s\n" % warnings[:40],
                                   encoding="utf-8")
    ok_pairs = [r for r in rows if r[2] and r[3] and r[4] and r[5] and r[6]]
    rec.step("S2 %d export pairs with console recomputes: every export wrote its PDF, every console line ran" % PAIRS,
             "API invoke DRAWING.EXPORT.PDF x2 + GUI console key clicks + Return from a timer, three orders; READ",
             "%d of %d pairs complete" % (PAIRS, PAIRS), len(rows) == PAIRS and len(ok_pairs) == PAIRS,
             "complete=%d/%d failed=%s" % (len(ok_pairs), len(rows), [r for r in rows if r not in ok_pairs][:5]))
    rec.step("S3 no paint warning (recursive repaint, painter not active, endPaint with an active painter)",
             "READ Qt message handler over the whole run", "none", not warnings, str(warnings[:8]))

    # ------------------------------------------------------------------ S4: the mechanism on purpose
    # A console line sleeps past the trace callback's 200 ms, then pumps (as SequencerBar::setValue does). A label's
    # paint runs 0.3 s of Python (as the tree's paint filter does) with an update still pending: the console's trace
    # callback fires inside that paint. Before the fix it pumped there: a zero timer posted in the paint ran before
    # the paint ended (run 17 pre4: 3 of 3 traced paints) -- the re-entry that painted the R26 window in its own paint.
    if console is not None and os.environ.get("R17_PROVOKE", "1") == "1":
        probe = QtWidgets.QLabel("r17 paint probe", g.window.statusBar())
        g.window.statusBar().addWidget(probe)
        probe.show()

        class PaintLoad(QtCore.QObject):
            armed = 0
            paints = 0
            line_open = False
            traced = []  # the paint ran inside the console line (its trace function on)
            pumped = []  # a zero timer posted in the paint ran before the paint ended: events were pumped in it

            def eventFilter(self, obj, event):  # noqa: N802 - Qt name
                if obj is probe and event.type() == QtCore.QEvent.Paint and self.armed > 0:
                    self.armed -= 1
                    self.paints += 1
                    probe.update()  # an update pending while this paint runs
                    self.traced.append(self.line_open)  # sys.gettrace() is None for a C trace function
                    fired = []
                    QtCore.QTimer.singleShot(0, lambda: fired.append(1))  # runs only if events are pumped
                    end = time.perf_counter() + 0.3
                    while time.perf_counter() < end:
                        pass
                    self.pumped.append(bool(fired))
                return False

        load = PaintLoad()
        probe.installEventFilter(load)
        g.pump(200)
        before_s4 = len(warnings)

        def arm():
            load.armed = 3
            load.line_open = True
            probe.update()

        def line_end():
            load.line_open = False

        __main__._r17_arm = arm
        __main__._r17_end = line_end
        provoked = []
        for k in range(3):
            g.activate()
            console.setFocus()
            g.pump(30)
            mark = __main__._r17_ran
            QtTest.QTest.keyClicks(console, "import time, FoamGui; _r17_arm(); time.sleep(0.25); "
                                            "FoamGui.updateGui(); _r17_end(); _r17_ran += 1")
            QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.keyClick(console, g.Q.Key_Return))
            provoked.append(g.wait(lambda: __main__._r17_ran > mark, 30.0))
            g.pump(300)
        probe.removeEventFilter(load)
        g.window.statusBar().removeWidget(probe)
        probe.deleteLater()
        g.pump(100)
        rec.step("S4 traced Python inside a paint while a console line pumps: no pump inside the paint",
                 "GUI console key clicks (sleep 0.25 s + updateGui) x3; a label paint runs 0.3 s of Python with an "
                 "update pending; READ Qt message handler",
                 "three lines ran, the label painted under the traced lines, no event pumped inside a paint, no "
                 "paint warning",
                 all(provoked) and any(load.traced) and not any(load.pumped) and len(warnings) == before_s4,
                 "ran=%s paints=%d traced=%s pumped_inside_paint=%s warnings=%s" % (
                     provoked, load.paints, load.traced, load.pumped, warnings[before_s4:before_s4 + 6]))

    QtCore.qInstallMessageHandler(None)
    try:
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass
    g.settle()
    rec.dump()
    return 1 if rec.failed else 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] p27s11b_r17_export_console_stress_check raised %s" % traceback.format_exc().splitlines()[-1],
          flush=True)
    raise
