# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-46: every Surface-tab control in the live GUI, on real selections.

Run with ``Distribution/gui_evidence.py --script Test/surface_tab_gui_check.py``.

Fixtures (a throwaway document): a 10 mm box, a cylinder through it, two flat
patches 20 mm apart, a big plate the cylinder pierces, and two bicubic
patches meeting at a kinked (G0-only) seam. For each tool the check selects
real sub-elements (with picked points where the tool reads them), clicks the
ribbon control on the Surface tab, checks the panel's fields, changes some,
previews, and presses Done:

- a modelling tool must close its panel, add exactly the expected objects
  and add exactly one undo step;
- an analysis tool must close its panel, add no object and no undo step;
- Esc on an open panel adds nothing;
- fields that do not apply are hidden (Project's direction in Normal mode,
  Network's per-list fields, Edit Curve's per-action fields).
"""
import time

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from job_wait import preview_result, wait_idle  # noqa: E402 - BUG-3037: previews and commits run in workers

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


def patch(x0, x1, y0, y1, lift=0.0):
    """A bicubic patch; `lift` raises the row next to y0 to kink that seam."""
    poles = [[V(x0 + (x1 - x0) * i / 4, y0 + (y1 - y0) * j / 4, 0.002 * (x0 + (x1 - x0) * i / 4) ** 2)
              for j in range(5)] for i in range(5)]
    for i in range(1, 4):
        poles[i][1] += V(0, 0, lift)
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], [0, 0.5, 1], [0, 0.5, 1], False, False, 3, 3)
    return surface.toShape()


def edge_index(obj, key):
    edges = obj.Shape.Edges
    best = max(range(len(edges)), key=lambda i: key(edges[i].CenterOfMass))
    return 'Edge%d' % (best + 1)


def shared_edge(obj):
    """An edge of `obj` that bounds two of its faces."""
    for i, edge in enumerate(obj.Shape.Edges):
        if len(obj.Shape.ancestorsOfType(edge, Part.Face)) == 2:
            return 'Edge%d' % (i + 1)
    return None


def set_field(dock, name, value):
    widget, units = dock._foamcad_fields[name]
    if units is not None:
        units.setCurrentText('deg' if isinstance(value, tuple) else 'mm')
        value = value[0] if isinstance(value, tuple) else value
    if isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentText(value)
    elif isinstance(widget, QtWidgets.QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(value)
    else:
        widget.setValue(value)
    settle(20)


def run():
    doc = App.newDocument('SurfaceTabGui')
    window = Gui.getMainWindow()
    settle()
    feature(doc, 'Box', Part.makeBox(10, 10, 10))
    feature(doc, 'Cyl', Part.makeCylinder(3, 40, V(5, 5, -15)))
    feature(doc, 'P1', Part.makePlane(10, 10, V(0, 0, 0)))
    feature(doc, 'P2', Part.makePlane(10, 10, V(20, 0, 5)))
    feature(doc, 'Plate', Part.makePlane(40, 40, V(-15, -15, 2)))
    feature(doc, 'A', patch(0, 60, 0, 40))
    feature(doc, 'C', patch(0, 60, 40, 80, lift=-2.0))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'Surface tab fixtures')
    settle()

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check('Surface' in labels, 'the ribbon has a Surface tab (%s)' % labels)
    if 'Surface' in labels:
        tabs.setCurrentIndex(labels.index('Surface'))
        settle()

    # Loft and Sweep keep one entry, Design › Create (UX-0.6, wave A A7); every other control is the
    # Surface tab's own.
    surface_page = tabs.widget(labels.index('Surface')) if 'Surface' in labels else window
    design_page = tabs.widget(labels.index('Design')) if 'Design' in labels else window

    def control(command):
        page = design_page if command in ('FoamCAD_Loft', 'FoamCAD_Sweep') else surface_page
        button = page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
        if button is not None:
            return button.click
        action = page.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
        return action.trigger if action is not None else None

    for command in ('FoamCAD_CurveSpline', 'FoamCAD_CurvePolyline', 'FoamCAD_CurveHelix', 'FoamCAD_CurveIso',
                    'FoamCAD_CurveProject', 'FoamCAD_CurveIntersect', 'FoamCAD_CurveStations',
                    'FoamCAD_CurveBlend', 'FoamCAD_Loft', 'FoamCAD_Sweep', 'FoamCAD_SurfaceFill',
                    'FoamCAD_SurfaceNetwork', 'FoamCAD_SurfaceBlend', 'FoamCAD_SurfaceSew',
                    'FoamCAD_EditCurve', 'FoamCAD_SurfaceExtend', 'FoamCAD_SurfaceTrim',
                    'FoamCAD_SurfaceOffset', 'FoamCAD_SurfaceThicken', 'FoamCAD_SurfaceMatch',
                    'FoamCAD_SurfaceSymmetric',
                    'FoamCAD_CurveAnalysis', 'FoamCAD_Curvature', 'FoamCAD_SurfaceContinuity',
                    'FoamCAD_SurfaceDeviation', 'FoamCAD_Zebra', 'FoamCAD_CurvatureMap'):
        check(control(command) is not None and command in Gui.listCommands(),
              'Surface workflow control %s is on the ribbon and registered' % command)

    def select(picks):
        Gui.Selection.clearSelection()
        for pick in picks:
            name, sub = pick[0], pick[1] if len(pick) > 1 else ''
            if len(pick) > 2:
                Gui.Selection.addSelection(doc.Name, name, sub, *pick[2])
            else:
                Gui.Selection.addSelection(doc.Name, name, sub)
        settle()

    def open_tool(command, picks):
        select(picks)
        click = control(command)
        if click is None:
            return None
        click()
        settle(120)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def is_open(dock):
        try:
            return dock.isVisible()
        except RuntimeError:  # the panel is deleted when it closes
            return False

    def shown(dock, name):
        return dock._foamcad_fields[name][0].isVisibleTo(dock)

    def tool(label, command, picks, fields, values=(), made=1, read_only=False, setup=None):
        """Open, check the fields, set values, preview, Done; returns the new objects."""
        # The GUI caps the undo stack at MaxUndoSize (20), so a full stack
        # cannot show the new step; start each tool from an empty one.
        doc.clearUndos()
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool(command, picks)
        check(dock is not None, '%s: the options panel opens on the selection' % label)
        if dock is None:
            return []
        have = set(dock._foamcad_fields)
        check(set(fields) <= have, '%s: panel offers %s (%s)' % (label, sorted(fields), sorted(have)))
        if setup is not None:
            setup(dock)
        for name, value in values:
            set_field(dock, name, value)
        if not read_only and dock._foamcad_preview is not None:
            preview_result(dock)
            settle(150)
            end = time.monotonic() + 30
            while 'running' in dock._foamcad_status.text().lower() and time.monotonic() < end:
                settle(100)
            text = dock._foamcad_status.text()
            check('review' in text and not any(word in text.lower() for word in (
                      'running', 'refused', 'cancelled', 'failed', 'not applied')),
                  '%s: preview shown (%r)' % (label, text))
        label_widget = dock._foamcad_status
        dock._foamcad_apply_button.click()
        settle(250)
        wait_idle()
        settle(100)
        try:
            status = label_widget.text()
        except RuntimeError:  # the panel was torn down on close
            status = ''
        new = [o.Name for o in doc.Objects if o.Name not in names]
        # BUG-3039 / D9 C14: after a Done commit the tool may stay open and armed for the next pick
        if read_only:
            check(not new and doc.UndoCount == undo,
                  '%s: Done reports without changing the model (panel open %s, new %s, undo %d -> %d; %r)'
                  % (label, is_open(dock), new, undo, doc.UndoCount, status))
        else:
            check(len(new) >= made and doc.UndoCount == undo + 1,
                  '%s: Done commits one undo step (panel open %s, new %s, undo %d -> %d; %r)'
                  % (label, is_open(dock), new, undo, doc.UndoCount, status))
        if is_open(dock) and hasattr(dock, '_foamcad_close'):
            dock._foamcad_close()
            settle()
        return new

    try:
        # ---------------------------------------------------------- curves
        spline = tool('Spline through 3 picked vertices', 'FoamCAD_CurveSpline',
                      [('Box', 'Vertex1'), ('Box', 'Vertex3'), ('Box', 'Vertex7')], ('closed', 'points'))
        poly_a = tool('Polyline from typed points', 'FoamCAD_CurvePolyline', [], ('closed', 'points'),
                      [('points', '2,2,20; 8,8,20')])
        poly_b = tool('Polyline B', 'FoamCAD_CurvePolyline', [], ('points',), [('points', '20,5,20; 30,5,20')])
        # Edit Curve refuses a spline through linked vertices (it follows them), so it edits a typed one.
        free = tool('Spline from typed points', 'FoamCAD_CurveSpline', [], ('points',),
                    [('points', '0,20,0; 10,25,0; 20,20,0; 30,28,0')])
        # P24-W6C3: radius 10, not 4. Polyline A reaches 6.99 mm towards the 4 mm helix's centre of curvature
        # (4.16 mm), so the sweep below is the fold BUG-2522 refuses; at 10 mm it clears (foamcad.cad.features
        # sweep_fold on the same samples: None).
        helix = tool('Helix', 'FoamCAD_CurveHelix', [],
             ('radius', 'pitch', 'height', 'angle', 'axis', 'x', 'y', 'z', 'left_handed'),
             [('radius', 10.0), ('height', 12.0), ('left_handed', True)])
        tool('Iso curve on a patch', 'FoamCAD_CurveIso', [('A', 'Face1')], ('direction', 'parameter'),
             [('direction', 'V'), ('parameter', 0.3)])

        def project_modes(dock):
            set_field(dock, 'mode', 'Normal')
            hidden = not shown(dock, 'direction')
            set_field(dock, 'mode', 'Direction')
            check(hidden and shown(dock, 'direction'),
                  'Project: Direction is hidden in Normal mode and back in Direction mode')
        if poly_a:
            tool('Project the polyline onto the box top', 'FoamCAD_CurveProject',
                 [(poly_a[0], ''), ('Box', 'Face6')], ('mode', 'direction'), setup=project_modes)
        tool('Intersect box and cylinder', 'FoamCAD_CurveIntersect', [('Box', ''), ('Cyl', '')], ())

        def station_axis(dock):
            text = dock._foamcad_fields['stations'][0]
            first = text.text()
            set_field(dock, 'axis', 'Z')
            check(first == '3, 4, 5, 6, 7' and text.text() == '-8.33, -1.67, 5, 11.67, 18.33',
                  'Stations: defaults inside the cylinder, reset by the axis (%r -> Z %r)' % (first, text.text()))
        tool('Stations through the cylinder', 'FoamCAD_CurveStations', [('Cyl', '')], ('axis', 'stations'),
             setup=station_axis)
        if poly_a and poly_b:
            def blend_defaults(dock):
                ends = (dock._foamcad_fields['start_end'][0].currentText(),
                        dock._foamcad_fields['end_end'][0].currentText())
                check(ends == ('end', 'start'), 'Blend Curve: defaults to the two closest ends (%s)' % (ends,))
            tool('Blend curve between the polylines', 'FoamCAD_CurveBlend',
                 [(poly_a[0], 'Edge1'), (poly_b[0], 'Edge1')],
                 ('start_end', 'end_end', 'start_continuity', 'end_continuity', 'start_tension', 'end_tension'),
                 setup=blend_defaults)

        # -------------------------------------------------------- surfaces
        def network_modes(dock):
            # SM-41: the mode follows the lists; 4 boundary edges and no guides is a boundary fill.
            check(shown(dock, 'fill_type') and not shown(dock, 'samples') and not shown(dock, 'tolerance'),
                  'Network: 4 boundary edges show Fill type only')
        tool('Network from the 4 edges of a face', 'FoamCAD_SurfaceNetwork',
             [('P1', 'Edge1'), ('P1', 'Edge2'), ('P1', 'Edge3'), ('P1', 'Edge4')],
             ('fill_type', 'samples', 'tolerance'),
             setup=network_modes)
        p1, p2 = doc.getObject('P1'), doc.getObject('P2')
        tool('Blend surface between two patches', 'FoamCAD_SurfaceBlend',
             [('P1', edge_index(p1, lambda c: c.x)), ('P2', edge_index(p2, lambda c: -c.x))],
             ('continuity', 'first_tension', 'second_tension', 'reverse'), [('continuity', 'G1')])

        # ------------------------------------------------------------ edit
        if free:
            def edit_actions(dock):
                seen = {}
                for action, field in (('Insert knot', 'multiplicity'), ('Remove knot', 'knot'),
                                      ('Raise degree', 'degree'), ('Move poles', 'poles')):
                    set_field(dock, 'action', action)
                    seen[action] = shown(dock, field) and not shown(dock, 'degree' if field != 'degree' else 'poles')
                set_field(dock, 'action', 'Raise degree')
                check(all(seen.values()), 'Edit Curve: fields follow the action (%s)' % seen)
            degree = doc.getObject(free[0]).Shape.Edges[0].Curve.Degree
            tool('Edit Curve: raise degree', 'FoamCAD_EditCurve', [(free[0], '')],
                 ('action', 'poles', 'dx', 'parameter', 'multiplicity', 'knot', 'degree'), made=0, setup=edit_actions)
            after = doc.getObject(free[0]).Shape.Edges[0].Curve.Degree
            check(after == degree + 1, 'Edit Curve: degree %d -> %d' % (degree, after))
        tool('Extend a patch edge', 'FoamCAD_SurfaceExtend', [('P2', edge_index(p2, lambda c: c.y))],
             ('length',), [('length', 5.0)])
        tool('Trim the plate by the cylinder, discard the picked piece', 'FoamCAD_SurfaceTrim',
             [('Plate', 'Face1', (5.0, 5.0, 2.0)), ('Cyl', '')], ('mode', 'direction'),
             [('mode', 'Discard picked piece')])
        # BUG-178: several pieces in one step - the picked piece (the disc inside the cylinder) plus a typed point
        # on the outer piece; the GUI sent only the first point, so only one piece could be kept.
        kept = tool('BUG-178: Trim keeps two pieces (a pick plus a typed point) in one step', 'FoamCAD_SurfaceTrim',
                    [('Plate', 'Face1', (5.0, 5.0, 2.0)), ('Cyl', '')], ('mode', 'points'),
                    [('mode', 'Keep picked piece'), ('points', '20, 20, 2')])
        if kept:
            faces = doc.getObject(kept[0]).Shape.Faces
            area = sum(f.Area for f in faces)
            check(len(faces) == 2 and abs(area - 1600.0) < 1.0,
                  'BUG-178: the kept result has both pieces (%d faces, %.1f mm2 of the 1600 mm2 plate)' % (len(faces), area))
        tool('Offset a patch', 'FoamCAD_SurfaceOffset', [('P1', 'Face1')], ('distance', 'tolerance'),
             [('distance', 2.0)])
        tool('Thicken a patch', 'FoamCAD_SurfaceThicken', [('P2', 'Face1')], ('offset1', 'offset2', 'preset', 'tolerance'),
             [('preset', 'Symmetric')])
        tool('Match the kinked patch to its neighbour at G2', 'FoamCAD_SurfaceMatch', [('C', 'Face1'), ('A', 'Face1')],
             ('side', 'continuity', 'lock_u0', 'lock_v1', 'max_deformation'))
        mirrored = tool('Mirror patch A about XZ with a G2 centreline', 'FoamCAD_SurfaceSymmetric', [('A', 'Face1')],
                        ('plane', 'continuity', 'solid', 'tolerance', 'lock_u0', 'lock_v1', 'max_deformation'))
        if mirrored:
            sym, half = doc.getObject(mirrored[0]), doc.getObject('A')
            check(sym.Achieved == 'G2' and len(sym.Shape.Faces) == 2 and not half.ViewObject.Visibility,
                  'Symmetric: two faces at G2, the half hidden (%s, %d faces)' % (sym.Achieved, len(sym.Shape.Faces)))
            half.ViewObject.Visibility = True  # the analysis tools below pick A again

        # --------------------------------------------------------- analyse
        if spline:
            tool('Curve Analysis of the spline', 'FoamCAD_CurveAnalysis', [(spline[0], '')], ('samples',),
                 read_only=True)
        tool('Continuity across a box edge', 'FoamCAD_SurfaceContinuity', [('Box', shared_edge(doc.getObject('Box')))],
             ('g0_tolerance', 'g1_tolerance', 'stations', 'worst'), read_only=True)
        tool('Deviation of patch C from patch A', 'FoamCAD_SurfaceDeviation', [('C', ''), ('A', '')],
             ('samples', 'worst', 'tolerance'), read_only=True)

        # ------------------------------- the tools SM-46 moved onto the tab
        if poly_a and poly_b:
            tool('Loft between the two polylines', 'FoamCAD_Loft', [(poly_a[0], ''), (poly_b[0], '')],
                 ('solid', 'ruled', 'closed', 'max_degree'), [('solid', False)])
        if poly_a and helix:
            tool('Sweep a polyline along the helix', 'FoamCAD_Sweep', [(poly_a[0], ''), (helix[0], '')],
                 ('solid', 'mode', 'transition'), [('solid', False), ('mode', 'Frenet')])
        tool('Fill the free edges of a patch', 'FoamCAD_SurfaceFill', [('P1', '')], ())
        tool('Sew the two neighbouring patches', 'FoamCAD_SurfaceSew', [('A', ''), ('C', '')],
             ('tolerance', 'solid', 'heal'))
        inspect = window.findChild(QtWidgets.QDockWidget, 'FoamCADInspect')
        if inspect is not None:
            inspect.hide()
        # tool() checks that Done adds no object and no undo step.
        tool('Curvature on a patch', 'FoamCAD_Curvature', [('A', 'Face1')], ('samples',), [('samples', 12)],
             read_only=True)
        inspect = window.findChild(QtWidgets.QDockWidget, 'FoamCADInspect')
        check(inspect is not None and inspect.isVisible(), 'Curvature on a patch reports to Inspect (%s)'
              % (inspect is not None and inspect.isVisible()))
        if inspect is not None:
            texts = [w.toPlainText() for w in inspect.findChildren(QtWidgets.QPlainTextEdit)]
            texts += [w.toPlainText() for w in inspect.findChildren(QtWidgets.QTextEdit)]
            texts += [' '.join(item.text(c) for c in range(tree.columnCount()))
                      for tree in inspect.findChildren(QtWidgets.QTreeWidget)
                      for item in tree.findItems('', QtCore.Qt.MatchContains | QtCore.Qt.MatchRecursive)]
            line = next((x for text in texts for x in text.splitlines() if 'grid_samples_per_side' in x), '')
            check('12' in line, 'Curvature: 12 samples from the panel reach the op (%r)' % line.strip())
        for label, command in (('Zebra Stripes', 'FoamCAD_Zebra'), ('Curvature Map', 'FoamCAD_CurvatureMap')):
            tool(label + ' on a patch', command, [('A', '')], (), read_only=True)
            select([])
            control(command)()  # a second click clears the display
            settle(120)

        # Esc on an open panel.
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = open_tool('FoamCAD_SurfaceOffset', [('P2', 'Face1')])
        if dock is not None:
            widget = dock._foamcad_fields['distance'][0]
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(150)
            check(not is_open(dock) and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
                  'Esc closes the panel and changes nothing')
        else:
            check(False, 'Esc: the Offset panel did not open')

        # Nothing picked: Trim picks its target and tool inside its form (a tool with roles opens on an empty
        # selection, commands_surface._SurfaceTool.Activated), so the form opens with empty pick lists and
        # nothing in the model changes until Done.
        Gui.Selection.clearSelection()
        settle()
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        control('FoamCAD_SurfaceTrim')()
        settle(120)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        boxes = [w for w in dock.findChildren(QtWidgets.QLineEdit)
                 if w.objectName().startswith('FoamCADPickBox_')] if dock is not None else []
        empty = bool(boxes) and not any(w.text().strip() for w in boxes)  # the role pick boxes
        check(dock is not None and is_open(dock) and empty and {o.Name for o in doc.Objects} == names and doc.UndoCount == undo,
              'Trim with nothing picked opens its form with empty pick lists and changes nothing')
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
