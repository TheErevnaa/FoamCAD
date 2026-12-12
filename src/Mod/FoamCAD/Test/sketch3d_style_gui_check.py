# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-7 / SF-1 / SF-2: 3D Sketch, Edit 3D Sketch and Style Spline in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/sketch3d_style_gui_check.py``.

Real QMouseEvents go to the 3D viewport, as for a hand on the mouse. In a throwaway document with a box
and a pole spline, the check:

- finds the three tools on the Surface tab, registered, and opens each on its default values;
- 3D Sketch: a click on a box corner snaps to that vertex, a click on an edge snaps to the edge, a click in
  empty space lands on the working plane; Done is one undo step, the sketch's vertex coincides with the box
  vertex, undo removes it; Esc leaves nothing behind and removes the canvas markers;
- Edit 3D Sketch: Move point sends one point to a typed position in one undo step;
- Style Spline: the CV polygon and the curvature comb are drawn; a Tangent drag of pole 2 moves it along the
  end tangent only, a Curvature drag of pole 3 along the end normal only; the comb follows the drag; Done is
  one undo step; End tangent sets the handle length; Match to edge reaches G1 with an arc; a refusal (no
  edge named) keeps the panel open and the document unchanged; Esc after a drag changes nothing.
"""
import math

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from job_wait import wait_idle  # noqa: E402

V = App.Vector
failed = []



def print_route(doc):
    """BUG-4691 evidence: where the scheduler ran the last commands of `doc`, and its workers' sync record."""
    try:
        from Gui import job_host  # noqa: PLC0415

        entry = job_host._HOST[0].entries.get(doc.Name) if job_host._HOST[0] is not None else None
        if entry is None:
            print('  [INFO] route: no scheduler for %s' % doc.Name, flush=True)
            return
        sched = entry.scheduler
        for receipt in sched.history[-6:]:
            print('  [INFO] route: %s %s %s worker %s timings %s' % (
                receipt.command_id, receipt.state, (receipt.detail or '')[:160], getattr(receipt, 'worker', None),
                {k: round(v, 3) for k, v in (getattr(receipt, 'timings', None) or {}).items()
                 if isinstance(v, (int, float))}), flush=True)
        executor = sched.executor
        master = getattr(executor, 'master', None)
        print('  [INFO] route: events %s' % sched.events[-8:], flush=True)
        print('  [INFO] route: sync log %s' % list(getattr(executor, 'sync_log', ()))[-10:], flush=True)
        if master is not None:
            print('  [INFO] route: master seq %s; replicas %s; master events %s' % (
                master.seq(), {n: r.acked_seq for n, r in master.replicas.items()}, master.events[-8:]), flush=True)
    except Exception as exc:  # noqa: BLE001 - evidence only
        print('  [INFO] route: not read (%s: %s)' % (type(exc).__name__, exc), flush=True)

def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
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


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow()
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return gv.viewport() if gv is not None else None


def to_qt(vp, coin_xy):
    ratio = vp.devicePixelRatioF()
    return QtCore.QPoint(round(coin_xy[0] / ratio), round(vp.height() - (coin_xy[1] + 1) / ratio))


def send(vp, kind, pos, buttons, modifiers=QtCore.Qt.NoModifier):
    button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
    event = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                              button, buttons, modifiers)
    QtWidgets.QApplication.sendEvent(vp, event)


