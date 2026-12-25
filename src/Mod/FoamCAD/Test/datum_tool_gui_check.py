# SPDX-License-Identifier: LGPL-2.1-or-later
"""Datum tool parity in the live GUI (datum-tool-20261015, CLAUDE.md section 5).

Run with ``Distribution/gui_evidence.py --script Test/datum_tool_gui_check.py``.

Expected poses are worked out by hand from the fixture (Box 40 x 20 x 10 at the
origin), not read back from the kernel:

1. Box top face -> Design > Datum: Mode Offset, the offset handle sits on the
   face and points +Z, dragging it and typing in its pill change Offset, the
   preview leaves the document alone, Enter makes one datum plane at z = 25
   (FlatFace) in one undo step.
2. The owner's case: the origin XY plane picked -> the plane is the reference,
   Offset 20 gives a datum (not a surface) at z = 20 with normal Z.
3. Top face + its front edge -> Mode Angle; 30 deg gives a plane through the
   edge at 30 deg to the face.
4. Three box vertices -> Three points; top + bottom faces -> Midplane at z = 5;
   an X edge -> Normal to curve at half length (x = 20, normal X).
5. Move on a selected datum opens Move/Rotate Datum: the handle sits on the
   datum along its normal; Esc after a typed 10 mm leaves it unchanged; Enter
   moves it 10 mm in one undo step; Undo puts it back.
6. Datum + a box edge -> Move/Rotate Datum with that edge as the hinge: the
   ring sits on the edge, 30 deg turns the plane about the edge.
"""
import math
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def info(text):
    print('[INFO] ' + text, flush=True)


def settle(ms=80):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def wait_until(condition, timeout=30.0, step=100):
    end = time.monotonic() + timeout
    while True:
        settle(step)
        try:
            if condition():
                return True
        except RuntimeError:
            return False
        if time.monotonic() > end:
            return False


