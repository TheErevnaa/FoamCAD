# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-1, F-12-9, F-12-16, F-12-17, F-12-21, F-12-22, F-12-24, F-14-1, F-3-15 (PLAN-038) in the window.

    python Distribution/gui_evidence.py --script Test/p38_param_window_gui_check.py

1. A bound value that also has an expression: slider and typed value never end as committed with another size standing.
2. Set Value and Generate Variant open the value of the selected parameter.
3. Three presses of an arrow key move the slider three steps.
4. Add Equation opens its dialog.
5. A form opened on one document does not change another one, also when its own document is closed.
6. A suppression unticked in the configurations grid comes back in the model, also after save and reopen.
8. Edit Dimension, in the form and in the box at the arrow: ``12,5`` and ``12.5`` are 12.5 in a German number format
   (F-14-6), an unreadable number is refused with its own reason, a dimension with another driver is not opened (F-4-1).
7. ``2,5`` typed as a fillet radius makes 2.5 or is refused, in an English and a German number format; never 25.
9. A study without a table, or without its file, gives the reason in the panel.

Each part has a control. Judged by [PASS]/[FAIL] lines.
"""
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Test"
sys.path[:0] = [str(HERE.parent), str(HERE)]
from job_wait import resolve  # noqa: E402

_failures = []
_modal = []
_errors = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


def wait(ms=300):
    QtTest.QTest.qWait(ms)


def type_text(widget, text):
    """Key by key; QTest.keyClicks ends the program at a sign that is not ASCII (a narrow space, an apostrophe)."""
    for sign in text:
        for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            QtWidgets.QApplication.sendEvent(widget, QtGui.QKeyEvent(kind, 0, QtCore.Qt.NoModifier, sign))


def mm(value):
    from foamcad.facade import Quantity
    return Quantity(float(value), "mm")


def run(operation, **params):
    from Gui.commands import invoke
    result = resolve(invoke(operation, **params))
    if not getattr(result, "succeeded", False):
        raise RuntimeError("fixture %s: %s" % (operation, getattr(result, "message", result)))
    wait(200)
    return result


def values(doc):
    from Gui import commands
    return {r["export_name"]: r["value"] for r in commands.session(doc).parameters()}


def model(name, names=("p",), bind=True):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 30, 60, 60
    doc.recompute()
    wait(300)
    for n in names:
        run("PARAM.REGISTER", name=n, value=mm(30), minimum=mm(10), maximum=mm(90))
    if bind:
        run("PARAM.BIND.PROPERTY", parameter=names[0], object="Block", property="Length")
    return doc, box


def panel():
    from Gui import panel_param
    dock = panel_param.show_parameters_panel()
    panel_param.refresh()
    wait(500)
    return dock


def close_modal():
    dialog = QtWidgets.QApplication.instance().activeModalWidget()
    if dialog is not None:
        _modal.append((dialog.objectName(), dialog.windowTitle()))
        dialog.reject()


def slider(dock, name):
    return next(s for s in dock.findChildren(QtWidgets.QSlider) if s.objectName() == "FoamCADParamSlider_%s_control" % name)


def one_driver():
    for driven in (False, True):
        doc, box = model("Driven%d" % driven)
        if driven:
            box.setExpression("Length", "25 mm")
            doc.recompute()
        dock = panel()
        dock._foamcad_auto_rebuild.setChecked(True)
        control = slider(dock, "p")
        control.setFocus()
        QtTest.QTest.keyClick(control, QtCore.Qt.Key_PageUp)
        wait(3000)
        table = dock._foamcad_table
        moved, length = values(doc)["p"], box.Length.Value
        row = " ".join(table.item(0, i).text() for i in range(table.columnCount()) if table.item(0, i))
        if driven:
            told = "25 mm" in row + dock._foamcad_status.text() + dock._foamcad_inline_error.text()
            check(abs(moved - length) < 1e-6 or told, "slider on a driven value: parameter %g, length %g, the panel names "
                  "the expression: %s" % (moved, length, told))
        else:
            check(moved > 30 and abs(moved - length) < 1e-6, "control, slider: parameter %g, length %g" % (moved, length))
        table.item(0, 3).setText("44")
        wait(3000)
        said = dock._foamcad_status.text()
        if driven:
            check(box.Length.Value == 44 or "25 mm" in said, "typed value on a driven value: length %g, answer %r"
                  % (box.Length.Value, said[:80]))
        else:
            check(box.Length.Value == 44, "control, typed value: length %g" % box.Length.Value)


def selected_row():
    doc, _box = model("Rows", ("aa", "bb", "dd"), bind=False)
    dock = panel()
    table = dock._foamcad_table
    for command in ("FoamCAD_ParamSet", "FoamCAD_ParamRegenerate"):
        rows = [table.item(i, 0).text() for i in range(table.rowCount())]
        table.setCurrentCell(rows.index("dd"), 0)
        wait(200)
        FoamGui.runCommand(command, 0)
        wait(700)
        check(rows[table.currentRow()] == "dd", "%s with dd selected opens the value of %s" % (command, rows[table.currentRow()]))
        editor = table.findChild(QtWidgets.QLineEdit)
        check(editor is not None, "control: the value can be typed")
        if editor is not None:
            QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Escape)
            wait(200)


def arrow_keys():
    doc, _box = model("Keys")
    window = FoamGui.getMainWindow()
    control = slider(panel(), "p")
    control.setFocus()
    seen = [values(doc)["p"]]
    for _ in range(3):
        target = window.focusWidget()
        if target is not None:
            QtTest.QTest.keyClick(target, QtCore.Qt.Key_Right)
        wait(1500)
        seen.append(values(doc)["p"])
    check(seen[1] > seen[0], "control: the first arrow key moves the slider (%s)" % seen)
    check(seen[0] < seen[1] < seen[2] < seen[3], "so do the second and the third")


def add_equation():
    model("Equation")
    dock = panel()
    button = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text().startswith("Add Equation"))
    del _modal[:], _errors[:]
    timer = QtCore.QTimer(FoamGui.getMainWindow())
    timer.timeout.connect(close_modal)
    timer.start(250)
    button.click()
    wait(1000)
    timer.stop()
    check(any(name == "FoamCADParamAddEquation" for name, _title in _modal) or dock._foamcad_inline is not None,
          "Add Equation opens its dialog (%s, errors %s)" % (_modal, _errors))


def front(doc):
    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    area.setActiveSubWindow(next(s for s in area.subWindowList() if s.windowTitle().startswith(doc.Label)))
    wait(900)


def forms():
    return {x for x in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget)
            if isinstance(x, (QtWidgets.QDialog, QtWidgets.QDockWidget)) and x.isVisible()}


def foreign_form():
    for closed in (False, True):
        for command, label in (("FoamCAD_ParamRegister", "Register"), ("FoamCAD_CreationPanel", "Create Box")):
            for name in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(name)
            other, _ = model("DocB")
            own, _ = model("DocA")
            front(own)
            before = forms()
            dock = panel() if "Param" in command else None
            FoamGui.runCommand(command, 0)
            wait(1000)
            form = dock._foamcad_inline if dock is not None else next(iter(forms() - before), None)
            check(form is not None, "control: %s opens" % label)
            if form is None:
                continue
            button = getattr(form, "_foamcad_commit_button", None) or next(
                b for b in form.findChildren(QtWidgets.QPushButton) if b.isVisible() and b.text().replace("&", "") in ("Done", "Create", "Apply", "OK"))
            for edit in form.findChildren(QtWidgets.QLineEdit) if label == "Register" else ():
                if edit.isVisible() and not edit.isReadOnly() and not isinstance(
                        edit.parent(), (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox)):
                    edit.setText("fresh")
                    break
            was = other.UndoCount, len(other.Objects), sorted(values(other))
            if closed:
                FoamApp.closeDocument(own.Name)
                wait(1000)
            else:
                front(other)
            try:
                if button.isVisible() and button.isEnabled():
                    button.click()
                    wait(2000)
            except RuntimeError:  # the form is gone: right
                pass
            now = other.UndoCount, len(other.Objects), sorted(values(other))
            check(now == was, "%s of DocA, %s: DocB is not changed (%s -> %s)"
                  % (label, "DocA closed" if closed else "DocB in front", was, now))


def suppression():
    folder = Path(tempfile.mkdtemp(prefix="p38 window "))
    doc, box = model("Grid", bind=False)
    box.Length, box.Width, box.Height = 40, 20, 10
    doc.recompute()
    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
    run("DIRECT.PULL.PLANAR", base="Block", faces=[top], distance=mm(5))
    pull = next(o for o in doc.Objects if hasattr(o, "Suppressed")).Name
    run("PARAM.CONFIG.ADD", name="K1")
    run("PARAM.CONFIG.ADD", name="K2")
    run("PARAM.CONFIG.ACTIVATE", name="K2")

    def tick(on):
        dock = panel()
        row = next(i for i, m in enumerate(dock._foamcad_config_model) if m["kind"] == "suppress" and m["key"] == pull)
        item = dock._foamcad_config_table.item(row, dock._foamcad_config_names.index("K2"))
        item.setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)
        wait(2500)

    tick(True)
    volume = round(doc.getObject(pull).Shape.Volume)
    check(volume == 8000, "control: ticked, the Pull is suppressed (%s)" % volume)
    tick(False)
    volume = round(doc.getObject(pull).Shape.Volume)
    check(volume == 12000, "unticked, the Pull is back (%s)" % volume)
    path = str(folder / "grid.foamcad")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    wait(1500)
    run("PARAM.CONFIG.ACTIVATE", name="K1")
    volume = round(doc.getObject(pull).Shape.Volume)
    check(volume == 12000, "saved, opened again, K1 activated: %s" % volume)
    FoamApp.closeDocument(doc.Name)
    shutil.rmtree(folder, ignore_errors=True)


def comma():
    for name, right, wrong in (("en_IN", "2.5", "2,5"), ("de_DE", "2,5", "2.5")):
        for text in (right, wrong):
            doc, _box = model("Number", bind=False)
            FoamGui.Selection.addSelection(doc.Name, "Block", "Edge1")
            FoamGui.runCommand("FoamCAD_Fillet", 0)
            wait(1500)
            boxes = [b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QDoubleSpinBox)
                     if b.isVisible() and type(b).__name__ == "ExpressionSpinBox"]
            check(bool(boxes), "control: %s, the fillet panel shows a radius" % name)
            if not boxes:
                continue
            boxes[0].setLocale(QtCore.QLocale(name))  # the number format of the computer
            edit = boxes[0].lineEdit()
            edit.setFocus()
            edit.selectAll()
            QtTest.QTest.keyClicks(edit, text)
            QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Tab)
            wait(500)
            for _ in range(40):  # the preview has to end before Done can be pressed
                done = [b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QPushButton)
                        if b.isVisible() and b.isEnabled() and b.text().replace("&", "") == "Done"]
                if done:
                    done[0].click()
                    break
                wait(250)
            for _ in range(40):
                radii = [e[1] for o in doc.Objects if o.TypeId == "Part::Fillet" for e in o.Edges]
                if radii or not done:
                    break
                wait(250)
            check(radii == [2.5], "%s, %r typed: fillet radius %s%s"
                  % (name, text, radii, " (control)" if text == right else ""))
            FoamGui.Control.closeDialog()
            FoamApp.closeDocument(doc.Name)
            wait(300)


def edit_dimension():
    import Part
    import Sketcher
    from Gui import sketch_tools

    usual = QtCore.QLocale()
    QtCore.QLocale.setDefault(QtCore.QLocale("de_DE"))
    try:
        doc = FoamApp.newDocument("Dimension")
        doc.UndoMode = 1
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(20, 0, 0)))
        index = sketch.addConstraint(Sketcher.Constraint("Distance", 0, 20.0))
        sketch.renameConstraint(index, "len")
        doc.recompute()
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        wait(1500)
        for where in ("form", "arrow"):
            for text, want in (("30", 30.0), ("12,5", 12.5), ("12.5", 12.5), ("1,2,3", 20.0)):
                sketch.setDatum(index, FoamApp.Units.Quantity("20 mm"))
                doc.recompute()
                dock = sketch_tools.show_dimension(sketch, index)
                wait(1200)
                field = dock._foamcad_fields["value"][0]
                field.setLocale(QtCore.QLocale("de_DE"))
                edit = field.lineEdit() if where == "form" else next(
                    (e for e in FoamGui.getMainWindow().findChildren(QtWidgets.QLineEdit, "FoamCADFloatingPillValue")
                     if e.isVisible()), None)
                if edit is None:
                    check(False, "%s: the value box is there" % where)
                    continue
                edit.setFocus()
                edit.selectAll()
                QtTest.QTest.keyClicks(edit, text)
                QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
                wait(2000)
                has = sketch.Constraints[index].Value
                check(abs(has - want) < 1e-6, "German format, %s, %r typed: %g, should be %g%s"
                      % (where, text, has, want, " (control)" if text == "30" else ""))
                if text == "1,2,3" and where == "arrow":
                    check("1,2,3" in edit.toolTip(), "the box says what is wrong: %s" % ascii(edit.toolTip()))
                try:
                    dock._foamcad_close()
                except (RuntimeError, AttributeError):
                    pass
                wait(300)
        sketch.setExpression("Constraints.len", "2 * 11 mm")
        doc.recompute()
        check(sketch_tools.show_dimension(sketch, index) is None, "a dimension with an expression is not opened")
        FoamGui.ActiveDocument.resetEdit()
        wait(500)
    finally:
        QtCore.QLocale.setDefault(usual)


def number_fields():
    """The table of cases in the tool field and in the value box of the view, for the language the window has."""
    from Gui.manipulator import typed_value
    from Gui.options_host import _expression_spin_box
    from p38_number_cases import CASES, EXPRESSIONS

    language = "de_DE" if FoamGui.getLocale() == "German" else "en_US"
    cases = [c for c in (*CASES, *EXPRESSIONS) if c[1] == language]
    host = QtWidgets.QWidget(FoamGui.getMainWindow())
    host.show()
    wrong = {"tool field": [], "value box": []}
    try:
        for locale, shown, text, want in cases:
            field = _expression_spin_box("length")(host)
            field.setRange(-1e9, 1e9)
            field.setDecimals(4)
            field.setLocale(QtCore.QLocale(locale))
            field.setValue(7)
            field.show()
            edit = field.lineEdit()
            edit.setFocus()
            edit.selectAll()
            type_text(edit, text)
            refused = bool(field._foamcad_problem())
            field.interpretText()
            got = {"tool field": None if refused else field.value()}
            try:
                got["value box"] = typed_value(field, None, text)
            except Exception:  # noqa: BLE001 - refused
                got["value box"] = None
            for where, value in got.items():
                if (value is None) != (want is None) or (want is not None and abs(value - want) > 1e-3):
                    wrong[where].append("%s/%s %r: %s, not %s" % (locale, shown, text, value, want))
            field.deleteLater()
    finally:
        host.deleteLater()
        wait(300)
    for where, rows in wrong.items():
        check(not rows, "%s, %s: %d of %d numbers wrong" % (language, where, len(rows), len(cases)))
        for row in rows:
            print("      " + ascii(row), flush=True)


def number_dialog():
    """The box of Fix Feature: 12,5 is 12.5; an unclear number is told and the dialog stays."""
    from Gui import commands_history

    window = FoamGui.getMainWindow()
    for name in ("en_US", "de_DE"):
        for text, want in (("12.5", 12.5), ("12,5", 12.5), ("1,2,3", None)):
            told = []

            def answer():
                dialog = QtWidgets.QApplication.activeModalWidget()
                box = dialog.findChild(QtWidgets.QDoubleSpinBox)
                box.setLocale(QtCore.QLocale(name))
                edit = box.lineEdit()
                edit.selectAll()
                type_text(edit, text) if want else edit.insert(text)  # as pasted: typed, the second comma is not taken
                button = next(b for b in dialog.findChildren(QtWidgets.QPushButton) if "OK" in b.text().replace("&", ""))
                button.click()
                if dialog.isVisible():
                    told.append(QtWidgets.QToolTip.text())
                    dialog.reject()

            QtCore.QTimer.singleShot(400, answer)
            value, accepted = commands_history._ask(window, "P38Ask", "Fix feature", "Radius (mm)", value=7.0)
            if want is None:
                check(not accepted and told and text in told[0] and value == 7, "%s, %r in the dialog: not taken, and told (%s, %s, %s)"
                      % (name, text, value, accepted, ascii(told)))
            else:
                check(accepted and value == want, "%s, %r in the dialog: %s%s" % (name, text, value,
                      " (control)" if "." in text and name == "en_US" else ""))


def study_reason():
    """F-12-24: why a study has no table, or no file, stands in the panel."""
    from Gui import panel_param

    folder = Path(tempfile.mkdtemp(prefix="p38 study "))
    (folder / "file").write_text("x")
    model("Study")
    dock = panel()
    axes = [{"parameter": "p", "start": "20 mm", "stop": "40 mm", "count": 3}]
    try:
        for label, export, objects, rows, said in (
                ("control", folder / "good.csv", "", 3, ""), ("a file that cannot be written", folder / "file" / "x.csv", "", 3, "x.csv"),
                ("an unknown object", "", "Nothing", 0, "Nothing")):
            dock._foamcad_study_export.setText(str(export))
            dock._foamcad_study_objects.setText(objects)
            panel_param.study_run(axes=axes)
            open_ = True
            for _ in range(120):
                open_ = any(d.isVisible() for d in FoamGui.getMainWindow().findChildren(
                    QtWidgets.QProgressDialog, "FoamCADParamStudy_progress"))
                if not open_:
                    break
                wait(250)
            summary = dock._foamcad_study_summary.text()
            check(not open_, "study, %s: the progress window closes" % label)
            check(dock._foamcad_study_results.rowCount() == rows, "study, %s: %d rows, should be %d"
                  % (label, dock._foamcad_study_results.rowCount(), rows))
            check(said in summary, "study, %s: the panel says %s" % (label, ascii(summary[-260:])))
            for dialog in FoamGui.getMainWindow().findChildren(QtWidgets.QProgressDialog, "FoamCADParamStudy_progress"):
                dialog.close()
        check((folder / "good.csv").is_file(), "control: the file is written")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def german_fields():
    """The same table once more in a German window; the last part, the language is changed once only."""
    usual = FoamGui.getLocale()
    FoamGui.setLocale("German")
    wait(1000)
    try:
        number_fields()
    finally:
        FoamGui.setLocale(usual)
        wait(1000)


def main():
    window = FoamGui.getMainWindow()
    window.resize(1600, 1000)
    window.activateWindow()
    window.raise_()
    wait(600)
    hook = sys.excepthook
    sys.excepthook = lambda kind, value, trace: (_errors.append("%s: %s" % (kind.__name__, value)), hook(kind, value, trace))
    try:
        for part in (comma, edit_dimension, number_fields, one_driver, selected_row, arrow_keys, add_equation, suppression, foreign_form,
                     number_dialog, study_reason,
                     german_fields):
            print(part.__name__, flush=True)
            try:
                part()
            except Exception:  # noqa: BLE001 - a crash is a FAIL line
                traceback.print_exc()
                check(False, "%s raised" % part.__name__)
            for name in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(name)
            wait(300)
    finally:
        sys.excepthook = hook
    print("P38 PARAM WINDOW CHECK: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "p38_param_window_gui_check"):
    sys.exit(main())
