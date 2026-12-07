# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 parity lane PC, the dynamic grid rows, through Display > Scene >
Dynamic Grid. Prints [PASS]/[FAIL] per parity row id.

On a box 100 mm wide lifted to z = 50: a new grid starts fitted (GR24); the panel labels and presets (GR28, GR29);
a change of style refits (GR23); the rose is dashed with N E S W (GR15, GR16); the Height moves a fixed grid and is
stored as its Placement (GR02); Add grid makes a second grid, both drawn (GR25); a sketch in edit hides the grids
(GR18); the Y axis is pure green (GR13, in grid.axes).
"""
import sys
import time
import traceback
from pathlib import Path

from job_wait import wait_idle  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.scene_fx import grid_view, offthread, scene_box
    from foamcad.scene import grid as g
    from foamcad.scene import model as m
    from foamcad.scene import objects as so

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = 0

    def check(row, label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s %s" % ("PASS" if condition else "FAIL", row, label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def drain(timeout=60.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if not (offthread.busy() or scene_box.busy()) and wait_idle(1.0):
                settle(0.3)
                if not (offthread.busy() or scene_box.busy()):
                    return True
            time.sleep(0.01)
        return False

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return found if found is not None and found.isVisible() else None

    def number(panel, name):
        return float(panel._foamcad_fields[name][0].value())

    def set_field(panel, name, value):
        widget = panel._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QAbstractButton):
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentText(str(value))
        elif hasattr(widget, "setValue"):
            widget.setValue(value)
        else:
            widget.setText(str(value))
        if panel._foamcad_preview is not None:
            panel._foamcad_preview()
        drain()

    def open_panel():
        FoamGui.runCommand("FoamCAD_DynamicGrid", 0)
        end = time.time() + 10
        while time.time() < end and dock() is None:
            settle(0.1)
        return dock()

    def done(panel):
        panel._foamcad_apply()
        wait_idle()
        drain()

    def label_of(panel, name):
        labels = [w.text() for w in panel.findChildren(QtWidgets.QLabel)
                  if w.buddy() is panel._foamcad_fields[name][0]]
        rows = [w.text() for w in panel.findChildren(QtWidgets.QLabel)]
        return labels[0] if labels else " | ".join(rows)

    doc = None
    try:
        doc = FoamApp.newDocument("P28PCGrid")
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 100, 100)
        box.Placement.Base = FoamApp.Vector(0, 0, 50)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        scene_box.ensure(doc)
        drain()
        fitted = g.fit(scene_box.box(doc), "Grid")

        # ---- GR24, GR28, GR29: a new grid's panel --------------------------------------
        panel = open_panel()
        if panel is None:
            raise RuntimeError("no options panel")
        check("GR24", "a new grid starts fitted %s (panel %.1f / %.1f)" % (fitted, number(panel, "size"),
              number(panel, "spacing")), fitted is not None and abs(number(panel, "size") - fitted[0]) < 1e-6
              and abs(number(panel, "spacing") - fitted[1]) < 1e-6)
        check("GR28", "the offset is 'Gap below the model' (%s)" % label_of(panel, "z_offset"),
              "Gap below the model" in label_of(panel, "z_offset"))
        swatches = [b for b in panel.findChildren(QtWidgets.QToolButton)
                    if b.objectName().startswith("FoamCADGridPreset_")]
        chips = panel.findChild(QtWidgets.QLabel, "FoamCADGridChips")
        check("GR29", "four line and four ground presets, chips '%s'" % (chips.text() if chips else None),
              len(swatches) == 8 and chips is not None and "Model bottom" in chips.text()
              and "Model size" in chips.text())
        blue = panel.findChild(QtWidgets.QToolButton, "FoamCADGridPreset_color_3d7bd6")
        if blue is not None:
            blue.click()
            drain()
        check("GR29", "a preset sets the line colour (%s)" % panel._foamcad_fields["color"][0].text(),
              panel._foamcad_fields["color"][0].text().lower() == "#3d7bd6")

        # ---- GR23, GR15, GR16: the compass rose ---------------------------------------------
        set_field(panel, "style", "Compass rose")
        rose = g.fit(scene_box.box(doc), "Compass rose")
        check("GR23", "a change of style refits the size to %s (panel %.1f)" % (rose, number(panel, "size")),
              rose is not None and abs(number(panel, "size") - rose[0]) < 1e-6)
        set_field(panel, "dynamic", False)
        done(panel)
        grid = so.grid_of(doc)
        state = grid_view.state(doc)
        item = state.get("grids", {}).get(grid.Name if grid is not None else "", {})
        check("GR16", "the rose shows N E S W (%r)" % item.get("letters"), item.get("letters") == "NESW")
        from pivy import coin

        node = grid_view._child(grid_view._object_group(FoamGui.activeView()), grid_view.NODE_NAME)
        search = coin.SoSearchAction()
        search.setType(coin.SoDrawStyle.getClassTypeId())
        search.setInterest(coin.SoSearchAction.ALL)
        search.apply(node)
        patterns = [search.getPaths()[i].getTail().linePattern.getValue() for i in range(search.getPaths().getLength())]
        check("GR15", "the rose circle is dashed 0xCCCC (%s)" % [hex(p) for p in patterns], 0xCCCC in patterns)
        check("GR13", "the Y axis is pure green %s" % (g.axes(1.0)[1][0],), g.axes(1.0)[1][0] == (0.0, 1.0, 0.0))

        # ---- GR02: the Height of a fixed grid is its Placement --------------------------------
        panel = open_panel()
        set_field(panel, "height", 25.0)
        z = grid_view.state(doc).get("at", (0, 0, None))[2]
        check("GR02", "the preview moves the fixed grid to z = 25 (%s)" % z, z is not None and abs(z - 25.0) < 1e-6)
        done(panel)
        stored = so.read_fields(so.grid_of(doc), m.GRID_FIELDS).get("placement")
        check("GR02", "Done stores Placement z = 25 (%s)" % (stored,), stored is not None and
              abs(stored[0][2] - 25.0) < 1e-6)

        # ---- GR25: a second grid --------------------------------------------------------------
        panel = open_panel()
        add = panel.findChild(QtWidgets.QPushButton, "FoamCADGridAdd")
        if add is not None:
            add.click()
            settle(0.5)
        panel = dock()
        if panel is not None:
            set_field(panel, "style", "Grid")
            set_field(panel, "dynamic", True)
            done(panel)
        names = [o.Name for o in so.grids_of(doc)]
        drawn = sorted(grid_view.state(doc).get("grids", {}))
        check("GR25", "Add grid makes a second grid, both drawn (%s / %s)" % (names, drawn),
              len(names) == 2 and drawn == sorted(names))
        panel = open_panel()
        pick = panel.findChild(QtWidgets.QComboBox, "FoamCADGridPick") if panel is not None else None
        check("GR25", "the panel picks between the grids (%s)" % (pick.count() if pick else None),
              pick is not None and pick.count() == 2)
        if dock() is not None:
            dock()._foamcad_close()
            drain()

        # ---- GR18: hidden while a sketch is in edit ------------------------------------------
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle(1.0)
        hidden = grid_view.state(doc)
        FoamGui.ActiveDocument.resetEdit()
        settle(1.0)
        back = grid_view.state(doc)
        check("GR18", "the grids hide in sketch edit and come back (%s -> %s)" % (hidden.get("shown"),
              back.get("shown")), hidden.get("sketch_hidden") and back.get("shown"))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("ALL", "the check ran to the end", False)
    finally:
        if dock() is not None:
            try:
                dock()._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("P28 PC grid GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_pc_grid_gui_check"):
    sys.exit(main())
