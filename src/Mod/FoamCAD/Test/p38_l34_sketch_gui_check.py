# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 34, the sketch in the window.

Run with ``Distribution/gui_evidence.py --script Test/p38_l34_sketch_gui_check.py``.

F-4-3 the Sketch Text dialog shows a moved text where it stands and rewrites it there; F-4-4 the ribbon's Mirror
Sketch keeps dimensions, names and formulas (dialog, Cancel, several sketches in one undo step); F-4-7 the ribbon's
Join Curves refuses ends that do not meet; F-4-2 a value the in-place dimension box refuses is said.
"""
import importlib.util
import os
import threading
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
import Sketcher
from FoamApp import Vector as V
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from job_wait import wait_idle

failed = []
_watchdog = threading.Timer(480, lambda: os._exit(3))
_watchdog.daemon = True
_watchdog.start()


def _unexpected():
    """A dialog nobody answers ends here, and is said."""
    dialog = QtWidgets.QApplication.activeModalWidget()
    if dialog is not None and dialog is _unexpected.seen:
        check(False, 'no unexpected dialog', dialog.windowTitle())
        dialog.close()
    _unexpected.seen = dialog


_unexpected.seen = None
_closer = QtCore.QTimer()
_closer.timeout.connect(_unexpected)
_closer.start(4000)


def check(ok, label, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else ' -- %s' % (detail,)), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def done():
    settle(200)
    wait_idle(60.0)
    settle(400)


def said():
    """The notices since the last call."""
    from Gui.notices import NOTICES
    texts = [n.text for n in NOTICES.items]
    NOTICES.clear()
    return texts


def bounds(sk):
    box = Part.Compound([g.toShape() for g in sk.Geometry]).BoundBox
    return [box.XMin, box.XMax, box.YMin, box.YMax]


def near(a, b, tol=1e-3):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def select(doc, *names):
    Gui.Selection.clearSelection()
    for name in names:
        Gui.Selection.addSelection(doc.Name, *(name if isinstance(name, tuple) else (name,)))
    settle(100)


def text_case(doc):
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    for name, string in (('Moved', 'AB'), ('Plain', 'ABC')):
        doc.addObject('Sketcher::SketchObject', name)
        doc.recompute()
        invoke('CAD.SKETCH.TEXT', sketch=name, text=string, height=mm(10), position=[mm(3), mm(2)])
        done()
    want = bounds(doc.Plain)
    invoke('CAD.SKETCH.MOVE', sketch='Moved', geometry=list(range(doc.Moved.GeometryCount)), delta=[mm(50), mm(20)])
    done()
    select(doc, 'Moved')
    Gui.runCommand('FoamCAD_SketchText')
    settle(300)
    dialog = Gui.getMainWindow().findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog')
    dialog.findChild(QtWidgets.QComboBox, 'FoamCADSketchTextEdit').setCurrentIndex(1)
    settle(150)
    shown = [dialog.findChild(QtWidgets.QAbstractSpinBox, 'FoamCADSketchText' + k).value() for k in ('X', 'Y', 'Height')]
    check(near(shown, [53, 22, 10], 1e-4), '4-3: the dialog shows where the moved text stands', shown)
    field = dialog.findChild(QtWidgets.QLineEdit, 'FoamCADSketchTextString')
    field.selectAll()
    QtTest.QTest.keyClicks(field, 'ABC')
    undo = doc.UndoCount
    buttons = dialog.findChild(QtWidgets.QDialogButtonBox, 'FoamCADSketchTextButtons')
    QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
    done()
    check(near(bounds(doc.Moved), [want[0] + 50, want[1] + 50, want[2] + 20, want[3] + 20]) and doc.UndoCount == undo + 1,
          '4-3: AB becomes ABC there, one undo step', (bounds(doc.Moved), want, doc.UndoCount - undo))


def plate(doc, name):
    sk = doc.addObject('Sketcher::SketchObject', name)
    corners = [(10, 5), (50, 5), (50, 25), (10, 25)]
    sk.addGeometry([Part.LineSegment(V(*a, 0), V(*b, 0)) for a, b in zip(corners, corners[1:] + corners[:1])])
    C = Sketcher.Constraint
    sk.addConstraint([C('Coincident', i, 2, (i + 1) % 4, 1) for i in range(4)]
                     + [C('Horizontal', 0), C('Horizontal', 2), C('Vertical', 1), C('Vertical', 3),
                        C('DistanceX', 0, 1, 10.0), C('DistanceY', 0, 1, 5.0), C('DistanceX', 0, 1, 0, 2, 40.0),
                        C('DistanceY', 1, 1, 1, 2, 20.0)])
    sk.renameConstraint(10, 'wide')
    sk.renameConstraint(11, 'high')
    doc.recompute()
    sk.setExpression('Constraints.high', 'Constraints.wide / 2')
    doc.recompute()
    return sk


def mirror(doc, names, radio, button):
    """The ribbon's Mirror Sketch with its dialog answered; the new objects, and what the dialog showed."""
    from Gui.native_tasks import run_command
    seen = []

    def answer():
        dialog = QtWidgets.QApplication.activeModalWidget()
        if dialog is None:
            seen.append(None)
            return
        seen.append([dialog.windowTitle(), [b.text() for b in dialog.findChildren(QtWidgets.QRadioButton)]])
        dialog.findChild(QtWidgets.QRadioButton, radio).click()
        dialog.findChild(QtWidgets.QDialogButtonBox).button(button).click()
        if QtWidgets.QApplication.activeModalWidget() is dialog:
            dialog.reject()

    before = [o.Name for o in doc.Objects]
    select(doc, *names)
    QtCore.QTimer.singleShot(600, answer)
    run_command('Sketcher_MirrorSketch')
    done()
    return [o for o in doc.Objects if o.Name not in before], seen


