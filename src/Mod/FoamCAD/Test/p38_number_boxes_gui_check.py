# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-14-1, F-3-15 (PLAN-038): a number typed into a box of the window is read right, or refused in words, never changed.

    python Distribution/gui_evidence.py --script Test/p38_number_boxes_gui_check.py

The table p38_number_cases.py, typed key by key into the number boxes of the window; the texts the boxes write themselves;
the forms that Python loads, and the look of their boxes; the Length of a box in the Data tab.
"""
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p38_number_cases import CASES, CH, DE, EXPRESSIONS, FR, US  # noqa: E402
import _qt_live  # noqa: E402

NAME = "p38_number_boxes_gui_check"
LIMIT = 500
_guard = threading.Timer(LIMIT, lambda: os._exit(9))
_guard.daemon = True
_guard.start()

LANGUAGE = {"en_US": "English", "de_DE": "German", "fr_FR": "French"}
START = 6.0
KINDS = ("QuantitySpinBox", "InputField", "DoubleSpinBox", "DecimalSpinBox", "PrefDoubleSpinBox")


def language(number_format, window):
    import FoamGui
    from PySide import QtCore
    if FoamGui.getLocale() != LANGUAGE[window]:
        FoamGui.setLocale(LANGUAGE[window])
    QtCore.QLocale.setDefault(QtCore.QLocale(number_format))


def key(widget, code, text=""):
    from PySide import QtCore, QtGui, QtWidgets
    for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
        QtWidgets.QApplication.sendEvent(widget, QtGui.QKeyEvent(kind, code, QtCore.Qt.NoModifier, text))


def edit_of(widget):
    from PySide import QtWidgets
    return widget if isinstance(widget, QtWidgets.QLineEdit) else widget.findChild(QtWidgets.QLineEdit)


def type_into(widget, text):
    edit_of(widget).selectAll()
    for c in text:
        key(widget, 0, c)


class Box:
    """One number box in a window of its own."""

    def __init__(self, kind, number_format):
        import FoamGui
        from PySide import QtCore, QtWidgets
        self.window = QtWidgets.QWidget(FoamGui.getMainWindow(), QtCore.Qt.Tool)
        self.window.setLocale(QtCore.QLocale(number_format))
        self.box = FoamGui.UiLoader().createWidget("Gui::" + kind, self.window)
        self.box.setLocale(QtCore.QLocale(number_format))
        self.number = "value" if kind in KINDS[2:] else "rawValue"
        if self.number == "value":
            self.box.setProperty("decimals", 6)
            self.box.setProperty("maximum", 1e9)
            self.box.setProperty("minimum", -1e9)
        else:
            self.box.setProperty("unit", "mm")
        QtWidgets.QVBoxLayout(self.window).addWidget(self.box)
        self.window.show()
        self.set(START)

    def set(self, value):
        self.box.setProperty(self.number, float(value))

    def value(self):
        return float(self.box.property(self.number))

    def text(self):
        return edit_of(self.box).text()

    def leave(self):
        from PySide import QtCore, QtGui, QtWidgets
        QtWidgets.QApplication.sendEvent(self.box, QtGui.QFocusEvent(QtCore.QEvent.FocusOut, QtCore.Qt.MouseFocusReason))

    def close(self):
        self.window.close()
        self.window.deleteLater()


def tips():
    """The messages on the screen (QToolTip.text() still gives one that is hidden)."""
    from PySide import QtWidgets
    return [w for w in QtWidgets.QApplication.allWidgets() if w.metaObject().className() == "QTipLabel" and w.isVisible()]


def typed(kind, number_format, text):
    """What stands after typing, after Enter and after leaving the box; the text after Enter; the message."""
    from PySide import QtCore, QtWidgets
    for tip in tips():
        tip.hide()  # the message of the case before
    box = Box(kind, number_format)
    try:
        type_into(box.box, text)
        told = " ".join(tip.text() for tip in tips())
        values = [box.value()]
        key(box.box, QtCore.Qt.Key_Return, "\r")
        values.append(box.value())
        kept = box.text()
        box.leave()
        return values + [box.value()], kept, told
    finally:
        box.close()
        QtWidgets.QToolTip.hideText()


def close(a, b):
    return abs(a - b) < 1e-6


def shown(a, b):
    """Equal in the two decimals that the box shows (1234567 mm is 1234.57 m): the text typed again is that number."""
    return abs(a - b) <= (5.1 if abs(b) >= 1e4 else 0.0051)


def scenario(live, lane):
    import re

    def judge(kind, number_format, window, text, want):
        live.gui(lambda doc: language(number_format, window))
        values, kept, told = live.gui(lambda doc: typed(kind, number_format, text))
        label = "%s, format %s, window %s: %r" % (kind, number_format, window, text)
        if want is None:
            lane.check(all(close(v, START) for v in values), label + " changes nothing", values)
            lane.check(kept == text and text in told, label + " stays in the box, with a message", (kept, told))
        else:
            lane.check(all(close(v, want) for v in values), "%s is %s" % (label, want), (values, told))

    try:
        for number_format, window, text, want in sorted(CASES, key=lambda c: c[1]):
            for kind in KINDS:
                judge(kind, number_format, window, text, want)
        functions = [c for c in EXPRESSIONS if re.search(r"[a-z]\(", c[2])]  # only in a box of an object: Data tab
        for number_format, window, text, want in sorted(EXPRESSIONS, key=lambda c: c[1]):
            for kind in KINDS[:2]:
                if (number_format, window, text, want) not in functions:
                    judge(kind, number_format, window, text, want)

        # A half-typed number is not an error yet
        live.gui(lambda doc: language(US, US))
        for text in ("12,", "12."):
            for kind in KINDS:
                values, kept, told = live.gui(lambda doc: typed(kind, US, text))
                lane.check(not told and all(close(v, 12) or close(v, START) for v in values),
                           "%s: %r is a half-typed number, no message" % (kind, text), (values, told))

        # What a box writes itself, it reads back
        def own(kind, number_format, value):
            box = Box(kind, number_format)
            try:
                box.set(value)
                text, first = box.text(), box.value()
                type_into(box.box, text)
                return text, first, box.value()
            finally:
                box.close()

        for number_format, window in ((US, US), (DE, DE), (US, DE), (DE, US), (CH, DE), (FR, FR)):
            live.gui(lambda doc: language(number_format, window))
            for kind in KINDS:
                for value in (1234.0, 1234567.5, 1.25, -1234.0):
                    text, first, again = live.gui(lambda doc: own(kind, number_format, value))
                    lane.check(close(first, value) and shown(again, value),
                               "%s, format %s, window %s: writes %s as %r and reads it back" % (
                                   kind, number_format, window, value, text), (first, again))

        # The forms loaded from Python still have boxes that Python knows as QDoubleSpinBox, and they look as before
        def forms(doc):
            import FoamApp
            import FoamGui
            from PySide import QtWidgets
            __import__("Draft_rc")
            __import__("Arch_rc")
            folder = Path(FoamApp.getHomePath()) / "Mod/TechDraw/TechDrawTools/Gui"
            found = {}
            for name, count in ((":/ui/dialogHatch.ui", 2), (":/ui/TaskPanel_SetStyle.ui", 2),
                                (":/ui/dialog_AnnotationStyleEditor.ui", 2), (":/ui/ArchNest.ui", 1),
                                (":/ui/dialogProjectManager.ui", 3), (str(folder / "TaskAddOffsetVertex.ui"), 2)):
                form = FoamGui.PySideUic.loadUi(name)
                boxes = form.findChildren(QtWidgets.QDoubleSpinBox)
                own = [w for w in boxes if w.metaObject().className() == "Gui::DecimalSpinBox"]
                named = [w for w in own if isinstance(getattr(form, w.objectName(), None), QtWidgets.QDoubleSpinBox)]
                found[Path(name).name] = (len(own), len(named), count)
                form.deleteLater()
            return found

        for name, (own, named, count) in live.gui(forms).items():
            lane.check(own == count and named == count, "%s: its %d number boxes are found from Python" % (name, count),
                       (own, named))

        def looks(doc):
            import FoamGui
            from PySide import QtGui, QtWidgets
            seen = []
            for name in ("Gui::DecimalSpinBox", "Gui::PrefDoubleSpinBox", None):
                box = FoamGui.UiLoader().createWidget(name) if name else QtWidgets.QDoubleSpinBox()
                box.setProperty("maximum", 1000.0)
                box.setProperty("value", 12.5)
                box.setProperty("suffix", " mm")
                box.resize(120, box.sizeHint().height())
                margins = box.findChild(QtWidgets.QLineEdit).textMargins()
                picture = QtGui.QImage(box.size(), QtGui.QImage.Format_ARGB32)
                picture.fill(0)
                box.render(picture)
                seen.append(((box.sizeHint().toTuple(), margins.left(), margins.top()), picture))
                box.deleteLater()
            return [s[0] for s in seen], [s[1] == seen[2][1] for s in seen]

        sizes, same = live.gui(looks)
        lane.check(sizes[0] == sizes[1] == sizes[2] and all(same), "The boxes look like Qt's own", (sizes, same))

        # The Data tab
        def make(doc):
            import FoamGui
            __import__("Gui.ribbon", fromlist=["x"]).show_property_view()
            box = doc.addObject("Part::Box", "Box")
            doc.recompute()
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(box)
            return True

        live.gui(make)
        time.sleep(1.5)

        def pick(doc, name):
            import FoamGui
            FoamGui.Selection.clearSelection()
            if name:
                FoamGui.Selection.addSelection(doc.getObject(name))

        def length(doc, text):
            import FoamGui
            from PySide import QtCore, QtWidgets
            for view in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView, "propertyEditorData"):
                model = _qt_live.view_model(view)
                for group in range(model.rowCount()):
                    parent = model.index(group, 0)
                    for r in range(model.rowCount(parent)):
                        if model.data(model.index(r, 0, parent)) not in ("Length", "Länge"):
                            continue
                        index = model.index(r, 1, parent)
                        view.setCurrentIndex(index)
                        view.edit(index)
                        QtWidgets.QApplication.processEvents()
                        spin = [w for w in view.findChildren(QtWidgets.QAbstractSpinBox) if w.isVisible()]
                        if not spin:
                            return "no editor"
                        type_into(spin[0], text)
                        key(spin[0], QtCore.Qt.Key_Return, "\r")
                        view.setCurrentIndex(QtCore.QModelIndex())
                        QtWidgets.QApplication.processEvents()
                        return doc.getObject("Box").Length.Value
            return "no row"

        for number_format, window, text, want in ((US, US, "12,5", 12.5), (US, US, "12.5", 12.5), (DE, DE, "12.5", 12.5),
                                                  (US, DE, "1,234", START), *functions):
            live.gui(lambda doc: language(number_format, window))
            live.gui(lambda doc: pick(doc, None))
            time.sleep(1.0)
            live.gui(lambda doc: pick(doc, "Box"))
            live.gui(lambda doc: setattr(doc.getObject("Box"), "Length", START))
            time.sleep(1.5)
            got = live.gui(lambda doc: length(doc, text))
            lane.check(isinstance(got, float) and close(got, want),
                       "Data tab, format %s, window %s: Length %r is %s" % (number_format, window, text, want), got)
    finally:
        live.gui(lambda doc: language(US, US))


L.run(scenario, NAME, timeout=LIMIT - 60)
