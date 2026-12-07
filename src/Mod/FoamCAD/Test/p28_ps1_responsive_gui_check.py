# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 PS-1, the GUI thread stays responsive while a slider drags a heavy
model.

The fixture is a plate with 150 holes (a Part::MultiFuse of 150 cylinders cut from a box) whose box Length is a
ranged parameter. The slider is dragged through 20 values at about 10 Hz. A 10 ms QTimer on the GUI thread is
the stall monitor: the longest gap between two of its ticks, from the press until the last preview landed, must
stay under 100 ms (each slider tick costs the GUI thread a lane request and, when a preview lands, its overlay).
The model must not change during the drag, and release must commit one undo step.

Printed for NOTES.md: GUI-thread ms per tick (the lane request), the stall monitor's longest gap, the worker
latency per preview (compute_ms) and the overlay install (display_ms).

    python Distribution/gui_evidence.py --script Test/p28_ps1_responsive_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path

HOLES = 150
LIMIT_MS = 100.0


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity
    from job_wait import resolve
    from Gui import panel_param
    from Gui import preview

    sliders = panel_param._sliders
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def until(condition, seconds=60.0):
        end = time.time() + seconds
        while time.time() < end and not condition():
            settle(0.05)
        return condition()

    gaps = []
    last = [None]

    def beat():
        now = time.perf_counter()
        if last[0] is not None:
            gaps.append((now - last[0]) * 1000.0)
        last[0] = now

    monitor = QtCore.QTimer()
    monitor.setInterval(10)
    monitor.timeout.connect(beat)

    doc = FoamApp.newDocument("P28PS1Responsive")
    try:
        FoamApp.setActiveDocument(doc.Name)
        box = doc.addObject("Part::Box", "Plate")
        box.Length, box.Width, box.Height = 100.0, 60.0, 5.0
        holes = []
        for index in range(HOLES):
            cyl = doc.addObject("Part::Cylinder", "Hole%03d" % index)
            cyl.Radius, cyl.Height = 1.0, 5.0
            cyl.Placement.Base = FoamApp.Vector(4.0 + (index % 15) * 3.0, 4.0 + (index // 15) * 5.0, 0.0)
            holes.append(cyl)
        fuse = doc.addObject("Part::MultiFuse", "Holes")
        fuse.Shapes = holes
        cut = doc.addObject("Part::Cut", "Drilled")
        cut.Base, cut.Tool = box, fuse
        began = time.perf_counter()
        doc.recompute()
        print("  fixture recompute: %.0f ms" % ((time.perf_counter() - began) * 1000.0), flush=True)
        FoamGui.SendMsgToActiveView("ViewFit")
        result = resolve(commands.invoke("PARAM.REGISTER", name="PlateLength", type="continuous", dimension="length",
                                         unit="mm", value=Quantity(100.0, "mm"), minimum=Quantity(60.0, "mm"),
                                         maximum=Quantity(160.0, "mm")))
        check("fixture: PlateLength registered", result is not None and result.succeeded)
        export = next(r["export_name"] for r in panel_param.parameter_rows() if r["display_name"] == "PlateLength")
        bind = resolve(commands.invoke("PARAM.BIND.PROPERTY", parameter=export, object="Plate", property="Length"))
        check("fixture: bound to Plate.Length", bind is not None and bind.succeeded)
        dock = panel_param.show_parameters_panel()
        dock._foamcad_auto_rebuild.setChecked(True)
        panel_param.refresh()
        settle(0.5)
        check("a preview backend (worker lane) is running",
              preview.backend_for(doc, commands.session(doc)) is not None)
        cell = next((c for c in sliders._ESCAPE.cells.values() if c.export == export), None)
        check("the plate has a slider", cell is not None)

        undo = doc.UndoCount
        mark = len(sliders.TELEMETRY)
        values = [100.0 + 2.5 * i for i in range(1, 21)]
        set_ms = []
        monitor.start()
        last[0] = None
        cell.control.setSliderDown(True)
        for value in values:
            began = time.perf_counter()
            cell.control.setValue(cell.scale.index_of(value))
            set_ms.append((time.perf_counter() - began) * 1000.0)
            settle(0.1)
        landed = lambda: [r for r in sliders.TELEMETRY[mark:] if r.get("action") in ("display", "display_failed")]  # noqa: E731
        got = until(lambda: any(abs(r["values"][export].value - values[-1]) < 1e-6 for r in landed()), 180)
        drag_gaps = list(gaps)
        check("the preview of the last value landed (%d previews landed of %d ticks sent)"
              % (len(landed()), len(sliders.TELEMETRY) - mark), got)
        check("the model did not change during the drag (Length %s)" % box.Length.Value,
              abs(box.Length.Value - 100.0) < 1e-9)
        worst = max(drag_gaps) if drag_gaps else float("inf")
        check("stall monitor: the GUI thread's longest gap while dragging is %.1f ms (< %.0f ms)"
              % (worst, LIMIT_MS), worst < LIMIT_MS)
        cell.control.setSliderDown(False)
        monitor.stop()
        check("release commits one undo step (Length %s, undo %d -> %d)" % (box.Length.Value, undo, doc.UndoCount),
              until(lambda: abs(box.Length.Value - values[-1]) < 1e-6 and doc.UndoCount == undo + 1, 180))

        rows = sliders.TELEMETRY[mark:]
        gui = sorted(r["gui_ms"] for r in rows)
        work = sorted(r["compute_ms"] for r in rows if r.get("compute_ms") is not None)
        shown = sorted(r["display_ms"] for r in rows if r.get("display_ms") is not None)
        print("  setValue ms per tick (slider handler + lane request): max %.2f, median %.2f"
              % (max(set_ms), sorted(set_ms)[len(set_ms) // 2]), flush=True)
        print("  GUI ms per lane request: max %.2f, median %.2f over %d" % (gui[-1], gui[len(gui) // 2], len(gui)),
              flush=True)
        if work:
            print("  worker latency ms: median %.0f, max %.0f over %d" % (work[len(work) // 2], work[-1], len(work)),
                  flush=True)
        if shown:
            print("  overlay install ms: median %.1f, max %.1f" % (shown[len(shown) // 2], shown[-1]), flush=True)
        big = sorted(drag_gaps)[-5:]
        print("  stall monitor: %d beats, longest gaps %s ms" % (len(drag_gaps), ["%.1f" % g for g in big]),
              flush=True)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        monitor.stop()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("P28 PS-1 RESPONSIVE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_ps1_responsive_gui_check"):
    sys.exit(main())