def near(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def vnear(a, b, tol=1e-6):
    return a is not None and (V(a) - V(b)).Length <= tol


def parallel(a, b, tol=1e-6):
    a, b = V(a), V(b)
    return a.Length > 0 and b.Length > 0 and abs(abs(a.normalize().dot(b.normalize())) - 1) <= tol


def frame(obj):
    placement = obj.getGlobalPlacement()
    return placement.Base, placement.Rotation.multVec(V(0, 0, 1))


#: Datum features carry a display face in their Shape but are not surfaces.
DATUM_TYPES = ('Part::DatumPlane', 'PartDesign::Plane', 'App::Plane')


def is_surface(obj):
    return (obj.TypeId not in DATUM_TYPES and obj.isDerivedFrom('Part::Feature')
            and bool(getattr(obj.Shape, 'Faces', ())))


# ------------------------------------------------------------------ panel helpers


def options_dock():
    for dock in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if getattr(dock, '_foamcad_tool_id', '') in ('Datum', 'Datum Edit') and visible(dock):
            return dock
    return None


def visible(dock):
    try:
        return dock is not None and dock.isVisible()
    except RuntimeError:
        return False


def field(dock, name):
    entry = dock._foamcad_fields.get(name)
    return entry[0] if entry else None


def shown(dock, name):
    widget = field(dock, name)
    # A field with units sits in a row container; the container is what is hidden.
    return widget is not None and widget.isVisibleTo(dock)


def val(dock, name):
    return float(field(dock, name).value())


def set_val(dock, name, value):
    field(dock, name).setValue(value)
    settle(150)


def choices(dock, name):
    widget = field(dock, name)
    return [widget.itemText(i) for i in range(widget.count())] if widget is not None else []


def set_choice(dock, name, text):
    widget = field(dock, name)
    index = widget.findText(text)
    if index >= 0:
        widget.setCurrentIndex(index)
    settle(150)
    return index >= 0


def select(doc, picks):
    Gui.Selection.clearSelection()
    for name, sub in picks:
        Gui.Selection.addSelection(doc.Name, name, sub)
    settle()


def ribbon_trigger(command):
    """Click the ribbon button for `command` (menu entries are QActions)."""
    window = Gui.getMainWindow()
    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    if tabs is not None:
        labels = [tabs.tabText(i) for i in range(tabs.count())]
        if 'Design' in labels:
            tabs.setCurrentIndex(labels.index('Design'))
            settle()
    button = window.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
    if button is not None and button.isVisible():
        button.click()
        how = 'ribbon button'
    else:
        action = window.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
        if action is None:
            Gui.runCommand(command)
            how = 'runCommand (no ribbon entry found)'
        else:
            action.trigger()
            how = 'ribbon menu'
    settle(400)
    return how


def open_datum(doc, picks, command='FoamCAD_CreateDatum'):
    select(doc, picks)
    how = ribbon_trigger(command)
    dock = options_dock()
    info('%s via %s -> %s' % (command, how, getattr(dock, '_foamcad_tool_id', None)))
    return dock


def commit_with_enter(dock, name):
    widget = field(dock, name)
    widget.setFocus()
    undo0 = Gui.ActiveDocument.Document.UndoCount
    QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
    # W7-X35: D9 C14 keeps the tool armed after Enter, so the commit is seen on the undo stack, not a closed panel
    wait_until(lambda: Gui.ActiveDocument.Document.UndoCount > undo0 or not visible(dock), timeout=20)
    settle(300)


def cancel_with_esc(dock):
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    settle(200)
    if visible(dock):
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(200)


def preview_on():
    try:
        from Gui import preview
        return preview._OVERLAY[0] is not None
    except Exception:  # noqa: BLE001
        return None


def created(doc, before):
    return [doc.getObject(n) for n in sorted({o.Name for o in doc.Objects} - before)]


def commit(doc, dock, name, label, asks=False):
    """Enter on `name`; returns the one datum created (checked) or None. *asks*: no value was changed, so the first
    Enter asks and commits nothing (D5, owner 2026-11-24)."""
    before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
    if asks:
        widget = field(dock, name)
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
        settle(600)
        said = dock.findChild(QtWidgets.QLabel, 'FoamCADOptionsTarget').text()
        check(doc.UndoCount == undo0 and 'press Enter again' in said,
              '%s: the first Enter on untouched values asks (%s)' % (label, said[-120:]))
    commit_with_enter(dock, name)
    new = [o for o in created(doc, before) if 'Plane' in o.TypeId or 'Datum' in o.TypeId]
    check(len(new) == 1 and doc.UndoCount == undo0 + 1,
          '%s: Enter makes one datum plane in one undo step (%s, undo %d -> %d; tool kept armed %s, D9 C14)'
          % (label, [(o.Name, o.TypeId) for o in new], undo0, doc.UndoCount, options_dock() is not None))
    if options_dock() is not None:  # the next scenario starts from its own picks
        options_dock()._foamcad_close()
        settle()
    if new:
        check(not is_surface(new[0]), '%s: %s is a datum, not a surface' % (label, new[0].TypeId))
    return new[0] if len(new) == 1 else None


# ------------------------------------------------------------------ viewport events


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow() if mdi is not None else None
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return gv.viewport() if gv is not None else None


def to_qt(view, vp, world):
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()), round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def send(vp, kind, pos, buttons):
    ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                           (QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton),
                           buttons, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(vp, ev)


