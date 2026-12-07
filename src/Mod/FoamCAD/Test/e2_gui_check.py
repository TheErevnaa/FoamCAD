# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave E2 in the live GUI: sketch text preview and edit, 3D sketch constraints and click plane, linked style
match, and the Drafting tab's added tools.

Run with ``Distribution/gui_evidence.py --script Test/e2_gui_check.py``. Real QMouseEvents go to the 3D view.

- BUG-800: the Sketch Text dialog draws the letters live in the view as they are typed (no document change),
  lists the sketch's texts, and choosing one fills the fields; OK rewrites it in place in one undo step; the
  preview goes away with the dialog.
- BUG-950: Edit 3D Sketch's Add constraint shows the constraint fields only; a Length of 25 on segment 1 holds
  after Done (one undo step); Remove constraint takes it out.
- BUG-952: a click in empty space lands on the Draft working plane (moved to z = 10), not on Z = 0; the panel's
  Click plane XY puts it back on z = 0.
- BUG-951: Style Spline's Match to edge with Keep linked follows the arc when the arc is resized; Unlink end
  shows only End and stops it.
- BUG-991: Bezier, Split, Path Array, Point Array, Label and Shape from Text are on the Drafting tab with their
  stock icons; DRAFT.MODIFY split of an open wire is one undo step.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

V = App.Vector
failed = []
passed = [0]


def check(ok, label, detail=''):
    passed[0] += int(bool(ok))
    print(('[PASS] ' if ok else '[FAIL] ') + label + ((' -- ' + str(detail)) if detail else ''), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=80):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def set_field(dock, name, value):
    widget, units = dock._foamcad_fields[name]
    if units is not None:
        units.setCurrentText('mm')
    if isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentText(value)
    elif isinstance(widget, QtWidgets.QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(value)
        widget.textEdited.emit(value)
    else:
        widget.setValue(value)
    settle(20)


def shown(dock, name):
    widget = dock._foamcad_fields[name][0]
    return not widget.isHidden()


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow()
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return gv.viewport() if gv is not None else None


def send(vp, kind, pos, buttons):
    button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
    event = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)), button, buttons,
                              QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(vp, event)


def click(vp, at):
    send(vp, QtCore.QEvent.MouseMove, at, QtCore.Qt.NoButton)
    settle(30)
    send(vp, QtCore.QEvent.MouseButtonPress, at, QtCore.Qt.LeftButton)
    settle(30)
    send(vp, QtCore.QEvent.MouseButtonRelease, at, QtCore.Qt.NoButton)
    settle(120)


def overlay_count(view, name):
    root = view.getSceneGraph()
    return sum(1 for i in range(root.getNumChildren()) if root.getChild(i).getName() == name)