def mirror_case(doc):
    Buttons = QtWidgets.QDialogButtonBox
    first, second = plate(doc, 'PlateA'), plate(doc, 'PlateB')
    from Gui.history_observer import install
    install().reconcile(doc, 'two plates')
    new, seen = mirror(doc, ['PlateA'], 'YAxisRadioButton', Buttons.Cancel)
    check(new == [] and seen and seen[0], '4-4 control: Cancel makes nothing', (new, seen))
    print('dialog: %s' % (seen,), flush=True)
    undo = doc.UndoCount
    new, seen = mirror(doc, ['PlateA'], 'YAxisRadioButton', Buttons.Ok)
    if check(len(new) == 1 and doc.UndoCount == undo + 1, '4-4 control: one new sketch, one undo step',
             ([o.Name for o in new], doc.UndoCount - undo)):
        copy = new[0]
        copy.solve()
        check(near(bounds(copy), [-50, -10, 5, 25]), '4-4 control: the image about the Y axis', bounds(copy))
        check(len(copy.Constraints) == len(first.Constraints) and copy.DoF == 0,
              '4-4: every constraint, no freedom', (len(copy.Constraints), len(first.Constraints), copy.DoF))
        check(sorted(c.Name for c in copy.Constraints if c.Name) == ['high', 'wide'] and len(copy.ExpressionEngine) == 1,
              '4-4: names and the formula', copy.ExpressionEngine)
    undo = doc.UndoCount
    new, seen = mirror(doc, ['PlateA', 'PlateB'], 'OriginRadioButton', Buttons.Ok)
    check(len(new) == 2 and doc.UndoCount == undo + 1, '4-4 control: two sketches, one undo step',
          ([o.Name for o in new], doc.UndoCount - undo))
    check(all(near(bounds(o), [-50, -10, -25, -5]) and len(o.Constraints) == len(second.Constraints) for o in new),
          '4-4: two sketches about the origin, every constraint', [(bounds(o), len(o.Constraints)) for o in new])


