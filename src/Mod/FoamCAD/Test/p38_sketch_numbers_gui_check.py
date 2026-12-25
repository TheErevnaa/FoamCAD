# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-4-8 (PLAN-038): a decimal comma typed while drawing a sketch gives the number typed, in every value box.

    python Distribution/gui_evidence.py --script Test/p38_sketch_numbers_gui_check.py

Line, arc, rectangle, slot and the dimension box in English format, each with 12.5 (control) and with 12,5. The other
formats are in p38_number_cases.py. Judged by [PASS]/[FAIL] lines.
"""
import math
import sys
import traceback

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


def wait(ms):
    QtTest.QTest.qWait(ms)


def mm(value):
    from foamcad.facade import Quantity

    return Quantity(value, "mm")


def view_widget():
    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    host = (area.activeSubWindow() or area.subWindowList()[-1]).widget()
    return host.findChild(QtWidgets.QGraphicsView).viewport()


def mouse(kind, x, y):
    view, widget = FoamGui.ActiveDocument.ActiveView, view_widget()
    at, size, ratio = view.getPointOnScreen(FoamApp.Vector(x, y, 0)), view.getSize(), widget.devicePixelRatioF()
    at = QtCore.QPointF(int(at[0] / ratio), int((size[1] - at[1]) / ratio))
    button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
    held = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseButtonRelease else button
    QtWidgets.QApplication.sendEvent(widget, QtGui.QMouseEvent(kind, at, QtCore.QPointF(widget.mapToGlobal(at.toPoint())),
                                                               button, held, QtCore.Qt.NoModifier))
    wait(80)


def move(x, y):
    mouse(QtCore.QEvent.MouseMove, x, y)


def new_sketch(height):
    from Gui import draw_session
    from Gui.commands import invoke

    doc = FoamApp.newDocument("P38Sketch")
    invoke("CAD.SKETCH.CREATE", plane="XY")
    wait(1000)
    sketch = next(o for o in doc.Objects if o.TypeId.startswith("Sketcher"))
    if FoamGui.getDocument(doc.Name).getInEdit() is None:
        draw_session.begin(doc, sketch.Name)
        wait(1000)
    FoamGui.ActiveDocument.ActiveView.getCameraNode().height.setValue(height)
    wait(400)
    return doc, sketch


def close(doc):
    FoamGui.getDocument(doc.Name).resetEdit()
    FoamApp.closeDocument(doc.Name)
    wait(400)


def step(locale, *values):
    """Types the values of one step into the boxes at the cursor, Tab between them, then Enter."""
    boxes = [b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox)
             if b.isVisible() and b.metaObject().className() == "Gui::QuantitySpinBox"
             and b.parentWidget().metaObject().className() == "QStackedWidget"]
    if len(boxes) < len(values):
        return False
    for box in boxes:
        box.setLocale(QtCore.QLocale(locale))
    focus = QtWidgets.QApplication.focusWidget
    for index, value in enumerate(values):
        if index:
            QtTest.QTest.keyClick(focus() or view_widget(), QtCore.Qt.Key_Tab)
            wait(200)
        for sign in value:
            QtTest.QTest.keyClicks(focus() or view_widget(), sign)
            wait(30)
        wait(150)
    QtTest.QTest.keyClick(focus() or view_widget(), QtCore.Qt.Key_Return)
    wait(700)
    return True


def lines(sketch):
    return sorted(round(math.dist(g.StartPoint[:2], g.EndPoint[:2]), 3) for g in sketch.Geometry
                  if type(g).__name__ == "LineSegment")


def radii(sketch):
    return sorted(round(g.Radius, 3) for g in sketch.Geometry if type(g).__name__ == "ArcOfCircle")


LOCALE = {"English": "en_US", "German": "de_DE"}
SHAPES = (  # name, command, steps (the {} is the number under test), what is measured, wanted
    ("line", "Sketcher_CreateLine", (("0", "0"), ("{}", "0")), lines, [12.5]),
    ("arc", "Sketcher_CreateArc", (("0", "0"), ("{}", "0"), ("90",)), radii, [12.5]),
    ("rectangle", "Sketcher_CreateRectangle", (("0", "0"), ("{}", "20")), lines, [12.5, 12.5, 20.0, 20.0]),
    ("slot", "Sketcher_CreateSlot", (("0", "0"), ("30", "0"), ("{}",)), radii, [12.5, 12.5]),
)


def shapes():
    from Gui.input_tools import _activate

    locale = LOCALE[FoamGui.getLocale()]  # the boxes at the cursor do not keep another one set from outside
    for text in ("12.5", "12,5"):
        for name, command, steps, measure, want in SHAPES:
            doc, sketch = new_sketch(80)
            _activate(view_widget())
            view_widget().setFocus()
            move(5, 5)
            FoamGui.runCommand(command, 0)
            wait(700)
            view_widget().setFocus()
            for at, values in enumerate(steps):
                move(6 + 5 * at, 6 + 4 * at)
                wait(250)
                if not step(locale, *[v.format(text) for v in values]):
                    check(False, "control: %s, step %d shows its value boxes" % (name, at + 1))
                    break
            for _ in range(50):  # the last value is taken in its own turn, late on a busy machine
                if measure(sketch) == want:
                    break
                wait(100)
            check(measure(sketch) == want, "%s%s, %s typed %r: %s, should be %s" % (
                "control: " if text == "12.5" else "", name, locale, text, measure(sketch), want))
            close(doc)


def dimension():
    from Gui.commands import invoke

    for text in ("12.5", "12,5"):
        doc, sketch = new_sketch(40)
        invoke("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch.Name, geometry="line", start=[mm(0), mm(0)],
               end=[mm(10), mm(0)])
        invoke("CAD.SKETCH.CONSTRAINT.ADD", sketch=sketch.Name, constraint="distance", geometry=0, value=mm(10))
        wait(1000)
        box = None
        for at in ((dx, sign * dy * 0.5) for dy in range(1, 30) for sign in (1, -1) for dx in (5, 4, 6)):
            move(*at)
            names = getattr(FoamGui.Selection.getPreselection(), "SubElementNames", None) or ()
            if any("Constraint" in n for n in names):
                for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                             QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.MouseButtonRelease):
                    mouse(kind, *at)
                wait(1000)
                box = next((b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox,
                                                                           "SketcherInPlaceDatum") if b.isVisible()), None)
                break
        check(box is not None, "control: a double click on the dimension opens its box")
        if box is not None:
            locale = LOCALE[FoamGui.getLocale()]
            box.setLocale(QtCore.QLocale(locale))
            edit = box.findChild(QtWidgets.QLineEdit)
            edit.selectAll()
            QtTest.QTest.keyClicks(edit, text)
            QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
            wait(1000)
            has = round(sketch.Constraints[0].Value, 3)
            check(has == 12.5, "%sdimension box, %s typed %r: %s, should be 12.5"
                  % ("control: " if text == "12.5" else "", locale, text, has))
        close(doc)


def german():
    FoamGui.setLocale("German")
    wait(1000)
    try:
        shapes()
        dimension()
    finally:
        FoamGui.setLocale("English")
        wait(1000)


def main():
    FoamGui.getMainWindow().resize(1600, 1000)
    wait(500)
    for part in (shapes, dimension, german):
        try:
            part()
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % part.__name__)
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    print("P38 SKETCH NUMBERS CHECK: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    raise SystemExit(main())
