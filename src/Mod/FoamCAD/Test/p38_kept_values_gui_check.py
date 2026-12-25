# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-36-2, F-36-3, F-36-5 (PLAN-038): a number box keeps the value it was given and rounds only what it shows.

    python Distribution/gui_evidence.py --script Test/p38_kept_values_gui_check.py

The boxes alone (typed values, values set by a program, read-only, formulas, other quantities, inches), then the windows that
read them: Data tab, Pad, Part primitives, Edit Placement, Part Mirroring, a Preferences page.
"""
import math
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import _qt_live  # noqa: E402

NAME = "p38_kept_values_gui_check"
LIMIT = 500
_guard = threading.Timer(LIMIT, lambda: os._exit(9))
_guard.daemon = True
_guard.start()

MM, INCH = 0, 3
BOXES = ("QuantitySpinBox", "PrefUnitSpinBox", "PrefQuantitySpinBox", "InputField")
PREFS = "User parameter:BaseApp/Preferences/P38KeptValues"
PAGE = """<ui version="4.0"><class>P38Page</class><widget class="QWidget" name="P38Page">
<property name="windowTitle"><string>P38 page</string></property><layout class="QVBoxLayout" name="v">%s</layout></widget></ui>"""
PAGE_BOX = """<item><widget class="Gui::%s" name="p38_%s">%s<property name="prefEntry" stdset="0"><cstring>%s</cstring></property>
<property name="prefPath" stdset="0"><cstring>P38KeptValues</cstring></property></widget></item>"""


def near(a, b):
    return isinstance(a, float) and math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-15)


def key(widget, code, text=""):
    import shiboken6
    from PySide import QtCore, QtGui, QtWidgets
    for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
        if shiboken6.isValid(widget):  # Enter may close the panel
            QtWidgets.QApplication.sendEvent(widget, QtGui.QKeyEvent(kind, code, QtCore.Qt.NoModifier, text))


def edit_of(widget):
    from PySide import QtWidgets
    return widget if isinstance(widget, QtWidgets.QLineEdit) else widget.findChild(QtWidgets.QLineEdit)


def type_into(widget, text):
    edit_of(widget).selectAll()
    for c in text:
        key(widget, 0, c)


def focus(widget, into):
    from PySide import QtCore, QtGui, QtWidgets
    kind = QtCore.QEvent.FocusIn if into else QtCore.QEvent.FocusOut
    QtWidgets.QApplication.sendEvent(widget, QtGui.QFocusEvent(kind, QtCore.Qt.TabFocusReason))


def enter(widget):
    from PySide import QtCore
    key(widget, QtCore.Qt.Key_Return, "\r")


def schema(number):
    import FoamApp
    FoamApp.Units.setSchema(number)


class Box:
    """One box in a window of its own, with a count of the changes it tells."""

    def __init__(self, kind, value, unit="mm"):
        import FoamGui
        from PySide import QtCore, QtWidgets
        self.window = QtWidgets.QWidget(FoamGui.getMainWindow(), QtCore.Qt.Tool)
        self.box = FoamGui.UiLoader().createWidget("Gui::" + kind, self.window)
        self.box.setProperty("unit", unit)
        QtWidgets.QVBoxLayout(self.window).addWidget(self.box)
        self.window.show()
        self.box.setProperty("rawValue", float(value))
        self.told = []
        QtCore.QObject.connect(self.box, QtCore.SIGNAL("valueChanged(double)"), self.told.append)

    def value(self):
        return float(self.box.property("rawValue"))

    def text(self):
        return edit_of(self.box).text()

    def close(self):
        self.window.close()
        self.window.deleteLater()


def scenario(live, lane):
    def boxed(kind, value, act, unit="mm", system=MM):
        def run(doc):
            schema(system)
            box = Box(kind, value, unit)
            try:
                return act(box)
            finally:
                box.close()
                schema(MM)
        return live.gui(run)

    # 1. typed, then Tab, Enter, Enter and Tab, or read as OK reads it; then left once more without typing
    def typing(text, way):
        def act(b):
            focus(b.box, True)
            type_into(b.box, text)
            values = [b.value()]
            for step in way:
                enter(b.box) if step == "Enter" else focus(b.box, False)
                values.append(b.value())
            shown = b.text()
            told = len(b.told)
            focus(b.box, True)
            focus(b.box, False)
            return values + [b.value()], shown, len(b.told) - told
        return act

    typed = [(MM, "1.234 mm", 1.234), (MM, "0.001 mm", 0.001), (MM, "1234.5678 mm", 1234.5678), (MM, "1.234", 1.234),
             (MM, "1.234*2 mm", 2.468), (INCH, "1.23456 in", 1.23456 * 25.4), (INCH, "0.001 in", 0.0254),
             (INCH, "1.234 mm", 1.234), (INCH, "1.23456", 1.23456 * 25.4)]
    for kind in BOXES:
        for system, text, want in typed:
            for way in (("Tab",), ("Enter",), ("Enter", "Tab"), ()):
                values, shown, more = boxed(kind, 6.0, typing(text, way), system=system)
                lane.check(all(near(v, want) for v in values) and more == 0,
                           "%s, %s, %r, %s: stays %.10g" % (kind, "inch" if system else "mm", text, " + ".join(way) or "OK", want),
                           (values, shown, more))
        shown = boxed(kind, 6.0, typing("1.23456 mm", ("Tab",)))[1]
        lane.check(shown.startswith("1.23 "), "%s shows two decimals of 1.23456" % kind, shown)

    # 2. a value of the program, only passed through; the same read-only; a value outside the limits is still refused
    def passing(read_only):
        def act(b):
            b.box.setProperty("readOnly", read_only)
            for _ in range(2):
                focus(b.box, True)
                focus(b.box, False)
                enter(b.box)
            return b.value(), b.told, b.text()
        return act

    for kind in BOXES:
        for system in (MM, INCH):
            for read_only in (False, True):
                for value in (12.3456, 0.001, 1234.5678):
                    got, told, text = boxed(kind, value, passing(read_only), system=system)
                    lane.check(near(got, value) and not told, "%s, %s%s: %s is only passed through and stays" % (
                        kind, "inch" if system else "mm", ", read-only" if read_only else "", value), (got, told, text))

    def limited(b):
        b.box.setProperty("maximum", 10.0)
        focus(b.box, True)
        type_into(b.box, "12.345 mm")
        focus(b.box, False)
        return b.value()

    for kind in BOXES:
        got = boxed(kind, 6.0, limited)
        lane.check(got <= 10.0, "%s: a typed value above the limit is not taken" % kind, got)

    # 3. steps count from the value, not from its text
    def stepping(b):
        from PySide import QtCore
        focus(b.box, True)
        values = []
        for code in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
            key(b.box, code)
            values.append(b.value())
        focus(b.box, False)
        return values + [b.value()]

    for kind in BOXES:
        for system, step in ((MM, 1.0), (INCH, 25.4)):
            got = boxed(kind, 12.3456, stepping, system=system)
            lane.check(all(near(v, 12.3456 + n * step) for v, n in zip(got, (1, 2, 1, 1))),
                       "%s, %s: up, up, down from 12.3456 goes in whole steps" % (kind, "inch" if system else "mm"), got)

    # 4. a formula bound to the box stays, and so does its value
    def bound(kind):
        def run(doc):
            import FoamGui
            obj = doc.addObject("Part::Box", "Bound")
            obj.setExpression("Length", "1.234 mm * 3")
            doc.recompute()
            box = Box(kind, obj.Length.Value)
            try:
                FoamGui.ExpressionBinding(box.box).bind(obj, "Length")
                del box.told[:]  # the binding itself may tell the value of the formula, as in 1.1.6
                focus(box.box, True)
                focus(box.box, False)
                return box.value(), obj.Length.Value, [e[1] for e in obj.ExpressionEngine], len(box.told)
            finally:
                box.close()
                doc.removeObject(obj.Name)
        return live.gui(run)

    for kind in BOXES:
        value, length, formulas, told = bound(kind)
        lane.check(near(value, 3.702) and near(length, 3.702) and len(formulas) == 1 and not told,
                   "%s: a formula of the box stays with its value" % kind, (value, length, formulas, told))

    # 5. InputField, a number without a unit: in the unit shown, from the first key on
    for system, unit, start, text, want in ((MM, "MPa", 5e5, "7", 7000.0), (MM, "MPa", 5e5, "5000", 5e6),
                                            (MM, "kg/m^3", 7850e-9, "1000", 1e-6), (MM, "mm", 5000.0, "20", 20.0),
                                            (MM, "mm", 6.0, "20000", 20000.0), (MM, "mm^2", 6.0, "20000", 20000.0),
                                            (INCH, "mm", 25.4, "5", 127.0), (INCH, "mm", 25.4, "500", 12700.0)):
        values, shown, more = boxed("InputField", start, typing(text, ("Enter", "Tab")), unit=unit, system=system)
        lane.check(all(near(v, want) for v in values) and more == 0,
                   "InputField, %s, %s typed over %s (%s): %.10g at every key" % ("inch" if system else "mm", text, start, unit, want),
                   (values, shown, more))

    # 6. the windows
    def fixture(doc):
        import FoamApp
        import FoamGui
        import Part
        __import__("Gui.ribbon", fromlist=["x"]).show_property_view()
        body = doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.Circle(FoamApp.Vector(), FoamApp.Vector(0, 0, 1), 5))
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        pad.Length = 12.3456
        doc.addObject("Part::Box", "Box").Length = 12.3456
        doc.addObject("Part::Box", "Rib").Label = "Rib %4 50%1"
        doc.recompute()
        FoamGui.Selection.clearSelection()
        return True

    live.gui(fixture)
    time.sleep(1.0)

    def row(doc, text):
        """Open the editor of Length in the Data tab, type *text* or nothing, and leave it."""
        import FoamGui
        from PySide import QtCore, QtWidgets
        for view in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView, "propertyEditorData"):
            model = _qt_live.view_model(view)
            for group in range(model.rowCount()):
                parent = model.index(group, 0)
                for r in range(model.rowCount(parent)):
                    if model.data(model.index(r, 0, parent)) != "Length":
                        continue
                    index = model.index(r, 1, parent)
                    view.setCurrentIndex(index)
                    view.edit(index)
                    QtWidgets.QApplication.processEvents()
                    spin = [w for w in view.findChildren(QtWidgets.QAbstractSpinBox) if w.isVisible()]
                    if not spin:
                        return "no editor"
                    if text:
                        type_into(spin[0], text)
                        enter(spin[0])
                    else:
                        focus(spin[0], False)
                    view.setCurrentIndex(QtCore.QModelIndex())
                    QtWidgets.QApplication.processEvents()
                    return doc.getObject("Box").Length.Value
        return "no row"

    for text, want in (("", 12.3456), ("1.234", 1.234), ("", 1.234), ("0.001 mm", 0.001)):
        live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
        time.sleep(1.0)
        live.select("Box")
        time.sleep(1.5)
        got = live.gui(lambda doc: row(doc, text))
        lane.check(near(got, want),
                   "Data tab: Length %s is %s" % (text or "left without typing", want), got)

    def visible(name):
        from PySide import QtWidgets
        hit = [w for w in QtWidgets.QApplication.allWidgets() if w.objectName() == name and w.isVisible()]
        return hit[0] if hit else None

    def press(name="buttonBox", which="Ok"):
        from PySide import QtWidgets
        boxes = [w for w in QtWidgets.QApplication.allWidgets() if isinstance(w, QtWidgets.QDialogButtonBox) and w.isVisible()]
        for box in boxes:
            button = box.button(getattr(QtWidgets.QDialogButtonBox, which))
            if button is not None and button.isVisible():
                button.click()
                return True
        return False

    def fill(name, text, by_enter=False):
        def run(doc):
            box = visible(name)
            if box is None:
                return False
            focus(box, True)
            if text:
                type_into(box, text)
            enter(box) if by_enter else focus(box, False)
            return True
        return live.gui(run)

    def pad(text, by_enter, system):
        live.gui(lambda doc: schema(system))
        live.gui(lambda doc: __import__("FoamGui").getDocument(doc.Name).setEdit("Pad") and None)
        time.sleep(1.5)
        found = fill("lengthEdit", text, by_enter)
        if not text:
            fill("lengthEdit2", "")
            fill("offsetEdit", "")
        time.sleep(0.5)
        pressed = live.gui(lambda doc: press()) or by_enter  # Enter is the OK of the panel
        time.sleep(1.0)
        live.gui(lambda doc: schema(MM))
        return found, pressed, live.gui(lambda doc: (doc.Pad.Length.Value, doc.Pad.Shape.BoundBox.ZLength))

    for system in (MM, INCH):
        live.gui(lambda doc: setattr(doc.Pad, "Length", 12.3456))
        for text, by_enter, want in (("", False, 12.3456), ("1.2345678 mm", False, 1.2345678), ("0.12345 mm", True, 0.12345)):
            found, pressed, (length, high) = pad(text, by_enter, system)
            lane.check(found and pressed and near(length, want) and abs(high - want) < 1e-6,
                       "Pad, %s: %s%s, then OK: %s" % ("inch" if system else "mm", repr(text) if text else "nothing typed",
                                                       " and Enter" if by_enter else "", want),
                       (found, pressed, length, high))

    # Part primitives: Create
    live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
    live.gui(lambda doc: __import__("FoamGui").runCommand("Part_Primitives"))
    time.sleep(1.5)

    def choose_box(doc):
        combo = visible("PrimitiveTypeCB")
        combo.setCurrentIndex(combo.findText("Box"))
        combo.activated.emit(combo.currentIndex())  # as a click on the entry does

    live.gui(choose_box)
    filled = fill("boxLength", "1.2345678 mm")

    def create(doc):
        from PySide import QtWidgets
        before = {o.Name for o in doc.Objects}
        for box in QtWidgets.QApplication.allWidgets():
            if isinstance(box, QtWidgets.QDialogButtonBox) and box.isVisible():
                for button in box.buttons():
                    if button.text().replace("&", "") in ("Create", "OK"):
                        button.click()
                        return [o.Length.Value for o in doc.Objects if o.Name not in before and hasattr(o, "Length")]
        return "no button"

    got = live.gui(create)
    lane.check(filled and isinstance(got, list) and len(got) == 1 and near(got[0], 1.2345678),
               "Part primitives: a box made with 1.2345678 mm has it", (filled, got))
    live.gui(lambda doc: press(which="Close") or press(which="Cancel"))
    live.esc_to_idle()

    # Edit Placement
    live.select("Box")
    live.gui(lambda doc: __import__("FoamGui").runCommand("Std_Placement"))
    time.sleep(1.5)
    filled = fill("xPos", "1234.5678 mm")
    pressed = live.gui(lambda doc: press())
    time.sleep(1.0)
    got = live.gui(lambda doc: doc.Box.Placement.Base.x)
    lane.check(filled and pressed and near(got, 1234.5678), "Edit Placement: X typed as 1234.5678 mm is it", (filled, pressed, got))
    live.esc_to_idle()

    # Part Mirroring: a label with %4
    live.select("Rib")
    live.gui(lambda doc: __import__("FoamGui").runCommand("Part_Mirror"))
    time.sleep(1.5)

    def choose(doc):
        tree = visible("shapes")
        if tree is None:
            return False
        tree.clearSelection()
        for i in range(tree.topLevelItemCount()):
            for item in [tree.topLevelItem(i)] + [tree.topLevelItem(i).child(k) for k in range(tree.topLevelItem(i).childCount())]:
                if item.text(0) == "Rib %4 50%1":
                    item.setSelected(True)
                    return True
        return False

    chosen = live.gui(choose)
    filled = fill("baseZ", "1234.5678 mm")
    pressed = live.gui(lambda doc: press())
    time.sleep(1.5)
    got = live.gui(lambda doc: [(o.Label, o.Source.Name, tuple(o.Base), tuple(o.Normal)) for o in doc.Objects
                                if o.TypeId == "Part::Mirroring"])
    lane.check(chosen and filled and pressed and len(got) == 1 and got[0][0].startswith("Rib %4 50%1 (Mirror #")
               and got[0][1] == "Rib" and near(got[0][2][2], 1234.5678) and got[0][3] == (0.0, 0.0, 1.0),
               "Part Mirroring: a part called 'Rib %4 50%1' is mirrored, label and base point as given", (chosen, filled, pressed, got))
    live.esc_to_idle()

    # A Preferences page: untouched it writes what was there, typed it writes the value
    folder = Path(tempfile.mkdtemp(prefix="p38-kept-"))
    unit = '<property name="unit" stdset="0"><string>mm</string></property>'
    six = '<property name="decimals"><number>2</number></property>'
    (folder / "page.ui").write_text(PAGE % "".join((
        PAGE_BOX % ("PrefUnitSpinBox", "unit", unit, "Unit"), PAGE_BOX % ("PrefQuantitySpinBox", "quantity", unit, "Quantity"),
        PAGE_BOX % ("PrefDoubleSpinBox", "double", six, "Double"))), encoding="utf-8")

    def page(doc, text):
        import FoamApp
        import FoamGui
        from PySide import QtCore, QtWidgets
        found = []

        def drive(left=20):
            dialog = QtWidgets.QApplication.activeModalWidget()
            boxes = [dialog.findChild(QtWidgets.QWidget, "p38_" + n) for n in ("unit", "quantity", "double")] if dialog else [None]
            if None in boxes:
                if left:
                    QtCore.QTimer.singleShot(300, lambda: drive(left - 1))
                elif dialog:
                    dialog.reject()
                return
            found.extend(edit_of(b).text() for b in boxes)
            for box in boxes:
                focus(box, True)
                if text:
                    type_into(box, text)
                focus(box, False)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()

        QtCore.QTimer.singleShot(300, drive)
        FoamGui.showPreferences("P38")
        group = FoamApp.ParamGet(PREFS)
        return found, group.GetFloat("Unit"), group.GetString("Quantity"), group.GetFloat("Double")

    def first(doc):
        import FoamGui
        FoamGui.addPreferencePage(str(folder / "page.ui").replace("\\", "/"), "P38")
        newer(doc)

    def newer(doc):
        import FoamApp
        group = FoamApp.ParamGet(PREFS)
        group.SetFloat("Unit", 12.3456)
        group.SetString("Quantity", "12.3456 mm")
        group.SetFloat("Double", 12.34)

    live.gui(first)
    try:
        def quantity(text):
            import FoamApp
            return FoamApp.Units.Quantity(text).Value

        def older(doc):  # as 1.1.6 wrote it: the rounded text
            import FoamApp
            FoamApp.ParamGet(PREFS).SetString("Quantity", "12.35 mm")
            FoamApp.ParamGet(PREFS).SetFloat("Unit", 12.35)

        live.gui(older)
        found, unit_value, text_value, double = live.gui(lambda doc: page(doc, ""))
        lane.check(near(unit_value, 12.35) and text_value == "12.35 mm", "Preferences: what 1.1.6 wrote is read and written the same",
                   (found, unit_value, text_value))
        live.gui(newer)
        for text, want, plain in (("", 12.3456, 12.34), ("1.234", 1.234, 1.23)):
            found, unit_value, text_value, double = live.gui(lambda doc: page(doc, text))
            lane.check(near(unit_value, want) and near(quantity(text_value), want),
                       "Preferences: %s, OK writes %s" % (text or "nothing typed", want), (found, unit_value, text_value))
            lane.check(near(double, plain), "Preferences: PrefDoubleSpinBox (two decimals) writes %s" % plain, (found, double))
    finally:
        def last(doc):
            import FoamApp
            FoamApp.ParamGet("User parameter:BaseApp/Preferences").RemGroup("P38KeptValues")
            schema(MM)
        live.gui(last)


L.run(scenario, NAME, timeout=LIMIT - 60)
