# SPDX-License-Identifier: LGPL-2.1-or-later
"""B4 (SF-7, SF-8, SF-9): the Blend and Match panels and the four surface body tools, in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/surface_b4_gui_check.py``.

On real selections (edges of two plates across a gap, a hold line, a kinked patch and a two-face
reference chain, a bicubic strip, a cylinder face, a dome) this clicks the ribbon control and checks:

- panel defaults (Blend: cubic / Hermite / rho 0.5 / radius 5; Match: curvature scale 1; Transform,
  Fair, Deform, Flatten defaults) and which fields show for which mode;
- Conic and Rolling ball pin Continuity to G1;
- the live preview runs (status line) and draws nothing permanent;
- Done and Enter each add exactly one undo step and the options land on the feature;
- Esc adds nothing; a refused request (Flatten of a dome at 1 %) leaves the document unchanged.
"""
import math

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def feature(doc, name, shape):
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    return obj


def bicubic(x0, x1, y0, y1, z, n=5):
    poles = [[V(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1),
                z(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1)))
              for j in range(n)] for i in range(n)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], [0, 0.5, 1], [0, 0.5, 1], False, False, 3, 3)
    return s


def height(x, y):
    return 8 * math.sin(x / 40.0) * math.cos(y / 50.0) + 0.002 * x * y - 0.01 * y * y


def num(x):
    """A panel value as a float (a length field delivers a Quantity)."""
    for attr in ('value', 'Value'):
        if hasattr(x, attr):
            return float(getattr(x, attr))
    return float(x)


def edge_at(obj, test):
    for i, e in enumerate(obj.Shape.Edges, 1):
        if test(e.valueAt(e.FirstParameter)) and test(e.valueAt(e.LastParameter)):
            return 'Edge%d' % i
    raise RuntimeError('no such edge on ' + obj.Name)


def face_at(obj, test):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if test(f.CenterOfMass):
            return 'Face%d' % i
    raise RuntimeError('no such face on ' + obj.Name)


