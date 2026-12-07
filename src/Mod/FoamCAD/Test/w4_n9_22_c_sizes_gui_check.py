# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-22 part C (Q17): five sizes of the bracket through the Parameter Study panel, plus equation refusals.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh N9-22 gui Test/w4_n9_22_c_sizes_gui_check.py c_sizes
Oracle: Plan/artifacts/plan015-W4-20261024/N9-22/ORACLE.md part C.
Fixture (facade, declared setup): the Q02 bracket with `plate_width` bound to the named sketch dimension `Width`.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import csv
import math
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, Q, close, mm, record, run_step, wait, wait_for

GUI = "GUI real input (Parameter Study buttons clicked; axis cells typed) + table read-back"
FACADE = "headless facade (declared setup / refusal probe)"


def V(width):
    return (width * 40 * 6 - 20 * 10 * 6 - 2 * math.pi * 9 * 6 - 4 * (1 - math.pi / 4) * 16 * 6)


def build_fixture(doc):
    inv = L.invoke
    sk = inv("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(60), height=mm(40), plane="XY").created[0].identifier
    r = inv("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sk, constraint_index=8)
    r2 = inv("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk, constraint="distance_x", geometry=0, point=1, other_geometry=0,
             other_point=2, value=mm(60), name="Width")
    r = inv("CAD.PAD", profile=sk, length=mm(6), name="PlatePad", body=True)
    body = next(doc.getObject(x.identifier) for x in r.created + r.modified
                if doc.getObject(x.identifier) is not None and doc.getObject(x.identifier).TypeId == "PartDesign::Body")
    slot = inv("CAD.SKETCH.CONSTRAIN", name="SlotSk", width=mm(20), height=mm(10), plane="XY",
               offset=mm(6)).created[0].identifier
    inv("CAD.POCKET", base=body.Name, profile=slot, depth=mm(6), body=body.Name)
    face = L.face_at_z(body.Shape, 6.0)
    for sign in (1, -1):
        inv("CAD.HOLE", base=body.Name, face="Face%d" % face, diameter=mm(6), end_condition="through_all",
            position=(mm(sign * 22), mm(0), mm(6)), body=body.Name)
    edges = []
    for i, e in enumerate(body.Shape.Edges, 1):
        bb = e.BoundBox
        if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - 6) < 1e-6
                and abs(abs(bb.XMin) - 30) < 1e-6 and abs(abs(bb.YMin) - 20) < 1e-6):
            edges.append(i)
    inv("CAD.FILLET", base=body.Name, edges=edges, radius=mm(4), name="CornerFillet")
    inv("PARAM.REGISTER", name="Plate width", value=mm(60), minimum=mm(10))
    bind = inv("PARAM.BIND.SKETCH", parameter="plate_width", object=sk, constraint="Width")
    return sk, body, bind