def run():
    from Gui.commands import invoke
    from foamcad.cad.sketch_transform import text_groups
    from foamcad.facade import Quantity

    MM = lambda v: Quantity(v, 'mm')  # noqa: E731
    window = Gui.getMainWindow()
    doc = App.newDocument('E2Gui')
    settle(300)
    view = Gui.activeDocument().activeView()
    view.viewTop()
    vp = viewport()
    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []

    def dock_of():
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def open_tool(command, name=None):
        Gui.Selection.clearSelection()
        if name:
            Gui.Selection.addSelection(doc.Name, name)
        settle()
        Gui.runCommand(command, 0)
        settle(300)
        return dock_of()

    def close(dock):
        try:
            if dock is not None and dock.isVisible():
                dock._foamcad_close()
                settle(150)
        except RuntimeError:
            pass

    try:
        # ------------------------------------------------------------ BUG-800 text
        _settled(invoke('CAD.SKETCH.CREATE', name='TX', plane='XY'))
        _settled(invoke('CAD.SKETCH.TEXT', sketch='TX', text='AB', height=MM(10), position=[MM(0), MM(0)]))
        tx = doc.getObject('TX')
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'TX')
        settle()
        Gui.runCommand('FoamCAD_SketchText', 0)
        settle(500)
        dialog = window.findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog')
        if check(dialog is not None and dialog.isVisible(), 'the Sketch Text dialog opens on the picked sketch'):
            chooser = dialog.findChild(QtWidgets.QComboBox, 'FoamCADSketchTextEdit')
            items = [chooser.itemText(i) for i in range(chooser.count())] if chooser else []
            check(items == ['New text', '1: AB'], 'the text chooser lists the sketch text', items)
            string = dialog.findChild(QtWidgets.QLineEdit, 'FoamCADSketchTextString')
            undo, geometry = doc.UndoCount, tx.GeometryCount
            string.setText('HELLO')
            settle(400)
            lines = dialog._foamcad_preview['lines']
            check(lines > 10 and overlay_count(view, 'FoamCADSketchTextPreview') == 1
                  and doc.UndoCount == undo and tx.GeometryCount == geometry,
                  'typing HELLO draws its outlines live in the view without touching the sketch', '%d lines' % lines)
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'FoamCADSketchTextHeight').setValue(20.0)
            settle(300)
            check(dialog._foamcad_preview['lines'] == lines, 'the preview redraws when the height changes')
            chooser.setCurrentIndex(1)
            settle(300)
            height = dialog.findChild(QtWidgets.QDoubleSpinBox, 'FoamCADSketchTextHeight')
            check(string.text() == 'AB' and abs(height.value() - 10.0) < 1e-9,
                  'choosing text 1 fills the fields with its string and height', (string.text(), height.value()))
            string.setText('ABC')
            settle(200)
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox, 'FoamCADSketchTextButtons')
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            _idle()
            settle(700)
            groups = text_groups(tx)
            check(len(groups) == 1 and groups[0]['text'] == 'ABC' and doc.UndoCount == undo + 1,
                  'OK rewrites text 1 to ABC in place, one undo step', [g['text'] for g in groups])
            check(window.findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog') is None
                  and overlay_count(view, 'FoamCADSketchTextPreview') == 0, 'the dialog closes and the preview goes')
            doc.undo()
            settle(300)
            check([g['text'] for g in text_groups(tx)] == ['AB'], 'undo brings back AB')

        # ------------------------------------------------------------ BUG-950 3D sketch constraints
        invoke('CAD.SKETCH3D.CREATE', name='K3', elements=[
            {'kind': 'polyline', 'points': [[MM(0), MM(0), MM(30)], [MM(10), MM(2), MM(30)], [MM(10), MM(9), MM(34)]]}])
        k3 = doc.getObject('K3')
        dock = open_tool('FoamCAD_Sketch3DEdit', 'K3')
        if check(dock is not None, 'Edit 3D Sketch opens on the picked 3D sketch'):
            set_field(dock, 'action', 'Add constraint')
            check(all(shown(dock, n) for n in ('constraint', 'first', 'value')) and not shown(dock, 'to')
                  and not shown(dock, 'points'), 'Add constraint shows the constraint fields only')
            undo = doc.UndoCount
            set_field(dock, 'constraint', 'Length')
            set_field(dock, 'first', '1.1')
            set_field(dock, 'value', 25.0)
            dock._foamcad_apply_button.click()
            settle(500)
            edge = k3.Shape.Edges[0]
            check(doc.UndoCount == undo + 1 and abs(edge.Length - 25.0) < 1e-6,
                  'Length 25 on segment 1: Done solves it in one undo step (%.6f)' % edge.Length)
        close(dock)
        dock = open_tool('FoamCAD_Sketch3DEdit', 'K3')
        if dock is not None:
            set_field(dock, 'action', 'Remove constraint')
            check(shown(dock, 'number') and not shown(dock, 'first'), 'Remove constraint shows the number only')
            set_field(dock, 'number', 1)
            dock._foamcad_apply_button.click()
            settle(500)
            from foamcad.cad.sketch3d import constraints_of
            check(constraints_of(k3) == [], 'Remove constraint 1 leaves none', constraints_of(k3))
        close(dock)

        # ------------------------------------------------------------ BUG-952 click plane
        import WorkingPlane

        wp = WorkingPlane.get_working_plane(update=False)
        wp.align_to_point_and_axis(V(0, 0, 10), V(0, 0, 1))
        settle()
        dock = open_tool('FoamCAD_Sketch3D')
        if check(dock is not None and vp is not None, '3D Sketch opens for the click-plane test'):
            check(dock._foamcad_fields['click_plane'][0].currentText() == 'Work plane',
                  'the click plane defaults to the Draft work plane')
            at = QtCore.QPoint(vp.width() // 2 + 60, vp.height() // 2 - 40)
            click(vp, at)
            text = dock._foamcad_fields['points'][0].text().split(';')[-1].strip()
            nums = [float(c) for c in text.split(',')] if text.count(',') == 2 and '@' not in text else []
            check(len(nums) == 3 and abs(nums[2] - 10.0) < 1e-6,
                  'an empty-space click lands on the work plane at z = 10, not z = 0 (%s)' % text)
            set_field(dock, 'click_plane', 'XY')
            click(vp, at)
            text = dock._foamcad_fields['points'][0].text().split(';')[-1].strip()
            nums = [float(c) for c in text.split(',')] if text.count(',') == 2 and '@' not in text else []
            check(len(nums) == 3 and abs(nums[2]) < 1e-6, 'with Click plane XY it lands on z = 0 (%s)' % text)
            undo, names = doc.UndoCount, {o.Name for o in doc.Objects}
            widget = dock._foamcad_fields['name'][0]
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(200)
            check(doc.UndoCount == undo and {o.Name for o in doc.Objects} == names, 'Esc leaves nothing behind')
        close(dock_of())
        wp.align_to_point_and_axis(V(0, 0, 0), V(0, 0, 1))

        # ------------------------------------------------------------ BUG-951 linked match
        arc = doc.addObject('Part::Circle', 'Arc')
        arc.Radius, arc.Angle1, arc.Angle2 = 30.0, 0.0, 90.0
        doc.recompute()
        invoke('CAD.CURVE.CREATE', kind='spline', name='M', degree=3, poles=[[MM(c) for c in p] for p in (
            (-2, 33, 0), (-12, 36, 0), (-22, 40, 0), (-32, 45, 0), (-42, 44, 0), (-52, 43, 0))])
        m = doc.getObject('M')
        dock = open_tool('FoamCAD_StyleSpline', 'M')
        if check(dock is not None, 'Style Spline opens on the spline'):
            set_field(dock, 'action', 'Match to edge')
            check(shown(dock, 'linked'), 'Match to edge shows Keep linked')
            set_field(dock, 'end', 'start')
            set_field(dock, 'edge', 'Arc.Edge1')
            set_field(dock, 'continuity', 'G1')
            set_field(dock, 'linked', True)
            undo = doc.UndoCount
            dock._foamcad_apply_button.click()
            settle(500)
            check(doc.UndoCount == undo + 1, 'the linked match is one undo step')
        close(dock)
        arc.Radius = 40.0
        doc.recompute()
        settle(200)
        c = m.Shape.Edges[0].Curve
        gap = (c.value(c.FirstParameter) - V(0, 40, 0)).Length
        check(gap < 1e-6, 'the arc grows to R40 and the linked spline start follows (gap %.2g mm)' % gap)
        dock = open_tool('FoamCAD_StyleSpline', 'M')
        if dock is not None:
            set_field(dock, 'action', 'Unlink end')
            check(shown(dock, 'end') and not shown(dock, 'edge') and not shown(dock, 'linked'),
                  'Unlink end shows End only')
            set_field(dock, 'end', 'start')
            dock._foamcad_apply_button.click()
            settle(500)
            arc.Radius = 30.0
            doc.recompute()
            c = m.Shape.Edges[0].Curve
            check((c.value(c.FirstParameter) - V(0, 40, 0)).Length < 1e-6 and (m.MatchLinks or '{}') == '{}',
                  'after Unlink the spline keeps its shape when the arc changes')
        close(dock)

        # ------------------------------------------------------------ BUG-991 drafting tab
        if 'Drafting' in labels:
            tabs.setCurrentIndex(labels.index('Drafting'))
            settle(300)
        for command in ('Draft_BezCurve', 'Draft_Split', 'Draft_PathArray', 'Draft_PointArray', 'Draft_Label',
                        'Draft_ShapeString'):
            actions = [a for a in window.findChildren(QtGui.QAction) if a.objectName().endswith(command)]
            check(actions and not actions[0].icon().isNull() and command in Gui.listCommands(),
                  '%s is on the Drafting tab with its stock icon' % command,
                  [a.objectName() for a in actions][:2])
        r = _settled(invoke('DRAFT.DRAW', kind='wire', points=[[MM(0), MM(50)], [MM(10), MM(50)], [MM(10), MM(60)]]))
        wire = doc.getObject(r.artifacts[0].payload['objects'][0]) if r is not None and r.succeeded else None
        undo = doc.UndoCount
        r = _settled(invoke('DRAFT.MODIFY', action='split', objects=[wire.Name], at=[MM(10), MM(55)])) if wire else None
        parts = sorted(round(doc.getObject(n).Shape.Length, 6) for n in r.artifacts[0].payload['objects']) \
            if r is not None and r.succeeded else []
        check(parts == [5.0, 15.0] and doc.UndoCount == undo + 1,
              'DRAFT.MODIFY split of an open wire gives 15 + 5 in one undo step', parts)
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()
    print('E2 GUI CHECK: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
