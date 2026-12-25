# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the GUI controls the parity audit added.

Plan/artifacts/gui-facade-parity-20261001/PARITY.md lists every new
capability, its facade op and its GUI entry point. This check drives the
controls that audit added or that no other GUI check drove:

- Parameters panel > Edit Definition... (a form in the panel since A6-12): Default,
  Choices and Constraints (PARAM.REPLACE), on a continuous and a categorical parameter.
- Feature Browser: a closed shell's ShellThickness is listed without
  "Show advanced properties" and Edit dimension rebuilds it (CAD.FEATURE.SET),
  one Undo step.
- Assembly > Explode...: Description and Custom radial centre (Advanced) reach
  CAD.ASSEMBLY.EXPLODE.
- CFD > Refinement Volume: the live box preview, one Esc cancels with no object and
  no undo step (D9), Done commits one step.

Every press is a ribbon button or a dock/dialog widget found by objectName or
label; the only direct facade calls build the fixture.

    python Distribution/gui_evidence.py --script Test/new_capabilities_gui_check.py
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
    from foamcad.cad import assembly_configs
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

    def run(operation, **params):
        result = _settled(commands.invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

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

    def select(*objects):
        FoamGui.Selection.clearSelection()
        for obj in objects:
            FoamGui.Selection.addSelection(obj)
        settle(0.3)

    def answer_modal(fill):
        """Fill and accept the next modal dialog when it opens (exec_ blocks)."""
        def poll():
            modal = app.activeModalWidget()
            if modal is None:
                QtCore.QTimer.singleShot(50, poll)
                return
            try:
                fill(modal)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                modal.reject()
        QtCore.QTimer.singleShot(50, poll)

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock, (getattr(dock, "_foamcad_fields", {}) if dock is not None else {})

    doc = FoamApp.newDocument("NewCapabilitiesGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        settle()

        # -- 1. Parameters panel > Edit Definition... (PARAM.REPLACE) -----------
        from Gui import panel_param

        run("PARAM.REGISTER", name="Width", type="continuous", dimension="length",
            unit="mm", value=mm(20), minimum=mm(5))
        run("PARAM.REGISTER", name="Finish", type="categorical", dimension="scalar",
            value="matte", choices=("matte", "gloss"))
        rows = {r["display_name"]: r for r in panel_param.parameter_rows()}
        width_name = rows["Width"]["export_name"]
        tab("Parameters")
        press("FoamCAD_ParametersPanel")
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADParameters")
        check("the Parameters panel opens", dock is not None and dock.isVisible())
        table = dock._foamcad_table
        edit_button = next((b for b in dock.findChildren(QtWidgets.QPushButton)
                            if b.text() == "Edit Definition..."), None)
        check("the panel has Edit Definition...", edit_button is not None)

        def row_of(label):
            for index in range(table.rowCount()):
                if table.item(index, 0) is not None and table.item(index, 0).text() == label:
                    return index
            return -1

        seen = {}
        # A6-12: Edit Definition opens as a form inside the Parameters panel (show_inline), not as a modal dialog;
        # its OK runs PARAM.REPLACE (routed), so the stored row is read once the job is idle.
        from job_wait import wait_idle

        def edit_inline(label, fill):
            table.selectRow(row_of(label))
            settle(0.2)
            edit_button.click()
            settle(0.5)
            form = getattr(dock, "_foamcad_inline", None)
            if form is None:
                return False
            try:
                fill(form)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                form.reject()
                return False
            ok = getattr(form, "_foamcad_fields", {}).get("ok")
            if ok is None or not ok.isEnabled():
                print("  OK disabled:", form.findChild(QtWidgets.QLabel, "FoamCADParamReplace_constraint_error")
                      and form.findChild(QtWidgets.QLabel, "FoamCADParamReplace_constraint_error").text(), flush=True)
                form.reject()
                return False
            ok.click()
            settle(0.5)
            wait_idle(30.0)
            settle(0.5)
            return getattr(dock, "_foamcad_inline", None) is not form

        def fill_width(dialog):
            fields = getattr(dialog, "_foamcad_fields", {})
            seen["width"] = sorted(fields)
            named = {k: dialog.findChild(QtWidgets.QWidget, "FoamCADParamReplace_" + k)
                     for k in ("default", "choices", "constraints")}
            seen["width_named"] = all(w is not None for w in named.values())
            seen["choices_enabled"] = named["choices"].isEnabled()
            named["default"].setText("25")
            fields["maximum"].setText("50")
            named["constraints"].setPlainText("%s >= 10 mm" % width_name)

        closed = edit_inline("Width", fill_width)
        check("Edit Definition opens in the panel and its OK closes the form", closed)
        check("Edit Definition shows formula, default, min, max, choices, constraints, "
              "description (%s)" % seen.get("width"),
              {"formula", "default", "minimum", "maximum", "choices", "constraints",
               "description"} <= set(seen.get("width") or ()))
        check("Default/Choices/Constraints are found by objectName", seen.get("width_named"))
        check("Choices is disabled for a continuous parameter", seen.get("choices_enabled") is False)
        width = {r["display_name"]: r for r in panel_param.parameter_rows()}["Width"]
        print("  Width after replace:", {k: width.get(k) for k in
                                         ("default", "maximum", "constraints")}, flush=True)
        check("PARAM.REPLACE stored default 25 mm, maximum 50 mm and the constraint",
              "25" in str(width.get("default")) and "50" in str(width.get("maximum"))
              and list(width.get("constraints") or ()) == ["%s >= 10 mm" % width_name])

        def fill_finish(dialog):
            choices = dialog.findChild(QtWidgets.QLineEdit, "FoamCADParamReplace_choices")
            default = dialog.findChild(QtWidgets.QLineEdit, "FoamCADParamReplace_default")
            seen["finish_choices"] = choices.text()
            seen["finish_enabled"] = choices.isEnabled()
            choices.setText("matte, gloss, satin")
            default.setText("satin")  # a choice added in the same edit

        edit_inline("Finish", fill_finish)
        check("Choices opens with the stored list and is enabled for a categorical (%r)"
              % seen.get("finish_choices"),
              seen.get("finish_choices") == "matte, gloss" and seen.get("finish_enabled"))
        finish = {r["display_name"]: r for r in panel_param.parameter_rows()}["Finish"]
        print("  Finish after replace:", finish.get("choices"), finish.get("default"), flush=True)
        check("PARAM.REPLACE stored choices + satin and default satin",
              list(finish.get("choices") or ()) == ["matte", "gloss", "satin"]
              and str(finish.get("default")) == "satin")

        # -- 2. Feature Browser: ShellThickness (CAD.FEATURE.SET) ---------------
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(30),
            height=mm(20))
        shell = run("CAD.SHELL", base="Block", thickness=mm(2))
        payload = next((a.payload for a in shell.artifacts if a.kind == "closed_shell"), {})
        skin = doc.getObject(payload.get("object", ""))
        check("fixture: closed skin made (%s)" % payload.get("method"), skin is not None)
        tab("Design")
        press("FoamCAD_FeatureBrowser")
        browser = window.findChild(QtWidgets.QDockWidget, "FoamCADFeatureBrowser")
        tree = browser._foamcad_tree
        check("Show advanced properties is off", not browser._foamcad_advanced.isChecked())
        item = None
        for index in range(tree.topLevelItemCount()):
            node = tree.topLevelItem(index)
            if node.data(0, QtCore.Qt.UserRole) == skin.Name:
                item = next((node.child(i) for i in range(node.childCount())
                             if node.child(i).text(0) == "ShellThickness"), None)
        check("the Feature Browser lists the skin's ShellThickness without advanced mode",
              item is not None)
        volume = skin.Shape.Volume
        undo_before = len(doc.UndoNames)
        if item is not None:
            tree.setCurrentItem(item)

            def fill_thickness(dialog):
                seen["thickness"] = dialog.findChild(QtWidgets.QDoubleSpinBox).value()
                dialog.findChild(QtWidgets.QDoubleSpinBox).setValue(3.0)
                dialog.accept()

            answer_modal(fill_thickness)
            next(b for b in browser.findChildren(QtWidgets.QPushButton)
                 if b.text() == "Edit dimension").click()
            settle(1.5)
        check("Edit dimension opens at 2 mm (%s, %s)" % (seen.get("thickness"), browser._foamcad_status.text()),
              abs(float(seen.get("thickness", 0)) - 2.0) < 1e-9)
        check("ShellThickness 3 mm rebuilds the skin (%.1f -> %.1f mm3)"
              % (volume, skin.Shape.Volume),
              abs(skin.ShellThickness.Value - 3.0) < 1e-9
              and abs(skin.Shape.Volume - (24000 - 34 * 24 * 14)) < 1e-3)
        check("... as one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        FoamGui.runCommand("Std_Undo", 0)
        settle(1.0)
        check("one Undo restores 2 mm and the volume",
              abs(skin.ShellThickness.Value - 2.0) < 1e-9 and abs(skin.Shape.Volume - volume) < 1e-3)

        # -- 3. Explode... Advanced: description and custom centre --------------
        a = run("CAD.PRIMITIVE.CREATE", kind="box", name="PartA", length=mm(10), width=mm(10),
                height=mm(10)).created[0].identifier
        b = run("CAD.PRIMITIVE.CREATE", kind="box", name="PartB", length=mm(10), width=mm(10),
                height=mm(10), position=(mm(100), mm(0), mm(0))).created[0].identifier
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="Pair").created[0].identifier)
        made = [doc.getObject(c.identifier) for c in run(
            "CAD.ASSEMBLY.INSERT", assembly=asm.Name,
            sources=[{"object": a, "name": "L_A"}, {"object": b, "name": "L_B"}]).created]
        links = [o for o in made if hasattr(o, "Placement")]  # OD-10: Insert also grounds the first part (a joint)
        check("Insert makes the two parts and one ground (%s)" % [o.Name for o in made],
              len(links) == 2 and [o.Name for o in made if o not in links] == ["GroundedJoint"])
        run("CAD.ASSEMBLY.PLACE", target=links[1].Name, position=[mm(100), mm(0), mm(0)])
        before = {o.Name: FoamApp.Vector(o.Placement.Base) for o in links}
        tab("Assembly")
        select(asm)
        press("FoamCAD_AssemblyExplode")
        dock, fields = options()
        check("Explode options have Description and Custom radial centre X/Y/Z (%s)"
              % sorted(fields),
              {"description", "custom_center", "center_x", "center_y", "center_z"} <= set(fields))
        if {"description", "custom_center", "center_x", "factor"} <= set(fields):
            check("Custom radial centre defaults off", not fields["custom_center"][0].isChecked())
            dock._foamcad_show_field("description", True)
            fields["factor"][0].setValue(1.0)
            fields["description"][0].setText("spread from origin")
            fields["custom_center"][0].setChecked(True)
            for key in ("center_x", "center_y", "center_z"):
                fields[key][0].setValue(0.0)
            settle(1.0)
            dock._foamcad_apply_button.click()
            settle(1.0)
        row = next((r for r in assembly_configs.stored(asm)["configurations"]
                    if r["name"] == "Exploded"), {})
        check("Done stored the description (%r)" % row.get("description"),
              row.get("description") == "spread from origin")
        moved = {o.Name: o.Placement.Base - before[o.Name] for o in links}
        print("  explode offsets:", {k: tuple(round(c, 3) for c in v) for k, v in moved.items()},
              flush=True)
        # Factor 1 from the origin: L_B moves by its own centre (105,5,5); from the default (mean) centre it would
        # move 50 in X. L_A is grounded by Insert (OD-10) and a grounded part stays where it is (BUG-3842).
        expected = {links[0].Name: FoamApp.Vector(0, 0, 0), links[1].Name: FoamApp.Vector(105, 5, 5)}
        check("the custom centre (origin) drives the radial spread",
              all((moved[name] - vector).Length < 1e-6 for name, vector in expected.items()))

        # -- 4. Refinement Volume: preview, Esc, Done ---------------------------
        from Gui import preview as preview_module

        def refinements():
            return [o for o in doc.Objects if "Refinement" in o.Label]

        select(doc.getObject("Block"))
        tab("Prepare")
        undo_before = len(doc.UndoNames)
        count_before = len(refinements())
        press("FoamCAD_RefinementVolume")
        dock, fields = options()
        check("Refinement Volume opens with Margin, Refinement level and Name (%s)" % sorted(fields),
              {"margin", "level", "name"} <= set(fields))
        if "margin" in fields:
            fields["margin"][0].setValue(5.0)
            dock._foamcad_request_preview()
            check("the live preview draws the box",
                  wait_for(lambda: preview_module._OVERLAY[0] is not None, 30))
            # BUG-107: no setFocus here; the dock must already hold the keyboard.
            focus = app.focusWidget() or window.focusWidget()  # the second: while another program is in front
            check("BUG-107: the options dock has keyboard focus when the tool starts (%s; window active %s)"
                  % (focus.objectName() or type(focus).__name__ if focus is not None else None,
                     app.activeWindow() is not None),
                  focus is not None and dock.isAncestorOf(focus))
            # PLAN-024 D9 (owner, 2026-11-19): one Esc cancels the tool, a pending edit included (no longer
            # "first Esc reverts the edit, second closes", ISSUE-26).
            QtTest.QTest.keyClick(focus or dock, QtCore.Qt.Key_Escape)
            settle(1.0)
            check("one Esc closes the dock with the margin edit pending (visible=%s)" % dock.isVisible(),
                  not dock.isVisible())
            check("... creates nothing (%d -> %d) and adds no undo step (%d -> %d: %s)"
                  % (count_before, len(refinements()), undo_before, len(doc.UndoNames),
                     list(doc.UndoNames)[:3]),
                  len(refinements()) == count_before and len(doc.UndoNames) == undo_before)
            check("... and leaves no preview", preview_module._OVERLAY[0] is None)
        select(doc.getObject("Block"))
        press("FoamCAD_RefinementVolume")
        dock, fields = options()
        if "margin" in fields:
            fields["margin"][0].setValue(5.0)
            dock._foamcad_apply_button.click()
            settle(1.5)
        made = [o for o in refinements()][count_before:]
        check("Done creates the refinement volume as one undo step (%d new, %d -> %d)"
              % (len(made), undo_before, len(doc.UndoNames)),
              len(made) >= 1 and len(doc.UndoNames) == undo_before + 1)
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
    print("NEW CAPABILITIES GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "new_capabilities_gui_check"):
    sys.exit(main())
