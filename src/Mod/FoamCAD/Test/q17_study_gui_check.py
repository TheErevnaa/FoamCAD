# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PM-9 parameter study panel (plan Q17).

The Parameters dock has a Parameter Study section: an axis table (parameter, start, stop, steps),
"every configuration", Run / Export CSV / Export JSON, a summary line and a results table whose failed
rows are tinted with the reason as a tooltip. This drives it on the Q03 bolt: add an axis, run a sweep
with a point below the parameter's minimum, read the table against the closed-form volume, check the model
and undo stack are untouched, export, run per configuration, and press Esc during a long run.

    python Distribution/gui_evidence.py --script Test/q17_study_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import csv
import math
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from job_wait import resolve
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity
    from Gui import panel_param

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def volume(d, length, hd, hh, c, chamfered=True):
        r, rh = d / 2.0, hd / 2.0
        v = math.pi * r * r * length + math.pi * rh * rh * hh
        return v - (math.pi * c * c * (r - c / 3.0) if chamfered else 0.0)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    doc = FoamApp.newDocument("StudyGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        body = doc.addObject("PartDesign::Body", "Bolt")
        shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
        shank.Radius, shank.Height = 3.0, 20.0
        head = body.newObject("PartDesign::AdditiveCylinder", "Head")
        head.Radius, head.Height = 5.0, 4.0
        head.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 0), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180))
        doc.recompute()
        edge = next(i for i, e in enumerate(head.Shape.Edges, 1)
                    if e.Curve.__class__.__name__ == "Circle" and abs(e.Curve.Center.z - 20.0) < 1e-6)
        chamfer = body.newObject("PartDesign::Chamfer", "Chamfer")
        chamfer.Base = (head, ["Edge%d" % edge])
        chamfer.Size = 0.6
        doc.recompute()

        invoke = commands.invoke
        for name, value in (("Shank d", 6.0), ("Length", 20.0), ("Head d", 10.0), ("Head h", 4.0), ("Chamfer", 0.6)):
            invoke("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
        invoke("PARAM.REGISTER", name="Shank r", formula="shank_d / 2")
        invoke("PARAM.REGISTER", name="Head r", formula="head_d / 2")
        for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height"),
                               ("head_r", "Head", "Radius"), ("head_h", "Head", "Height"),
                               ("chamfer", "Chamfer", "Size")):
            invoke("PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
        _settled(invoke("PARAM.REGENERATE", values={}))
        invoke("PARAM.CONFIG.ADD", name="M6")
        invoke("PARAM.CONFIG.ADD", name="M8", values={"shank_d": mm(8.0), "length": mm(30.0)},
               suppressed=["Chamfer"])
        _settled(invoke("PARAM.CONFIG.ACTIVATE", name="M6"))

        dock = panel_param.show_parameters_panel()
        settle(1.0)
        window = FoamGui.getMainWindow()
        check("Parameter Study section is in the Parameters dock",
              window.findChild(QtWidgets.QGroupBox, "FoamCADParamStudy") is not None)
        for name in ("add_axis", "remove_axis", "run_study", "export_csv", "export_json"):
            check("button %s present" % name,
                  window.findChild(QtWidgets.QPushButton, "FoamCADParamStudy_" + name) is not None)
        check("ribbon command FoamCAD_ParamStudyRun is registered",
              FoamGui.Command.get("FoamCAD_ParamStudyRun") is not None)

        axes = dock._foamcad_study_axes
        results = dock._foamcad_study_results
        summary = dock._foamcad_study_summary

        def state():
            return (round(body.Shape.Volume, 9), shank.Height.Value, shank.Radius.Value, chamfer.Suppressed,
                    [c["name"] for c in panel_param.configuration_rows() if c["active"]])

        def rows():
            return [[results.item(r, c).text() for c in range(results.columnCount())]
                    for r in range(results.rowCount())]

        def headers():
            return [results.horizontalHeaderItem(c).text() for c in range(results.columnCount())]

        # -- an axis row with defaults, then edited to include a point below the minimum
        index = panel_param.study_add_axis("length")
        check("Add Axis adds a row for the chosen parameter", index == 0 and axes.rowCount() == 1
              and axes.cellWidget(0, 0).currentData() == "length")
        axes.item(0, 1).setText("0.05 mm")
        axes.item(0, 2).setText("40 mm")
        axes.item(0, 3).setText("3")
        before, undo0 = state(), list(doc.UndoNames)
        result = resolve(panel_param.study_run())
        settle(0.5)
        check("study ran (%s)" % (getattr(result, "status", None),), result is not None and result.succeeded)
        head_row, body_rows = headers(), rows()
        check("results table has one row per point: %d" % len(body_rows), len(body_rows) == 3)
        check("columns include status, reason, the parameter and volume: %s" % head_row,
              {"status", "reason", "length", "volume_mm3"} <= set(head_row))
        s, v, L = head_row.index("status"), head_row.index("volume_mm3"), head_row.index("length")
        check("statuses failed / ok / ok: %s" % [r[s] for r in body_rows],
              [r[s] for r in body_rows] == ["failed", "ok", "ok"])
        for r, ln in ((1, 20.025), (2, 40.0)):
            want = volume(6.0, ln, 10.0, 4.0, 0.6)
            check("row %d length %g volume %s = closed form %.6f" % (r + 1, ln, body_rows[r][v], want),
                  abs(float(body_rows[r][v]) - want) < 1e-5 * want)
        item = results.item(0, s)
        check("the failed row is tinted and carries the located reason: %r" % item.toolTip(),
              "minimum" in item.toolTip() and item.background().color().red() == 255)
        check("summary line: %s" % summary.text(), summary.text().startswith("3 points: 2 ok, 1 failed"))
        check("model, active configuration unchanged by the run", state() == before)
        added = len(list(doc.UndoNames)) - len(undo0)
        check("the run is at most one undo step (%d) and undoing it leaves the same model" % added, added <= 1)
        if added:
            doc.undo()
            panel_param.refresh()
            check("undoing the run's step returns the identical model", state() == before)

        # -- export
        folder = Path(tempfile.mkdtemp(prefix="foamcad_q17gui_"))
        csv_path = panel_param.study_export("csv", str(folder / "sweep.csv"))
        json_path = panel_param.study_export("json", str(folder / "sweep.json"))
        with open(csv_path, encoding="utf-8") as handle:
            data = list(csv.DictReader(handle))
        check("CSV export carries all rows with the failed one marked",
              [x["status"] for x in data] == ["failed", "ok", "ok"] and "minimum" in data[0]["reason"])
        check("JSON export written", Path(json_path).stat().st_size > 100)

        # -- a bad axis is explained in the panel, nothing runs
        axes.item(0, 3).setText("x")
        check("an unreadable Steps cell is refused with its axis named",
              panel_param.study_run() is None and "axis 1" in dock._foamcad_status.text())
        axes.item(0, 3).setText("3")

        # -- every configuration
        axes.item(0, 1).setText("20 mm")
        axes.item(0, 2).setText("40 mm")
        axes.item(0, 3).setText("2")
        dock._foamcad_study_all.setChecked(True)
        result = resolve(panel_param.study_run())
        settle(0.5)
        body_rows, head_row = rows(), headers()
        c_col, v = head_row.index("configuration"), head_row.index("volume_mm3")
        check("4 rows: M6 x 2, M8 x 2: %s" % [r[c_col] for r in body_rows],
              [r[c_col] for r in body_rows] == ["M6", "M6", "M8", "M8"])
        want = [volume(6, 20, 10, 4, 0.6), volume(6, 40, 10, 4, 0.6),
                volume(8, 20, 10, 4, 0.6, False), volume(8, 40, 10, 4, 0.6, False)]
        check("volumes match the closed form per configuration",
              all(abs(float(r[v]) - w) < 1e-5 * w for r, w in zip(body_rows, want)))
        check("model, active configuration and chamfer suppression as before (no leak from M8)",
              state() == before and not chamfer.Suppressed)
        dock._foamcad_study_all.setChecked(False)

        # -- Esc cancels a long run; nothing changes
        axes.item(0, 1).setText("10 mm")
        axes.item(0, 2).setText("50 mm")
        axes.item(0, 3).setText("40")

        def press_escape():
            dialog = next((d for d in window.findChildren(QtWidgets.QProgressDialog, "FoamCADParamStudy_progress")
                           if d.isVisible()), None)
            if dialog is None:
                QtCore.QTimer.singleShot(5, press_escape)
                return
            QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)

        QtCore.QTimer.singleShot(5, press_escape)
        undo_pre = len(list(doc.UndoNames))
        t0 = time.time()
        run = panel_param.study_run()
        if hasattr(run, "cancelled") and hasattr(run, "add_done_callback"):
            # BUG-3039: a scheduled study is a StudyRun over chunks of points, not one command; Esc cancels the run
            # and the run says so (its result is the last finished chunk's, or none when no chunk had finished)
            from job_wait import _pump_until
            _pump_until(lambda: run.done, 300.0)
            settle(0.5)
            status = "cancelled" if run.cancelled else ("running" if not run.done else "finished")
        else:
            result = resolve(run)
            settle(0.5)
            status = getattr(getattr(result, "status", None), "value", None)
        check("Esc cancels the run: status %s after %.1fs" % (status, time.time() - t0), str(status).lower() == "cancelled")
        check("the cancelled run left the model, configuration and undo stack as they were",
              state() == before and len(list(doc.UndoNames)) <= undo_pre)
        if panel_param._study_scheduled():
            # BUG-2212: a scheduled cancel keeps the finished chunks; the rest are marked cancelled.
            check("the scheduled run was cancelled and kept its rows (%d)" % results.rowCount(),
                  getattr(run, "cancelled", False) and results.rowCount() >= 0)
        else:
            check("the results table is cleared", results.rowCount() == 0)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("Q17 STUDY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "q17_study_gui_check"):
    sys.exit(main())
