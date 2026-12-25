# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 34, F-4-9: Tab in the drawing tools' boxes only goes to the next box.

Run with ``Distribution/gui_evidence.py --script Test/p38_l34_tab_gui_check.py``.

For each tool with two boxes for a point: type 12, Tab, 14, Enter. After Tab and while 14 is typed nothing is placed and
both boxes stay; Enter places (12, 14). The controls are tools that always did so.
"""
import os
import threading

import FoamApp as App
import FoamGui as Gui
import Part
from FoamApp import Vector as V
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

failed = []
_watchdog = threading.Timer(480, lambda: os._exit(3))
_watchdog.daemon = True
_watchdog.start()


def check(ok, label, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else ' -- %s' % (detail,)), flush=True)
    if not ok:
        failed.append(label)
    return ok


def wait(ms):
    QtTest.QTest.qWait(ms)


def viewport():
    area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    host = (area.activeSubWindow() or area.subWindowList()[-1]).widget()
    return host.findChild(QtWidgets.QGraphicsView).viewport()


def move(x, y):
    view, port = Gui.activeDocument().activeView(), viewport()
    p, size, ratio = view.getPointOnScreen(V(x, y, 0)), view.getSize(), port.devicePixelRatioF()
    at = QtCore.QPoint(int(p[0] / ratio), int((size[1] - p[1]) / ratio))
    event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(at), QtCore.QPointF(port.mapToGlobal(at)),
                              QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(port, event)
    wait(200)


def boxes():
    """The texts of the boxes in the view."""
    return [w.findChild(QtWidgets.QLineEdit).text() for w in Gui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox)
            if w.metaObject().className() == 'Gui::QuantitySpinBox' and w.isVisible()
            and w.parentWidget().metaObject().className() == 'QStackedWidget']


def focused():
    """The widget with the keyboard. Another program's window in front takes it away: FoamCAD's is brought back."""
    for _i in range(20):
        if QtWidgets.QApplication.focusWidget() is not None:
            break
        print('the window lost the keyboard, brought back', flush=True)
        Gui.getMainWindow().raise_()
        Gui.getMainWindow().activateWindow()
        wait(250)
    return QtWidgets.QApplication.focusWidget() or viewport()


def press(key):
    QtTest.QTest.keyClick(focused(), key)
    wait(400)


def write(text):
    for letter in text:
        QtTest.QTest.keyClicks(focused(), letter)
        wait(60)
    wait(200)


def answer():
    """The number of sides of Regular Polygon."""
    dialog = QtWidgets.QApplication.activeModalWidget()
    if dialog is not None:
        dialog.accept()


def has(values, *starts):
    return len(values) == len(starts) and all(v.startswith(s) for v, s in zip(values, starts))


def tool(command, kind, first=False):
    from Gui.input_tools import _activate
    doc = App.newDocument('L34T')
    try:
        sk = doc.addObject('Sketcher::SketchObject', 'Sketch')
        sk.addGeometry(Part.LineSegment(V(-20, -20, 0), V(-15, -20, 0)))
        doc.recompute()
        from Gui import draw_session
        draw_session.begin(doc, sk.Name)
        wait(1500)
        Gui.activeDocument().activeView().getCameraNode().height.setValue(100)
        wait(400)
        Gui.Selection.clearSelection()
        if command == 'Sketcher_Scale':
            Gui.Selection.addSelection(doc.Name, sk.Name, 'Edge1')
        _activate(viewport())
        move(5, 5)
        QtCore.QTimer.singleShot(700, answer)
        Gui.runCommand(command, 0)
        wait(1200)
        viewport().setFocus()
        move(6, 7)
        wait(400)
        if first:  # its second point is the one looked at
            write('2')
            press(QtCore.Qt.Key_Tab)
            write('3')
            press(QtCore.Qt.Key_Return)
            move(8, 9)
        name = '%s %s' % (kind, command)
        start = boxes()
        if not check(len(start) == 2, 'control: two boxes, ' + command, start):
            return
        write('12')
        focus = QtWidgets.QApplication.focusWidget()
        print('typed in: %s %s' % (focus and focus.metaObject().className(), boxes()), flush=True)
        press(QtCore.Qt.Key_Tab)
        tabbed = boxes()
        check(len(tabbed) == 2 and tabbed[0].startswith('12'), name + ': Tab goes to Y and places nothing', (start, tabbed))
        write('1')
        one = boxes()
        write('4')
        both = boxes()
        check(has(one, '12', '1') and has(both, '12', '14'), name + ': Y is typed with X kept', (one, both))
        press(QtCore.Qt.Key_Return)
        after = boxes()
        check(not has(after, '12', '14'), name + ': Enter takes both', after)
        if command in ('Sketcher_CreatePoint', 'Sketcher_CreateBSpline', 'Sketcher_CreateBSplineByInterpolation'):
            points = [(round(g.X, 6), round(g.Y, 6)) for g in sk.Geometry if type(g).__name__ == 'Point']
            circles = [(round(g.Center.x, 6), round(g.Center.y, 6)) for g in sk.Geometry if type(g).__name__ == 'Circle']
            check((12.0, 14.0) in points + circles, name + ': the point is (12, 14)', (points, circles))
        for _i in range(4):
            press(QtCore.Qt.Key_Escape)
    finally:
        if Gui.getDocument(doc.Name).getInEdit() is not None:
            Gui.getDocument(doc.Name).resetEdit()
        wait(300)
        App.closeDocument(doc.Name)
        wait(300)


for row in (('Sketcher_CreatePoint', 'control'), ('Sketcher_CreatePolyline', 'control'),
            ('Sketcher_CreateRegularPolygon', 'control'), ('Sketcher_CreateLine', 'control'),
            ('Sketcher_CreateBSpline', '4-9'), ('Sketcher_CreateBSplineByInterpolation', '4-9'),
            ('Sketcher_CreatePeriodicBSpline', '4-9'), ('Sketcher_CreatePeriodicBSplineByInterpolation', '4-9'),
            ('Sketcher_Create3PointCircle', '4-9', True), ('Sketcher_Scale', '4-9')):
    try:
        tool(*row)
    except Exception as exc:  # noqa: BLE001 - a crash in one tool is that tool's failure
        import traceback
        traceback.print_exc()
        check(False, '%s ran to the end' % row[0], exc)
print('SUMMARY: %d failed' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
