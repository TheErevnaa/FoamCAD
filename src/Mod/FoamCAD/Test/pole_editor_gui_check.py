# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-40: Edit Surface / Edit Curve pole editing in the live canvas.

Run with ``Distribution/gui_evidence.py --script Test/pole_editor_gui_check.py``.

Real QMouseEvents go to the 3D viewport and Coin translates them, as for a
hand on the mouse. In a throwaway document with a bicubic 5 x 5 patch (mirror
symmetric across XZ) and a typed spline, the check:

- opens Edit Surface from the Surface tab on the patch face; the control
  polygon is drawn, and nothing changes in the model while the panel is open;
- drags a pole: the pole follows the pointer, the Poles field shows it, the
  FoamCAD selection is untouched;
- Shift-clicks a second pole, types Move Z for both, drags another pole in
  X mode (only X changes), then Done: one SurfaceEdit, one undo step, every
  pole where the session put it; undo removes it;
- Esc after a drag changes nothing and removes the polygon;
- a G1 lock refuses a click on a locked pole;
- symmetry XZ moves the mirror partner; Keep tool open appends a second step
  to the same edit;
- zebra stripes follow the patch and its preview, and leave with the panel;
- Edit Curve: a dragged spline pole lands where the pointer left it.
"""
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from job_wait import preview_result, wait_idle  # noqa: E402

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def patch():
    """5 x 5 bicubic poles over x 0..60, y -20..20, z = 0.002 x^2: symmetric across XZ."""
    poles = [[V(15.0 * i, -20.0 + 10.0 * j, 0.002 * (15.0 * i) ** 2) for j in range(5)] for i in range(5)]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], [0, 0.5, 1], [0, 0.5, 1], False, False, 3, 3)
    return surface.toShape()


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


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow()
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return gv.viewport() if gv is not None else None


def to_qt(vp, coin_xy):
    """Coin pixels (bottom-left, physical) -> Qt widget point (top-left, logical)."""
    ratio = vp.devicePixelRatioF()
    return QtCore.QPoint(round(coin_xy[0] / ratio), round(vp.height() - (coin_xy[1] + 1) / ratio))


def send(vp, kind, pos, buttons, modifiers=QtCore.Qt.NoModifier):
    button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
    event = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                              button, buttons, modifiers)
    QtWidgets.QApplication.sendEvent(vp, event)


def drag(vp, start, offset, modifiers=QtCore.Qt.NoModifier, steps=6):
    """Press at *start*, move by *offset* (Qt pixels) in steps, release; returns the end point."""
    send(vp, QtCore.QEvent.MouseMove, start, QtCore.Qt.NoButton, modifiers)
    settle(30)
    send(vp, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton, modifiers)
    settle(30)
    end = start
    for step in range(1, steps + 1):
        end = QtCore.QPoint(start.x() + offset[0] * step // steps, start.y() + offset[1] * step // steps)
        send(vp, QtCore.QEvent.MouseMove, end, QtCore.Qt.LeftButton, modifiers)
        settle(15)
    send(vp, QtCore.QEvent.MouseButtonRelease, end, QtCore.Qt.NoButton, modifiers)
    settle(60)
    return end


def click(vp, at, modifiers=QtCore.Qt.NoModifier):
    return drag(vp, at, (0, 0), modifiers, steps=1)


def overlay_count(view):
    root = view.getSceneGraph()
    return sum(1 for i in range(root.getNumChildren()) if root.getChild(i).getName() == 'FoamCADPoleEditor')


def has_zebra(node):
    from pivy import coin
    search = coin.SoSearchAction()
    search.setName(coin.SbName('FoamCADZebra'))
    search.setInterest(coin.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(node)
    return search.getPath() is not None


def run():
    doc = App.newDocument('PoleEditorGui')
    window = Gui.getMainWindow()
    settle()
    target = doc.addObject('Part::Feature', 'A')
    target.Shape = patch()
    doc.recompute()
    view = Gui.activeDocument().activeView()
    view.viewTop()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'Pole editor fixtures')
    settle(200)
    vp = viewport()
    check(vp is not None, 'the 3D viewport widget is found')

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    if 'Surface' in labels:
        tabs.setCurrentIndex(labels.index('Surface'))
        settle()
    page = tabs.widget(labels.index('Surface')) if 'Surface' in labels else window

    def button(command):
        found = page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
        return found.click if found is not None else None

    check(button('FoamCAD_EditSurface') is not None and 'FoamCAD_EditSurface' in Gui.listCommands(),
          'Edit Surface is on the Surface tab and registered')

    def open_tool(command, name, sub):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, name, sub)
        settle()
        button(command)()
        settle(200)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def is_open(dock):
        try:
            return dock.isVisible()
        except RuntimeError:
            return False

    def pole_at(session, key):
        return to_qt(vp, session.screen()[key])

    def edit_poles(name):
        face = doc.getObject(name).Shape.Faces[0]
        return {(i + 1, j + 1): p for i, row in enumerate(face.Surface.getPoles()) for j, p in enumerate(row)}

    def close(dock):
        if is_open(dock):
            dock._foamcad_close()
            settle(150)

    base = edit_poles('A')
    try:
        # ------------------------------------------------- drag, pick, Done
        doc.clearUndos()
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_EditSurface', 'A', 'Face1')
        check(dock is not None, 'Edit Surface: the panel opens on the patch face')
        if dock is None:
            raise RuntimeError('no panel')
        fields = set(dock._foamcad_fields)
        check({'action', 'mode', 'poles', 'dx', 'dy', 'dz', 'distance', 'lock_u0', 'lock_u1', 'lock_v0',
               'lock_v1', 'symmetry', 'zebra', 'direction', 'parameter', 'multiplicity', 'u_degree',
               'v_degree'} <= fields, 'Edit Surface: every option is on the panel (%s)' % sorted(fields))
        session = getattr(dock, '_foamcad_pole_session', None)
        check(session is not None and overlay_count(view) == 1 and len(session.base) == 25,
              'Edit Surface: the 5 x 5 control polygon is drawn in the view')
        if session is None:
            raise RuntimeError('no session')
        start = pole_at(session, (3, 3))
        end = drag(vp, start, (40, 0))
        landed = pole_at(session, (3, 3))
        check(abs(landed.x() - end.x()) <= 2 and abs(landed.y() - end.y()) <= 2,
              'drag: pole 3,3 follows the pointer (pole at %s, pointer at %s)' % (landed.toTuple(), end.toTuple()))
        check(dock._foamcad_fields['poles'][0].text() == '3,3', 'drag: the Poles field shows the dragged pole (%r)'
              % dock._foamcad_fields['poles'][0].text())
        dragged = session.effective()[(3, 3)]
        check(dragged[0] > 1.0 and abs(dragged[1]) < 1e-6 and abs(dragged[2]) < 1e-6,
              'drag: a rightward drag in the top view moves +X in the view plane (%s)' % (dragged,))
        selection = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
        check(selection == [('A', ('Face1',))], 'drag: the FoamCAD selection is untouched (%s)' % selection)
        check({o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
              'drag: nothing is committed while the panel is open')
        click(vp, pole_at(session, (3, 4)), QtCore.Qt.ShiftModifier)
        check(session.selected == [(3, 3), (3, 4)] and dock._foamcad_fields['poles'][0].text() == '3,3; 3,4',
              'Shift-click adds pole 3,4 to the pick (%s)' % session.selected)
        set_field(dock, 'dz', 2.0)
        set_field(dock, 'mode', 'X')
        click(vp, pole_at(session, (4, 2)))
        end = drag(vp, pole_at(session, (4, 2)), (30, -30))
        moved = session.effective().get((4, 2), (0.0, 0.0, 0.0))
        check(moved[0] > 1.0 and abs(moved[1]) < 1e-9 and abs(moved[2]) < 1e-9,
              'X mode: a diagonal drag only moves X (%s)' % (moved,))
        expected = dict(session.effective())
        dock._foamcad_preview()
        settle(200)
        status = dock._foamcad_status.text()
        check(not any(word in status.lower() for word in ('refused', 'failed', 'not applied')), 'preview of the session (%r)' % status)
        dock._foamcad_apply_button.click()
        wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
        settle(300)
        new = [o.Name for o in doc.Objects if o.Name not in names]
        # the tool closes after Done, or stays armed with Keep tool open (OD-1); the polygon leaves when the tool is left
        check(new == ['SurfaceEdit'] and doc.UndoCount == undo + 1,
              'Done: one SurfaceEdit and one undo step (new %s, undo %d -> %d; tool kept armed %s)'
              % (new, undo, doc.UndoCount, is_open(dock)))
        close(dock)
        check(overlay_count(view) == 0, 'Done: the control polygon leaves with the panel')
        if new == ['SurfaceEdit']:
            after = edit_poles('SurfaceEdit')
            worst = max((after[k] - base[k] - V(*expected.get(k, (0, 0, 0)))).Length for k in base)
            check(worst < 1e-6, 'Done: every pole is where the session put it (worst %.2e mm)' % worst)
            check(expected[(3, 3)][2] == 2.0 and expected[(3, 4)] == (0.0, 0.0, 2.0),
                  'typed Move Z applied to both picked poles (%s, %s)' % (expected[(3, 3)], expected[(3, 4)]))
            doc.undo()
            settle(150)
            check(doc.getObject('SurfaceEdit') is None, 'undo removes the edit in one step')
            doc.redo()
            settle(150)

        # -------------------------------------------------------------- Esc
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_EditSurface', 'SurfaceEdit', 'Face1')
        session = getattr(dock, '_foamcad_pole_session', None) if dock else None
        if check(session is not None, 'Edit Surface reopens on the edit'):
            drag(vp, pole_at(session, (2, 3)), (0, 40))
            widget = dock._foamcad_fields['dx'][0]
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(200)
            check(not is_open(dock) and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo
                  and overlay_count(view) == 0, 'Esc after a drag changes nothing and removes the polygon')

        # ------------------------------------------------------------ locks
        dock = open_tool('FoamCAD_EditSurface', 'SurfaceEdit', 'Face1')
        session = getattr(dock, '_foamcad_pole_session', None) if dock else None
        if check(session is not None, 'Edit Surface opens for the lock test'):
            set_field(dock, 'lock_u0', 'G1')
            settle(500)  # the preview the lock change queued
            check(len(session.locked) == 10, 'a u start G1 lock fixes two rows (%d poles)' % len(session.locked))
            # The form puts its own target back after an empty click (BUG-3720), named without a point; a click that
            # reached FoamCAD would pick the face under the pole at a point.
            picked = []

            class Watch:
                def addSelection(self, _doc, obj, sub, point):  # noqa: N802 - FoamCAD API
                    if any(point):
                        picked.append((obj, sub, tuple(point)))

            watch = Watch()
            Gui.Selection.addObserver(watch)
            Gui.Selection.clearSelection()
            settle(300)
            click(vp, pole_at(session, (2, 3)))
            settle(300)
            Gui.Selection.removeObserver(watch)
            check(session.selected == [] and 'locked' in dock._foamcad_status.text(),
                  'a click on a locked pole is refused (%r)' % dock._foamcad_status.text())
            check(not picked,
                  'a pole click never reaches FoamCAD selection, which acts on release (%s)' % picked)
            close(dock)

        # ------------------------------------- symmetry + Keep tool open + zebra
        undo = doc.UndoCount
        steps = len(doc.getObject('SurfaceEdit').Steps)
        before = edit_poles('SurfaceEdit')
        dock = open_tool('FoamCAD_EditSurface', 'SurfaceEdit', 'Face1')
        session = getattr(dock, '_foamcad_pole_session', None) if dock else None
        if check(session is not None, 'Edit Surface opens for the symmetry test'):
            keep = next((b for b in dock.findChildren(QtWidgets.QCheckBox) if b.text() == 'Keep tool open'), None)
            if keep is not None:
                keep.setChecked(True)
            # W7-X35: Drag is remembered (2C.5) and the X-mode step above left it at X, where the vertical drag
            # below moves nothing; this step drags in the view plane
            set_field(dock, 'mode', 'View plane')
            set_field(dock, 'symmetry', 'XZ')
            set_field(dock, 'zebra', True)
            check(has_zebra(doc.getObject('SurfaceEdit').ViewObject.RootNode), 'zebra stripes on the patch')
            click(vp, pole_at(session, (2, 2)))
            set_field(dock, 'dz', 3.0)
            # W7-X35: the preview is scheduled (PLAN-019 P5) and the field edit has one running already
            wait_idle(60.0)
            preview_result(dock)
            settle(300)  # the stripes join a rebuilt preview on the pole editor's 100 ms follow timer
            from Gui import preview
            overlay = preview._OVERLAY[0]
            check(overlay is not None and has_zebra(overlay[1]), 'zebra stripes follow the preview')
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(300)
            after = edit_poles('SurfaceEdit')
            check((after[(2, 2)] - before[(2, 2)] - V(0, 0, 3)).Length < 1e-9
                  and (after[(2, 4)] - before[(2, 4)] - V(0, 0, 3)).Length < 1e-9,
                  'symmetry XZ: the mirror partner 2,4 follows pole 2,2')
            check(is_open(dock) and doc.UndoCount == undo + 1
                  and len(doc.getObject('SurfaceEdit').Steps) == steps + 1,
                  'Keep tool open: the panel stays and the edit gains one step (%d)'
                  % len(doc.getObject('SurfaceEdit').Steps))
            # W7-X35: D9 C14 re-opens the tool on its result after the commit; the second drag goes to that form
            dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions') or dock
            session = getattr(dock, '_foamcad_pole_session', None) or session
            drag(vp, pole_at(session, (4, 3)), (0, -30))
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(300)
            check(len(doc.getObject('SurfaceEdit').Steps) == steps + 2 and doc.UndoCount == undo + 2,
                  'Keep tool open: a second drag appends a second step to the same edit (steps %d -> %d, undo %d -> %d)'
                  % (steps, len(doc.getObject('SurfaceEdit').Steps), undo, doc.UndoCount))
            if keep is not None:
                keep.setChecked(False)
            close(dock)
            check(not has_zebra(doc.getObject('SurfaceEdit').ViewObject.RootNode) and overlay_count(view) == 0,
                  'closing the panel removes the zebra stripes and the polygon')

        # -------------------------------------------------------- Edit Curve
        names = {o.Name for o in doc.Objects}
        Gui.Selection.clearSelection()
        button('FoamCAD_CurveSpline')()
        settle(200)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        set_field(dock, 'points', '0,40,0; 15,50,0; 30,40,0; 45,50,0')
        dock._foamcad_apply_button.click()
        wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
        settle(300)
        made = [o.Name for o in doc.Objects if o.Name not in names]
        if check(len(made) == 1, 'a typed spline for Edit Curve (%s)' % made):
            Gui.SendMsgToActiveView('ViewFit')
            settle(150)
            undo = doc.UndoCount
            dock = open_tool('FoamCAD_EditCurve', made[0], '')
            session = getattr(dock, '_foamcad_pole_session', None) if dock else None
            if check(session is not None, 'Edit Curve: the control polygon is drawn'):
                end = drag(vp, pole_at(session, (2,)), (0, 40))
                landed = pole_at(session, (2,))
                check(abs(landed.x() - end.x()) <= 2 and abs(landed.y() - end.y()) <= 2,
                      'Edit Curve: pole 2 follows the pointer')
                expected = session.effective()[(2,)]
                poles = [V(p) for p in doc.getObject(made[0]).Shape.Edges[0].Curve.getPoles()]
                dock._foamcad_apply_button.click()
                wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
                settle(300)
                moved = doc.getObject(made[0]).Shape.Edges[0].Curve.getPoles()
                close(dock)  # W7-X35: D9 C14, the tool stays armed after Done
                check(doc.UndoCount == undo + 1
                      and (moved[1] - poles[1] - V(*expected)).Length < 1e-6
                      and (moved[0] - poles[0]).Length < 1e-9,
                      'Edit Curve: Done moves pole 2 by the drag in one undo step (%s)' % (expected,))
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
