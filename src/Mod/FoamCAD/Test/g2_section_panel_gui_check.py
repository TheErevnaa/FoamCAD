# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2404 live check: the Section panel opens and returns on the box and on the pavilion, after the sequence
that preceded the build-1 hang (pavilion, Select All, documents closed, a new box document).

Run with ``Distribution/gui_evidence.py --script Test/g2_section_panel_gui_check.py --timeout 600``.

A 10 ms heartbeat timer measures the longest GUI-thread turn of each step (as ``gui_block_by_tool_check``):

1. pavilion fixture (``FOAMCAD_BLOCK_PAVILION``, default the vents50 STEP), Select All, all documents closed;
2. box fixture: ``FoamCAD_SectionPanel`` from the ribbon command: the panel opens clipping, the call returns, the
   longest turn is under 2 s;
3. the plane moved by typing an offset (+X 7, Z 12 read back from the clip and the status), then by a real
   mouse drag on the manipulator's dragger: the clip moves, runs through the dragger, the panel follows;
4. pavilion fixture with the panel open: clip on again (re-apply on a new view), under 2 s; with the cap left at
   its default the pavilion (over the face limit) is not capped and says so;
5. the user ticks the cap on the pavilion: the turn is reported (INFO; a user-asked compute), and it returns.
"""
import os
import time

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

failed = []
BEAT_MS = 10
PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or "N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step"


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


beats = []
heart = QtCore.QTimer()
heart.setInterval(BEAT_MS)
heart.timeout.connect(lambda: beats.append(time.perf_counter()))
heart.start()


def timed(action, settle_ms=800):
    """(seconds the call took, longest GUI turn in ms) of `action()` plus `settle_ms` of events after it."""
    settle(50)
    b0, t0 = len(beats), time.perf_counter()
    action()
    t_call = time.perf_counter() - t0
    settle(settle_ms)
    t1 = time.perf_counter()
    ticks = [t0] + beats[b0:] + [t1]
    return t_call, max((b - a) * 1000.0 for a, b in zip(ticks, ticks[1:])) - BEAT_MS


def close_all():
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    settle(200)


def fixture(kind, shape_cache={}):
    close_all()
    doc = App.newDocument('Sec')
    App.setActiveDocument(doc.Name)
    if kind == 'pavilion':
        if 'p' not in shape_cache:
            shape_cache['p'] = Part.read(PAVILION)
        body = doc.addObject('Part::Feature', 'Pavilion')
        body.Shape = shape_cache['p']
    else:
        body = doc.addObject('Part::Box', 'Box')
        body.Length = body.Width = body.Height = 20
    doc.recompute()
    Gui.activeDocument().activeView().viewAxonometric()
    Gui.SendMsgToActiveView('ViewFit')
    settle(300)
    return doc, body


def _to_qt(view, vp, world):
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()), round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def _mouse(vp, kind, pos, buttons):
    button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
    QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                                                           button, buttons, QtCore.Qt.NoModifier))


def _translator_pixels(view, vp, around, arm):
    """Viewport points along *arm* (the projected normal arrow) whose Coin ray pick hits a one-axis translator of a
    dragger, nearest to *around* first. BUG-2610/4240: the arrow is thin and free only past the shown part."""
    from pivy import coin
    manager = view.getViewer().getSoRenderManager()
    root, region = manager.getSceneGraph(), manager.getViewportRegion()
    dpr = vp.devicePixelRatioF()
    found = []
    for on_arm in arm:
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (0, 2), (0, -2)):
            q = on_arm + QtCore.QPoint(dx, dy)
            if not vp.rect().contains(q):
                continue
            pick = coin.SoRayPickAction(region)
            pick.setPoint(coin.SbVec2s(int(q.x() * dpr), int((vp.height() - q.y()) * dpr) - 1))
            pick.apply(root)
            hit = pick.getPickedPoint()
            if hit is None:
                continue
            # a manipulator hides its dragger's parts from the public path; the full path names them (BUG-2610)
            path = coin.cast(hit.getPath(), 'SoFullPath')
            names = [path.getNode(i).getTypeId().getName().getString() for i in range(path.getLength())]
            if any('Translate1Dragger' in n for n in names):
                found.append(((q - around).manhattanLength(), tuple(n for n in names if 'Dragger' in n), q))
                break
    found.sort(key=lambda f: f[0])
    return [(names, q) for _d, names, q in found]


def drag_dragger(dock, label='', settle_ms=800, hint=None, back=False):
    """BUG-2404: a real left-button drag on the manipulator's jack along the plane normal, as a user does.

    The press starts at the dragger's centre (and a few points along its normal arrow); the clip must move, land
    on the dragger (not mirrored about it), the panel must read the plane that is clipped, and the release caps.
    """
    view = Gui.activeDocument().activeView()
    vp = view.graphicsView().viewport()
    clip = dock._foamcad_clip
    before = clip.plane.getValue().getDistanceFromOrigin()
    centre = tuple(clip.draggerPosition.getValue().getValue())
    normal = tuple(clip.plane.getValue().getNormal().getValue())
    size = max(1.0, float(body_size(dock)))
    attempts = []
    # Where a user would press: pixels whose pick lands on a one-axis translator of the jack (the part that
    # moves the plane along its normal), found with Coin's own ray pick; then the dragger's centre line.
    c0 = _to_qt(view, vp, centre)
    n0 = _to_qt(view, vp, tuple(c + n * size * 0.2 for c, n in zip(centre, normal)))
    half = dock._foamcad_manip_box[0]
    arm = [_to_qt(view, vp, tuple(c + n * half * k / 40.0 for c, n in zip(centre, normal))) for k in range(-44, 45)]
    starts = [(('hint', None), hint)] if hint is not None else []
    starts += [(('pick', parts), point) for parts, point in _translator_pixels(view, vp, c0, arm)][:6]
    starts += [(('along', along), _to_qt(view, vp, tuple(c + n * size * along for c, n in zip(centre, normal))))
               for along in (0.0, 0.05, -0.05, 0.1, 0.15)]
    for how, p0 in starts:
        p1 = p0 - (n0 - c0) if back else p0 + (n0 - c0)
        if (p1 - p0).manhattanLength() < 10:
            p1 = p0 + QtCore.QPoint(0, -40)
        _mouse(vp, QtCore.QEvent.MouseMove, p0, QtCore.Qt.NoButton)
        QtTest.QTest.qWait(40)
        _mouse(vp, QtCore.QEvent.MouseButtonPress, p0, QtCore.Qt.LeftButton)
        b0 = len(beats)
        for k in range(1, 9):
            _mouse(vp, QtCore.QEvent.MouseMove, p0 + (p1 - p0) * (k / 8.0), QtCore.Qt.LeftButton)
            QtTest.QTest.qWait(30)
        _mouse(vp, QtCore.QEvent.MouseButtonRelease, p1, QtCore.Qt.NoButton)
        settle(settle_ms)
        ticks = beats[b0:]
        turn = max([(b - a) * 1000.0 for a, b in zip(ticks, ticks[1:])] or [0.0]) - BEAT_MS
        after = clip.plane.getValue().getDistanceFromOrigin()
        attempts.append((how, p0.x(), p0.y(), round(after, 3)))
        if abs(after - before) > 1e-3:
            break
    plane = clip.plane.getValue()
    n, d = tuple(plane.getNormal().getValue()), plane.getDistanceFromOrigin()
    on_dragger = sum(a * b for a, b in zip(n, clip.draggerPosition.getValue().getValue()))
    print('[INFO] %sdragger drag attempts (start, x, y, plane after): %r' % (label, attempts), flush=True)
    check(abs(d - before) > 1e-3 and turn < 2000,
          'BUG-2404 %sa real mouse drag on the dragger moves the clip plane (%.3f -> %.3f, longest turn %.0f ms)'
          % (label, before, d, turn))
    check(abs(d - on_dragger) < 1e-2 * size,
          'BUG-2404 the dragged plane runs through the dragger, not mirrored about it (plane %.3f, dragger %.3f)'
          % (d, on_dragger))
    set_n, set_d = dock._foamcad_plane_set
    check(max(abs(a - b) for a, b in zip(n + (d,), tuple(set_n) + (set_d,))) < 1e-3 * max(1.0, abs(d)),
          'BUG-2404 the panel follows the dragged plane: field %s, status %r, plane %s at %.3f'
          % (dock._foamcad_offset.value(), dock._foamcad_status.text(), tuple(round(v, 4) for v in n), d))
    return (p0, p1) if abs(d - before) > 1e-3 else None  # where the drag started and where the part now is


def wait_caps(dock, seconds=3.0):
    end = time.perf_counter() + seconds  # BUG-2377: the cap is built one body per event-loop turn
    while time.perf_counter() < end and len(dock._foamcad_cap_nodes) != 1:
        settle(50)
    return len(dock._foamcad_cap_nodes)


def body_size(dock):
    doc = App.ActiveDocument
    return max((o.Shape.BoundBox.DiagonalLength for o in doc.Objects if hasattr(o, 'Shape')), default=20.0)


def run():
    window = Gui.getMainWindow()
    doc, body = fixture('pavilion')
    print('[INFO] pavilion: %d faces' % len(body.Shape.Faces), flush=True)
    t, turn = timed(lambda: Gui.runCommand('Std_SelectAll', 0))
    print('[INFO] Select All on the pavilion: %.2f s, longest turn %.0f ms' % (t, turn), flush=True)

    doc, body = fixture('box')
    t, turn = timed(lambda: Gui.runCommand('FoamCAD_SectionPanel', 0))
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADSectionEdit')
    check(dock is not None and dock.isVisible() and dock._foamcad_enabled.isChecked()
          and dock._foamcad_clip is not None and turn < 2000,
          'BUG-2404 Section panel on the box after the pavilion opens clipping and returns (%.2f s, longest turn '
          '%.0f ms, status %r)' % (t, turn, dock._foamcad_status.text() if dock else None))
    if dock is None:
        return
    t, turn = timed(lambda: dock._foamcad_offset.setValue(5.0))
    check(turn < 2000, 'typed offset 5: returns, longest turn %.0f ms (%r)' % (turn, dock._foamcad_status.text()))
    for axis, value in (('X', 7.0), ('Z', 12.0)):  # typed into the panel: the plane and the status read it back
        dock._foamcad_axis.setCurrentIndex(dock._foamcad_axis.findText(axis))
        t, turn = timed(lambda: dock._foamcad_offset.setValue(value))
        plane = dock._foamcad_clip.plane.getValue()
        normal, dist = tuple(plane.getNormal().getValue()), plane.getDistanceFromOrigin()
        want = tuple(1.0 if a == axis else 0.0 for a in 'XYZ')
        status = dock._foamcad_status.text()
        check(turn < 2000 and max(abs(a - b) for a, b in zip(normal, want)) < 1e-4 and abs(dist - value) < 1e-3
              and ('+%s at %.3f mm' % (axis, value)) in status,
              'BUG-2404 typed +%s %g: the clip plane is %s at %.3f and the status says %r (longest turn %.0f ms)'
              % (axis, value, tuple(round(v, 4) for v in normal), dist, status, turn))
    # BUG-2589: the release must not crash with a cap in the scene (the session record is the proof).
    caps = wait_caps(dock)
    check(caps == 1, 'BUG-2589 precondition: the box is capped before the drag (%d cap node)' % caps)
    point = drag_dragger(dock)
    caps = wait_caps(dock)
    check(caps == 1, 'the box is capped once the plane stops (%d cap node)' % caps)
    # BUG-2589: drag twice in a row; the second starts while the first release's cap is still pending.
    if check(point is not None, 'BUG-2589 a drag point that moves the plane was found for the back-to-back drags'):
        # back down from where the first left the dragger, then up again, so the plane stays in the box
        drag_dragger(dock, 'second drag right after the first: ', settle_ms=50, hint=point[1], back=True)
        drag_dragger(dock, 'third drag right after the second: ', settle_ms=50, hint=point[0])
        caps = wait_caps(dock)
        check(caps == 1, 'BUG-2589 after back-to-back drags the box is capped once (%d cap node)' % caps)

    doc, body = fixture('pavilion')
    t, turn = timed(lambda: Gui.runCommand('FoamCAD_SectionPanel', 0))
    t2, turn2 = timed(lambda: (dock._foamcad_enabled.setChecked(False), dock._foamcad_enabled.setChecked(True)))
    status = dock._foamcad_status.text()
    check(turn < 2000 and turn2 < 2000 and dock._foamcad_clip is not None,
          'BUG-2404 Section panel on the pavilion: reopen %.0f ms, clip off/on %.0f ms (status %r)'
          % (turn, turn2, status))
    t, turn = timed(lambda: settle(600))
    check(len(dock._foamcad_cap_nodes) == 0 and 'Pavilion' in dock._foamcad_status.text(),
          'the pavilion (over the face limit) is not capped unasked and the panel says so (%r)'
          % dock._foamcad_status.text())
    t, turn = timed(lambda: (dock._foamcad_cap.setChecked(False), dock._foamcad_cap.setChecked(True)), 3000)
    print('[INFO] user ticks the cap on the pavilion: longest turn %.0f ms, %d cap node(s)'
          % (turn, len(dock._foamcad_cap_nodes)), flush=True)
    check(True, 'the user-asked pavilion cap returned')
    dock._foamcad_enabled.setChecked(False)
    settle(200)
    dock.hide()
    close_all()


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, 'check raised %s' % exc)
heart.stop()
print('G2 SECTION PANEL GUI: %s' % ('FAIL (%d)' % len(failed) if failed else 'PASS'), flush=True)
