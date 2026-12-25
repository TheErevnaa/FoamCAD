# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4826: 3D Sketch in the window, on a box inside a moved and turned App::Part.

Run with ``Distribution/gui_evidence.py --script Test/bug4826_sketch3d_in_part_gui_check.py``.

Real mouse events in the 3D view: a click on a corner, and one on an edge, of the box as it is drawn snaps to that
corner / edge, and Done puts the 3D sketch there (one undo step). A click on that sketch's own corner in Edit 3D
Sketch fills in its point number. Enter commits as Done does, Esc leaves nothing.
"""
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from job_wait import wait_idle

V = App.Vector
failed = []


def check(ok, label, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else ' -- %s' % (detail,)), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def near(a, b, tol=1e-6):
    return (V(*a) - V(*b)).Length < tol


def run():
    doc = App.newDocument('Sketch3DInPart')
    window = Gui.getMainWindow()
    part = doc.addObject('App::Part', 'Asm')
    box = doc.addObject('Part::Box', 'Box')
    box.Length, box.Width, box.Height = 40, 30, 20
    part.addObject(box)
    part.Placement = App.Placement(V(100, 0, 0), App.Rotation(V(0, 0, 1), 25))
    other = doc.addObject('Part::Box', 'Other')  # where the box would be if the Part had not moved
    other.Length, other.Width, other.Height = 40, 30, 20
    doc.recompute()
    view = Gui.activeDocument().activeView()
    view.viewIsometric()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'a box in a moved Part')
    settle(600)
    mdi = window.findChild(QtWidgets.QMdiArea).currentSubWindow()
    vp = mdi.findChild(QtWidgets.QGraphicsView).viewport()

    def click(point):
        x, y = view.getPointOnScreen(point.x, point.y, point.z)
        ratio = vp.devicePixelRatioF()
        at = QtCore.QPoint(round(x / ratio), round(vp.height() - (y + 1) / ratio))
        for kind, buttons in ((QtCore.QEvent.MouseMove, QtCore.Qt.NoButton),
                              (QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton),
                              (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton)):
            button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
            QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
                kind, QtCore.QPointF(at), QtCore.QPointF(vp.mapToGlobal(at)), button, buttons,
                QtCore.Qt.NoModifier))
            settle(60)
        settle(120)

    def open_tool(command, name=None):
        Gui.Selection.clearSelection()
        if name:
            Gui.Selection.addSelection(doc.Name, name, '')
        settle()
        Gui.runCommand(command)
        settle(300)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def close():
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        if dock is not None and dock.isVisible():
            dock._foamcad_close()
        settle(200)

    def made(before):
        wait_idle(60.0)
        settle(400)
        return [o for o in doc.Objects if o.Name not in before and o.TypeId != 'App::FeaturePython' and
                hasattr(o, 'Definition')]

    def in_model(obj):
        # the container's placement, taken apart from the code under test
        own = obj.getParentGeoFeatureGroup()
        frame = own.getGlobalPlacement() if own is not None else App.Placement()
        return [frame.multVec(v.Point) for v in obj.Shape.Vertexes]

    world = part.Placement
    corners = [world.multVec(V(40, 0, 20)), world.multVec(V(40, 30, 20))]  # on the top face, as the box is drawn
    middle = world.multVec(V(20, 0, 20))
    try:
        for how in ('Done', 'Enter'):
            names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
            dock = open_tool('FoamCAD_Sketch3D')
            if not check(dock is not None, '%s: 3D Sketch opens' % how):
                continue
            for point in (corners[0], corners[1], middle):
                click(point)
            field = dock._foamcad_fields['points'][0]
            said = [t.strip() for t in field.text().split(';')]
            check(len(said) == 3 and said[0].startswith('Box.Vertex') and said[1].startswith('Box.Vertex')
                  and said[2].startswith('Box.Edge'),
                  '%s: clicks on two corners and an edge of the box as drawn snap to them' % how, field.text())
            if how == 'Done':
                QtTest.QTest.mouseClick(dock._foamcad_apply_button, QtCore.Qt.LeftButton)
            else:
                field.setFocus()
                QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
            new = made(names)
            close()
            if not check(len(new) == 1 and doc.UndoCount == undo + 1, '%s: one 3D sketch in one undo step' % how,
                         ([o.Name for o in new], doc.UndoCount - undo)):
                continue
            sketch = new[0]
            stands = in_model(sketch)
            check(len(stands) == 3 and near(stands[0], corners[0]) and near(stands[1], corners[1])
                  and near(stands[2], middle, 0.5), '%s: the 3D sketch stands on the picked corners' % how,
                  ([tuple(p) for p in stands], [tuple(p) for p in corners + [middle]]))
            if how == 'Done':
                dock = open_tool('FoamCAD_Sketch3DEdit', sketch.Name)
                if check(dock is not None, 'Edit 3D Sketch opens on it'):
                    dock._foamcad_fields['action'][0].setCurrentText('Move point')
                    settle(100)
                    Gui.Selection.addSelection(doc.Name, sketch.Name, 'Vertex2')
                    settle(200)
                    fields = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')._foamcad_fields
                    check((fields['element'][0].value(), fields['point'][0].value()) == (1, 2),
                          'picking its second corner fills in element 1, point 2 (%s)'
                          % window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')._foamcad_fields['action'][0].currentText(),
                          (fields['element'][0].value(), fields['point'][0].value()))
                close()
            name = sketch.Name
            doc.undo()
            settle(300)
            check(doc.getObject(name) is None and {o.Name for o in doc.Objects} == names,
                  '%s: one Undo takes it away' % how, [o.Name for o in doc.Objects])
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_Sketch3D')
        if check(dock is not None, '3D Sketch opens for Esc'):
            click(corners[0])
            widget = dock._foamcad_fields['name'][0]
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(300)
            check({o.Name for o in doc.Objects} == names and doc.UndoCount == undo, 'Esc leaves nothing')
    finally:
        close()
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()
    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
