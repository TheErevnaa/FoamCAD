# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-18-3 (PLAN-038): paths, texts and formulas typed into the Data tab and into dialogs arrive as typed.

    python Distribution/gui_evidence.py --script Test/p38_quoted_values_gui_check.py

The Data tab (file, path, included file, font, text, choice), Add Property with macro recording, the formula window with a new
variable, Bind cells, and Project Utility. Every value is typed as on Windows, with backslashes, or with a quote in it; plain
values are the control.
"""
import ast
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import _qt_live  # noqa: E402

NAME = "p38_quoted_values_gui_check"
LIMIT = 500
_guard = threading.Timer(LIMIT, lambda: os._exit(9))
_guard.daemon = True
_guard.start()


def rows(name):
    """(view, index of the value) of the row *name* in the Data tab."""
    import FoamGui
    from PySide import QtCore, QtWidgets
    for view in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView, "propertyEditorData"):
        model = _qt_live.view_model(view)
        stack = [QtCore.QModelIndex()]
        while stack:
            parent = stack.pop()
            for r in range(model.rowCount(parent)):
                i = model.index(r, 0, parent)
                if model.data(i) == name:
                    return view, model.index(r, 1, parent)
                stack.append(i)
    return None, None


def answer(act, found, tries=40):
    """Run *act(dialog)* in the next modal dialog, and close the message boxes that follow; *found* gets their texts."""
    from PySide import QtCore, QtWidgets
    seen = []

    def look(left):
        box = QtWidgets.QApplication.activeModalWidget()
        if isinstance(box, QtWidgets.QMessageBox):
            found.append(box.text())
            box.reject()
        elif box is not None and not seen:
            seen.append(box)
            found.append(type(box).__name__)
            QtCore.QTimer.singleShot(200, lambda: look(left - 1))
            try:
                act(box)
            except Exception as exc:  # noqa: BLE001 - recorded, and the dialog is closed below
                found.append("%s: %s" % (type(exc).__name__, exc))
            return
        if left == 1 and box is not None:
            found.append("closed by the check: %s" % box.windowTitle())
            box.reject()
        if left > 0:
            QtCore.QTimer.singleShot(200, lambda: look(left - 1))

    QtCore.QTimer.singleShot(200, lambda: look(tries))


def menu(name, action, before=lambda: None, tries=5):
    """Pick *action* in the right-click menu of the row *name*; returns the texts of the menu."""
    from PySide import QtCore, QtGui, QtWidgets
    view, index = rows(name)
    view.setCurrentIndex(index)
    view.scrollTo(index)
    QtWidgets.QApplication.processEvents()
    texts = []

    def pick():
        popup = QtWidgets.QApplication.activePopupWidget()
        if popup is None:
            return
        texts.extend(a.text() for a in popup.actions())
        hit = [a for a in popup.actions() if a.text().replace("&", "").startswith(action)]
        if hit:
            before()
            popup.setActiveAction(hit[0])
            for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                QtWidgets.QApplication.sendEvent(popup, QtGui.QKeyEvent(kind, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier))
        else:
            popup.close()

    QtCore.QTimer.singleShot(300, pick)
    spot = view.visualRect(index).center()
    QtWidgets.QApplication.sendEvent(view.viewport(), QtGui.QContextMenuEvent(
        QtGui.QContextMenuEvent.Mouse, spot, view.viewport().mapToGlobal(spot)))
    if not texts and tries > 1:  # the list of rows was being built anew, and no menu came
        for _ in range(10):
            QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
            time.sleep(0.05)
        return menu(name, action, before, tries - 1)
    return texts


def scenario(live, lane):
    folder = Path(tempfile.mkdtemp(prefix="p38 new'table "))
    (folder / "table.svg").write_text("<svg/>", encoding="utf-8")
    native = str(folder).replace("/", "\\")

    def make(doc):
        import FoamGui
        __import__("Gui.ribbon", fromlist=["x"]).show_property_view()
        o = doc.addObject("App::FeaturePython", "PE")
        for kind, name in (("File", "Src"), ("Path", "Dir"), ("FileIncluded", "Inc"), ("Font", "Fnt"), ("String", "Txt"),
                           ("Enumeration", "Size"), ("StringList", "Lst")):
            o.addProperty("App::Property" + kind, name, "Base")
        o.Size = ["1/2", '3/4"', "5'", r"a\nb", "Größe"]
        doc.addObject("Part::Box", "Box")
        doc.addObject("App::VarSet", "VarSet")
        doc.recompute()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(o)
        return True

    live.gui(make)
    time.sleep(1.5)

    def typed(name, value):
        def edit(doc):
            from PySide import QtCore
            view, index = rows(name)
            return view is not None and _qt_live.view_model(view).setData(index, value, QtCore.Qt.EditRole)
        found = live.gui(edit)
        time.sleep(0.5)
        return found, live.gui(lambda doc: getattr(doc.getObject("PE"), name))

    def same(got, value):
        got, value = str(got), str(value)
        return got == value or got.replace("\\", "/") == value.replace("\\", "/")

    for name, values in (
            ("Src", ("C:/temp/new/table.svg", r"C:\temp\new\table.svg", r"C:\Users\Public\a.svg", "C:\\temp\\")),
            ("Dir", ("C:/temp/new", r"C:\temp\new", r"C:\Users\Public")),
            ("Fnt", ("Arial", r"C:\Windows\Fonts\arial.ttf", 'My "own" font')),
            ("Txt", ("plain", r"C:\temp\new", 'say "hi"', "it's", "two\nlines")),
            ("Size", ("1/2", '3/4"', "5'", r"a\nb", "Größe"))):
        for value in values:
            found, got = typed(name, value)
            lane.check(found and same(got, value), "Data tab, %s: %r arrives" % (name, value), repr(got))
    found, got = typed("Lst", ['3/4"', "it's", r"a\nb", "Größe"])
    lane.check(found and list(got) == ['3/4"', "it's", r"a\nb", "Größe"], "Data tab, a list of texts arrives", repr(got))
    def choices(doc):
        from PySide import QtCore
        view, index = rows("Enum")
        return view is not None and _qt_live.view_model(view).setData(index, ["1/2", '3/4"', "5'", "Größe"], QtCore.Qt.EditRole)
    lane.note(live.gui(lambda doc: menu("Txt", "Show Hidden")))  # the list of choices is a row of its own only then
    time.sleep(1.5)
    found = live.gui(choices)
    live.gui(lambda doc: menu("Txt", "Show Hidden"))
    time.sleep(1.5)
    got = live.gui(lambda doc: doc.getObject("PE").getEnumerationsOfProperty("Size"))
    lane.check(found and got == ["1/2", '3/4"', "5'", "Größe"], "Data tab, the list of choices arrives", (found, got))
    found, got = typed("Inc", native + "\\table.svg")
    lane.check(found and Path(str(got)).name.startswith("table") and Path(str(got)).is_file(),
               "Data tab, an included file is taken in", repr(got))

    # Add Property writes a line into the macro
    def add_property(doc, group, tip, name):
        from PySide import QtWidgets
        found = []

        def fill(box):
            box.findChild(QtWidgets.QComboBox, "comboBoxType").setCurrentText("App::PropertyString")
            box.findChild(QtWidgets.QComboBox, "comboBoxGroup").setCurrentText(group)
            box.findChild(QtWidgets.QLineEdit, "lineEditToolTip").setText(tip)
            box.findChild(QtWidgets.QLineEdit, "lineEditName").setText(name)
            bar = box.findChild(QtWidgets.QDialogButtonBox, "buttonBox")
            [b for b in bar.buttons() if bar.buttonRole(b) == QtWidgets.QDialogButtonBox.AcceptRole][0].click()
            if box.isVisible():
                box.reject()

        return found, menu("Txt", "Add Property", lambda: answer(fill, found))

    def lines(doc):
        """Lines of the Python console: every App line of the macro manager goes there, recording or not."""
        import FoamGui
        from PySide import QtWidgets
        return [w.toPlainText() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QPlainTextEdit)
                if "ython" in w.objectName() or "ython" in w.windowTitle()]

    for group, tip, name in (("Mine", "plain", "One"), ("Two_words", "it's 3/4\" in C:\\new", "Two")):
        done = live.gui(lambda doc: add_property(doc, group, tip, name))
        time.sleep(1.0)
        lane.note("Add Property %s: %s" % (name, done))
        o = live.gui(lambda doc: (name in doc.getObject("PE").PropertiesList and
                                  (doc.getObject("PE").getGroupOfProperty(name),
                                   doc.getObject("PE").getDocumentationOfProperty(name))))
        lane.check(o == (group, tip), "Add Property: group %r and tooltip %r are kept" % (group, tip), o)
        text = "\n".join(live.gui(lines)).splitlines()
        text = [t.lstrip("> ").strip() for t in text if "addProperty(" in t and "'%s'" % name in t]
        good = bool(text)
        for line in text:
            try:
                ast.parse(line)
            except SyntaxError:
                good = False
        lane.check(good, "Add Property: the recorded line of %r is right Python" % group, text[-2:])

    # A formula turned into a new variable: a size with the inch sign
    def variable(doc, text, name):
        from PySide import QtCore, QtGui, QtWidgets
        view, index = rows("Length")
        if view is None:
            return "no row"
        view.setCurrentIndex(index)
        view.edit(index)
        QtWidgets.QApplication.processEvents()
        spin = [w for w in view.findChildren(QtWidgets.QAbstractSpinBox) if w.isVisible()]
        if not spin:
            return "no editor"
        QtWidgets.QApplication.sendEvent(spin[0], QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Equal,
                                                                  QtCore.Qt.NoModifier, "="))
        QtWidgets.QApplication.processEvents()
        box = [w for w in QtWidgets.QApplication.allWidgets() if w.objectName() == "DlgExpressionInput" and w.isVisible()]
        if not box:
            return "no formula window"
        box = box[0]
        box.findChild(QtWidgets.QPlainTextEdit, "expression").setPlainText(text)
        box.findChild(QtWidgets.QCheckBox, "checkBoxVarSets").setChecked(True)
        box.findChild(QtWidgets.QComboBox, "comboBoxGroup").setCurrentText("Base")
        box.findChild(QtWidgets.QLineEdit, "lineEditPropNew").setText(name)
        ok = box.findChild(QtWidgets.QDialogButtonBox, "buttonBox").button(QtWidgets.QDialogButtonBox.Ok)
        enabled = ok.isEnabled()
        found = []
        answer(lambda b: None, found, tries=8)
        QtCore.QMetaObject.invokeMethod(ok, "click", QtCore.Qt.QueuedConnection)  # an error in it must not end this callback
        for _ in range(40):
            QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
        for left in [w for w in QtWidgets.QApplication.allWidgets() if w.objectName() == "DlgExpressionInput" and w.isVisible()]:
            left.reject()
        return "ok enabled %s %s" % (enabled, found)

    def pick_box(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.getObject("Box"))

    live.gui(pick_box)
    time.sleep(1.5)
    for text, name, size in (("5 mm", "Plain", 5.0), ('2"', "Inch", 50.8), ("1'", "Foot", 304.8)):
        how = live.gui(lambda doc: variable(doc, text, name))
        time.sleep(0.8)
        got = live.gui(lambda doc: float(getattr(doc.getObject("VarSet"), name, 0)))
        lane.check(abs(got - size) < 1e-6, "Formula window: %s becomes the variable %s" % (text, name), (got, how))
        live.gui(lambda doc: doc.getObject("Box").setExpression("Length", None))

    # Bind cells with a formula as the target
    def bind(doc, start):
        from PySide import QtCore, QtWidgets
        sheet = doc.getObject("Sheet") or doc.addObject("Spreadsheet::Sheet", "Sheet")
        other = doc.getObject("Other") or doc.addObject("Spreadsheet::Sheet", "Other")
        other.set("A1", "7")
        other.set("A2", "8")
        doc.recompute()
        sheet.ViewObject.doubleClicked()
        QtWidgets.QApplication.processEvents()
        table = [t for t in QtWidgets.QApplication.allWidgets() if t.metaObject().className().endswith("SheetTableView")
                 and t.isVisible()]  # it stands in the scene of a zoom view, not below the main window
        if not table:
            return "no table"
        table = table[0]
        table.clearSelection()
        for row in (0, 1):
            table.selectionModel().select(_qt_live.view_model(table).index(row, 0), QtCore.QItemSelectionModel.Select)
        found = []

        def fill(box):
            combo = box.findChild(QtWidgets.QComboBox, "comboBox")
            for i in range(combo.count()):
                if "Other" in combo.itemText(i):
                    combo.setCurrentIndex(i)
            for field, text in (("lineEditFromStart", "A1"), ("lineEditFromEnd", "A2"), ("lineEditToStart", start),
                                ("lineEditToEnd", "=<<A2>>")):
                box.findChild(QtWidgets.QLineEdit, field).setText(text)
            box.findChild(QtWidgets.QPushButton, "btnOk").click()

        answer(fill, found, tries=15)
        hit = [a for a in table.horizontalHeader().actions() if a.text().startswith("Bind")]
        if not hit:
            return "no action"
        hit[0].trigger()
        for _ in range(20):
            QtWidgets.QApplication.processEvents()
        return found

    def cells(doc):
        doc.recompute()
        sheet = doc.getObject("Sheet")
        return [str(getattr(sheet, c, "")) for c in ("A1", "A2")]

    for start in ("=<<A1>>", "=<<x>> == <<it's>> ? <<A2>> : <<A1>>"):
        how = live.gui(lambda doc: bind(doc, start))
        time.sleep(0.8)
        got = live.gui(cells)
        lane.check(got == ["7", "8"], "Bind cells to %s" % start, (got, how))
        live.gui(lambda doc: [doc.getObject("Sheet").setExpression(".cells.Bind.A1.A2", None), doc.recompute()] and None)

    # Project Utility, paths typed as on Windows
    def pack(doc, source, target):
        import FoamGui
        from PySide import QtWidgets
        found = []

        def fill(box):
            for field, text in (("createSource", source), ("createDest", target)):
                box.findChild(QtWidgets.QWidget, field).findChild(QtWidgets.QLineEdit).setText(text)
            box.findChild(QtWidgets.QCheckBox, "checkLoadProject").setChecked(False)
            box.findChild(QtWidgets.QPushButton, "createButton").click()
            box.reject()

        answer(fill, found, tries=15)
        FoamGui.runCommand("Std_ProjectUtil")
        return found

    (folder / "Document.xml").write_text("<?xml version='1.0'?><Document/>", encoding="utf-8")
    for label, base in (("forward slashes", native.replace("\\", "/")), ("backslashes", native)):
        sep = "/" if "/" in base else "\\"
        out = folder / "project.foamcad"
        if out.exists():
            out.unlink()
        how = live.gui(lambda doc: pack(doc, base + sep + "Document.xml", base))
        time.sleep(0.8)
        lane.check(out.is_file(), "Project Utility packs a folder typed with %s" % label, how)


L.run(scenario, NAME, timeout=LIMIT - 60)