def drag_handle(h, delta):
    """Real mouse press on the handle's arrow, move `delta` mm along it, release."""
    view, vp = Gui.ActiveDocument.ActiveView, viewport()
    if vp is None:
        return False
    base = h.handle_point()
    drag_handle.attempts = []
    # Arrow body first: a press past the tip is a click on empty space, which clears the selection.
    for factor in (1.0, 0.6, 1.5, 0.3, 2.0):
        w = base + h.direction * (h.scale * factor)
        pos = to_qt(view, vp, (w.x, w.y, w.z))
        send(vp, QtCore.QEvent.MouseMove, pos, QtCore.Qt.NoButton)
        QtTest.QTest.qWait(40)
        send(vp, QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(40)
        drag_handle.attempts.append((factor, pos.x(), pos.y(), bool(h.moving)))
        if h.moving:
            end = to_qt(view, vp, tuple(w + h.direction * delta))
            for k in range(1, 9):
                step = QtCore.QPoint(round(pos.x() + (end.x() - pos.x()) * k / 8),
                                     round(pos.y() + (end.y() - pos.y()) * k / 8))
                send(vp, QtCore.QEvent.MouseMove, step, QtCore.Qt.LeftButton)
                QtTest.QTest.qWait(30)
            send(vp, QtCore.QEvent.MouseButtonRelease, end, QtCore.Qt.NoButton)
            settle(250)
            return True
        send(vp, QtCore.QEvent.MouseButtonRelease, pos, QtCore.Qt.NoButton)
        settle(60)
    return False


def type_in_pill(h, text):
    pill = h.pill
    pill.show()
    pill.line_edit.setFocus()
    pill.line_edit.setText(text)
    # Tab takes the typed value and keeps the form open (A1-04); Enter commits the tool (A1-03: one Enter,
    # one commit), which retired the dock this scenario goes on to read (round B, build 2).
    QtTest.QTest.keyClick(pill.line_edit, QtCore.Qt.Key_Tab)
    settle(250)


def choose_handle(dock, name):
    h = getattr(dock, '_foamcad_handle', None)
    if h is None or not hasattr(h, 'chooser'):
        return None
    index = h.chooser.findData(name)
    if index >= 0:
        h.chooser.setCurrentIndex(index)
        settle(150)
    return dock._foamcad_handle


# ------------------------------------------------------------------ the scenarios


def edge_along_x(box, y, z):
    for i, e in enumerate(box.Shape.Edges, 1):
        a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
        if near(a.y, y) and near(b.y, y) and near(a.z, z) and near(b.z, z) and not near(a.x, b.x):
            return 'Edge%d' % i
    return None


def face_at_z(box, z):
    for i, f in enumerate(box.Shape.Faces, 1):
        if near(f.BoundBox.ZMin, z) and near(f.BoundBox.ZMax, z):
            return 'Face%d' % i
    return None


def scenario_offset_face(doc, box):
    print('[1] Box top face -> Datum, Offset', flush=True)
    top = face_at_z(box, 10)
    dock = open_datum(doc, [(box.Name, top)])
    if not check(dock is not None and dock._foamcad_tool_id == 'Datum', '1: Datum panel opens on %s' % top):
        return None
    # PLAN-021 3A (A2-02): Attach to is Picked references or World; the picks are in the References box.
    reference = (field(dock, 'reference').currentText(), field(dock, 'references').text())
    mode = field(dock, 'mode').currentText() if field(dock, 'mode') else None
    check(reference == ('Picked references', '%s.%s' % (box.Name, top)),
          '1: Attach to is the picked face (%r)' % (reference,))
    check(mode == 'Offset', '1: Mode is inferred as Offset (%r)' % mode)
    for name in ('mode', 'offset', 'rotation', 'flip'):
        check(shown(dock, name), '1: option %r is visible' % name)
    for name in ('position_x', 'plane', 'angle', 'parameter'):
        check(not shown(dock, name), '1: option %r is hidden for an attached Offset plane' % name)
    names0, undo0 = sorted(o.Name for o in doc.Objects), doc.UndoCount
    h = choose_handle(dock, 'offset')
    if check(h is not None, '1: an offset handle is shown'):
        check(parallel(h.direction, V(0, 0, 1)) and near(h.position.z, 10, 1e-3),
              '1: the handle sits on the face and points along its normal (pos %s dir %s)' % (h.position, h.direction))
        start = val(dock, 'offset')
        dragged = drag_handle(h, 5.0)
        after = val(dock, 'offset')
        check(dragged and abs(after - (start + 5.0)) < 0.5,
              '1: dragging the handle +5 mm changes Offset %.3f -> %.3f' % (start, after))
        type_in_pill(dock._foamcad_handle, '15')
        check(near(val(dock, 'offset'), 15, 1e-6), '1: typing 15 in the handle pill sets Offset (%.3f)' % val(dock, 'offset'))
    else:
        set_val(dock, 'offset', 15)
    wait_until(lambda: preview_on(), timeout=20)
    check(preview_on() is True, '1: a live preview is shown')
    check(sorted(o.Name for o in doc.Objects) == names0 and doc.UndoCount == undo0,
          '1: the preview adds nothing to the document and no undo step')
    datum = commit(doc, dock, 'offset', '1')
    if datum is not None:
        origin, normal = frame(datum)
        check(near(origin.z, 25, 1e-6) and parallel(normal, V(0, 0, 1)),
              '1: the plane is 15 mm above the top face (origin %s normal %s, %s)' % (origin, normal, datum.MapMode))
    check(not preview_on(), '1: the preview is gone after Enter')
    return datum


def scenario_origin_plane(doc, body):
    print('[2] The owner\'s case: the XY origin plane picked', flush=True)
    xy = next(o for o in body.Origin.OriginFeatures if o.Role == 'XY_Plane')
    dock = open_datum(doc, [(xy.Name, '')])
    if not check(dock is not None, '2: Datum panel opens'):
        return
    reference = (field(dock, 'reference').currentText(), field(dock, 'references').text())
    check(reference == ('Picked references', xy.Name),
          '2: Attach to is the picked origin plane %s (%r)' % (xy.Name, reference))
    check(field(dock, 'mode') is not None and field(dock, 'mode').currentText() == 'Offset',
          '2: Mode Offset')
    h = choose_handle(dock, 'offset')
    check(h is not None and parallel(h.direction, V(0, 0, 1)) and near(h.position.z, 0, 1e-3),
          '2: the handle sits on the XY plane along +Z (%s %s)'
          % (getattr(h, 'position', None), getattr(h, 'direction', None)))
    set_val(dock, 'offset', 20)
    datum = commit(doc, dock, 'offset', '2')
    if datum is not None:
        origin, normal = frame(datum)
        check(near(origin.z, 20) and parallel(normal, V(0, 0, 1)),
              '2: the plane is parallel to XY at z = 20 (%s %s)' % (origin, normal))


def scenario_angle(doc, box):
    print('[3] Top face + front top edge -> Angle 30', flush=True)
    top, edge = face_at_z(box, 10), edge_along_x(box, 0, 10)
    dock = open_datum(doc, [(box.Name, top), (box.Name, edge)])
    if not check(dock is not None, '3: Datum panel opens'):
        return
    check(field(dock, 'mode').currentText() == 'Angle', '3: Mode is inferred as Angle (%r)' % field(dock, 'mode').currentText())
    check(shown(dock, 'angle'), '3: Angle option is visible')
    h = choose_handle(dock, 'angle')
    check(h is not None and parallel(h.direction, V(1, 0, 0)) and near(h.position.y, 0, 1e-3) and near(h.position.z, 10, 1e-3),
          '3: the angle ring sits on the hinge edge, axis X (%s %s)'
          % (getattr(h, 'position', None), getattr(h, 'direction', None)))
    set_val(dock, 'angle', 30)
    datum = commit(doc, dock, 'angle', '3')
    if datum is not None:
        origin, normal = frame(datum)
        on_edge = all(abs((V(x, 0, 10) - origin).dot(normal)) < 1e-6 for x in (0, 40))
        check(on_edge and near(abs(normal.z), math.cos(math.radians(30)), 1e-6) and near(normal.x, 0),
              '3: the plane contains the edge and is 30 deg from the face (normal %s)' % normal)


def scenario_more_modes(doc, box):
    print('[4] Three points, Midplane, Normal to curve', flush=True)
    vs = box.Shape.Vertexes
    picks = []
    for target in (V(0, 0, 10), V(40, 0, 10), V(0, 20, 0)):
        index = next(i for i, v in enumerate(vs, 1) if (v.Point - target).Length < 1e-9)
        picks.append((box.Name, 'Vertex%d' % index))
    dock = open_datum(doc, picks)
    if check(dock is not None and field(dock, 'mode').currentText() == 'Three points',
             '4a: three vertices -> Mode Three points'):
        datum = commit(doc, dock, 'offset', '4a', asks=True)
        if datum is not None:
            origin, normal = frame(datum)
            check(all(abs((V(p) - origin).dot(normal)) < 1e-6 for p in ((0, 0, 10), (40, 0, 10), (0, 20, 0))),
                  '4a: the plane passes through the three points')

    dock = open_datum(doc, [(box.Name, face_at_z(box, 0)), (box.Name, face_at_z(box, 10))])
    if check(dock is not None and field(dock, 'mode').currentText() == 'Midplane',
             '4b: bottom + top faces -> Mode Midplane'):
        datum = commit(doc, dock, 'offset', '4b', asks=True)
        if datum is not None:
            origin, normal = frame(datum)
            check(near(origin.z, 5) and parallel(normal, V(0, 0, 1)), '4b: midplane at z = 5 (%s)' % origin)

    dock = open_datum(doc, [(box.Name, edge_along_x(box, 0, 0))])
    if check(dock is not None and field(dock, 'mode').currentText() == 'Normal to curve',
             '4c: an X edge -> Mode Normal to curve'):
        check(shown(dock, 'parameter'), '4c: Position along curve is visible')
        set_val(dock, 'parameter', 0.5)
        datum = commit(doc, dock, 'parameter', '4c')
        if datum is not None:
            origin, normal = frame(datum)
            check(near(origin.x, 20, 1e-6) and parallel(normal, V(1, 0, 0)),
                  '4c: normal to the edge at its middle (%s %s)' % (origin, normal))


def scenario_edit(doc, datum):
    print('[5] Move on a selected datum -> Move/Rotate Datum', flush=True)
    origin0, normal0 = frame(datum)
    dock = open_datum(doc, [(datum.Name, '')], command='FoamCAD_MoveFace')
    if not check(dock is not None and dock._foamcad_tool_id == 'Datum Edit',
                 '5: Move with a datum selected opens Move/Rotate Datum'):
        return
    for name in ('distance', 'angle', 'hinge', 'flip'):
        check(shown(dock, name), '5: option %r is visible' % name)
    h = choose_handle(dock, 'distance')
    check(h is not None and vnear(h.position, origin0, 1e-3) and parallel(h.direction, normal0),
          '5: the distance handle sits on the datum along its normal (%s %s)'
          % (getattr(h, 'position', None), getattr(h, 'direction', None)))
    undo0 = doc.UndoCount
    if h is not None:
        dragged = drag_handle(h, 4.0)
        print('5: press attempts (factor, x, y, grabbed): %s; dock fields %s'
              % (drag_handle.attempts, hasattr(dock, '_foamcad_fields')), flush=True)
        check(dragged and abs(val(dock, 'distance') - 4.0) < 0.5,
              '5: dragging the handle +4 mm sets Distance (%.3f, grabbed=%s, handle=%s scale=%.3f)'
              % (val(dock, 'distance'), dragged, getattr(h, 'name', None), getattr(h, 'scale', 0)))
    set_val(dock, 'distance', 10)
    wait_until(lambda: preview_on(), timeout=20)
    check(preview_on() is True, '5: a live preview is shown while editing')
    check(vnear(frame(datum)[0], origin0) and doc.UndoCount == undo0, '5: the preview does not move the datum itself')
    cancel_with_esc(dock)
    check(not visible(dock) and vnear(frame(datum)[0], origin0) and doc.UndoCount == undo0 and not preview_on(),
          '5: Esc closes the panel, leaves the datum and undo stack unchanged, clears the preview')

    dock = open_datum(doc, [(datum.Name, '')], command='FoamCAD_MoveFace')
    if not check(dock is not None, '5: re-open'):
        return
    set_val(dock, 'distance', 10)
    commit_with_enter(dock, 'distance')
    origin1, normal1 = frame(datum)
    check(not visible(dock) and vnear(origin1, origin0 + normal0 * 10) and parallel(normal1, normal0)
          and doc.UndoCount == undo0 + 1,
          '5: Enter moves the datum 10 mm along its normal in one undo step (%s -> %s, undo %d -> %d)'
          % (origin0, origin1, undo0, doc.UndoCount))
    check(bool(datum.AttachmentSupport) == bool(datum.MapMode != 'Deactivated'), '5: the datum stays attached')
    doc.undo()
    doc.recompute()
    settle(200)
    check(vnear(frame(datum)[0], origin0), '5: Undo puts it back (%s)' % frame(datum)[0])


def scenario_hinge(doc, datum, box):
    print('[6] Datum + box edge -> rotate about the edge', flush=True)
    edge = edge_along_x(box, 0, 10)
    origin0, normal0 = frame(datum)
    dock = open_datum(doc, [(datum.Name, ''), (box.Name, edge)], command='FoamCAD_EditDatum')
    if not check(dock is not None and dock._foamcad_tool_id == 'Datum Edit', '6: Move/Rotate Datum opens from the Datum menu'):
        return
    hinge = '%s.%s' % (box.Name, edge)
    check(hinge in choices(dock, 'hinge'), '6: the picked edge is offered as the hinge (%s)' % choices(dock, 'hinge'))
    set_choice(dock, 'hinge', hinge)
    h = choose_handle(dock, 'angle')
    check(h is not None and parallel(h.direction, V(1, 0, 0)) and near(h.position.y, 0, 1e-3) and near(h.position.z, 10, 1e-3),
          '6: the rotation ring sits on the hinge edge (%s %s)'
          % (getattr(h, 'position', None), getattr(h, 'direction', None)))
    set_val(dock, 'angle', 30)
    undo0 = doc.UndoCount
    commit_with_enter(dock, 'angle')
    origin1, normal1 = frame(datum)
    distance0 = abs((V(0, 0, 10) - origin0).dot(normal0))
    distance1 = abs((V(0, 0, 10) - origin1).dot(normal1))
    check(near(abs(normal1.z), math.cos(math.radians(30)), 1e-6) and near(normal1.x, 0) and near(distance0, distance1, 1e-6)
          and doc.UndoCount == undo0 + 1,
          '6: 30 deg about the edge: normal %s, distance from the edge %.4f -> %.4f, one undo step'
          % (normal1, distance0, distance1))


def run():
    doc = App.newDocument('DatumToolGui')
    box = doc.addObject('Part::Box', 'Box')
    box.Length, box.Width, box.Height = 40, 20, 10
    body = doc.addObject('PartDesign::Body', 'Body')
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    Gui.ActiveDocument.ActiveView.viewIsometric()
    settle(300)
    steps = (
        ('offset', lambda: scenario_offset_face(doc, box)),
    )
    datum = None
    for label, step in steps:
        datum = step()
    for label, step in (('origin', lambda: scenario_origin_plane(doc, body)),
                        ('angle', lambda: scenario_angle(doc, box)),
                        ('modes', lambda: scenario_more_modes(doc, box))):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - one scenario's crash is a failure, not the end
            check(False, '%s raised %r' % (label, exc))
        if options_dock() is not None:
            options_dock()._foamcad_close()
            settle()
    if datum is not None:
        for label, step in (('edit', lambda: scenario_edit(doc, datum)),
                            ('hinge', lambda: scenario_hinge(doc, datum, box))):
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                check(False, '%s raised %r' % (label, exc))
            if options_dock() is not None:
                options_dock()._foamcad_close()
                settle()
    App.closeDocument(doc.Name)
    print('datum_tool_gui_check: %d failed' % len(failed), flush=True)
    if failed:
        raise AssertionError('; '.join(failed))


run()
