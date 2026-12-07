# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the Parameters panel's Apply Variant
reports only the objects the design point wrote (BUG-244).

Two boxes, each driven by its own parameter. A new value is typed into one
parameter's Value cell and the panel's own Apply Variant button is pressed.
PARAM.REGENERATE used to write every bound parameter, so "touched:" listed
both boxes whatever moved; it must now list the moved box only, and the other
box must keep its shape. A6-10 (PLAN-021 3E): with Rebuild on Enter ticked, a
typed value rebuilds the model at once, in one undo step. BUG-2478: a value set
whose regenerate is refused (a box height of 0) stays marked against the value
the model is built with, the dock counts it, Revert puts it back in one undo
step, a valid value regenerated clears it, and Undo brings the mark back.

    python Distribution/gui_evidence.py --script Test/param_apply_touched_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity
    from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
    from Gui import panel_param

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    modals = []
    real_tell = panel_param._tell
    panel_param._tell = lambda *args, **kw: modals.append(args)  # never block on a modal
    doc = FoamApp.newDocument("ParamApplyTouchedGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        boxes = {}
        for name, length in (("SpanBox", 40.0), ("DepthBox", 30.0)):
            box = doc.addObject("Part::Box", name)
            box.Length, box.Width, box.Height = length, 10.0, 10.0
            boxes[name] = box
        doc.recompute()

        for param, box, length in (("Span", "SpanBox", 40.0), ("Depth", "DepthBox", 30.0)):
            result = resolve(commands.invoke("PARAM.REGISTER", name=param, type="continuous", dimension="length",
                                     unit="mm", value=Quantity(length, "mm"), minimum=Quantity(5.0, "mm")))
            check("fixture: %s registered" % param, result is not None and result.succeeded)
            row = {r["display_name"]: r for r in panel_param.parameter_rows()}[param]
            bind = resolve(commands.invoke("PARAM.BIND.PROPERTY", parameter=row["export_name"],
                                   object=box, property="Length"))
            check("fixture: %s bound to %s.Length" % (param, box), bind is not None and bind.succeeded)
        volume_depth = boxes["DepthBox"].Shape.Volume

        dock = panel_param.show_parameters_panel()
        panel_param.refresh()
        settle()
        dock._foamcad_auto_rebuild.setChecked(False)  # A6-10: this check drives the pending Apply Variant flow
        table = dock._foamcad_table
        span_row = next((i for i in range(table.rowCount())
                         if (panel_param._row_at(table, i) or {}).get("display_name") == "Span"), None)
        check("the panel lists Span (%d rows)" % table.rowCount(), span_row is not None)
        table.item(span_row, panel_param._VALUE_COLUMN).setText("55 mm")
        settle()
        apply_button = next((b for b in dock.findChildren(QtWidgets.QPushButton)
                             if b.text() == "Apply Variant"), None)
        check("Apply Variant button is shown for the typed value",
              apply_button is not None and apply_button.isVisible() and apply_button.isEnabled())
        apply_button.click()
        settle(1.5)

        status = dock._foamcad_status.text()
        print("  status:\n    " + status.replace("\n", "\n    "), flush=True)
        touched = [line for line in status.splitlines() if line.startswith("touched:")]
        check("the result names what was touched (%s)" % touched, len(touched) == 1)
        listed = [s.strip() for s in touched[0].split(":", 1)[1].split(",")] if touched else []
        check("touched lists only SpanBox, the object the design point wrote (%s)" % listed,
              listed == ["SpanBox"])
        check("SpanBox was rebuilt: V %s == 55*10*10" % boxes["SpanBox"].Shape.Volume,
              abs(boxes["SpanBox"].Shape.Volume - 5500.0) < 1e-6)
        check("DepthBox kept its shape: V %s == %s" % (boxes["DepthBox"].Shape.Volume, volume_depth),
              abs(boxes["DepthBox"].Shape.Volume - volume_depth) < 1e-9 and boxes["DepthBox"].Length.Value == 30.0)
        check("no modal box was shown (%s)" % modals, not modals)

        # A6-10: with Rebuild on Enter ticked, a typed value rebuilds the model with no Apply Variant.
        dock._foamcad_auto_rebuild.setChecked(True)
        undo = doc.UndoCount
        table.item(span_row, panel_param._VALUE_COLUMN).setText("60 mm")
        settle(2.0)
        check("A6-10 typed 60 mm with Rebuild on Enter: SpanBox V %s == 60*10*10, nothing pending (%s)"
              % (boxes["SpanBox"].Shape.Volume, dict(dock._foamcad_pending)),
              abs(boxes["SpanBox"].Shape.Volume - 6000.0) < 1e-6 and not dock._foamcad_pending)
        check("A6-10 one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)

        # BUG-2478: a set value whose regenerate is refused, shown against the value the model is built with.
        def until(condition, seconds=8.0):
            end = time.time() + seconds
            while time.time() < end and not condition():
                settle(0.1)
            return condition()

        result = resolve(commands.invoke("PARAM.REGISTER", name="Lid", type="continuous", dimension="length",
                                 unit="mm", value=Quantity(10.0, "mm")))
        check("fixture: Lid registered (no minimum)", result is not None and result.succeeded)
        lid = {r["display_name"]: r for r in panel_param.parameter_rows()}["Lid"]["export_name"]
        bind = resolve(commands.invoke("PARAM.BIND.PROPERTY", parameter=lid, object="DepthBox", property="Height"))
        check("fixture: Lid bound to DepthBox.Height", bind is not None and bind.succeeded)
        panel_param.refresh()
        settle()
        banner = dock.findChild(QtWidgets.QWidget, "FoamCADParamRegeneratePending")
        banner_text = dock.findChild(QtWidgets.QLabel, "FoamCADParamRegeneratePendingText")
        regenerate = dock.findChild(QtWidgets.QPushButton, "FoamCADParamRegenerateNow")
        revert = dock.findChild(QtWidgets.QPushButton, "FoamCADParamRevertToModel")
        check("BUG-2478 the banner, Regenerate and Revert exist; hidden while every value is in step",
              None not in (banner, banner_text, regenerate, revert) and not banner.isVisible())

        def lid_cells():
            index = next((i for i in range(table.rowCount())
                          if (panel_param._row_at(table, i) or {}).get("display_name") == "Lid"), None)
            if index is None:
                return None, "", ""
            return (index, table.item(index, panel_param._VALUE_COLUMN).text(),
                    table.item(index, panel_param._ERROR_COLUMN).text())

        def set_only(text):
            table.item(lid_cells()[0], panel_param._VALUE_COLUMN).setText(text)
            settle()
            button = next((b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() == "Set Only"), None)
            button.click()

        dock._foamcad_auto_rebuild.setChecked(False)
        set_only("0 mm")
        check("BUG-2478 Set Only 0 mm: the banner reads '%s'" % banner_text.text(),
              until(banner.isVisible) and banner_text.text() == "1 parameter(s) changed since the last regenerate")
        regenerate.click()
        until(lambda: "rejected" in dock._foamcad_status.text())
        _, value, note = lid_cells()
        check("BUG-2478 Regenerate refused (%s); DepthBox keeps Height %s"
              % (dock._foamcad_status.text().splitlines()[0][:120], boxes["DepthBox"].Height.Value),
              "rejected" in dock._foamcad_status.text() and boxes["DepthBox"].Height.Value == 10.0)
        check("BUG-2478 the Lid row shows the set value and the model's ('%s' | '%s')" % (value, note),
              value.startswith("0") and "regenerate pending: model built with 10 mm" in note)
        check("BUG-2478 after the refusal the banner still counts 1 and Revert is enabled ('%s')" % banner_text.text(),
              banner.isVisible() and banner_text.text() == "1 parameter(s) changed since the last regenerate"
              and revert.isEnabled())

        undo = doc.UndoCount
        revert.click()
        until(lambda: not banner.isVisible())
        _, value, note = lid_cells()
        check("BUG-2478 Revert restores Lid to the model's 10 mm and clears the mark ('%s' | '%s', banner %s)"
              % (value, note, banner.isVisible()),
              value.startswith("10") and "pending" not in note and not banner.isVisible())
        check("BUG-2478 Revert is one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)

        set_only("12 mm")
        check("BUG-2478 Set Only 12 mm marks Lid again ('%s')" % banner_text.text(),
              until(banner.isVisible) and banner_text.text() == "1 parameter(s) changed since the last regenerate")
        regenerate.click()
        until(lambda: not banner.isVisible())
        _, value, note = lid_cells()
        check("BUG-2478 Regenerate with a valid value clears the mark (DepthBox Height %s, '%s' | '%s')"
              % (boxes["DepthBox"].Height.Value, value, note),
              boxes["DepthBox"].Height.Value == 12.0 and "pending" not in note and not banner.isVisible())

        import FoamGui
        FoamGui.runCommand("Std_Undo")
        check("BUG-2478 Undo of that regenerate brings the mark back without a manual Refresh ('%s')"
              % banner_text.text(),
              until(banner.isVisible) and "model built with 10 mm" in lid_cells()[2])
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        panel_param._tell = real_tell
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("PARAM APPLY TOUCHED GUI (BUG-244): %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "param_apply_touched_gui_check"):
    sys.exit(main())
