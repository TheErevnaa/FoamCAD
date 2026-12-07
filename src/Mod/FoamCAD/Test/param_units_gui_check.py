# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: CR-06 / PM-4 on the live Parameters panel.

The table shows unit, expression, value and an error column; the Register and
Edit dialogs refuse a bad expression inline (red message, OK disabled); a bad
value typed into a cell is refused in the cell; Apply Variant drives the model
through the expression; a range violation is refused with the model unchanged.

    python Distribution/gui_evidence.py --script Test/param_units_gui_check.py
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - A-D5: a routed command result, once it ended
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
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

    def row_index(table, export_name):
        for index in range(table.rowCount()):
            if table.item(index, 1).text() == export_name:
                return index
        return -1

    def cell(table, export_name, column):
        index = row_index(table, export_name)
        return table.item(index, panel_param._COLUMNS.index(column)).text()

    doc = FoamApp.newDocument("ParamUnitsGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        box = doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
        doc.recompute()
        def invoke(*args, **kwargs):  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
            return _settled(commands.invoke(*args, **kwargs))
        check("fixture: width", invoke("PARAM.REGISTER", name="Width", value=Quantity(20.0, "mm")).succeeded)
        check("fixture: tilt", invoke("PARAM.REGISTER", name="Tilt", value=Quantity(10.0, "deg")).succeeded)
        result = invoke("PARAM.REGISTER", name="Box length", formula="2*width + 10 mm",
                        maximum=Quantity(100.0, "mm"))
        check("fixture: box_length = 2*width + 10 mm (%s)" % getattr(result, "message", ""),
              result is not None and result.succeeded)
        invoke("PARAM.BIND.PROPERTY", parameter="box_length", object="Block", property="Length")
        invoke("PARAM.BIND.PROPERTY", parameter="width", object="Block", property="Width")

        dock = panel_param.show_parameters_panel()
        settle(1.0)
        dock._foamcad_auto_rebuild.setChecked(False)  # A6-10: this check drives the pending Apply Variant flow
        table = dock._foamcad_table
        headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
        for needed in ("Unit", "Expression", "Value", "Error"):
            check("column %s present %s" % (needed, headers), needed in headers)
        check("box_length row: expression %r" % cell(table, "box_length", "Expression"),
              cell(table, "box_length", "Expression") == "2*width + 10 mm")
        check("box_length row: value %s unit %s" % (cell(table, "box_length", "Value"),
                                                    cell(table, "box_length", "Unit")),
              float(cell(table, "box_length", "Value")) == 50.0 and cell(table, "box_length", "Unit") == "mm")
        check("error column empty for a sound table", cell(table, "box_length", "Error") == "")

        # -- Register dialog refuses a mismatch inline ----------------------
        dialog, _read = panel_param.build_register_dialog()
        fields = dialog._foamcad_fields
        fields["name"].setText("Bad")
        fields["formula"].setText("width + tilt")
        settle(0.2)
        message = fields["formula_error"].text()
        check("Register: length + angle refused inline (%s)" % message,
              "angle" in message and "length" in message and not fields["ok"].isEnabled())
        fields["formula"].setText("2*width + 5 mm")
        settle(0.2)
        check("Register: a valid expression clears the error and enables Register",
              fields["formula_error"].text() == "" and fields["ok"].isEnabled())
        fields["formula"].setText("width +")
        settle(0.2)
        check("Register: a syntax error is refused inline (%s)" % fields["formula_error"].text(),
              fields["formula_error"].text() != "" and not fields["ok"].isEnabled())
        dialog.reject()

        # -- Edit dialog refuses a cycle inline -----------------------------
        row = next(r for r in panel_param.parameter_rows() if r["export_name"] == "width")
        dialog, _read = panel_param.build_replace_dialog(row)
        fields = dialog._foamcad_fields
        fields["formula"].setText("box_length + 1 mm")
        settle(0.2)
        message = fields["formula_error"].text()
        check("Edit: a cycle is refused inline with its path (%s)" % message,
              "width -> box_length -> width" in message and not fields["ok"].isEnabled())
        dialog.reject()

        # -- Table cell: a bad value is refused in the cell ------------------
        index = row_index(table, "width")
        item = table.item(index, panel_param._VALUE_COLUMN)
        item.setText("abc")
        settle(0.2)
        check("cell: 'abc' refused inline (%s)" % item.toolTip(),
              item.toolTip().startswith("refused") and "width" not in dock._foamcad_pending)
        item.setText("200 mm")
        settle(0.2)
        check("cell: '200 mm' accepted as pending", "width" in dock._foamcad_pending)

        # -- Range violation: refused, model unchanged ------------------------
        before = (box.Length.Value, box.Width.Value)
        undo0 = doc.UndoCount
        panel_param.apply_variant()
        _idle()
        settle(0.8)
        status = dock._foamcad_status.text()
        check("range violation refused in the panel (%s)" % status.splitlines()[0],
              "maximum" in status and "rejected" in status.lower())
        check("model unchanged (%s -> %s) and no undo step" % (before, (box.Length.Value, box.Width.Value)),
              (box.Length.Value, box.Width.Value) == before and doc.UndoCount == undo0)

        # -- Apply 1 in: the expression drives the model, one undo step -------
        index = row_index(table, "width")
        item = table.item(index, panel_param._VALUE_COLUMN)
        item.setText("1 in")
        settle(0.2)
        undo0 = doc.UndoCount
        panel_param.apply_variant()
        _idle()
        settle(1.0)
        check("width 1 in -> Block.Length %.4f mm (want 60.8)" % box.Length.Value,
              abs(box.Length.Value - 60.8) < 1e-9)
        check("one undo step for the variant (%d)" % (doc.UndoCount - undo0), doc.UndoCount - undo0 == 1)
        table = dock._foamcad_table
        check("table refreshed: box_length shows %s" % cell(table, "box_length", "Value"),
              abs(float(cell(table, "box_length", "Value")) - 60.8) < 1e-9)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("PARAM UNITS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "param_units_gui_check"):
    sys.exit(main())
