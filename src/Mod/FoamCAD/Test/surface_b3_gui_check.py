# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3 (SF-3, SF-5, SF-6): the new Surface-tab tools driven through the live GUI on their default panel values.

Run with ``Distribution/gui_evidence.py --script Test/surface_b3_gui_check.py``.

On a throwaway document the check clicks each B3 ribbon button on a real selection and checks that the options
panel opens with its fields and defaults, that Done (Enter) commits exactly one undo step and a valid result, and
that closing the panel (Esc) adds nothing:

- Boundary Surface (four edges, G0), Ruled Surface, Planar Surface, Surface from Profile (extrude),
- Untrim (holes), Delete Face and Patch (auto), Rebuild, Convert to NURBS, Flip / Unify Normals;
- the extended Extend (mode, until, point, whole boundary), Trim (mutual), Offset (per-face distances) and
  Edit Surface (knot, tolerance) panels expose their new options.
"""
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtGui, QtTest, QtWidgets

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


def face_at(obj, point):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if f.distToShape(Part.Vertex(V(*point)))[0] < 1e-6:
            return 'Face%d' % i
    raise AssertionError('no face at %r' % (point,))


def run():
    doc = App.newDocument('SurfaceB3Gui')
    window = Gui.getMainWindow()
    settle()

    # ---- fixtures
    for name, a, b in (('Q1', (0, 0, 0), (10, 0, 0)), ('Q2', (10, 0, 0), (10, 10, 2)),
                       ('Q3', (10, 10, 2), (0, 10, 0)), ('Q4', (0, 10, 0), (0, 0, 0))):
        feature(doc, name, line(a, b))
    feature(doc, 'R1', line((0, 30, 0), (10, 30, 0)))
    feature(doc, 'R2', line((0, 40, 5), (10, 40, 5)))
    feature(doc, 'Flat', Part.Face(Part.makePolygon([V(20, 0, 0), V(30, 0, 0), V(30, 10, 0), V(20, 10, 0),
                                                     V(20, 0, 0)])))
    flat = doc.getObject('Flat')
    feature(doc, 'Poly', Part.makePolygon([V(40, 0, 0), V(50, 0, 0), V(50, 10, 0), V(40, 10, 0), V(40, 0, 0)]))
    curve = Part.BSplineCurve()
    curve.buildFromPoles([V(60, 0, 0), V(63, 3, 0), V(66, -3, 0), V(70, 0, 0)])
    feature(doc, 'Prof', curve.toShape())
    outer = Part.makePolygon([V(0, 60, 0), V(20, 60, 0), V(20, 80, 0), V(0, 80, 0), V(0, 60, 0)])
    inner = Part.makePolygon([V(8, 68, 0), V(12, 68, 0), V(12, 72, 0), V(8, 72, 0), V(8, 68, 0)])
    feature(doc, 'Holey', Part.Face([outer, inner]))
    sheet = Part.Compound([Part.makePlane(10, 10, V(40 + 10 * i, 60 + 10 * j, 0)) for i in range(3)
                           for j in range(3)])
    sheet.sewShape(1e-6)
    feature(doc, 'Sheet', sheet)
    surf = Part.BSplineSurface()
    surf.buildFromPolesMultsKnots([[V(80 + 4 * i, 4 * j, ((i * j) % 3) * 0.7) for j in range(5)] for i in range(5)],
                                  [5, 5], [5, 5], [0.0, 1.0], [0.0, 1.0], False, False, 4, 4)
    feature(doc, 'Patch', surf.toShape())
    patch = doc.getObject('Patch')
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'B3 fixtures')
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
        for name, sub in picks:
            Gui.Selection.addSelection(doc.Name, name, sub)
        settle()
        fire = control(command)
        check(fire is not None, '%s has a Surface-tab control' % command)
        if fire is None:
            return None
        fire()
        settle(150)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def value(dock, name):
        widget = dock._foamcad_fields[name][0]
        for getter in ('value', 'currentText', 'text', 'isChecked'):
            if hasattr(widget, getter):
                return getattr(widget, getter)()
        return None

    def done(dock, label, shape_check=None):
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock._foamcad_apply_button.click()
        waited = 0  # BUG-3181: the commit runs in the background; wait for it, not a fixed 400 ms
        while doc.UndoCount == undo and waited < 20000:
            settle(100)
            waited += 100
        settle(300)
        new = [o.Name for o in doc.Objects if o.Name not in names]
        try:  # D9 (C14): after Done the tool stays open and armed for the next pick, as Pull does
            still = dock.isVisible()
        except RuntimeError:
            still = False
        check(bool(new) and doc.UndoCount == undo + 1,
              '%s: Done commits one undo step (new %s, undo %d -> %d, tool still open %s)'
              % (label, new, undo, doc.UndoCount, still))
        if still:
            close_adds_nothing(dock, label + ' after Done')
        for name in new:
            shape = doc.getObject(name).Shape
            check(not shape.isNull() and shape.isValid() and (shape.Faces or shape.Edges),
                  '%s: %s is a valid shape (%d faces, area %.4g)' % (label, name, len(shape.Faces), shape.Area))
            if shape_check:
                check(shape_check(shape), '%s: %s has the expected shape' % (label, name))
        return new

    def close_adds_nothing(dock, label):
        before = {o.Name for o in doc.Objects}
        undo = doc.UndoCount
        dock._foamcad_close()
        settle(200)
        check({o.Name for o in doc.Objects} == before and doc.UndoCount == undo,
              '%s: closing (Esc) adds nothing' % label)

    def fields_of(dock, expected, label):
        have = set(dock._foamcad_fields)
        check(set(expected) <= have, '%s: the panel offers %s (has %s)' % (label, sorted(expected), sorted(have)))

    try:
        from foamcad.facade.preview import GEOMETRY_COMMANDS
        ops = ('CAD.SURFACE.BOUNDARY', 'CAD.SURFACE.RULED', 'CAD.SURFACE.PLANAR', 'CAD.SURFACE.PROFILE',
               'CAD.SURFACE.UNTRIM', 'CAD.SURFACE.DELETE_FACE', 'CAD.SURFACE.REBUILD', 'CAD.SURFACE.TO_NURBS',
               'CAD.SURFACE.ORIENT')
        check(all(o in GEOMETRY_COMMANDS for o in ops), 'every B3 op is admitted to live preview')

        # -- Boundary (default G0 on all four edges)
        quad = [('Q1', 'Edge1'), ('Q2', 'Edge1'), ('Q3', 'Edge1'), ('Q4', 'Edge1')]
        dock = open_tool('FoamCAD_SurfaceBoundary', quad)
        check(dock is not None, 'Boundary: the panel opens')
        if dock is not None:
            fields_of(dock, ('c1', 'c2', 'c3', 'c4', 'scale', 'supports', 'poles', 'tolerance', 'angle_tolerance'),
                      'Boundary')
            check(all(value(dock, 'c%d' % i) == 'G0' for i in range(1, 5)), 'Boundary: every edge defaults to G0')
            close_adds_nothing(dock, 'Boundary')
        dock = open_tool('FoamCAD_SurfaceBoundary', quad)
        if dock is not None:
            done(dock, 'Boundary', lambda s: s.Area > 90.0)

        # -- Ruled
        dock = open_tool('FoamCAD_SurfaceRuled', [('R1', 'Edge1'), ('R2', 'Edge1')])
        check(dock is not None, 'Ruled: the panel opens')
        if dock is not None:
            fields_of(dock, ('align',), 'Ruled')
            done(dock, 'Ruled', lambda s: abs(s.Area - 10 * (100 + 25) ** 0.5) < 0.5)

        # -- Planar
        dock = open_tool('FoamCAD_SurfacePlanar', [('Poly', 'Edge%d' % i) for i in range(1, 5)])
        check(dock is not None, 'Planar: the panel opens')
        if dock is not None:
            fields_of(dock, ('tolerance',), 'Planar')
            done(dock, 'Planar', lambda s: abs(s.Area - 100.0) < 0.01)

        # -- From Profile (extrude along the normal by 10)
        dock = open_tool('FoamCAD_SurfaceProfile', [('Prof', 'Edge1')])
        check(dock is not None, 'Profile: the panel opens')
        if dock is not None:
            fields_of(dock, ('kind', 'length', 'direction', 'axis', 'angle', 'symmetric', 'frenet'), 'Profile')
            check(value(dock, 'kind') == 'Extrude', 'Profile: Kind defaults to Extrude')
            done(dock, 'Profile', lambda s: s.Area > 90.0)

        # -- Untrim (holes)
        dock = open_tool('FoamCAD_SurfaceUntrim', [('Holey', 'Face1')])
        check(dock is not None, 'Untrim: the panel opens')
        if dock is not None:
            fields_of(dock, ('mode',), 'Untrim')
            check(value(dock, 'mode').startswith('Holes'),
                  'Untrim: a plane (no finite natural boundary) defaults to removing its holes (%s)' % value(dock, 'mode'))
            done(dock, 'Untrim', lambda s: abs(s.Area - 400.0) < 0.01)

        # -- Delete Face and Patch (auto): the centre face of the sheet
        dock = open_tool('FoamCAD_SurfaceDeleteFace', [('Sheet', face_at(doc.getObject('Sheet'), (55, 75, 0)))])
        check(dock is not None, 'Delete Face: the panel opens')
        if dock is not None:
            fields_of(dock, ('patch', 'continuity', 'poles', 'tolerance'), 'Delete Face')
            done(dock, 'Delete Face', lambda s: abs(s.Area - 900.0) < 1.0)

        # -- Rebuild
        dock = open_tool('FoamCAD_SurfaceRebuild', [('Patch', 'Face1')])
        check(dock is not None, 'Rebuild: the panel opens')
        if dock is not None:
            fields_of(dock, ('u_poles', 'v_poles', 'u_degree', 'v_degree', 'tolerance'), 'Rebuild')
            check(value(dock, 'u_poles') == 5 and value(dock, 'u_degree') == 4,
                  'Rebuild: the panel starts from the face (%s poles, degree %s)'
                  % (value(dock, 'u_poles'), value(dock, 'u_degree')))
            done(dock, 'Rebuild')

        # -- Convert to NURBS and Flip
        dock = open_tool('FoamCAD_SurfaceToNurbs', [('Flat', 'Face1')])
        check(dock is not None, 'Convert to NURBS: the panel opens')
        if dock is not None:
            done(dock, 'Convert to NURBS', lambda s: 'BSpline' in s.Faces[0].Surface.TypeId or
                    'Bezier' in s.Faces[0].Surface.TypeId)
        dock = open_tool('FoamCAD_SurfaceOrient', [('Flat', 'Face1')])
        check(dock is not None, 'Flip / Unify: the panel opens')
        if dock is not None:
            fields_of(dock, ('action',), 'Flip / Unify')
            before = flat.Shape.Faces[0].normalAt(0, 0)
            new = done(dock, 'Flip / Unify')
            if new:
                after = doc.getObject(new[0]).Shape.Faces[0].normalAt(0, 0)
                check(before.dot(after) < -0.99, 'Flip: the normal is reversed (%s -> %s)' % (before, after))

        # -- extended panels
        dock = open_tool('FoamCAD_SurfaceExtend', [('Flat', 'Edge1')])
        check(dock is not None, 'Extend: the panel opens')
        if dock is not None:
            fields_of(dock, ('length', 'mode', 'until', 'to_point', 'whole_boundary'), 'Extend')
            check(value(dock, 'mode') == 'Natural' and value(dock, 'until') == 'Length',
                  'Extend: defaults are Natural, by Length')
            close_adds_nothing(dock, 'Extend')
        dock = open_tool('FoamCAD_SurfaceOffset', [('Flat', 'Face1')])
        check(dock is not None, 'Offset: the panel opens')
        if dock is not None:
            fields_of(dock, ('distance', 'face_distances'), 'Offset')
            close_adds_nothing(dock, 'Offset')
        dock = open_tool('FoamCAD_EditSurface', [('Patch', 'Face1')])
        check(dock is not None, 'Edit Surface: the panel opens')
        if dock is not None:
            fields_of(dock, ('action', 'knot', 'tolerance', 'u_degree', 'v_degree'), 'Edit Surface')
            actions = [dock._foamcad_fields['action'][0].itemText(i)
                       for i in range(dock._foamcad_fields['action'][0].count())]
            check('Remove knot' in actions and 'Reduce degree' in actions,
                  'Edit Surface: lists Remove knot and Reduce degree (%s)' % actions)
            close_adds_nothing(dock, 'Edit Surface')
        dock = open_tool('FoamCAD_SurfaceTrim', [('Flat', 'Face1'), ('Patch', 'Face1')])
        check(dock is not None, 'Trim: the panel opens')
        if dock is not None:
            fields_of(dock, ('mutual',), 'Trim')
            close_adds_nothing(dock, 'Trim')
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