def join_case(doc):
    from Gui.native_tasks import run_command
    sk = doc.addObject('Sketcher::SketchObject', 'Gap')
    sk.addGeometry([Part.LineSegment(V(*a, 0), V(*b, 0)) for a, b in
                    (((0, 0), (10, 0)), ((20, 0), (20, 10)), ((10, 0), (15, 8)))])
    doc.recompute()
    from Gui.history_observer import install
    install().reconcile(doc, 'three lines')
    Gui.activeDocument().setEdit('Gap')
    settle(600)
    for label, picks in (('two edges', ('Edge1', 'Edge2')), ('two ends', ('Vertex2', 'Vertex3'))):
        undo, _old = doc.UndoCount, said()
        select(doc, *(('Gap', p) for p in picks))
        run_command('Sketcher_JoinCurves')
        done()
        notices = said()
        check(sk.GeometryCount == 3 and doc.UndoCount == undo and any('10 mm' in n for n in notices),
              '4-7: %s with a gap are refused, with the gap named' % label,
              (sk.GeometryCount, doc.UndoCount - undo, notices))
        while sk.GeometryCount != 3:
            doc.undo()
            settle(200)
    undo = doc.UndoCount
    select(doc, ('Gap', 'Edge1'), ('Gap', 'Edge3'))
    run_command('Sketcher_JoinCurves')
    done()
    kinds = sorted(type(g).__name__ for i, g in enumerate(sk.Geometry) if not sk.getConstruction(i))
    check(kinds == ['BSplineCurve', 'LineSegment'] and doc.UndoCount == undo + 1,
          '4-7 control: two lines that meet are joined', (kinds, doc.UndoCount - undo))
    Gui.activeDocument().resetEdit()
    settle(400)


def box():
    return next((b for b in Gui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, 'SketcherInPlaceDatum')
                 if b.isVisible()), None)


def box_case(doc):
    spec = importlib.util.spec_from_file_location(
        'l34_pointer', str(Path(__file__).resolve().parent / 'live_pointer_drag_check.py'))
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)
    sk = doc.addObject('Sketcher::SketchObject', 'Sized')
    sk.addGeometry(Part.LineSegment(V(0, 0, 0), V(30, 0, 0)))
    sk.addConstraint(Sketcher.Constraint('Distance', 0, 30.0))
    doc.recompute()
    Gui.activeDocument().setEdit('Sized')
    settle(600)
    view = Gui.activeDocument().activeView()
    view.viewTop()
    view.setCameraType('Orthographic')
    view.fitAll()
    settle(800)
    _gv, vp = live.viewport()

    def label():
        for step in range(1, 60):
            for y in (step * 0.4, -step * 0.4):
                for dx in (0, -1, 1):
                    live.send(vp, QtCore.QEvent.MouseMove, live.to_qt(view, vp, (15 + dx, y, 0)), QtCore.Qt.NoButton)
                    settle(15)
                    if any('Constraint' in n for n in getattr(Gui.Selection.getPreselection(), 'SubElementNames', ())):
                        return live.to_qt(view, vp, (15 + dx, y, 0))
        return None

    for typed in ('0', '-4', '0.0000001', '45'):
        at = label()
        if not check(at is not None, '4-2 control: the label is found (%s)' % typed):
            return
        live.press(vp, at)
        live.release(vp, at)
        live.send(vp, QtCore.QEvent.MouseButtonDblClick, at, QtCore.Qt.LeftButton)
        live.release(vp, at)
        settle(700)
        field = box()
        if not check(field is not None, '4-2 control: a double click opens the box (%s)' % typed):
            continue
        said()
        edit = field.findChild(QtWidgets.QLineEdit)
        edit.selectAll()
        QtTest.QTest.keyClicks(edit, typed)
        settle(100)
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
        done()
        notices = said()
        if typed == '45':
            check(abs(sk.Constraints[0].Value - 45) < 1e-9 and not notices, '4-2 control: 45 is taken',
                  (sk.Constraints[0].Value, notices))
        else:
            check(abs(sk.Constraints[0].Value - 30) < 1e-9 and any('too small' in n for n in notices),
                  '4-2: %s is refused in the box, with the reason, and 30 stays' % typed,
                  (sk.Constraints[0].Value, notices))
            if abs(sk.Constraints[0].Value - 30) > 1e-9:
                sk.setDatum(0, 30.0)
    Gui.activeDocument().resetEdit()
    settle(300)


for case in (text_case, mirror_case, join_case, box_case):
    document = App.newDocument('L34')
    settle(300)
    try:
        case(document)
    except Exception as exc:  # noqa: BLE001 - a crash in one case is that case's failure
        import traceback
        traceback.print_exc()
        check(False, '%s ran to the end' % case.__name__, exc)
    finally:
        App.closeDocument(document.Name)
        settle(300)
print('SUMMARY: %d failed' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
