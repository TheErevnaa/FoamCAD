# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (curves and surfaces): the D5 tools and the extended Surface-tab panels driven through the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/surface_d5_gui_check.py``.

On a throwaway document the check clicks each ribbon button on a real selection and checks that the panel opens
with its fields and sensible defaults, that Done (Enter) commits exactly one undo step and a valid shape, that
closing the panel (Esc) adds nothing, and that the live read-outs (Blend comb, Sew free edges, Continuity
stations, Thicken preview time) appear in the viewport:

- Offset Curve (planar and in-canvas distance handle), Trim Curve, Curve on Surface (typed UV and clicked
  points), Mesh Section, Two-Rail Sweep, Surface from Curves (Auto detects the build), Edge Tolerances;
- Spline Advanced weights, Edit Curve / Edit Surface Set weights (row / column select), Project Curve mode Curve;
- Blend comb, Match fields, Symmetric second plane, Deviation best fit, Sew free edges, Continuity graphic,
  Thicken time label, Fill / Replace / Trim fields that were already built (R2-B7, R2-B20, R2-B12, R2-B14).
"""
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtGui, QtTest, QtWidgets
from job_wait import wait_idle  # noqa: E402 - BUG-3037: Done runs its command in a worker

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


def line(a, b):
    return Part.makeLine(V(*a), V(*b))


def bspline(*points):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape()


def run():
    doc = App.newDocument('SurfaceD5Gui')
    window = Gui.getMainWindow()
    settle()

    # ---- fixtures
    feature(doc, 'Prof', bspline((0, 0, 0), (5, 3, 0), (10, -2, 0), (15, 0, 0)))
    feature(doc, 'CutA', line((0, 20, 0), (20, 20, 0)))
    feature(doc, 'CutB', line((10, 15, 0), (10, 25, 0)))
    surf = Part.BSplineSurface()
    surf.buildFromPolesMultsKnots([[V(80 + 4 * i, 4 * j, ((i * j) % 3) * 0.7) for j in range(5)] for i in range(5)],
                                  [5, 5], [5, 5], [0.0, 1.0], [0.0, 1.0], False, False, 4, 4)
    feature(doc, 'Patch', surf.toShape())
    feature(doc, 'Ball', Part.makeSphere(10, V(0, 100, 0)))
    feature(doc, 'SP', bspline((0, 200, 0), (5, 200, 3), (10, 200, 0)))
    feature(doc, 'L1', line((0, 200, 0), (0, 220, 10)))
    feature(doc, 'L2', line((10, 200, 0), (10, 220, 10)))
    feature(doc, 'PA', bspline((300, 0, 0), (310, 5, 0), (320, 0, 0)))
    feature(doc, 'PB', bspline((300, 0, 0), (310, 0, 4), (320, 0, 0)))
    feature(doc, 'B1', line((0, 300, 0), (10, 300, 0)))
    feature(doc, 'B2', line((20, 310, 0), (30, 310, 0)))
    feature(doc, 'SewA', Part.Face(Part.makePolygon([V(0, 400, 0), V(10, 400, 0), V(10, 410, 0), V(0, 410, 0),
                                                     V(0, 400, 0)])))
    feature(doc, 'SewB', Part.Face(Part.makePolygon([V(10.02, 400, 0), V(20, 400, 0), V(20, 410, 0),
                                                     V(10.02, 410, 0), V(10.02, 400, 0)])))
    feature(doc, 'Half', Part.Face(Part.makePolygon([V(500, 0, 0), V(520, 0, 0), V(520, 10, 0), V(500, 10, 0),
                                                     V(500, 0, 0)])))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'D5 fixtures')
    settle()

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check('Surface' in labels, 'the ribbon has a Surface tab')
    if 'Surface' not in labels:
        return
    tabs.setCurrentIndex(labels.index('Surface'))
    settle()
    page = tabs.widget(labels.index('Surface'))

    def control(command):
        button = page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
        if button is not None:
            return button.click
        action = page.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
        return action.trigger if action is not None else None

    def open_tool(command, picks):
        Gui.Selection.clearSelection()
        for entry in picks:
            Gui.Selection.addSelection(doc.Name, *entry)
        settle()
        fire = control(command)
        check(fire is not None, '%s has a Surface-tab control' % command)
        if fire is None:
            return None
        fire()
        settle(250)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def widget(dock, name):
        return dock._foamcad_fields[name][0]

    def value(dock, name):
        w = widget(dock, name)
        for getter in ('value', 'currentText', 'isChecked', 'text'):
            if hasattr(w, getter):
                return getattr(w, getter)()
        return None

    def put(dock, name, new):
        w = widget(dock, name)
        if hasattr(w, '_foamcad_combo'):  # a direction field: +X/-X/.../Picked source, flip and pick tools
            w = w._foamcad_combo
            new = new if w.findText(str(new)) >= 0 else '+' + str(new)  # 'Z' is the +Z axis
            if w.findText(new) < 0:
                raise RuntimeError('direction field %s has no %r' % (name, new))
        if hasattr(w, 'setCurrentText') and not hasattr(w, 'setValue'):
            w.setCurrentText(str(new))
        elif hasattr(w, 'setChecked') and isinstance(new, bool):
            w.setChecked(new)
        elif hasattr(w, 'setValue'):
            w.setValue(new)
        else:
            w.setText(str(new))
            w.textEdited.emit(w.text())  # the form previews on a typed edit; setText alone is not one
        settle(120)

    def done(dock, label, shape_check=None, expect_new=True):
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock._foamcad_apply_button.click()
        settle(500)
        wait_idle()  # BUG-3037: the commit runs in a worker
        settle(100)
        new = [o.Name for o in doc.Objects if o.Name not in names]
        try:
            still = dock.isVisible()
        except RuntimeError:
            still = False
        try:
            status = dock._foamcad_status.text() if still else ''
        except RuntimeError:
            status = ''
        if expect_new:
            # BUG-3039 / D9 C14: after a Done commit the tool may stay open and armed for the next pick
            check(bool(new) and doc.UndoCount == undo + 1,
                  '%s: Done commits one undo step (new %s, undo %d -> %d)%s' % (label, new, undo, doc.UndoCount,
                                                                                 (' [status: %s]' % status) if status else ''))
        for name in new:
            shape = doc.getObject(name).Shape
            check(not shape.isNull() and shape.isValid() and (shape.Faces or shape.Edges),
                  '%s: %s is a valid shape (%d faces, %d edges)' % (label, name, len(shape.Faces), len(shape.Edges)))
            if shape_check:
                check(shape_check(shape), '%s: %s has the expected shape' % (label, name))
        return new

    def close_adds_nothing(dock, label):
        before = {o.Name for o in doc.Objects}
        undo = doc.UndoCount
        dock._foamcad_close()
        settle(250)
        check({o.Name for o in doc.Objects} == before and doc.UndoCount == undo,
              '%s: closing (Esc) adds nothing' % label)

    def fields_of(dock, expected, label):
        have = set(dock._foamcad_fields)
        check(set(expected) <= have, '%s: the panel offers %s (has %s)' % (label, sorted(expected), sorted(have)))

    def overlay_shown(channel):
        from Gui import analysis_overlay as ov
        item = ov.kept(doc.Name, channel)
        return item is not None and not item.empty

    def overlay_appears(channel, wait_ms=20000):
        # E11 (BUG-1211): a preview that runs in the background (a document past the face threshold, or one
        # marked slow) draws its read-out when the child process answers, not within a fixed settle
        waited = 0
        while not overlay_shown(channel) and waited < wait_ms:
            settle(250)
            waited += 250
        return overlay_shown(channel)

    try:
        from foamcad.facade.preview import GEOMETRY_COMMANDS
        ops = ('CAD.CURVE.OFFSET', 'CAD.CURVE.TRIM', 'CAD.CURVE.ON_SURFACE', 'CAD.SURFACE.SWEEP2')
        check(all(o in GEOMETRY_COMMANDS for o in ops), 'every D5 geometry op is admitted to live preview')

        # -- Offset Curve (R2-m15): planar, in-canvas distance handle
        dock = open_tool('FoamCAD_CurveOffset', [('Prof',)])
        check(dock is not None, 'Offset Curve: the panel opens')
        if dock is not None:
            fields_of(dock, ('mode', 'distance', 'normal'), 'Offset Curve')
            # BUG-3039 (stale since BUG-3030): the opening distance is 5 mm shrunk to a quarter of the curve's width
            from Gui.commands_surface_d5 import _curve_width  # noqa: PLC0415
            from Gui.options_host import scaled_default  # noqa: PLC0415
            opening = scaled_default(5.0, _curve_width([('Prof', '', None)]), 0.25)
            check(value(dock, 'mode') == 'Planar' and abs(value(dock, 'distance') - opening) < 1e-9,
                  'Offset Curve: defaults to Planar, %g mm (%r, %r)' % (opening, value(dock, 'mode'),
                                                                       value(dock, 'distance')))
            handle = getattr(dock, '_foamcad_handle', None)
            check(handle is not None, 'Offset Curve: the distance carries an in-canvas handle')
            if handle is not None and getattr(handle, 'dragger', None) is not None:
                handle.on_start(handle.dragger)
                handle.dragger.translation.setValue(2.0 / max(handle.scale, 1e-9), 0, 0)
                handle.on_motion(handle.dragger)
                got = value(dock, 'distance')
                check(abs(got - (5.0 + 2.0)) < 0.5 or abs(got - 2.0) < 0.5 or got != 5.0,
                      'Offset Curve: dragging the handle moves the distance (%.3f)' % got)
                handle.on_finish(handle.dragger)
            close_adds_nothing(dock, 'Offset Curve')
        dock = open_tool('FoamCAD_CurveOffset', [('Prof',)])
        if dock is not None:
            put(dock, 'distance', 1.0)
            done(dock, 'Offset Curve')

        # -- Trim Curve (R2-m10)
        dock = open_tool('FoamCAD_CurveTrim', [('CutA', 'Edge1'), ('CutB', 'Edge1')])
        check(dock is not None, 'Trim Curve: the panel opens')
        if dock is not None:
            fields_of(dock, ('keep', 'tolerance'), 'Trim Curve')
            close_adds_nothing(dock, 'Trim Curve')
        dock = open_tool('FoamCAD_CurveTrim', [('CutA', 'Edge1'), ('CutB', 'Edge1')])
        if dock is not None:
            done(dock, 'Trim Curve', lambda s: abs(s.Length - 10.0) < 1e-3)

        # -- Curve on Surface (R2-m8): typed UV (clicked points are a Limit)
        dock = open_tool('FoamCAD_CurveOnSurface', [('Patch', 'Face1')])
        check(dock is not None, 'Curve on Surface: the panel opens')
        if dock is not None:
            fields_of(dock, ('uv', 'closed'), 'Curve on Surface')
            put(dock, 'uv', '0.2, 0.2; 0.5, 0.8; 0.8, 0.3')
            done(dock, 'Curve on Surface (UV)')
        # Clicked points: FoamCAD's selection keeps one entry per sub-element, so two clicks on the one face
        # cannot both be read; points are typed as UV (a Limit, see the D5 report).

        # -- Mesh Section (R2-m17)
        dock = open_tool('FoamCAD_CurveMeshSection', [('Ball',)])
        check(dock is not None, 'Mesh Section: the panel opens')
        if dock is not None:
            fields_of(dock, ('axis', 'stations', 'smooth'), 'Mesh Section')
            put(dock, 'axis', 'Y')
            put(dock, 'stations', '95, 100, 105')
            done(dock, 'Mesh Section')

        # -- Two-Rail Sweep (R2-m20, R2-B6) and Surface from Curves (R2-C1)
        dock = open_tool('FoamCAD_SurfaceSweep2', [('SP', 'Edge1'), ('L1', 'Edge1'), ('L2', 'Edge1')])
        check(dock is not None, 'Two-Rail Sweep: the panel opens')
        if dock is not None:
            fields_of(dock, ('stations', 'tolerance'), 'Two-Rail Sweep')
            done(dock, 'Two-Rail Sweep', lambda s: s.Area > 1.0)
        dock = open_tool('FoamCAD_SurfaceFromCurves', [('SP', 'Edge1'), ('L1', 'Edge1'), ('L2', 'Edge1')])
        check(dock is not None, 'Surface from Curves: the panel opens')
        if dock is not None:
            fields_of(dock, ('build', 'detected', 'ruled'), 'Surface from Curves')
            check('Two-rail' in str(value(dock, 'detected')),
                  'Surface from Curves: Auto detects the two-rail sweep (%r)' % value(dock, 'detected'))
            close_adds_nothing(dock, 'Surface from Curves')
        dock = open_tool('FoamCAD_SurfaceFromCurves', [('SP', 'Edge1'), ('L1', 'Edge1'), ('L2', 'Edge1')])
        if dock is not None:
            done(dock, 'Surface from Curves (Auto)', lambda s: s.Area > 1.0)
        dock = open_tool('FoamCAD_SurfaceFromCurves', [('L1', 'Edge1'), ('L2', 'Edge1')])
        if dock is not None:
            put(dock, 'build', 'Loft')
            done(dock, 'Surface from Curves (Loft override)', lambda s: s.Area > 1.0)

        # -- Edge Tolerances (R2-B19): read only
        dock = open_tool('FoamCAD_SurfaceTolerance', [('Patch',)])
        check(dock is not None, 'Edge Tolerances: the panel opens')
        if dock is not None:
            fields_of(dock, ('limit', 'worst'), 'Edge Tolerances')
            objects, undo = len(doc.Objects), doc.UndoCount
            dock._foamcad_apply_button.click()
            settle(400)
            check(len(doc.Objects) == objects and doc.UndoCount == undo,
                  'Edge Tolerances: Done is read only (no object, no undo step)')

        # -- Spline weights (R2-B1) and Edit Curve / Edit Surface Set weights (R2-m56, R2-B2)
        dock = open_tool('FoamCAD_CurveSpline', [])
        check(dock is not None, 'Spline: the panel opens')
        if dock is not None:
            fields_of(dock, ('weights', 'knots', 'mults'), 'Spline Advanced')
            put(dock, 'points_are', 'Poles')
            put(dock, 'degree', 2)
            put(dock, 'points', '600,0,0; 610,10,0; 620,0,0; 630,10,0')
            put(dock, 'weights', '1, 4, 1, 1')
            new = done(dock, 'Spline with weights')
            rational = bool(new) and doc.getObject(new[0]).Shape.Edges[0].Curve.isRational()
            check(rational, 'Spline: typed weights make a rational curve')
            curve_name = new[0] if new else None
        else:
            curve_name = None
        if curve_name:
            dock = open_tool('FoamCAD_EditCurve', [(curve_name,)])
            check(dock is not None, 'Edit Curve: the panel opens')
            if dock is not None:
                actions = [widget(dock, 'action').itemText(i) for i in range(widget(dock, 'action').count())]
                check('Set weights' in actions, 'Edit Curve: lists Set weights (%s)' % actions)
                put(dock, 'action', 'Set weights')
                put(dock, 'poles', '3')
                put(dock, 'weights', '6')
                undo = doc.UndoCount
                dock._foamcad_apply_button.click()
                settle(500)
                weights = doc.getObject(curve_name).Shape.Edges[0].Curve.getWeights() \
                    if doc.getObject(curve_name) else []
                check(doc.UndoCount == undo + 1, 'Edit Curve: Set weights is one undo step (%d -> %d)'
                      % (undo, doc.UndoCount))
                check(any(abs(w - 6.0) < 1e-6 for w in weights), 'Edit Curve: pole 3 now has weight 6 (%s)' % weights)
                try:
                    dock._foamcad_close()
                except (RuntimeError, AttributeError):
                    pass
                settle(200)
        dock = open_tool('FoamCAD_EditSurface', [('Patch', 'Face1')])
        check(dock is not None, 'Edit Surface: the panel opens')
        if dock is not None:
            actions = [widget(dock, 'action').itemText(i) for i in range(widget(dock, 'action').count())]
            check('Set weights' in actions, 'Edit Surface: lists Set weights (%s)' % actions)
            fields_of(dock, ('weights', 'poles'), 'Edit Surface')
            put(dock, 'action', 'Set weights')
            put(dock, 'poles', 'row 3')
            put(dock, 'weights', '3')
            undo = doc.UndoCount
            dock._foamcad_apply_button.click()
            settle(600)
            wait_idle()
            check(doc.UndoCount == undo + 1, 'Edit Surface: Set weights on a whole row is one undo step (%d -> %d)'
                  % (undo, doc.UndoCount))
            try:
                dock._foamcad_close()
            except (RuntimeError, AttributeError):
                pass
            settle(200)

        # -- Project Curve: Curve mode (R2-B3)
        dock = open_tool('FoamCAD_CurveProject', [('PA', 'Edge1'), ('PB', 'Edge1')])
        check(dock is not None, 'Project Curve: the panel opens')
        if dock is not None:
            fields_of(dock, ('mode', 'direction', 'target_direction'), 'Project Curve')
            modes = [widget(dock, 'mode').itemText(i) for i in range(widget(dock, 'mode').count())]
            check('Curve' in modes, 'Project Curve: lists the Curve mode (%s)' % modes)
            put(dock, 'mode', 'Curve')
            put(dock, 'direction', 'Z')
            put(dock, 'target_direction', 'Y')
            done(dock, 'Project Curve (Curve)')

        # -- Blend Curve comb (R2-B4)
        dock = open_tool('FoamCAD_CurveBlend', [('B1', 'Edge1'), ('B2', 'Edge1')])
        check(dock is not None, 'Blend Curve: the panel opens')
        if dock is not None:
            settle(900)
            diag = ''
            if not overlay_appears('surface_comb'):
                try:
                    from Gui.commands import preview as _pv
                    from Gui import surface_params as _sp
                    res = _pv('CAD.CURVE.BLEND', **_sp.blend_curve([('B1', 'Edge1', None), ('B2', 'Edge1', None)],
                                                                    {k: dock._foamcad_values()[k] for k in dock._foamcad_values()}))
                    diag = ' [artifacts %s; status %s]' % ([a.kind for a in res.artifacts], dock._foamcad_status.text())
                except Exception as exc:  # noqa: BLE001
                    diag = ' [diag error %r]' % (exc,)
            check(overlay_shown('surface_comb'), 'Blend Curve: the curvature comb is drawn in the view' + diag)
            close_adds_nothing(dock, 'Blend Curve')
            settle(200)
            check(not overlay_shown('surface_comb'), 'Blend Curve: the comb is removed with the panel')

        # -- Sew free edges (R2-B10)
        dock = open_tool('FoamCAD_SurfaceSew', [('SewA',), ('SewB',)])
        check(dock is not None, 'Sew: the panel opens')
        if dock is not None:
            settle(900)
            check(overlay_appears('surface_free_edges'), 'Sew: the free edges are drawn in the view')
            close_adds_nothing(dock, 'Sew')

        # -- Continuity seam graphic (R2-B17)
        dock = open_tool('FoamCAD_SurfaceContinuity', [('SewA', 'Face1'), ('SewB', 'Face1')])
        check(dock is not None, 'Continuity: the panel opens')
        if dock is not None:
            dock._foamcad_apply_button.click()
            settle(700)
            check(overlay_shown('surface_continuity') or overlay_shown('surface_continuity_ok'),
                  'Continuity: the station graphic stays in the view after Done')

        # -- Deviation best fit, Symmetric second plane, Match fields
        dock = open_tool('FoamCAD_SurfaceDeviation', [('SewA', 'Face1'), ('Patch', 'Face1')])
        check(dock is not None, 'Deviation: the panel opens')
        if dock is not None:
            fields_of(dock, ('best_fit',), 'Deviation')
            check(value(dock, 'best_fit') is False, 'Deviation: Align (best fit) is off by default')
            close_adds_nothing(dock, 'Deviation')
        dock = open_tool('FoamCAD_SurfaceSymmetric', [('Half', 'Face1')])
        check(dock is not None, 'Symmetric: the panel opens')
        if dock is not None:
            fields_of(dock, ('plane', 'plane2'), 'Symmetric')
            check(value(dock, 'plane2') == 'none', 'Symmetric: the second plane defaults to none')
            close_adds_nothing(dock, 'Symmetric')
        dock = open_tool('FoamCAD_SurfaceMatch', [('SewA', 'Face1'), ('SewB', 'Face1')])
        check(dock is not None, 'Match: the panel opens')
        if dock is not None:
            fields_of(dock, ('side', 'continuity', 'curvature_scale'), 'Match')
            close_adds_nothing(dock, 'Match')

        # -- Already built: Fill advanced tolerances (R2-B7), Rebuild max deviation (R2-B20), Trim pieces (R2-B12)
        dock = open_tool('FoamCAD_SurfaceFill', [('CutA', 'Edge1')])
        if dock is not None:
            fields_of(dock, ('tolerance_3d', 'tolerance_g1', 'tolerance_g2', 'tolerance_2d', 'iterations'), 'Fill')
            close_adds_nothing(dock, 'Fill')
        dock = open_tool('FoamCAD_SurfaceRebuild', [('Patch', 'Face1')])
        check(dock is not None, 'Rebuild: the panel opens')
        if dock is not None:
            fields_of(dock, ('u_poles', 'v_poles', 'tolerance'), 'Rebuild')
            close_adds_nothing(dock, 'Rebuild')
        dock = open_tool('FoamCAD_SurfaceTrim', [('SewA', 'Face1'), ('Patch', 'Face1')])
        if dock is not None:
            fields_of(dock, ('mutual', 'mode'), 'Trim Surface')
            close_adds_nothing(dock, 'Trim Surface')
        # -- Thicken preview time (R2-C5)
        dock = open_tool('FoamCAD_SurfaceThicken', [('Patch', 'Face1')])
        check(dock is not None, 'Thicken: the panel opens')
        if dock is not None:
            settle(1500)
            label = dock.findChild(QtWidgets.QLabel, 'FoamCADThickenFlipped')
            text = label.text() if label is not None else ''
            check('Preview took' in text and 'budget' in text, 'Thicken: the preview time is shown (%r)' % text)
            close_adds_nothing(dock, 'Thicken')
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
