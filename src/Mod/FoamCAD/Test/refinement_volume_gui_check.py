# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Refinement Volume per-side margins and flow.

Drives Prepare > Refinement Volume from the ribbon on a 40 x 30 x 20 mm block:

- the panel opens Uniform with one Margin; turning Uniform off shows
  -X/+X/-Y/+Y/-Z/+Z margins seeded from it, and puts one in-canvas handle on
  every side, each with an unpickable label;
- dragging the +X side handle's dragger (the callbacks the view's trampoline
  calls) changes only +X margin, and the handle rides on the +X face;
- a flow direction shows the upstream/downstream (wake) extensions and their
  handles beyond the flow faces; a picked face fills Flow reference;
- the live preview draws, Esc cancels with no object and no undo step, and
  Enter commits one undo step whose box carries the margin properties.

    python Distribution/gui_evidence.py --script Test/refinement_volume_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from Gui import preview as preview_module
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            app.processEvents()
            time.sleep(0.05)
        return condition()

    def tab(label):
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == label:
                    tabs.setCurrentIndex(index)
        settle()

    def press(name):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        if button is None:
            button = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
        ok = button is not None and button.isEnabled()
        check("ribbon control %s is there and enabled" % name, ok)
        if ok:
            button.trigger() if isinstance(button, QtGui.QAction) else button.click()
        settle()

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock, (getattr(dock, "_foamcad_fields", {}) if dock is not None else {})

    def handles(dock):
        main = getattr(dock, "_foamcad_handle", None)
        if main is None:
            return {}
        return {h.name: h for h in (main,) + tuple(main.companions)}

    def unpickable(handle):
        # PLAN-024 2-B: the labels left the scene graph (Qt widgets over the view), so none can take a Coin pick
        return getattr(handle, "label_group", None) is None and getattr(handle, "layer", None) is not None

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton,
                                pos=QtCore.QPoint(8, widget.height() // 2))
        settle(0.4)

    def choose(combo, text):
        combo.setCurrentIndex(combo.findText(text))
        settle(0.4)

    def escape_out(dock):
        for _ in range(3):
            if not dock.isVisible():
                break
            QtTest.QTest.keyClick(app.focusWidget() or dock, QtCore.Qt.Key_Escape)
            settle(0.6)

    sides = ("margin_xmin", "margin_xmax", "margin_ymin", "margin_ymax", "margin_zmin", "margin_zmax")
    doc = FoamApp.newDocument("RefinementVolumeGUI")
    dock = None
    try:
        FoamApp.setActiveDocument(doc.Name)
        settle()
        _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block",
                        length=Quantity(40.0, "mm"), width=Quantity(30.0, "mm"),
                        height=Quantity(20.0, "mm")))
        block = doc.getObject("Block")
        FoamGui.SendMsgToActiveView("ViewFit")
        FoamGui.activeDocument().activeView().viewIsometric()

        def refinements():
            return [o for o in doc.Objects if o.TypeId == "Part::Box" and o.Name != "Block"]

        # -- 1. Uniform by default, then one handle per side ----------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(block)
        tab("Prepare")
        undo_before, count_before = len(doc.UndoNames), len(refinements())
        press("FoamCAD_RefinementVolume")
        dock, fields = options()
        expected = {"margin", "uniform", "flow_axis", "flow_ref", "reverse_flow",
                    "extend_upstream", "extend_downstream", "level", "name"} | set(sides)
        check("the panel has every option (%s)" % sorted(set(fields)),
              expected <= set(fields))
        uniform = fields["uniform"][0]
        check("Uniform is on, Margin shows and the per-side margins are hidden",
              uniform.isChecked() and fields["margin"][0].isVisible()
              and not any(fields[s][0].isVisible() for s in sides))
        check("flow defaults to None with its extensions hidden",
              fields["flow_axis"][0].currentText() == "None"
              and not fields["extend_downstream"][0].isVisible())
        check("uniform: one margin handle (%s)" % sorted(handles(dock)),
              sorted(handles(dock)) == ["margin"])
        margin = fields["margin"][0].value()
        click(uniform)
        check("Uniform off shows the six side margins, seeded from Margin (%.3g)" % margin,
              not uniform.isChecked() and not fields["margin"][0].isVisible()
              and all(fields[s][0].isVisible() and abs(fields[s][0].value() - margin) < 1e-9
                      for s in sides))
        settle(0.5)
        per_side = handles(dock)
        check("one in-canvas handle per side (%s)" % sorted(per_side), sorted(per_side) == sorted(sides))
        directions = {name: tuple(round(v, 6) for v in h.direction) for name, h in per_side.items()}
        print("  handle directions:", directions, flush=True)
        check("each side's handle points out of its own face",
              directions.get("margin_xmax") == (1.0, 0.0, 0.0)
              and directions.get("margin_zmin") == (0.0, 0.0, -1.0) and len(set(directions.values())) == 6)
        check("every handle label is unpickable", all(unpickable(h) for h in per_side.values()))

        # -- 2. A side handle drags only its own side ------------------------
        main = dock._foamcad_handle
        target = next((h for h in main.companions if h.name == "margin_xmax"), per_side["margin_xmax"])
        before = {s: fields[s][0].value() for s in sides}
        target.on_start(target.dragger)
        target.dragger.translation = (1.0, 0.0, 0.0)
        target.on_motion(target.dragger)
        target.on_finish(target.dragger)
        settle(0.6)
        after = {s: fields[s][0].value() for s in sides}
        print("  drag +X: %s -> %s (scale %.4g)" % (before["margin_xmax"], after["margin_xmax"],
                                                     target.scale), flush=True)
        check("dragging the +X handle grows only +X margin",
              after["margin_xmax"] > before["margin_xmax"] + 1e-6
              and all(abs(after[s] - before[s]) < 1e-9 for s in sides if s != "margin_xmax"))
        check("the main handle no longer pans or drags (moving=%s)" % main.moving, not main.moving)
        main = dock._foamcad_handle
        check("after the drag the pill handle takes +X margin for typing (%s)" % main.name,
              main.name == "margin_xmax")
        point = handles(dock)["margin_xmax"].handle_point()
        check("the +X handle rides on the +X face (x=%.4g)" % point.x,
              abs(point.x - (40.0 + after["margin_xmax"])) < 1e-6)

        # -- 3. Flow direction: extensions and their handles -----------------
        choose(fields["flow_axis"][0], "+x")
        check("a flow shows Reverse and both extensions",
              all(fields[k][0].isVisible() for k in ("reverse_flow", "extend_upstream", "extend_downstream"))
              and not fields["flow_ref"][0].isVisible())
        settle(0.4)
        flow_handles = handles(dock)
        check("extension handles join the side handles (%s)" % sorted(flow_handles),
              {"extend_upstream", "extend_downstream"} <= set(flow_handles))
        downstream = fields["extend_downstream"][0].value()
        wake = flow_handles["extend_downstream"].handle_point()
        check("the wake handle sits past the +X margin by the extension (x=%.4g)" % wake.x,
              abs(wake.x - (40.0 + after["margin_xmax"] + downstream)) < 1e-6)
        click(fields["reverse_flow"][0])
        settle(0.4)
        wake = handles(dock)["extend_downstream"].handle_point()
        check("Reverse puts the wake on -X (x=%.4g)" % wake.x,
              abs(wake.x - (0.0 - after["margin_xmin"] - downstream)) < 1e-6)
        dock._foamcad_request_preview()
        check("the live preview draws the box",
              wait_for(lambda: preview_module._OVERLAY[0] is not None, 30))

        # -- 4. Esc cancels -------------------------------------------------
        escape_out(dock)
        check("Esc closes the dock (visible=%s)" % dock.isVisible(), not dock.isVisible())
        check("... creates nothing and adds no undo step (%d -> %d)"
              % (undo_before, len(doc.UndoNames)),
              len(refinements()) == count_before and len(doc.UndoNames) == undo_before)
        check("... and leaves no preview", preview_module._OVERLAY[0] is None)

        # -- 5. A picked face fills Flow reference ---------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(block, "Face2")
        settle(0.3)
        press("FoamCAD_RefinementVolume")
        dock, fields = options()
        check("Flow reference is prefilled from the picked face (%r)" % fields["flow_ref"][0].text(),
              fields["flow_ref"][0].text() == "Block.Face2")
        choose(fields["flow_axis"][0], "Reference")
        check("Reference shows the Flow reference field", fields["flow_ref"][0].isVisible())
        settle(0.4)
        wake = handles(dock).get("extend_downstream")
        point = wake.handle_point() if wake is not None else None
        check("the wake handle follows the face normal (+X) (%s)" % (point,),
              point is not None and abs(point.x - (40.0 + fields["margin"][0].value()
                                                   + fields["extend_downstream"][0].value())) < 1e-6)
        escape_out(dock)
        check("Esc again leaves no undo step", len(doc.UndoNames) == undo_before)

        # -- 6. Enter commits one undo step ---------------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(block)
        press("FoamCAD_RefinementVolume")
        dock, fields = options()
        click(fields["uniform"][0])
        fields["margin_xmax"][0].setValue(10.0)
        fields["margin_zmin"][0].setValue(0.0)
        choose(fields["flow_axis"][0], "-y")
        fields["extend_downstream"][0].setValue(50.0)
        settle(0.3)
        field = fields["margin_ymax"][0]
        field.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(app.focusWidget() or field, QtCore.Qt.Key_Return)
        settle(2.0)
        made = refinements()[count_before:]
        check("Enter creates one refinement box as one undo step (%d new, undo %d -> %d)"
              % (len(made), undo_before, len(doc.UndoNames)),
              len(made) == 1 and len(doc.UndoNames) == undo_before + 1)
        if made:
            box = made[0]
            bb = box.Shape.BoundBox
            got = tuple(round(v, 6) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax))
            print("  committed box:", got, box.FlowDirection if hasattr(box, "FlowDirection") else None,
                  flush=True)
            check("the box is the per-side margins plus the -Y wake",
                  got == (-4.0, -54.0, 0.0, 50.0, 34.0, 24.0))
            check("it keeps editable margins and the flow (MarginXMax %s, %s, wake %s)"
                  % (box.MarginXMax, getattr(box, "FlowDirection", None),
                     getattr(box, "DownstreamExtension", None)),
                  abs(box.MarginXMax.Value - 10.0) < 1e-9 and box.FlowDirection == "-y"
                  and abs(box.DownstreamExtension.Value - 50.0) < 1e-9)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("REFINEMENT VOLUME GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "refinement_volume_gui_check"):
    sys.exit(main())
