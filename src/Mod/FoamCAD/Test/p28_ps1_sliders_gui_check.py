# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 PS-1 parameter sliders in the Parameters dock.

Ten parameters: P0..P6 continuous with a range, P7 an integer with a range (spin box), P8 with a Minimum only (no
slider until its Max cell is typed), P9 driven by a formula (no slider). P0..P8 each drive one box's Length.

From the dock's own widgets (QSlider sliderDown / setValue / key events, the range preview button):

  * each slider and the spin box changes its box: during the drag the model does not change (the worker draws the
    preview overlay), the value cell is yellow until the model answers, release commits ONE undo step, Undo
    puts the start value back;
  * Esc mid-drag drops the preview, puts the slider back and leaves no undo step;
  * a refused value (Length 0) turns the cell red with the reason, and release snaps back (to the start, or to
    the newest value the model took, committed as one step);
  * a keyboard step is one undo step;
  * with Rebuild on Enter unticked, release adds the value to the pending design point instead;
  * the range preview steps Minimum..Maximum and returns to the start: no model change, no undo step;
  * the Sliders view lists exactly the ranged parameters; typing a Max makes P8's slider appear at once.

    python Distribution/gui_evidence.py --script Test/p28_ps1_sliders_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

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
            time.sleep(0.02)

    def until(condition, seconds=30.0):
        end = time.time() + seconds
        while time.time() < end and not condition():
            settle(0.1)
        return condition()

    modals = []
    real_tell = panel_param._tell
    panel_param._tell = lambda *args, **kw: modals.append(args)
    doc = FoamApp.newDocument("P28PS1Sliders")
    try:
        FoamApp.setActiveDocument(doc.Name)
        boxes = {}
        for index in range(9):
            box = doc.addObject("Part::Box", "Box%d" % index)
            box.Length, box.Width, box.Height = 30.0, 10.0, 10.0
            box.Placement.Base = FoamApp.Vector(0, index * 15.0, 0)
            boxes[index] = box
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")

        exports = {}
        for index in range(9):
            kind = "integer" if index == 7 else "continuous"
            spec = dict(name="P%d" % index, type=kind, dimension="length", unit="mm",
                        value=30 if kind == "integer" else Quantity(30.0, "mm"),
                        minimum=Quantity(0.0 if index == 0 else 10.0, "mm"))
            if index != 8:
                spec["maximum"] = Quantity(60.0, "mm")
            result = resolve(commands.invoke("PARAM.REGISTER", **spec))
            check("fixture: P%d registered (%s)" % (index, getattr(result, "message", None)),
                  result is not None and result.succeeded)
            rows = {r["display_name"]: r for r in panel_param.parameter_rows()}
            exports[index] = rows["P%d" % index]["export_name"]
            bind = resolve(commands.invoke("PARAM.BIND.PROPERTY", parameter=exports[index],
                                           object="Box%d" % index, property="Length"))
            check("fixture: P%d bound to Box%d.Length" % (index, index), bind is not None and bind.succeeded)
        panel_param.add_equation(name="P9", formula="%s * 2" % exports[1])
        check("fixture: P9 = P1 * 2 registered (a formula)",
              until(lambda: any(r["display_name"] == "P9" for r in panel_param.parameter_rows()), 15))
        exports[9] = next((r["export_name"] for r in panel_param.parameter_rows() if r["display_name"] == "P9"), "")
        check("fixture: ten parameters", len(panel_param.parameter_rows()) == 10)

        dock = panel_param.show_parameters_panel()
        dock._foamcad_auto_rebuild.setChecked(True)
        panel_param.refresh()
        settle()
        session = commands.session(doc)
        check("a preview backend (worker lane) is running", preview.backend_for(doc, session) is not None)

        def cell(index):
            name = exports[index]
            return next((c for c in sliders._ESCAPE.cells.values() if c.export == name), None)

        def value_item(index):
            return panel_param._value_item(dock, exports[index])[1]

        def landed(mark, index=None):
            rows = sliders.TELEMETRY[mark:]
            if index is not None:
                rows = [r for r in rows if exports[index] in r["values"]]
            return [r for r in rows if r.get("action") in ("display", "display_failed")]

        def committed(index, value, undo):
            return lambda: (abs(boxes[index].Length.Value - value) < 1e-6 and doc.UndoCount == undo + 1
                            and cell(index) is not None)

        for index in range(9):
            has = cell(index) is not None
            widget = dock.findChild(QtWidgets.QWidget, "FoamCADParamSlider_" + exports[index])
            want = index != 8
            check("P%d %s a slider cell (%s)" % (index, "has" if want else "has no", widget is not None),
                  has == want and (widget is not None) == want)
        check("P9 (a formula) has no slider", dock.findChild(QtWidgets.QWidget, "FoamCADParamSlider_" + exports[9])
              is None)
        check("P7 (integer) is a spin box", isinstance(cell(7).control, QtWidgets.QSpinBox))
        reason = dock._foamcad_table.item(
            next(i for i in range(dock._foamcad_table.rowCount())
                 if dock._foamcad_table.item(i, panel_param._EXPORT_COLUMN).text() == exports[9]),
            panel_param._SLIDER_COLUMN).toolTip()
        check("P9's Slider cell says why it has none (%r)" % reason, "formula" in reason)
        low = dock.findChild(QtWidgets.QLabel, "FoamCADParamSlider_%s_min" % exports[1])
        high = dock.findChild(QtWidgets.QLabel, "FoamCADParamSlider_%s_max" % exports[1])
        check("min [slider] max labels (%s .. %s)" % (low and low.text(), high and high.text()),
              low is not None and high is not None and low.text() == "10" and high.text() == "60")

        # ---- each slider changes the model; one drag is one undo step; Undo restores
        for index, target in ((0, 45.0), (1, 22.0), (2, 50.0), (3, 12.0), (4, 58.0), (5, 33.0), (6, 41.0)):
            c = cell(index)
            control = c.control
            start = boxes[index].Length.Value
            volume = boxes[index].Shape.Volume
            undo = doc.UndoCount
            mark = len(sliders.TELEMETRY)
            control.setSliderDown(True)
            for value in (start + (target - start) * f for f in (0.33, 0.66, 1.0)):
                control.setValue(c.scale.index_of(value))
                settle(0.15)
            if index == 0:
                item = value_item(0)
                check("the value cell is yellow until the model answers",
                      item is not None and item.background().color().name() == sliders.YELLOW
                      or len(landed(mark)) > 0)
            got = until(lambda: any(abs(r["values"][exports[index]].value - target) < 1e-6
                                    for r in landed(mark, index)), 60)
            check("P%d: the worker preview of %s landed (%d landed)" % (index, target, len(landed(mark, index))), got)
            check("P%d: the model is unchanged during the drag (Length %s) and the overlay is on"
                  % (index, boxes[index].Length.Value),
                  abs(boxes[index].Length.Value - start) < 1e-9 and preview._OVERLAY[0] is not None)
            control.setSliderDown(False)
            ok = until(committed(index, target, undo), 60)
            check("P%d: release committed %s as one undo step (Length %s, undo %d -> %d, V %s -> %s)"
                  % (index, target, boxes[index].Length.Value, undo, doc.UndoCount, volume, boxes[index].Shape.Volume),
                  ok and abs(boxes[index].Shape.Volume - volume) > 1e-6)
            check("P%d: the overlay is gone after the commit" % index, until(lambda: preview._OVERLAY[0] is None, 5))
            FoamGui.runCommand("Std_Undo")
            check("P%d: one Undo puts Length back to %s (%s)" % (index, start, boxes[index].Length.Value),
                  until(lambda: abs(boxes[index].Length.Value - start) < 1e-9, 15))
            settle(0.3)

        # ---- the integer spin box: one step, one undo step
        undo = doc.UndoCount
        cell(7).control.setValue(42)
        check("P7 spin box 42: Box7 Length 42, one undo step (%s, %d -> %d)"
              % (boxes[7].Length.Value, undo, doc.UndoCount), until(committed(7, 42.0, undo), 60))
        FoamGui.runCommand("Std_Undo")
        until(lambda: abs(boxes[7].Length.Value - 30.0) < 1e-9, 15)

        # ---- Esc mid-drag
        c = cell(2)
        undo, mark = doc.UndoCount, len(sliders.TELEMETRY)
        start_index = c.control.value()
        c.control.setSliderDown(True)
        c.control.setValue(c.scale.index_of(55.0))
        until(lambda: landed(mark, 2), 60)
        QtWidgets.QApplication.sendEvent(c.control, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                                     QtCore.Qt.NoModifier))
        settle(0.2)
        check("Esc mid-drag: the slider is back (%d == %d) and the overlay is gone"
              % (c.control.value(), start_index), c.control.value() == start_index and preview._OVERLAY[0] is None)
        c.control.setSliderDown(False)
        settle(1.0)
        check("Esc mid-drag: Box2 Length still 30 (%s), no undo step (%d -> %d)"
              % (boxes[2].Length.Value, undo, doc.UndoCount),
              abs(boxes[2].Length.Value - 30.0) < 1e-9 and doc.UndoCount == undo)

        # ---- a refused value: red with the reason, snaps back on release
        c = cell(0)
        undo, mark = doc.UndoCount, len(sliders.TELEMETRY)
        start_index = c.control.value()
        c.control.setSliderDown(True)
        c.control.setValue(0)  # Length 0: the box cannot be built
        until(lambda: landed(mark, 0), 60)
        item = value_item(0)
        red = item is not None and item.foreground().color().name() == sliders.RED
        check("refused Length 0: the value cell is red with the reason (%r)" % (item and item.toolTip()),
              red and "refused" in item.toolTip())
        c.control.setSliderDown(False)
        settle(1.0)
        check("refused on release: the slider snaps back (%d == %d), Length 30 (%s), no undo step (%d -> %d)"
              % (c.control.value(), start_index, boxes[0].Length.Value, undo, doc.UndoCount),
              c.control.value() == start_index and abs(boxes[0].Length.Value - 30.0) < 1e-9 and doc.UndoCount == undo)
        # good, then refused, then release: back to the last good value, committed as one step
        c = cell(0)
        undo, mark = doc.UndoCount, len(sliders.TELEMETRY)
        c.control.setSliderDown(True)
        c.control.setValue(c.scale.index_of(40.0))
        until(lambda: landed(mark, 0), 60)
        settle(0.2)
        mark2 = len(sliders.TELEMETRY)
        c.control.setValue(0)
        until(lambda: landed(mark2, 0), 60)
        c.control.setSliderDown(False)
        check("good 40 then refused 0, released: the last good 40 is committed as one step (%s, %d -> %d)"
              % (boxes[0].Length.Value, undo, doc.UndoCount), until(committed(0, 40.0, undo), 60))
        FoamGui.runCommand("Std_Undo")
        until(lambda: abs(boxes[0].Length.Value - 30.0) < 1e-9, 15)

        # ---- a keyboard step is one undo step
        c = cell(3)
        undo = doc.UndoCount
        expected = c.scale.value_at(c.control.value() + 1)
        c.control.setFocus()
        QtWidgets.QApplication.sendEvent(c.control, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right,
                                                                     QtCore.Qt.NoModifier))
        check("a Right-arrow step on P3: Length %s == %s, one undo step (%d -> %d)"
              % (boxes[3].Length.Value, expected, undo, doc.UndoCount), until(committed(3, expected, undo), 60))
        FoamGui.runCommand("Std_Undo")
        until(lambda: abs(boxes[3].Length.Value - 30.0) < 1e-9, 15)

        # ---- Rebuild on Enter unticked: release asks Apply Variant / Discard
        dock._foamcad_auto_rebuild.setChecked(False)
        c = cell(4)
        undo, mark = doc.UndoCount, len(sliders.TELEMETRY)
        c.control.setSliderDown(True)
        c.control.setValue(c.scale.index_of(20.0))
        until(lambda: landed(mark, 4), 60)
        c.control.setSliderDown(False)
        check("unticked: release makes a pending design point (%s); model unchanged (%s), no undo step"
              % (sorted(dock._foamcad_pending), boxes[4].Length.Value),
              until(lambda: exports[4] in dock._foamcad_pending, 10)
              and abs(boxes[4].Length.Value - 30.0) < 1e-9 and doc.UndoCount == undo
              and dock._foamcad_pending_box.isVisible())
        panel_param.discard_pending()
        settle()
        dock._foamcad_auto_rebuild.setChecked(True)

        # ---- range preview: Minimum..Maximum and back to the start, no model change, no undo step
        dock._foamcad_preview_steps.setValue(4)
        undo, mark = doc.UndoCount, len(sliders.TELEMETRY)
        button = dock.findChild(QtWidgets.QToolButton, "FoamCADParamRangePreview_" + exports[5])
        check("P5 has a range preview button", button is not None)
        button.click()
        run = dock._foamcad_range_preview
        until(lambda: run.done, 120)
        frames = [r["values"][exports[5]].value for r in landed(mark, 5)]
        check("range preview showed 10, 22.5, 35, 47.5, 60 (%s)" % frames, frames == [10.0, 22.5, 35.0, 47.5, 60.0])
        check("range preview returned to the start: Length 30 (%s), no undo step (%d -> %d), overlay gone"
              % (boxes[5].Length.Value, undo, doc.UndoCount),
              abs(boxes[5].Length.Value - 30.0) < 1e-9 and doc.UndoCount == undo and preview._OVERLAY[0] is None)
        # Esc stops a range preview
        dock._foamcad_preview_steps.setValue(40)
        panel_param.range_preview_all()
        run = dock._foamcad_range_preview
        settle(1.0)
        QtWidgets.QApplication.sendEvent(dock, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                               QtCore.Qt.NoModifier))
        settle(0.5)
        check("Esc stops Preview all (frame %d of %d) and removes the overlay" % (run.index, len(run.frames)),
              run.done and run.index < len(run.frames) and preview._OVERLAY[0] is None)
        # F-12-8: another document made active ends it too (it stood still for good, the overlay on screen)
        panel_param.range_preview_all()
        run = dock._foamcad_range_preview
        settle(1.0)
        other = FoamApp.newDocument("OtherRange")
        settle(1.0)
        check("a document switch stops Preview all (frame %d of %d) and removes the overlay" % (
            run.index, len(run.frames)), run.done and run.index < len(run.frames) and preview._OVERLAY[0] is None)
        FoamApp.closeDocument(other.Name)
        FoamApp.setActiveDocument(doc.Name)
        settle(1.0)
        dock._foamcad_preview_steps.setValue(10)

        # ---- the Sliders view lists exactly the ranged parameters
        dock._foamcad_sliders_view.setChecked(True)
        settle()
        compact = dock.findChild(QtWidgets.QTableWidget, "FoamCADParamSliders")
        listed = sorted(compact.item(i, 0).data(QtCore.Qt.UserRole) for i in range(compact.rowCount()))
        want = sorted(exports[i] for i in range(8))
        check("the Sliders view lists exactly P0..P7 (%s)" % listed, compact.isVisible() and listed == want)
        check("the Sliders view has a slider per row", all(
            compact.findChild(QtWidgets.QWidget, "FoamCADParamSlider_" + name) is not None for name in want))
        dock._foamcad_sliders_view.setChecked(False)
        settle()

        # ---- typing a Max makes P8's slider appear at once
        table = dock._foamcad_table
        row8 = next(i for i in range(table.rowCount())
                    if table.item(i, panel_param._EXPORT_COLUMN).text() == exports[8])
        table.item(row8, panel_param._MAX_COLUMN).setText("80 mm")
        check("typing Max 80 mm on P8 gives it a slider at once (PARAM.REPLACE)",
              until(lambda: cell(8) is not None, 30))
        check("no modal box was shown (%s)" % modals, not modals)
        rows = [r for r in sliders.TELEMETRY if "gui_ms" in r]
        print("  GUI ms per tick: max %.2f, median %.2f over %d ticks" % (
            max(r["gui_ms"] for r in rows), sorted(r["gui_ms"] for r in rows)[len(rows) // 2], len(rows)), flush=True)
        work = sorted(r["compute_ms"] for r in rows if r.get("compute_ms") is not None)
        if work:
            print("  worker latency ms: median %.1f, max %.1f over %d" % (work[len(work) // 2], work[-1], len(work)),
                  flush=True)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        panel_param._tell = real_tell
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("P28 PS-1 SLIDERS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_ps1_sliders_gui_check"):
    sys.exit(main())