def drag(vp, start, offset, steps=6):
    send(vp, QtCore.QEvent.MouseMove, start, QtCore.Qt.NoButton)
    settle(30)
    send(vp, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton)
    settle(30)
    end = start
    for step in range(1, steps + 1):
        end = QtCore.QPoint(start.x() + offset[0] * step // steps, start.y() + offset[1] * step // steps)
        send(vp, QtCore.QEvent.MouseMove, end, QtCore.Qt.LeftButton)
        settle(15)
    send(vp, QtCore.QEvent.MouseButtonRelease, end, QtCore.Qt.NoButton)
    settle(80)
    return end


def click(vp, at):
    return drag(vp, at, (0, 0), steps=1)


def overlay_count(view, name):
    root = view.getSceneGraph()
    return sum(1 for i in range(root.getNumChildren()) if root.getChild(i).getName() == name)


def unit(v):
    return v * (1.0 / v.Length)


def run():
    doc = App.newDocument('Sketch3DStyleGui')
    window = Gui.getMainWindow()
    settle()
    box = doc.addObject('Part::Feature', 'Box')
    box.Shape = Part.makeBox(40, 30, 20)
    arc = doc.addObject('Part::Feature', 'Arc')
    arc.Shape = Part.makeCircle(30, V(0, 130, 0), V(0, 0, 1), 270, 360)
    doc.recompute()
    view = Gui.activeDocument().activeView()
    view.viewTop()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'Sketch3D and style fixtures')
    settle(200)
    vp = viewport()
    check(vp is not None, 'the 3D viewport widget is found')
    if vp is None:
        return

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    if 'Surface' in labels:
        tabs.setCurrentIndex(labels.index('Surface'))
        settle()
    page = tabs.widget(labels.index('Surface')) if 'Surface' in labels else window

    def button(command):
        found = page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
        return found.click if found is not None else None

    for command in ('FoamCAD_Sketch3D', 'FoamCAD_Sketch3DEdit', 'FoamCAD_StyleSpline'):
        check(button(command) is not None and command in Gui.listCommands(),
              '%s is on the Surface tab and registered' % command)

    def open_tool(command, name=None, sub=''):
        Gui.Selection.clearSelection()
        if name:
            Gui.Selection.addSelection(doc.Name, name, sub)
        settle()
        button(command)()
        settle(250)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def is_open(dock):
        try:
            return dock.isVisible()
        except RuntimeError:
            return False

    def close(dock):
        if dock is not None and is_open(dock):
            dock._foamcad_close()
            settle(150)

    def esc(dock, field):
        widget = dock._foamcad_fields[field][0]
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        settle(200)

    def screen_of(point):
        x, y = view.getPointOnScreen(point.x, point.y, point.z)
        return to_qt(vp, (x, y))

    try:
        # ------------------------------------------------------- 3D sketch
        doc.clearUndos()
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_Sketch3D')
        session = getattr(dock, '_foamcad_pole_session', None) if dock else None
        if check(session is not None and overlay_count(view, 'FoamCADSketch3D') == 1,
                 '3D Sketch opens on its defaults with the click session live'):
            fields = dock._foamcad_fields
            check(fields['kind'][0].currentText() == 'Polyline' and fields['place'][0].isChecked()
                  and fields['points'][0].text() == '', '3D Sketch defaults: Polyline, click to place, no points')
            corner = box.Shape.Vertexes[0]
            click(vp, screen_of(corner.Point) + QtCore.QPoint(3, 2))
            first = fields['points'][0].text()
            check(first.startswith('Box.Vertex'), 'a click near a box corner snaps to that vertex (%s)' % first)
            vertex_name = first.split(';')[0].strip()
            edge_point = V(20, 0, 20)
            click(vp, screen_of(edge_point))
            text = fields['points'][0].text()
            second = text.split(';')[-1].strip()
            check(second.startswith('Box.Edge') and '@' in second,
                  'a click on a box edge snaps to the edge (%s)' % second)
            far = V(150, 40, 0)
            click(vp, screen_of(far))
            third = fields['points'][0].text().split(';')[-1].strip()
            parts = third.split(',')
            nums = [float(c) for c in parts] if len(parts) == 3 and '.Vertex' not in third and '@' not in third else []
            check(len(nums) == 3 and abs(nums[2]) < 1e-6 and abs(nums[0] - 150) < 3 and abs(nums[1] - 40) < 3,
                  'a click in empty space lands on the working plane (%s)' % third)
            check(session.points and len(session.points) == 3, 'the placed points are drawn (%d)' % len(session.points))
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(400)
            made = [o for o in doc.Objects if o.Name not in names]
            close(window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions'))  # Keep tool open: Done leaves the tool armed
            if check(len(made) == 1 and doc.UndoCount == undo + 1,
                     'Done makes one 3D sketch in one undo step (%s)' % [o.Name for o in made]):
                sketch = made[0]
                sketch_name = sketch.Name
                index = int(vertex_name.split('Vertex')[1])
                gap = (sketch.Shape.Vertexes[0].Point - box.Shape.Vertexes[index - 1].Point).Length
                check(len(sketch.Shape.Edges) == 2 and gap < 1e-7,
                      'the sketch is a 2-edge polyline whose start coincides with %s (gap %.2g)' % (vertex_name, gap))
                check(overlay_count(view, 'FoamCADSketch3D') == 0, 'closing the panel removes the click markers')
                # ------------------------------------------------ edit 3D sketch
                undo = doc.UndoCount
                dock = open_tool('FoamCAD_Sketch3DEdit', sketch.Name)
                if check(dock is not None, 'Edit 3D Sketch opens on the picked sketch'):
                    set_field(dock, 'action', 'Move point')
                    set_field(dock, 'element', 1)
                    set_field(dock, 'point', 3)
                    set_field(dock, 'to', '100, 20, 15')
                    dock._foamcad_apply_button.click()
                    wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
                    settle(400)
                    end = sketch.Shape.Vertexes[-1].Point
                    if not check(doc.UndoCount == undo + 1 and (end - V(100, 20, 15)).Length < 1e-7,
                                 'Move point sends point 3 to the typed position in one undo step (%s)' % (tuple(end),)):
                        print_route(doc)
                    doc.undo()
                    settle(200)
                    restored = sketch.Shape.Vertexes[-1].Point
                    check((restored - V(100, 20, 15)).Length > 1.0, 'undo restores the point')
                close(dock)
                doc.undo()
                settle(200)
                check(doc.getObject(sketch_name) is None, 'undo removes the 3D sketch')
        close(dock)

        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_Sketch3D')
        if check(dock is not None, '3D Sketch reopens for the Esc test'):
            click(vp, screen_of(V(150, 40, 0)))
            esc(dock, 'name')
            check(not is_open(dock) and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo
                  and overlay_count(view, 'FoamCADSketch3D') == 0,
                  'Esc after a click changes nothing and removes the markers')

        # ----------------------------------------------------- style spline
        names = {o.Name for o in doc.Objects}
        dock = open_tool('FoamCAD_CurveSpline')
        set_field(dock, 'points_are', 'Poles')
        set_field(dock, 'degree', 3)
        set_field(dock, 'points', '60,90,0; 70,90,0; 80,98,0; 90,98,0; 100,90,0; 110,90,0')
        dock._foamcad_apply_button.click()
        wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
        settle(400)
        made = [o.Name for o in doc.Objects if o.Name not in names]
        if not check(len(made) == 1, 'a pole spline for Style Spline (%s)' % made):
            return
        curve = doc.getObject(made[0])
        Gui.SendMsgToActiveView('ViewFit')
        settle(200)
        doc.clearUndos()

        def poles():
            return [V(p) for p in curve.Shape.Edges[0].Curve.getPoles()]

        undo = doc.UndoCount
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        session = getattr(dock, '_foamcad_pole_session', None) if dock else None
        if check(session is not None and overlay_count(view, 'FoamCADPoleEditor') == 1,
                 'Style Spline opens on its defaults with the control polygon drawn'):
            fields = dock._foamcad_fields
            check(fields['action'][0].currentText() == 'Move poles' and fields['comb'][0].isChecked()
                  and fields['degree'][0].value() == 4, 'Style Spline defaults: Move poles, comb on, degree 4')
            check(getattr(session, 'comb_points', 0) == 60, 'the curvature comb is drawn (%s teeth)'
                  % getattr(session, 'comb_points', 0))
            base = poles()
            tips_before = session._local_comb()[1]

            def pole_at(key):
                return to_qt(vp, session.screen()[key])

            set_field(dock, 'mode', 'Tangent')
            drag(vp, pole_at((2,)), (30, 30))
            move = V(*session.effective()[(2,)])
            check(move.Length > 1e-3 and abs(move.y) < 1e-9 and abs(move.z) < 1e-9,
                  'Tangent drag of pole 2 moves it along the end tangent only (%s)' % (tuple(move),))
            tips_after = session._local_comb()[1]
            check(any(math.dist(a, b) > 1e-6 for a, b in zip(tips_before, tips_after)),
                  'the comb follows the drag')
            set_field(dock, 'mode', 'Curvature')
            drag(vp, pole_at((3,)), (30, -30))
            move3 = V(*session.effective()[(3,)])
            check(move3.Length > 1e-3 and abs(move3.x) < 1e-9 and abs(move3.z) < 1e-9,
                  'Curvature drag of pole 3 moves it along the end normal only (%s)' % (tuple(move3),))
            set_field(dock, 'mode', 'Tangent')
            drag(vp, pole_at((4,)), (20, 20), steps=4)
            check((4,) not in session.effective() or V(*session.effective()[(4,)]).Length < 1e-9,
                  'a Tangent drag of pole 4 (not a handle) moves nothing')
            expected = {k: V(*v) for k, v in session.effective().items()}
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(400)
            after = poles()
            ok = doc.UndoCount == undo + 1
            for key, delta in expected.items():
                ok = ok and (after[key[0] - 1] - base[key[0] - 1] - delta).Length < 1e-6
            check(ok, 'Done applies both handle moves in one undo step (%d undo)' % (doc.UndoCount - undo))
            close(window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions'))  # Keep tool open: the polygon is drawn on
            check(overlay_count(view, 'FoamCADPoleEditor') == 0, 'closing the panel removes the polygon and comb')

        # end tangent: handle length
        undo = doc.UndoCount
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        if check(dock is not None, 'Style Spline reopens for End tangent'):
            set_field(dock, 'action', 'End tangent')
            set_field(dock, 'end', 'start')
            set_field(dock, 'tangent_length', 12.0)
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(400)
            p = poles()
            check(doc.UndoCount == undo + 1 and abs((p[1] - p[0]).Length - 12.0) < 1e-6,
                  'End tangent: the start handle is 12 mm long (%.9f) in one undo step' % (p[1] - p[0]).Length)

        # refusal keeps the panel and the document
        undo = doc.UndoCount
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        if check(dock is not None, 'Style Spline reopens for the refusal test'):
            set_field(dock, 'action', 'Match to edge')
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(300)
            check(is_open(dock) and doc.UndoCount == undo and 'edge' in dock._foamcad_status.text().lower(),
                  'a match with no edge named is refused, locating the fix (%s)' % dock._foamcad_status.text())
            # match to the arc
            set_field(dock, 'edge', 'Arc.Edge1')
            set_field(dock, 'continuity', 'G1')
            dock._foamcad_apply_button.click()
            wait_idle(60.0)  # a routed commit lands when the scheduler is idle, not after a fixed wait
            settle(400)
            p = poles()
            curve_edge = curve.Shape.Edges[0]
            c0 = curve_edge.valueAt(curve_edge.FirstParameter)
            arc_edge = arc.Shape.Edges[0]
            ends = [arc_edge.valueAt(arc_edge.FirstParameter), arc_edge.valueAt(arc_edge.LastParameter)]
            near = min(ends, key=lambda e: (e - c0).Length)
            tangent = curve_edge.tangentAt(curve_edge.FirstParameter)
            arc_t = arc_edge.tangentAt(arc_edge.FirstParameter if near is ends[0] else arc_edge.LastParameter)
            angle = math.degrees(math.acos(min(1.0, abs(tangent.dot(arc_t)))))
            check(doc.UndoCount == undo + 1 and (c0 - near).Length < 1e-3 and angle < 0.05,
                  'Match to edge reaches G1 with the arc in one undo step (gap %.2g mm, angle %.4f deg)'
                  % ((c0 - near).Length, angle))

        # Esc after a drag
        undo, before = doc.UndoCount, poles()
        dock = open_tool('FoamCAD_StyleSpline', curve.Name)
        session = getattr(dock, '_foamcad_pole_session', None) if dock else None
        if check(session is not None, 'Style Spline reopens for the Esc test'):
            drag(vp, to_qt(vp, session.screen()[(5,)]), (0, 30))
            esc(dock, 'dx')
            after = poles()
            check(not is_open(dock) and doc.UndoCount == undo
                  and all((a - b).Length < 1e-12 for a, b in zip(before, after))
                  and overlay_count(view, 'FoamCADPoleEditor') == 0,
                  'Esc after a drag changes nothing and removes the polygon')
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
