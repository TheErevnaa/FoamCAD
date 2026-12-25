# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 34, F-14-5, F-14-7, F-14-8: Alt+click, More > Box under a filter, and what Pointer help says of a drag.

Run with ``Distribution/gui_evidence.py --script Test/p38_l34_pick_gui_check.py``.

Top view: box A over box U, box B beside them, box C in a part, a cylinder lying over a plate. Real Qt mouse input:

* each Alt+click takes the next face under the pointer, also behind the front body, in a part and through a round body;
* More > Box with the Face, Edge or Vertex filter on takes those elements, enclosed (left to right) or touched (right to
  left); without a filter it takes the bodies, as before;
* a drag from empty canvas selects nothing, and Pointer help says so.
"""
import os
import threading

import FoamApp as App
import FoamGui as Gui
import Part
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest, QtWidgets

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


def canvas():
    return Gui.activeDocument().activeView().graphicsView().viewport()


def at(x, y, z=10):
    port = canvas()
    ratio = port.devicePixelRatioF()
    px, py = Gui.activeDocument().activeView().getPointOnScreen(V(x, y, z))
    return QtCore.QPoint(int(px / ratio), int(port.height() - (py + 1) / ratio))


def drag(start, end):
    port, a, b = canvas(), at(*start), at(*end)
    QtTest.QTest.mousePress(port, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, a)
    wait(80)
    for k in range(1, 11):
        QtTest.QTest.mouseMove(port, a + (b - a) * k / 10)
        wait(30)
    QtTest.QTest.mouseRelease(port, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, b)
    wait(900)


def picked():
    """{object: {elements}} with full paths; a whole object is {''}."""
    out = {}
    for entry in Gui.Selection.getSelectionEx('', 0):
        out.setdefault(entry.Object.Name, set()).update(entry.SubElementNames or ('',))
    return out


def set_filter(mode):
    from Gui import statusbar
    statusbar.set_selection_filter(mode)
    wait(200)


def box_drag(start, end):
    Gui.Selection.clearSelection()
    button = Gui.getMainWindow().findChild(QtWidgets.QToolButton, 'FoamCADSelectBox')
    action = getattr(button, '_foamcad_overflow_action', None)
    action.trigger() if action is not None else button.click()
    wait(400)
    drag(start, end)
    return picked()


def names(kind, count):
    return {'%s%d' % (kind, n) for n in range(1, count + 1)}


def alt_clicks(x, y, times):
    Gui.Selection.clearSelection()
    out = []
    for _n in range(times):
        QtTest.QTest.mouseClick(canvas(), QtCore.Qt.LeftButton, QtCore.Qt.AltModifier, at(x, y))
        wait(900)
        out.append(['%s.%s' % (name, sub) for name, subs in picked().items() for sub in sorted(subs)])
    return out


doc = App.newDocument('L34Pick')


def solid(name, shape):
    item = doc.addObject('Part::Feature', name)
    item.Shape = shape
    return item


solid('A', Part.makeBox(20, 20, 10))
solid('U', Part.makeBox(20, 20, 10, V(0, 0, -30)))
solid('B', Part.makeBox(20, 20, 10, V(40, 0, 0)))
part = doc.addObject('App::Part', 'P')
part.addObject(solid('C', Part.makeBox(20, 20, 10, V(80, 0, 0))))
solid('R', Part.makeCylinder(5, 20, V(0, 50, 5), V(1, 0, 0)))
solid('W', Part.makeBox(20, 20, 5, V(0, 40, -20)))
doc.recompute()
view = Gui.activeDocument().activeView()
view.setAnimationEnabled(False)
view.viewTop()
view.fitAll()
view.getCameraNode().height.setValue(170)
wait(800)

LEFT, RIGHT = (-10, -10), (30, 30)
try:
    # F-14-5
    got = alt_clicks(7, 8, 5)
    check(got == [['A.Face6'], ['A.Face5'], ['U.Face6'], ['U.Face5'], ['A.Face6']],
          '14-5: A, then U behind it, then A again', got)
    got = alt_clicks(87, 8, 3)
    check(got == [['P.C.Face6'], ['P.C.Face5'], ['P.C.Face6']], '14-5: a body in a part', got)
    got = alt_clicks(7, 49, 4)
    check(got == [['R.Face1'], ['W.Face6'], ['W.Face5'], ['R.Face1']],
          '14-5: through a round body to the plate', got)
    Gui.Selection.clearSelection()
    QtTest.QTest.mouseClick(canvas(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, at(7, 8))
    wait(900)
    check(picked() == {'A': {'Face6'}}, '14-5 control: a plain click takes the front face', picked())

    # F-14-7
    got = box_drag(LEFT, RIGHT)
    check(got == {'A': {''}, 'U': {''}}, '14-7 control: no filter, the bodies', got)
    for mode, elements in (('Face', names('Face', 6)), ('Edge', names('Edge', 12)), ('Vertex', names('Vertex', 8)),
                           ('Face+Edge', names('Face', 6) | names('Edge', 12))):
        set_filter(mode)
        for label, start, end in (('left to right', LEFT, RIGHT), ('right to left', RIGHT, LEFT)):
            got = box_drag(start, end)
            check(got == {'A': elements, 'U': elements}, '14-7: %s, %s around A and U' % (mode, label), got)
    set_filter('Edge')
    edges = {n: e.BoundBox for n, e in (('Edge%d' % i, e) for i, e in enumerate(doc.A.Shape.Edges, 1))}
    got = box_drag((-10, -10), (10, 30))
    check(got.get('A') == {n for n, b in edges.items() if b.XMax < 1}, '14-7: Edge, the enclosed ones only', got)
    got = box_drag((10, 30), (-10, -10))
    check(got.get('A') == {n for n, b in edges.items() if b.XMin < 1}, '14-7: Edge, right to left the touched ones', got)
    set_filter('Face')
    got = box_drag((70, -10), (110, 30))
    check(got == {'P': {'C.' + n for n in names('Face', 6)}}, '14-7: Face, a body in a part', got)
    set_filter('Body')
    got = box_drag(LEFT, RIGHT)
    check(got == {'A': {''}, 'U': {''}}, '14-7 control: Body filter, the bodies', got)
    set_filter('Smart')
    got = box_drag(LEFT, RIGHT)
    check(got == {'A': {''}, 'U': {''}}, '14-7 control: the filter off again, the bodies', got)

    # F-14-8
    from Gui.input_context import pointer_help_text
    Gui.Selection.clearSelection()
    drag(LEFT, RIGHT)
    told = [line for line in pointer_help_text().split('\n') if 'left to right' in line.lower()]
    check(not picked(), '14-8 control: a drag from empty canvas selects nothing', picked())
    check(len(told) == 1 and 'More > Box' in told[0], '14-8: Pointer help names More > Box for the drag', told)
finally:
    set_filter('Smart')
    Gui.Selection.clearSelection()
    App.closeDocument(doc.Name)
print('SUMMARY: %d failed' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