def set_field(dock, name, value):
    widget, units = dock._foamcad_fields[name]
    if hasattr(widget, '_foamcad_combo'):  # a direction field: +X/-X/.../Picked source, flip and pick tools
        combo = widget._foamcad_combo
        text = value if combo.findText(value) >= 0 else '+' + value  # 'Z' is the +Z axis
        if combo.findText(text) < 0:
            raise RuntimeError('direction field %s has no %r' % (name, value))
        combo.setCurrentText(text)
        settle(20)
        return
    if units is not None:
        units.setCurrentText('deg' if isinstance(value, tuple) else 'mm')
        value = value[0] if isinstance(value, tuple) else value
    if isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentText(value)
    elif isinstance(widget, QtWidgets.QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(value)
        widget.textEdited.emit(widget.text())  # the form previews on a typed edit; setText alone is not one
    else:
        widget.setValue(value)
    settle(20)


def run():
    doc = App.newDocument('SurfaceB4Gui')
    window = Gui.getMainWindow()
    settle()
    # Blend: a plate with a hold line facing a wall across a gap; a second pair for the rolling ball.
    plate = Part.makePlane(20, 20, V(0, 0, 0))
    hplate = feature(doc, 'HPlate', Part.Compound([plate, Part.makeLine(V(0, 12, 0), V(20, 12, 0))]))
    wall = feature(doc, 'Wall', Part.makePlane(20, 20, V(0, 40, 10), V(0, -1, 0)))
    plate2 = feature(doc, 'Plate2', Part.makePlane(50, 36, V(100, 0, 0)))
    wall2 = feature(doc, 'Wall2', Part.Face(Part.makePolygon(
        [V(100, 40, 0), V(150, 40, 0), V(150, 40, 30), V(100, 40, 30), V(100, 40, 0)])))
    # Match: a two-face reference chain and a kinked target along it.
    ref_surface = bicubic(0, 120, -40, 0, height)
    feature(doc, 'Ref', Part.Compound([ref_surface.toShape(0.0, 0.5, 0.0, 1.0).Faces[0],
                                       ref_surface.toShape(0.5, 1.0, 0.0, 1.0).Faces[0]]))
    tgt = bicubic(0, 120, 0, 40, height)
    poles = tgt.getPoles()
    for i in range(1, 4):
        poles[i][1] = V(poles[i][1].x, poles[i][1].y, poles[i][1].z + 2.0 + 0.5 * i)
    tgt.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], [0, 0.5, 1], [0, 0.5, 1], False, False, 3, 3)
    feature(doc, 'Tgt', tgt.toShape())
    # SF-9: a strip (bend / twist / fair), a cylinder, a dome.
    feature(doc, 'Strip', bicubic(0, 100, -20, 20, lambda x, y: 0.002 * x * y).toShape().translated(V(300, 0, 0)))
    feature(doc, 'Fairme', bicubic(0, 60, 0, 60, lambda x, y: 0.05 * ((x * 7 + y * 3) % 11)).toShape()
            .translated(V(300, 100, 0)))
    feature(doc, 'Cyl', Part.makeCylinder(20, 50, V(300, 200, 0)))
    spans = 6  # 9 x 9 poles, a spherical cap of radius 25
    dome = Part.BSplineSurface()
    dome.buildFromPolesMultsKnots(
        [[V(10.0 * i, 10.0 * j, 25 - math.sqrt(max(625 - (10.0 * i - 40) ** 2 - (10.0 * j - 40) ** 2, 0)))
          for j in range(9)] for i in range(9)],
        [4] + [1] * (spans - 1) + [4], [4] + [1] * (spans - 1) + [4],
        [k / spans for k in range(spans + 1)], [k / spans for k in range(spans + 1)], False, False, 3, 3)
    feature(doc, 'Dome', dome.toShape().translated(V(300, 300, 0)))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui import toolmode
    from Gui.history_observer import install
    install().reconcile(doc, 'B4 fixtures')
    settle()

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check('Surface' in labels, 'the ribbon has a Surface tab')
    tabs.setCurrentIndex(labels.index('Surface'))
    settle()
    page = tabs.widget(labels.index('Surface'))

    def control(command):
        button = page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
        if button is not None:
            return button.click
        action = page.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
        return action.trigger if action is not None else None

    for command in ('FoamCAD_SurfaceBlend', 'FoamCAD_SurfaceMatch', 'FoamCAD_SurfaceTransform',
                    'FoamCAD_SurfaceFair', 'FoamCAD_SurfaceDeform', 'FoamCAD_SurfaceFlatten'):
        check(control(command) is not None and command in Gui.listCommands(),
              'Surface tab control %s is on the ribbon and registered' % command)

    def select(picks):
        Gui.Selection.clearSelection()
        for name, sub in picks:
            Gui.Selection.addSelection(doc.Name, name, sub)
        settle()

    def open_tool(command, picks):
        select(picks)
        control(command)()
        settle(150)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def is_open(dock):
        try:
            return dock.isVisible()
        except RuntimeError:
            return False

    def shown(dock, name):
        """Whether the tool left the field on show (a field in a collapsed disclosure counts as shown)."""
        widget = dock._foamcad_fields[name][0]
        for _toggle, content, _form in dock._foamcad_groups.values():
            if content.isAncestorOf(widget):
                return widget.isVisibleTo(content)
        return widget.isVisibleTo(dock)

    def drawn(text):
        """Whether the status line shows a finished preview (the panel says its states in words, BUG-2459)."""
        low = text.lower()
        return 'review' in low and not any(word in low for word in (
            'running', 'waiting', 'cancelled', 'refused', 'failed', 'not applied'))

    def preview(dock, label, expect=True):
        dock._foamcad_preview()
        settle(250)
        for _ in range(100):  # the exact preview is computed in the background
            if 'running' not in dock._foamcad_status.text().lower():
                break
            settle(200)
        text = dock._foamcad_status.text()
        ok = drawn(text) if expect else not drawn(text) and 'running' not in text.lower()
        check(ok, '%s: live preview %s (%r)' % (label, 'shown' if expect else 'refused', text[:150]))
        return ok

    def commit(dock, label, how='button'):
        """Done (or Enter): exactly one undo step lands; returns the new objects."""
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        if how == 'button':
            dock._foamcad_apply_button.click()
        else:
            widget = next(iter(dock._foamcad_fields.values()))[0]
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
        settle(300)
        # BUG-3037: the commit runs in a worker; closing the panel before it ended cancelled it (undo 0 -> 0)
        from job_wait import wait_idle  # noqa: PLC0415
        wait_idle()
        settle(100)
        new = [o for o in doc.Objects if o.Name not in names]
        # BUG-3039 / D9 C14: after an Enter or Done commit the tool may stay open and armed for the next pick
        check(new and doc.UndoCount == undo + 1,
              '%s: %s commits one undo step (panel open %s, new %s, undo %d -> %d)'
              % (label, 'Done' if how == 'button' else 'Enter', is_open(dock), [o.Name for o in new],
                 undo, doc.UndoCount))
        if is_open(dock) and hasattr(dock, '_foamcad_close'):
            dock._foamcad_close()
            settle()
        return new

    def escape(command, picks, label):
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool(command, picks)
        if dock is None:
            check(False, '%s: the panel did not open for Esc' % label)
            return
        widget = next(iter(dock._foamcad_fields.values()))[0]
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        settle(200)
        check(not is_open(dock) and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
              '%s: Esc closes the panel and changes nothing' % label)

    def fresh():
        doc.clearUndos()
        settle()

    try:
        hp = doc.getObject('HPlate')
        pe = ('HPlate', edge_at(hp, lambda p: abs(p.y - 20) < 1e-6))
        hold = ('HPlate', edge_at(hp, lambda p: abs(p.y - 12) < 1e-6 and abs(p.z) < 1e-6))
        we = ('Wall', edge_at(wall, lambda p: abs(p.z - 10) < 1e-6))

        # ------------------------------------------------ Blend: defaults and visibility
        fresh()
        dock = open_tool('FoamCAD_SurfaceBlend', [pe, we])
        check(dock is not None, 'Blend: the panel opens on two picked edges')
        if dock is not None:
            v = dock._foamcad_values()
            want = ('continuity', 'first_tension', 'second_tension', 'reverse', 'mode', 'section', 'rho', 'rho_end',
                    'first_tension_end', 'second_tension_end', 'radius', 'ball_side')
            check(set(want) <= set(dock._foamcad_fields), 'Blend: panel offers the SF-7 fields')
            check((v['continuity'], v['mode'], v['section'], v['rho'], v['rho_end'], v['ball_side'])
                  == ('G2', 'Hermite', 'Cubic', 0.5, 0.0, 'Normal')
                  and abs(num(v['radius']) - 5.0) < 1e-9
                  and v['first_tension_end'] == 0.0 and v['second_tension_end'] == 0.0,
                  'Blend: defaults are G2, Hermite, Cubic, rho 0.5, rho end 0, radius 5, tension ends 0 (%s)'
                  % {k: str(v[k]) for k in want})
            check(shown(dock, 'section') and not shown(dock, 'rho') and not shown(dock, 'radius')
                  and not shown(dock, 'ball_side'),
                  'Blend: Cubic shows Section, hides Rho and the rolling-ball fields')
            check(dock._foamcad_fields['continuity'][0].isEnabled(), 'Blend: Continuity is free for a cubic blend')
            model = dock._foamcad_picks[0]
            check(model.refs('first') == [pe[0] + '.' + pe[1]] and model.refs('second') == [we[0] + '.' + we[1]],
                  'Blend: the picked edges are listed first and second (%s, %s)'
                  % (model.refs('first'), model.refs('second')))
            # variable tension ends
            set_field(dock, 'first_tension_end', 2.5)
            set_field(dock, 'second_tension_end', 0.5)
            # conic
            set_field(dock, 'section', 'Conic')
            check(shown(dock, 'rho') and shown(dock, 'rho_end')
                  and dock._foamcad_fields['continuity'][0].currentText() == 'G1'
                  and not dock._foamcad_fields['continuity'][0].isEnabled(),
                  'Blend: Conic shows Rho / Rho end and pins Continuity to G1')
            set_field(dock, 'rho', 0.35)
            set_field(dock, 'rho_end', 0.6)
            if preview(dock, 'Blend conic'):
                new = commit(dock, 'Blend conic with variable tension')
                blend = new[0] if new else None
                check(blend is not None and blend.Section == 'conic' and abs(blend.Rho - 0.35) < 1e-9
                      and abs(blend.RhoEnd - 0.6) < 1e-9 and abs(blend.FirstTensionEnd - 2.5) < 1e-9
                      and abs(blend.SecondTensionEnd - 0.5) < 1e-9,
                      'Blend conic: Section %s, Rho %s, Rho end %s, tension ends %s / %s on the feature'
                      % tuple(getattr(blend, p, None) for p in ('Section', 'Rho', 'RhoEnd', 'FirstTensionEnd',
                                                                'SecondTensionEnd')))
                check(blend is not None and blend.Shape.isValid() and len(blend.Shape.Faces) == 1,
                      'Blend conic: a valid single face (area %.2f)' % (blend.Shape.Area if blend else -1))
            elif is_open(dock):
                dock._foamcad_close()
            settle()

        # ------------------------------------------------ Blend: hold line, Enter commits
        fresh()
        dock = open_tool('FoamCAD_SurfaceBlend', [pe, we])
        if dock is not None:
            model = dock._foamcad_picks[0]
            check(model.add_to('first_hold', hold[0] + '.' + hold[1]) == 'first_hold',
                  'Blend: a hold line goes on the First hold line list')
            if preview(dock, 'Blend with a hold line'):
                new = commit(dock, 'Blend with a hold line', how='enter')
                blend = new[0] if new else None
                held = getattr(blend, 'FirstHold', None) if blend is not None else None
                check(bool(held), 'Blend with a hold line: FirstHold = %s' % (held,))
            elif is_open(dock):
                dock._foamcad_close()
            settle()

        # ------------------------------------------------ Blend: rolling ball
        fresh()
        pe2 = ('Plate2', edge_at(plate2, lambda p: abs(p.y - 36) < 1e-6))
        we2 = ('Wall2', edge_at(wall2, lambda p: abs(p.z) < 1e-6))
        dock = open_tool('FoamCAD_SurfaceBlend', [pe2, we2])
        if dock is not None:
            set_field(dock, 'mode', 'Rolling ball')
            check(shown(dock, 'radius') and shown(dock, 'ball_side') and not shown(dock, 'section')
                  and not shown(dock, 'rho')
                  and dock._foamcad_fields['continuity'][0].currentText() == 'G1'
                  and not dock._foamcad_fields['continuity'][0].isEnabled(),
                  'Blend: Rolling ball shows Radius / Ball side, hides Section, pins G1')
            set_field(dock, 'radius', 8.0)
            done = False
            for side in ('Normal', 'Reverse'):
                set_field(dock, 'ball_side', side)
                dock._foamcad_preview()
                settle(250)
                for _ in range(100):
                    if 'running' not in dock._foamcad_status.text().lower():
                        break
                    settle(200)
                if drawn(dock._foamcad_status.text()):
                    done = True
                    break
            check(done, 'Blend rolling ball: a live preview on one ball side (%r)' % dock._foamcad_status.text()[:150])
            if done:
                new = commit(dock, 'Blend rolling ball')
                blend = new[0] if new else None
                check(blend is not None and blend.Mode == 'rolling_ball' and abs(blend.Radius.Value - 8.0) < 1e-9,
                      'Blend rolling ball: Mode %s, Radius %s on the feature'
                      % (getattr(blend, 'Mode', None), getattr(blend, 'Radius', None)))
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        escape('FoamCAD_SurfaceBlend', [pe, we], 'Blend')

        # ------------------------------------------------ Match: chain and curvature scale
        fresh()
        dock = open_tool('FoamCAD_SurfaceMatch', [('Tgt', 'Face1'), ('Ref', 'Face1'), ('Ref', 'Face2')])
        check(dock is not None, 'Match: the panel opens on a target face and a two-face reference chain')
        if dock is not None:
            v = dock._foamcad_values()
            check('curvature_scale' in dock._foamcad_fields and v['curvature_scale'] == 1.0
                  and v['continuity'] == 'G2',
                  'Match: Curvature scale defaults to 1.0 and Continuity to G2')
            slider = dock.findChild(QtWidgets.QSlider, 'foamcad_curvature_scale_slider')
            check(slider is not None and slider.value() == 100, 'Match: a slider sits beside Curvature scale')
            if slider is not None:
                slider.setValue(50)
                settle(40)
                check(abs(dock._foamcad_values()['curvature_scale'] - 0.5) < 1e-9,
                      'Match: moving the slider to 50 sets Curvature scale 0.5')
            if preview(dock, 'Match chain, curvature scale 0.5'):
                new = commit(dock, 'Match chain, curvature scale 0.5')
                match = new[0] if new else None
                check(match is not None and abs(match.CurvatureScale - 0.5) < 1e-9 and len(match.ChainMore) == 1,
                      'Match: CurvatureScale %s, chain faces beyond the first %s (%s)'
                      % (getattr(match, 'CurvatureScale', None), len(getattr(match, 'ChainMore', ())),
                         getattr(match, 'Achieved', '')))
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        escape('FoamCAD_SurfaceMatch', [('Tgt', 'Face1'), ('Ref', 'Face1')], 'Match')

        # ------------------------------------------------ Transform
        strip = ('Strip', 'Face1')
        fresh()
        dock = open_tool('FoamCAD_SurfaceTransform', [('Strip', '')])
        check(dock is not None, 'Transform: the panel opens on a picked surface body')
        if dock is not None:
            v = dock._foamcad_values()
            check(v['mode'] == 'Move' and num(v['dx']) == 0.0 and v['factor'] == 1.0
                  and not v['copy'] and shown(dock, 'dx') and not shown(dock, 'angle') and not shown(dock, 'factor'),
                  'Transform: defaults Move, 0 mm, Scale 1, no copy; only the Move fields show')
            preview(dock, 'Transform with no distance', expect=False)
            set_field(dock, 'dx', 10.0)
            set_field(dock, 'dz', 5.0)
            before = doc.getObject('Strip').Shape.BoundBox
            if preview(dock, 'Transform move'):
                new = commit(dock, 'Transform move')
                moved = new[0] if new else None
                bb = moved.Shape.BoundBox if moved is not None else None
                check(bb is not None and abs(bb.XMin - before.XMin - 10) < 1e-6 and abs(bb.ZMin - before.ZMin - 5) < 1e-6
                      and not doc.getObject('Strip').ViewObject.Visibility,
                      'Transform move: the body moved by (10, 0, 5) and the source is hidden (bbox %s vs %s, source visible %s)'
                      % (bb, before, doc.getObject('Strip').ViewObject.Visibility))
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        fresh()
        doc.getObject('Strip').ViewObject.Visibility = True
        dock = open_tool('FoamCAD_SurfaceTransform', [('Strip', '')])
        if dock is not None:
            set_field(dock, 'mode', 'Rotate')
            check(shown(dock, 'angle') and shown(dock, 'axis') and not shown(dock, 'dx'),
                  'Transform: Rotate shows Angle and Axis, hides Move')
            set_field(dock, 'angle', (90.0,))
            set_field(dock, 'axis', 'Z')
            set_field(dock, 'copy', True)
            if preview(dock, 'Transform rotate copy'):
                new = commit(dock, 'Transform rotate copy', how='enter')
                rot = new[0] if new else None
                check(rot is not None and rot.Copy and doc.getObject('Strip').ViewObject.Visibility
                      and abs(rot.Shape.BoundBox.XLength - 40) < 1e-6,
                      'Transform rotate: a copy 40 mm wide in X, the source stays visible')
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        fresh()
        dock = open_tool('FoamCAD_SurfaceTransform', [('Strip', '')])
        if dock is not None:
            set_field(dock, 'mode', 'Scale')
            set_field(dock, 'factor', 2.0)
            if preview(dock, 'Transform scale'):
                new = commit(dock, 'Transform scale')
                check(bool(new) and abs(new[0].Shape.BoundBox.XLength - 200) < 1e-6,
                      'Transform scale 2: 200 mm long')
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        escape('FoamCAD_SurfaceTransform', [('Strip', '')], 'Transform')

        # ------------------------------------------------ Fair
        fresh()
        dock = open_tool('FoamCAD_SurfaceFair', [('Fairme', 'Face1')])
        check(dock is not None, 'Fair: the panel opens on a picked face')
        if dock is not None:
            v = dock._foamcad_values()
            check(v['hold'] == 'G1' and abs(num(v['max_deviation']) - 0.1) < 1e-9,
                  'Fair: defaults Hold G1, Max deviation 0.1 mm')
            if preview(dock, 'Fair'):
                # D5 (owner 2026-11-24): in a form nothing was changed in, the first Enter asks, the second applies
                names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
                widget = next(iter(dock._foamcad_fields.values()))[0]
                widget.setFocus()
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
                settle(300)
                check(is_open(dock) and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
                      'Fair: the first Enter in an untouched form asks and changes nothing (undo %d -> %d)'
                      % (undo, doc.UndoCount))
                new = commit(dock, 'Fair', how='enter')
                fair = new[0] if new else None
                check(fair is not None and fair.Achieved.startswith('deviation') and fair.Hold == 'G1',
                      'Fair: %r, Hold %s' % (getattr(fair, 'Achieved', None), getattr(fair, 'Hold', None)))
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        escape('FoamCAD_SurfaceFair', [('Fairme', 'Face1')], 'Fair')

        # ------------------------------------------------ Deform
        fresh()
        dock = open_tool('FoamCAD_SurfaceDeform', [('Strip', 'Face1')])
        check(dock is not None, 'Deform: the panel opens on a picked face')
        if dock is not None:
            v = dock._foamcad_values()
            # a direction field's value is its unit vector
            check(v['mode'] == 'Bend' and tuple(v['axis']) == (0.0, 0.0, 1.0)
                  and tuple(v['direction']) == (1.0, 0.0, 0.0) and shown(dock, 'direction')
                  and not shown(dock, 'lattice') and not shown(dock, 'handles'),
                  'Deform: defaults Bend about Z along X; the lattice fields are hidden (%s, %s, %s)'
                  % (v['mode'], v['axis'], v['direction']))
            set_field(dock, 'axis', 'Y')
            set_field(dock, 'angle', (90.0,))
            set_field(dock, 'length', 100.0)
            if preview(dock, 'Deform bend'):
                new = commit(dock, 'Deform bend')
                bent = new[0] if new else None
                check(bent is not None and bent.Mode == 'bend' and 'mm' in bent.Achieved and bent.Shape.isValid(), 'Deform bend: Mode %s, %r' % (getattr(bent, 'Mode', None),
                                                                            getattr(bent, 'Achieved', None)))
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        fresh()
        dock = open_tool('FoamCAD_SurfaceDeform', [('Strip', 'Face1')])
        if dock is not None:
            set_field(dock, 'mode', 'Lattice')
            check(shown(dock, 'lattice') and shown(dock, 'handles') and not shown(dock, 'angle')
                  and not shown(dock, 'direction'), 'Deform: Lattice shows the counts and handles, hides Angle')
            preview(dock, 'Deform lattice without handles', expect=False)
            set_field(dock, 'handles', '1, 1, 1: 0, 0, 5')
            if preview(dock, 'Deform lattice'):
                new = commit(dock, 'Deform lattice')
                check(bool(new) and new[0].Mode == 'lattice', 'Deform lattice: Mode lattice on the feature')
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        escape('FoamCAD_SurfaceDeform', [('Strip', 'Face1')], 'Deform')

        # ------------------------------------------------ Flatten
        fresh()
        cyl = doc.getObject('Cyl')
        lateral = next('Face%d' % i for i, f in enumerate(cyl.Shape.Faces, 1)
                       if f.Surface.TypeId == 'Part::GeomCylinder')
        dock = open_tool('FoamCAD_SurfaceFlatten', [('Cyl', lateral)])
        check(dock is not None, 'Flatten: the panel opens on a picked cylinder face')
        if dock is not None:
            v = dock._foamcad_values()
            check(v['max_distortion'] == 1.0, 'Flatten: Max distortion defaults to 1 %')
            if preview(dock, 'Flatten cylinder'):
                new = commit(dock, 'Flatten cylinder')
                flat = new[0] if new else None
                bb = flat.Shape.BoundBox if flat is not None else None
                check(bb is not None and abs(bb.XLength - 2 * math.pi * 20) < 1e-3 and abs(bb.ZLength) < 1e-6
                      or bb is not None and abs(bb.YLength - 2 * math.pi * 20) < 1e-3,
                      'Flatten cylinder: unrolled to 2 pi R = %.4f (bbox %.4f x %.4f x %.4f)'
                      % (2 * math.pi * 20, bb.XLength, bb.YLength, bb.ZLength) if bb else 'no result')
            elif is_open(dock):
                dock._foamcad_close()
            settle()
        fresh()
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_SurfaceFlatten', [('Dome', 'Face1')])
        if dock is not None:
            preview(dock, 'Flatten a dome at 1 %', expect=False)
            dock._foamcad_apply_button.click()
            settle(300)
            check({o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
                  'Flatten: the dome is refused at 1 % and the document is unchanged')
            if is_open(dock):
                set_field(dock, 'max_distortion', 60.0)
                if preview(dock, 'Flatten a dome at 60 pct'):
                    new = commit(dock, 'Flatten dome at 60 pct')
                    check(bool(new), 'Flatten: the dome flattens at 60 pct with a distortion report (%s)'
                          % (new[0].Achieved if new else ''))
                elif is_open(dock):
                    dock._foamcad_close()
            settle()
        escape('FoamCAD_SurfaceFlatten', [('Dome', 'Face1')], 'Flatten')

        # Nothing picked: the tool arms and asks for the pick, and changes nothing (PLAN-021 2C.2; a refusal before).
        Gui.Selection.clearSelection()
        settle()
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        for command in ('FoamCAD_SurfaceTransform', 'FoamCAD_SurfaceFair', 'FoamCAD_SurfaceDeform',
                        'FoamCAD_SurfaceFlatten'):
            control(command)()
            settle(120)
            dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
            armed = toolmode._ARMED[0]
            check(bool(armed) and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
                  '%s with nothing picked arms and waits for the pick, nothing changed (armed %r, panel %s)'
                  % (command, armed, dock is not None and dock.isVisible()))
            QtTest.QTest.keyClick(window, QtCore.Qt.Key_Escape)
            settle(120)
        # Match picks its face and reference inside its form (a tool with roles opens on an empty selection,
        # commands_surface._SurfaceTool.Activated): the form opens with empty pick lists and changes nothing.
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        control('FoamCAD_SurfaceMatch')()
        settle(120)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        boxes = [w for w in dock.findChildren(QtWidgets.QLineEdit)
                 if w.objectName().startswith('FoamCADPickBox_')] if dock is not None else []
        empty = bool(boxes) and not any(w.text().strip() for w in boxes)  # the role pick boxes
        check(dock is not None and is_open(dock) and empty and {o.Name for o in doc.Objects} == names
              and doc.UndoCount == undo,
              'FoamCAD_SurfaceMatch with nothing picked opens its form with empty pick lists and changes nothing')
        if dock is not None and is_open(dock):
            dock._foamcad_close()
            settle()
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