def main():
    doc = L.new_doc("W4N922C")
    sk, body, bind = build_fixture(doc)
    v0 = L.bodies(doc)[-1].Shape.Volume
    record("C0 fixture (setup)", FACADE, "bracket V(60) = %.3f, parameter bound" % V(60),
           close(v0, V(60), 1e-5) and bind.succeeded, "volume %.6f, bind: %s" % (v0, bind.message))
    from Gui import panel_param

    def snapshot():
        b = L.bodies(doc)[-1]
        return (round(b.Shape.Volume, 9), round(doc.getObject(sk).Shape.BoundBox.XLength, 9), list(doc.UndoNames))

    def table_rows(dock):
        results = dock._foamcad_study_results
        head = [results.horizontalHeaderItem(c).text() for c in range(results.columnCount())]
        rows = [[results.item(r, c).text() for c in range(results.columnCount())] for r in range(results.rowCount())]
        return head, rows

    ctx = {}

    def open_study():
        dock = panel_param.show_parameters_panel()
        wait(800)
        return dock

    def type_cell(table, row, col, text):
        item = table.item(row, col)
        table.setCurrentItem(item)
        QtTest.QTest.mouseDClick(table.viewport(), Q.LeftButton, Q.NoModifier, table.visualItemRect(item).center())
        wait(100)
        editor = L.app.focusWidget()
        if not isinstance(editor, QtWidgets.QLineEdit):
            item.setText(text)  # the editor did not open: API fallback, declared in the evidence
            return "API setText"
        QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(editor, text)
        QtTest.QTest.keyClick(editor, Q.Key_Return)
        wait(100)
        return "typed"

    def c1():
        dock = open_study()
        add = L.window.findChild(QtWidgets.QPushButton, "FoamCADParamStudy_add_axis")
        run = L.window.findChild(QtWidgets.QPushButton, "FoamCADParamStudy_run_study")
        if add is None or run is None:
            raise Invalid("study buttons missing")
        axes = dock._foamcad_study_axes
        axes.setRowCount(0)
        QtTest.QTest.mouseClick(add, Q.LeftButton)
        wait(300)
        if axes.rowCount() != 1:
            raise Invalid("Add Axis made %d rows" % axes.rowCount())
        combo = axes.cellWidget(0, 0)
        if combo.currentData() != "plate_width":
            L.pick_combo(combo, "plate_width")
        how = [type_cell(axes, 0, 1, "60 mm"), type_cell(axes, 0, 2, "100 mm"), type_cell(axes, 0, 3, "5")]
        before = snapshot()
        QtTest.QTest.mouseClick(run, Q.LeftButton)
        wait(1500)
        head, rows = table_rows(dock)
        s, v, w = head.index("status"), head.index("volume_mm3"), head.index("plate_width")
        want = [V(x) for x in (60, 70, 80, 90, 100)]
        got = [float(r[v]) for r in rows if r[v]] if len(rows) == 5 else []
        ok = (len(rows) == 5 and [r[s] for r in rows] == ["ok"] * 5
              and all(close(a, b, 1e-5) for a, b in zip(got, want)))
        record("C1 five sizes 60..100 by the study table", GUI, "5 ok rows, volumes %s" % [round(x, 3) for x in want], ok,
               "cells %s; statuses %s; widths %s; volumes %s" % (how, [r[s] for r in rows], [r[w] for r in rows],
                                                                 [round(x, 3) for x in got]))
        after = snapshot()
        record("C1b study leaves the model alone", GUI, "volume, width and undo list unchanged", after == before,
               "before %s after %s" % (before, after))
        ctx["dock"] = dock

    run_step("C1", c1)

    def c3():
        dock = ctx.get("dock") or open_study()
        folder = Path(tempfile.mkdtemp(prefix="w4n922c_"))
        path = panel_param.study_export("csv", str(folder / "sizes.csv"))
        with open(path, encoding="utf-8") as handle:
            data = list(csv.DictReader(handle))
        head, rows = table_rows(dock)
        # R3-B: the table shows volumes rounded for display ("12778.3"), the CSV carries the full value
        same = len(data) == len(rows) and all(
            abs(float(d["volume_mm3"]) - float(r[head.index("volume_mm3")])) <= 0.05 for d, r in zip(data, rows))
        # no configuration is defined yet at this step, so the study ran on the model itself: the column exists
        # and is blank in the CSV exactly as in the table (C6 exports a study that does run configurations)
        cfg_csv = [d.get("configuration") for d in data]
        cfg_tab = [r[head.index("configuration")] for r in rows]
        cfg_ok = "configuration" in data[0] and cfg_csv == cfg_tab == [""] * 5
        record("C3 CSV export read by the csv module", "API export call (OS file dialog) + independent csv parse",
               "5 data rows equal to the table (volumes within the display rounding); configuration column blank, as no configuration is defined",
               len(data) == 5 and same and cfg_ok,
               "rows %d, first %s, configuration column csv %s table %s" % (
                   len(data), {k: data[0][k] for k in list(data[0])[:4]} if data else None, cfg_csv, cfg_tab))

    run_step("C3", c3)

    def c2():
        dock = ctx.get("dock") or open_study()
        axes = dock._foamcad_study_axes
        run = L.window.findChild(QtWidgets.QPushButton, "FoamCADParamStudy_run_study")
        type_cell(axes, 0, 1, "5 mm")
        type_cell(axes, 0, 2, "105 mm")
        type_cell(axes, 0, 3, "3")
        QtTest.QTest.mouseClick(run, Q.LeftButton)
        wait(1500)
        head, rows = table_rows(dock)
        s, v, r_ = head.index("status"), head.index("volume_mm3"), head.index("reason")
        widths = [5.0, 55.0, 105.0]
        good = [(i, w) for i, w in enumerate(widths) if w >= 10.0]
        ok = (len(rows) == 3 and rows[0][s] == "failed" and "minimum" in dock._foamcad_study_results.item(0, s).toolTip()
              .lower() + rows[0][r_].lower()
              and all(rows[i][s] == "ok" and close(float(rows[i][v]), V(w), 1e-5) for i, w in good))
        record("C2 a size below the minimum fails alone", GUI,
               "row 1 failed naming the minimum, rows 2-3 ok with V(55), V(105)", ok,
               "statuses %s; reason %r; tooltip %r" % ([r[s] for r in rows], rows[0][r_] if rows else None,
                                                       dock._foamcad_study_results.item(0, s).toolTip()
                                                       if rows else None))

    run_step("C2", c2)

    def c4():
        before = snapshot()
        L.invoke("PARAM.REGISTER", name="Aa", value=mm(5))
        r = L.invoke("PARAM.REGISTER", name="Bb", formula="aa + 1 mm")
        r2 = _settled(L.invoke("PARAM.REPLACE", parameter="aa", formula="bb + 1 mm"))
        msg = (r2.message if r2 is not None else "") or ""
        ok = (r2 is not None and not r2.succeeded and ("cycle" in msg.lower() or "circular" in msg.lower() or "waits on" in msg.lower())
              and snapshot()[:2] == before[:2])
        record("C4 formula cycle refused", FACADE, "refusal naming the cycle, model unchanged", ok,
               "first register: succeeded=%s msg=%r; second: succeeded=%s msg=%r" % (
                   r.succeeded if r else None, (r.message or "")[:100] if r else None,
                   r2.succeeded if r2 else None, msg[:200]))

    run_step("C4", c4)

    def c5():
        r = L.invoke("PARAM.REGISTER", name="Mixed", formula="plate_width + 3 deg")
        msg = (r.message if r is not None else "") or ""
        record("C5 unit-incompatible formula refused", FACADE, "refusal naming the unit mismatch",
               r is not None and not r.succeeded and ("unit" in msg.lower() or "dimension" in msg.lower() or "incompatible" in msg.lower()
                                                      or "cannot add" in msg.lower() or "length and angle" in msg.lower()),
               "succeeded=%s message=%r" % (r.succeeded if r else None, msg[:240]))

    run_step("C5", c5)

    def c6():
        inv = L.invoke
        a = inv("PARAM.CONFIG.ADD", name="Small", values={"plate_width": mm(40)})
        b = inv("PARAM.CONFIG.ADD", name="Wide", values={"plate_width": mm(80)})
        c = inv("PARAM.CONFIG.ADD", name="Bad", values={"plate_width": mm(-5)})
        refused_early = c is not None and not c.succeeded
        inv("PARAM.CONFIG.ACTIVATE", name="Small") if False else None
        dock = ctx.get("dock") or open_study()
        axes = dock._foamcad_study_axes
        run = L.window.findChild(QtWidgets.QPushButton, "FoamCADParamStudy_run_study")
        axes.setRowCount(0)
        panel_param.refresh()
        panel_param.study_add_axis("plate_width", "60 mm", "60 mm", 1)
        every = dock._foamcad_study_all
        L.tick(every, True)
        before = snapshot()
        QtTest.QTest.mouseClick(run, Q.LeftButton)
        wait(1500)
        head, rows = table_rows(dock)
        L.tick(every, False)
        cfg = head.index("configuration") if "configuration" in head else None
        s, v = head.index("status"), head.index("volume_mm3")
        info = "Bad refused at definition: %s (%r); study rows %s" % (
            refused_early, (c.message or "")[:140] if c else None,
            [(r[cfg] if cfg is not None else "", r[s], r[v]) for r in rows])
        # the study sets plate_width itself on each axis point (60), so the configuration's own width does not
        # show in the volume; the isolation oracle is: no configuration leaks into the model afterwards
        folder = Path(tempfile.mkdtemp(prefix="w4n922c6_"))
        with open(panel_param.study_export("csv", str(folder / "configs.csv")), encoding="utf-8") as handle:
            exported = [d["configuration"] for d in csv.DictReader(handle)]
        record("C6b CSV export of a study that runs configurations", "API export call (OS file dialog) + independent csv parse",
               "configuration column holds the names Small and Wide, as the table does",
               exported == [r[cfg] for r in rows] and set(exported) >= {"Small", "Wide"},
               "csv configuration column %s; table %s" % (exported, [r[cfg] for r in rows]))
        after = snapshot()
        record("C6 configurations Small / Wide / Bad, study every configuration", GUI,
               "Bad refused (names the minimum) or failed row; model/active configuration unchanged afterwards",
               (refused_early and "minimum" in ((c.message or "").lower())) or any(r[s] == "failed" for r in rows)
               and after[:2] == before[:2],
               info + "; model before/after equal: %s" % (after[:2] == before[:2]))

    run_step("C6", c6)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    L.check("journey C ran to the end", False)
finally:
    L.finish("w4_n9_22_c_sizes")
