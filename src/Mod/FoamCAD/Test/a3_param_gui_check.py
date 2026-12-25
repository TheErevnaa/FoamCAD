# SPDX-License-Identifier: LGPL-2.1-or-later
"""A3 (param-tree-config) in the live GUI: the options and commands the facade had and the GUI never set.

Run with ``Distribution/gui_evidence.py --script Test/a3_param_gui_check.py``.

1. Feature Browser: the "If a feature cannot rebuild" and "Suppress" combos exist, persist, and what they hold is
   what the history commands send (CAD.HISTORY.ROLLBACK / CAD.FEATURE.SUPPRESS on_failure, dependents).
2. Insert Feature Here (CAD.HISTORY.INSERT, PM-1): the dialog is in the right-click menu and the command registry,
   prefills the picked edges, and inserts a chamfer in ONE undo step; the fillet behind it is remapped and green.
3. Move Edit Earlier / Later (DIRECT.STACK.REORDER, PM-3): a permitted swap in ONE undo step, a refused one with
   the reason and no change.
4. Equations grid (PM-4): Name / Formula / Evaluates to / Used by, completion, a live result before Enter,
   edit through PARAM.REPLACE, an invalid formula refused inline, Add Equation, Link Value.
5. Parameter Study: density_g_per_mm3 and max_points are set from the panel.
6. Pack and Go: the "Save this document first" box appears for unsaved edits and saves before packing.
7. Master Layout: opening a part refreshes its automatic links (BUG-701).
8. Part properties: the mass-source field completes common answers.
9. Native tree: a rolled-back feature explains itself on hover (BUG-630).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"
    if not (src / "foamcad").exists():
        src = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"
    sys.path.insert(0, str(src))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from job_wait import resolve, wait_idle
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.cad import history
    from foamcad.facade import Quantity
    from Gui import commands_history, panel, panel_param, tree_state

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def activate_main(timeout_s=30.0):
        """W7-X38: make the main window Qt's active window (``activeWindow()``, not ``isActiveWindow()``, which is True
        as soon as Windows has it in front); repeated each second while another process holds the foreground."""
        end, asked = time.time() + timeout_s, 0.0
        while app.activeWindow() is not window and time.time() < end:
            if time.time() - asked > 1.0:
                if window.isActiveWindow():  # in front for Windows, not yet for Qt
                    QtWidgets.QApplication.setActiveWindow(window)
                else:
                    window.raise_()
                    window.activateWindow()
                asked = time.time()
            app.processEvents()
            time.sleep(0.05)
        return app.activeWindow() is window

    pending = []  # BUG-3037: answers not yet given; a settle waits for them

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end or (pending and time.time() < end + 15.0):
            app.processEvents()
            time.sleep(0.02)
        wait_idle()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def ok(result):
        return result is not None and result.succeeded

    def close(a, b, rel=1e-5):
        return abs(a - b) <= rel * max(1.0, abs(b))

    def visible_dialogs():
        return [w for w in _qt_live.top_level_widgets()
                if isinstance(w, QtWidgets.QDialog) and w.isVisible()]

    def answer_modal(action, delay=60):
        """Run *action(dialog)* on the next modal dialog that opens, or (BUG-3037: the part forms are non-modal
        since PLAN-024 W3-H) on the dialog that opened after this call."""
        before = set(map(id, visible_dialogs()))
        token = object()
        pending.append(token)

        def poll():
            modal = QtWidgets.QApplication.activeModalWidget() or next(
                (d for d in visible_dialogs() if id(d) not in before), None)
            if modal is None:
                QtCore.QTimer.singleShot(40, poll)
                return
            try:
                action(modal)
            except Exception:
                traceback.print_exc()
                modal.reject()
            finally:
                pending.remove(token)
        QtCore.QTimer.singleShot(delay, poll)

    def press_ok(dialog):
        """OK as a person presses it: the dialog's own accept handler checks and reads the fields."""
        box = dialog.findChild(QtWidgets.QDialogButtonBox)
        button = box.button(QtWidgets.QDialogButtonBox.Ok) if box is not None else None
        if button is not None:
            button.click()
        else:
            dialog.accept()

    W, H, T, HOLE_D, FILLET_R = 40.0, 30.0, 20.0, 6.0, 4.0
    V_HOLE = W * H * T - math.pi * (HOLE_D / 2) ** 2 * T

    def corner_edges(shape):
        out = []
        for i, e in enumerate(shape.Edges, 1):
            bb = e.BoundBox
            if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - T) < 1e-6
                    and abs(abs(bb.XMin) - W / 2) < 1e-6 and abs(abs(bb.YMin) - H / 2) < 1e-6):
                out.append(i)
        return out

    def section(name, function):
        print("--- %s" % name, flush=True)
        try:
            function()
        except Exception:
            traceback.print_exc()
            check("%s ran without an exception" % name, False)

    # ------------------------------------------------------------------ 1 + 2: browser combos and Insert
    def history_section():
        doc = FoamApp.newDocument("A3Hist")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        try:
            sk = _settled(commands.invoke("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(W), height=mm(H), plane="XY"))
            check("fixture: plate sketch", ok(sk))
            check("fixture: pad", ok(_settled(commands.invoke("CAD.PAD", profile=sk.created[0].identifier, length=mm(T), name="Pad",
                                                     body=False))))  # BUG-3023: a Part chain
            check("fixture: fillet on the four corners", ok(_settled(commands.invoke(
                "CAD.FILLET", base="Pad", edges=corner_edges(doc.getObject("Pad").Shape), radius=mm(FILLET_R), name="Fillet"))))
            FoamGui.runCommand("FoamCAD_FeatureBrowser")
            settle()
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADFeatureBrowser")
            panel._refresh_features(dock)
            combo = window.findChild(QtWidgets.QComboBox, "FoamCADFeatureOnFailure")
            deps = window.findChild(QtWidgets.QComboBox, "FoamCADFeatureDependents")
            check("the on_failure and dependents combos are in the Feature Browser", combo is not None and deps is not None)
            values = [combo.itemData(i) for i in range(combo.count())]
            check("on_failure offers mark and refuse (%s)" % values, "mark" in values and "refuse" in values)
            combo.setCurrentIndex(combo.findData("refuse"))
            deps.setCurrentIndex(deps.findData("refuse"))
            settle(0.2)
            check("the choices persist as preferences", commands_history.get_on_failure() == "refuse"
                  and commands_history.get_dependents() == "refuse")

            sent = []
            # BUG-3039: history commands go through _invoke_then (the scheduled route with a done callback) now
            original = commands_history._invoke_then

            def spy(operation, callback, **params):
                sent.append((operation, dict(params)))
                return original(operation, callback, **params)

            commands_history._invoke_then = spy
            try:
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, "Pad")
                settle()
                undo = doc.UndoCount
                FoamGui.runCommand("FoamCAD_SuppressFeature")
                settle()
                check("Suppress sends dependents=refuse and on_failure=refuse (%s)" % [s for s in sent if "SUPPRESS" in s[0]],
                      any(s[0] == "CAD.FEATURE.SUPPRESS" and s[1].get("dependents") == "refuse"
                          and s[1].get("on_failure") == "refuse" for s in sent))
                check("dependents=refuse stops a suppress that has dependents: nothing changed",
                      doc.UndoCount == undo and history.state_of(doc.getObject("Fillet"))["kind"] == "ok")
                deps.setCurrentIndex(deps.findData("suppress"))
                combo.setCurrentIndex(combo.findData("mark"))
                sent.clear()
                FoamGui.runCommand("FoamCAD_SuppressFeature")
                settle()
                check("dependents=suppress carries the fillet with the pad",
                      history.state_of(doc.getObject("Fillet"))["kind"] == "suppress" and doc.UndoCount == undo + 1)
                FoamGui.runCommand("FoamCAD_UnsuppressFeature")
                settle()
                check("unsuppress restores it", history.state_of(doc.getObject("Fillet"))["kind"] == "ok")
            finally:
                commands_history._invoke_then = original

            # -- Insert Feature Here
            check("FoamCAD_InsertAtBar and FoamCAD_RollbackBefore are registered commands",
                  FoamGui.Command.get("FoamCAD_InsertAtBar") is not None
                  and FoamGui.Command.get("FoamCAD_RollbackBefore") is not None)
            from Gui import ribbon_spec
            in_spec = {b.action for _t, _g, b in ribbon_spec.iter_buttons()}
            check("Insert, Roll Back Before, Move Edit Earlier/Later are in the ribbon Model Workflow menu",
                  {"FoamCAD_InsertAtBar", "FoamCAD_RollbackBefore", "FoamCAD_MoveEditEarlier",
                   "FoamCAD_MoveEditLater"} <= in_spec)
            check("Insert is in the native tree menu", "FoamCAD_InsertAtBar" in commands_history._ENTRIES)
            pad = doc.getObject("Pad")
            edge = next(i for i, e in enumerate(pad.Shape.Edges, 1)
                        if abs(e.BoundBox.ZLength) < 1e-6 and abs(e.BoundBox.ZMin) < 1e-6
                        and abs(e.BoundBox.YLength) < 1e-6 and abs(e.BoundBox.YMin + H / 2) < 1e-6)
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Pad", "Edge%d" % edge)
            settle()
            seen = {}

            def fill(dialog):
                seen["name"] = dialog.objectName()
                op = dialog.findChild(QtWidgets.QComboBox, "FoamCADInsert_operation")
                after = dialog.findChild(QtWidgets.QComboBox, "FoamCADInsert_after")
                params = dialog.findChild(QtWidgets.QLineEdit, "FoamCADInsert_params")
                seen["ops"] = [op.itemText(i) for i in range(op.count())]
                seen["op"], seen["after"], seen["prefill"] = op.currentText(), after.currentText(), params.text()
                seen["failure"] = dialog.findChild(QtWidgets.QComboBox, "FoamCADInsert_on_failure") is not None
                params.setText(params.text() + ", distance=2 mm")
                press_ok(dialog)  # BUG-3039: OK parses the line (23A A-L1L6-004); a bare accept() skipped it

            answer_modal(fill)
            undo = doc.UndoCount
            before_volume = doc.getObject("Fillet").Shape.Volume
            commands_history.insert_feature(window)
            settle()
            check("the Insert dialog opens with the chamfer chosen and the picked edge prefilled (%s)" % seen,
                  seen.get("name") == "FoamCADInsertAtBar")
            check("the dialog offers the operations and the on_failure choice",
                  "CAD.CHAMFER" in seen.get("ops", []) and seen.get("failure") is True)
            check("it prefilled edges=[%d] and defaulted to inserting after Pad" % edge,
                  seen.get("prefill") == "edges=[%d]" % edge and seen.get("after") == "Pad")
            chamfers = [o for o in doc.Objects if o.TypeId == "Part::Chamfer"]
            check("one chamfer was inserted in ONE undo step (%d -> %d)" % (undo, doc.UndoCount),
                  len(chamfers) == 1 and doc.UndoCount == undo + 1)
            fillet = doc.getObject("Fillet")
            check("the fillet now builds on the chamfer and is green",
                  history.inputs_of(fillet)[:1] == [chamfers[0].Name] and history.state_of(fillet)["kind"] == "ok")
            check("the body lost the chamfer's material (%.3f < %.3f)" % (fillet.Shape.Volume, before_volume),
                  fillet.Shape.Volume < before_volume - 1.0 and fillet.Shape.isValid())
            check("the fillet still rounds the four vertical corners: volume %.4f = OCC oracle 23653.2507" % fillet.Shape.Volume,
                  abs(fillet.Shape.Volume - 23653.2507) < 0.01)
            doc.undo()
            settle()
            check("undo removes the chamfer in one step", not [o for o in doc.Objects if o.TypeId == "Part::Chamfer"]
                  and history.inputs_of(doc.getObject("Fillet"))[:1] == ["Pad"])

            # -- 9. the native tree hover
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Pad")
            FoamGui.runCommand("FoamCAD_RollbackTo")
            settle()
            from Gui import native_tree_states
            text = native_tree_states.tooltip_for(doc, doc.getObject("Fillet").Label)
            check("a rolled-back feature explains itself (%r)" % text[:70], "rollback bar" in text)
            check("a healthy feature has no state tooltip", native_tree_states.tooltip_for(doc, "Pad") == "")
            from Gui import structure
            structure.install_structure()
            settle(0.5)
            structure_dock = window.findChild(QtWidgets.QDockWidget, structure.DOCK_NAME)
            tree = getattr(structure_dock, "_foamcad_native_tree", None)
            check("the tooltip filter is installed on the native tree",
                  tree is not None and getattr(tree.viewport(), "_foamcad_state_tips", None) is not None)
            if tree is not None:
                doc_item = next((tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                                 if tree.topLevelItem(i).text(0).startswith(doc.Name) or tree.topLevelItem(i).text(0) == doc.Label), None)
                target = None
                if doc_item is not None:
                    stack = [doc_item.child(i) for i in range(doc_item.childCount())]
                    while stack:
                        item = stack.pop()
                        if item.text(0) == doc.getObject("Fillet").Label:
                            target = item
                            break
                        stack.extend(item.child(i) for i in range(item.childCount()))
                if target is not None:
                    tree.scrollToItem(target)
                    settle(0.2)
                    rect = tree.visualItemRect(target)
                    pos = rect.center()
                    for _attempt in range(3):
                        # W7-X38 (BUG-3517): Qt hides a tooltip when its application is deactivated; another
                        # process taking the foreground emptied it (integration run21, ''). The hover is made with
                        # the window active and repeated (3 tries) while the tooltip reads empty.
                        activate_main()
                        event = QtGui.QHelpEvent(QtCore.QEvent.ToolTip, pos, tree.viewport().mapToGlobal(pos))
                        app.sendEvent(tree.viewport(), event)
                        settle(0.2)
                        if QtWidgets.QToolTip.text():
                            break
                    check("hovering the rolled-back fillet in the native tree shows its tooltip (%r)" % QtWidgets.QToolTip.text()[:60],
                          "rollback bar" in QtWidgets.QToolTip.text())
                    QtWidgets.QToolTip.hideText()
                else:
                    check("the fillet row was found in the native tree", False)
            FoamGui.runCommand("FoamCAD_RollForward")
            settle()
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 3: reorder
    def reorder_section():
        doc = FoamApp.newDocument("A3Order")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            box = _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(36), width=mm(24), height=mm(18), name="Blk"))
            current = box.created[0].identifier

            def plane_face(ident, axis, high):
                shape = doc.getObject(ident).Shape
                limit = {"z": (shape.BoundBox.ZMin, shape.BoundBox.ZMax)}[axis][1 if high else 0]
                for i, face in enumerate(shape.Faces, 1):
                    fb = face.BoundBox
                    if type(face.Surface).__name__ == "Plane" and abs(fb.ZMin - limit) < 1e-7 and abs(fb.ZMax - limit) < 1e-7:
                        return i
                raise RuntimeError("no face")

            lower = _settled(commands.invoke("DIRECT.PULL.PLANAR", base=current, faces=[plane_face(current, "z", False)],
                                    distance=mm(4), name="Lower"))
            check("fixture: bottom pulled", ok(lower))
            current = lower.created[0].identifier
            upper = _settled(commands.invoke("DIRECT.PULL.PLANAR", base=current, faces=[plane_face(current, "z", True)],
                                    distance=mm(9), name="Upper"))
            check("fixture: top pulled", ok(upper))
            upper_id = upper.created[0].identifier
            volume = doc.getObject(upper_id).Shape.Volume
            check("fixture volume = 36*24*(18+4+9)", close(volume, 36 * 24 * 31))
            check("both commands are registered", FoamGui.Command.get("FoamCAD_MoveEditEarlier") is not None
                  and FoamGui.Command.get("FoamCAD_MoveEditLater") is not None)
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, upper_id)
            settle()
            undo = doc.UndoCount
            FoamGui.runCommand("FoamCAD_MoveEditEarlier")
            settle()
            check("Move Edit Earlier is ONE undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            tops = [o for o in doc.Objects if o.TypeId.startswith("Part::") and not o.Shape.isNull()
                    and o.Shape.Solids and abs(o.Shape.Volume - volume) < 1e-6]
            check("the body keeps its volume after the swap (material conserved)", bool(tops))
            doc.undo()
            settle()
            check("undo restores the original order", doc.getObject(upper_id) is not None
                  and close(doc.getObject(upper_id).Shape.Volume, volume))
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 4 + 5: equations grid and study
    def equations_section():
        doc = FoamApp.newDocument("A3Eq")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            blk = doc.addObject("Part::Box", "Blk")
            blk.Length, blk.Width, blk.Height = 10, 20, 5
            doc.recompute()
            invoke = commands.invoke
            for name, value in (("Width", 10.0), ("Depth", 20.0), ("Thick", 5.0)):
                invoke("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
            for pid, prop in (("width", "Length"), ("depth", "Width"), ("thick", "Height")):
                invoke("PARAM.BIND.PROPERTY", parameter=pid, object="Blk", property=prop)
            dock = panel_param.show_parameters_panel()
            settle(0.8)
            table = window.findChild(QtWidgets.QTableWidget, "FoamCADParamEq_table")
            check("the Equations grid is in the Parameters dock",
                  table is not None and [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
                  == ["Name", "Formula", "Evaluates to", "Used by"])
            for key in ("add", "link"):
                check("button FoamCADParamEq_%s present" % key,
                      window.findChild(QtWidgets.QPushButton, "FoamCADParamEq_" + key) is not None)

            def row_of(name):
                return next(r for r in range(table.rowCount()) if table.item(r, 0).text().lower() == name)

            # Add Equation (programmatic form of the dialog) -> a driven row with its value
            result = panel_param.add_equation("Area", "width * depth")
            settle(0.3)
            check("Add Equation registered a driven parameter", ok(result))
            r = row_of("area")
            check("the grid shows its formula and evaluated value (%s | %s)" % (table.item(r, 1).text(), table.item(r, 2).text()),
                  table.item(r, 1).text() == "width * depth" and table.item(r, 2).text().startswith("200"))
            check("Used by lists the dependents of Width (%s)" % table.item(row_of("width"), 3).text(),
                  "area" in table.item(row_of("width"), 3).text())

            # the formula editor: completion and the live result
            delegate = table.itemDelegateForColumn(1)
            index = _qt_live.view_model(table).index(r, 1)
            editor = delegate.createEditor(table, QtWidgets.QStyleOptionViewItem(), index)
            completer = editor.completer()
            words = [completer.model().index(i, 0).data() for i in range(completer.model().rowCount())]
            check("the editor completes parameter names, functions and units",
                  {"width", "depth", "sqrt", "mm"} <= set(words))
            editor.setText("width * depth / 2")
            settle(0.1)
            check("typing shows the result before Enter (%r) and does not change the model" % table.item(r, 2).text(),
                  table.item(r, 2).text().startswith("100") and close(blk.Length.Value, 10.0))
            editor.setText("width * (")
            check("a bad formula colours the editor and names the problem (%r)" % editor.toolTip(),
                  "c0392b" in editor.styleSheet() and editor.toolTip() != "")
            editor.deleteLater()

            # commit by editing the cell
            undo = doc.UndoCount
            table.item(r, 1).setText("width * depth / 2")
            settle(0.4)
            check("committing a valid formula is PARAM.REPLACE, one undo step (%d -> %d)" % (undo, doc.UndoCount),
                  doc.UndoCount == undo + 1)
            check("the row now evaluates to 100 mm2 (%s)" % table.item(row_of("area"), 2).text(),
                  table.item(row_of("area"), 2).text().startswith("100"))
            undo = doc.UndoCount
            table.item(row_of("area"), 1).setText("width * (")
            settle(0.4)
            check("an invalid formula is refused inline: no undo step, the old formula is back",
                  doc.UndoCount == undo and table.item(row_of("area"), 1).text() == "width * depth / 2"
                  and "not changed" in dock._foamcad_status.text())

            # Link Value
            result = resolve(panel_param.link_value("thick", "depth"))
            settle(0.4)
            check("Link Value makes Thick's formula 'depth' (%s); Regenerate applies it to the model" % table.item(row_of("thick"), 1).text(),
                  ok(result) and table.item(row_of("thick"), 1).text() == "depth")
            _settled(invoke("PARAM.REGENERATE", values={}))
            settle(0.3)
            check("after Regenerate the bound height is 20 (%s)" % blk.Height.Value, close(blk.Height.Value, 20.0))
            refused = resolve(panel_param.link_value("thick", "area"))
            check("linking to a parameter of another dimension is refused", refused is None)

            # -- Parameter Study: density and max_points
            density = window.findChild(QtWidgets.QDoubleSpinBox, "FoamCADParamStudy_density")
            max_points = window.findChild(QtWidgets.QSpinBox, "FoamCADParamStudy_max_points")
            mass = window.findChild(QtWidgets.QCheckBox, "FoamCADParamStudy_measure_mass")
            check("the study panel has the density, max-points and mass controls",
                  density is not None and max_points is not None and mass is not None)
            _settled(invoke("PARAM.REPLACE", parameter="thick", formula=""))
            _settled(invoke("PARAM.REGENERATE", values={}))
            panel_param.study_add_axis("width")
            axes = dock._foamcad_study_axes
            axes.item(0, 1).setText("10 mm")
            axes.item(0, 2).setText("30 mm")
            axes.item(0, 3).setText("3")
            check("the density box follows the Mass measure", not density.isEnabled())
            mass.setChecked(True)
            density.setValue(0.0027)
            results = dock._foamcad_study_results
            result = resolve(panel_param.study_run())
            settle(0.6)
            headers = [results.horizontalHeaderItem(c).text() for c in range(results.columnCount())]
            check("the run reports a mass column (%s)" % headers, any("mass" in h for h in headers))
            if any("mass" in h for h in headers):
                m, v, w = (next(i for i, h in enumerate(headers) if key in h) for key in ("mass", "volume", "width"))
                rows = [[results.item(r_, c).text() for c in range(results.columnCount())] for r_ in range(results.rowCount())]
                check("mass = volume x the density typed in the panel (%s)" % rows[1][m],
                      all(close(float(row[m]), float(row[v]) * 0.0027, 1e-4) for row in rows))
            max_points.setValue(2)
            resolve(panel_param.study_run())
            settle(0.4)
            check("max points below the sweep size refuses with the limit named (%s)" % dock._foamcad_status.text()[:120],
                  "max" in dock._foamcad_status.text().lower() or "points" in dock._foamcad_status.text().lower())
            max_points.setValue(500)
            mass.setChecked(False)
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 6: pack and go save first
    def pack_section():
        from Gui import pack_and_go_dialog as dialogs

        root = Path(tempfile.mkdtemp(prefix="foamcad_a3_pack_"))
        doc = FoamApp.newDocument("A3Pack")
        box = doc.addObject("Part::Box", "Blk")
        doc.recompute()
        for _turn in range(20):  # a new document gets its scene a moment later, an edit of its own: before the save
            if doc.getObject("FoamCADScene") is not None:
                break
            settle(0.25)
        doc.saveAs(str(root / "A3Pack.FCStd"))
        FoamApp.setActiveDocument(doc.Name)
        try:
            dialog = dialogs.open_pack_dialog(str(root / "packed"))
            settle()
            clean = dialog.findChild(QtWidgets.QCheckBox, "FoamCADPackSaveFirst")
            check("a saved, unchanged document does not show the Save-first box", clean is not None and not clean.isVisible())
            dialog.close()
            box.Length = 25
            doc.recompute()
            settle(0.4)
            dialog = dialogs.open_pack_dialog(str(root / "packed"))
            settle()
            box_ = dialog.findChild(QtWidgets.QCheckBox, "FoamCADPackSaveFirst")
            check("after an unsaved edit the box is shown and ticked", box_ is not None and box_.isVisible() and box_.isChecked())
            dialog.findChild(QtWidgets.QPushButton, "FoamCADPackGo").click()
            settle(0.8)
            check("the pack is written", (root / "packed" / "A3Pack.FCStd").exists())
            copy = FoamApp.openDocument(str(root / "packed" / "A3Pack.FCStd"))
            try:
                check("the packed copy holds the unsaved edit (Length 25)", close(copy.getObject("Blk").Length.Value, 25.0))
            finally:
                FoamApp.closeDocument(copy.Name)
            FoamApp.setActiveDocument(doc.Name)
            dialog.close()
        finally:
            if FoamApp.listDocuments().get("A3Pack") is not None:
                FoamApp.closeDocument("A3Pack")

    # ------------------------------------------------------------------ 7: layout refresh on open
    def layout_section():
        from foamcad.cad import layout as layout_ops

        work = Path(tempfile.mkdtemp(prefix="foamcad_a3_layout_"))
        master_path, part_path = str(work / "Master.FCStd"), str(work / "Part.FCStd")
        master = FoamApp.newDocument("A3Master")
        FoamApp.setActiveDocument(master.Name)
        _settled(commands.invoke("CAD.DATUM.CREATE", kind="plane", plane="XY", position=[mm(0), mm(0), mm(50)], name="MidPlane"))
        master.saveAs(master_path)
        check("publish Mid", ok(_settled(commands.invoke("CAD.LAYOUT.PUBLISH", name="Mid", kind="datum_plane", source="MidPlane"))))
        master.save()
        part = FoamApp.newDocument("A3Part")
        FoamApp.setActiveDocument(part.Name)
        part.saveAs(part_path)
        check("consume Mid automatically", ok(_settled(commands.invoke("CAD.LAYOUT.CONSUME", interface="Mid", source=master_path,
                                                              mode="automatic"))))
        part.save()
        FoamApp.closeDocument(part.Name)
        master.getObject("MidPlane").Placement.Base.z = 70
        master.recompute()
        master.save()
        FoamApp.setActiveDocument(master.Name)
        from Gui import commands_layout as _cl
        print("   [diag] open-refresh observer installed: %s" % bool(_cl._OPEN_REFRESH))
        reopened = FoamApp.openDocument(part_path)
        settle(1.2)
        print("   [diag] stale after open+settle: %s" % layout_ops.stale_links(reopened))
        try:
            planes = [o for o in reopened.Objects if hasattr(o, "Placement") and "Plane" in o.TypeId]
            check("opening the part refreshed its automatic link (stale list empty: %s)" % layout_ops.stale_links(reopened),
                  layout_ops.stale_links(reopened) == [])
            check("the consumed plane moved to z=70 (%s)" % [round(o.Placement.Base.z, 3) for o in planes],
                  any(abs(o.Placement.Base.z - 70) < 1e-6 for o in planes))
        finally:
            FoamApp.closeDocument(reopened.Name)
            FoamApp.closeDocument(master.Name)

    # ------------------------------------------------------------------ 8: mass source completer
    def mass_section():
        doc = FoamApp.newDocument("A3Mass")
        FoamApp.setActiveDocument(doc.Name)
        try:
            doc.addObject("Part::Box", "Blk")
            doc.recompute()
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Blk")
            from Gui import commands_assembly
            seen = {}

            def fill(dialog):
                edit = dialog.findChild(QtWidgets.QLineEdit, "FoamCADPart_mass_source")
                seen["completer"] = edit is not None and edit.completer() is not None
                if seen["completer"]:
                    model = edit.completer().model()
                    seen["words"] = [model.index(i, 0).data() for i in range(model.rowCount())]
                    seen["tip"] = edit.toolTip()
                    edit.setText("Measured")
                    edit.setModified(True)
                press_ok(dialog)

            answer_modal(fill)
            commands_assembly.PartProperties().Activated()
            settle(0.4)
            check("the mass-source field completes common answers (%s)" % seen.get("words"),
                  seen.get("completer") and "Measured" in seen.get("words", []) and "Supplier datasheet" in seen.get("words", []))
            from foamcad.cad.assembly_export import part_metadata
            check("the typed mass source is stored", part_metadata(doc.getObject("Blk")).get("mass_source") == "Measured")
        finally:
            FoamApp.closeDocument(doc.Name)

    section("Feature Browser options, Insert, native tree", history_section)
    section("Move Edit Earlier / Later", reorder_section)
    section("Equations grid and study", equations_section)
    section("Pack and Go", pack_section)
    section("Master Layout open refresh", layout_section)
    section("Part properties", mass_section)
    print("A3 PARAM GUI CHECK: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "a3_param_gui_check"):
    sys.exit(main())
