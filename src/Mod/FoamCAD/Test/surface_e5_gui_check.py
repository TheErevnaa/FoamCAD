# SPDX-License-Identifier: LGPL-2.1-or-later
"""E5 (surfaces): the E5 register rows driven through the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/surface_e5_gui_check.py``.

On a throwaway document, from the Surface-tab buttons and real selections:

- BUG-1060 Curve on Surface pick session: real mouse clicks on the face (sent to the 3D view's viewport) fill
  the UV list one point per click without changing the selection; Done commits one undo step and the curve
  passes through the clicked points;
- BUG-1063 Edge Tolerances: the Inspect dock shows the measured gaps and the open seam of an unsewn pair;
- BUG-944 Bend / Twist / Lattice: two joined faces bent from the panel come back as one sewn shell;
- BUG-933 Offset Surface: per-face distances typed in the panel give one joined skin;
- BUG-931 Extend Surface: Whole boundary on a trimmed (L-shaped, holed) plate;
- BUG-942 Move / Rotate / Scale: a per-axis scale from the panel keeps planar faces planes.
"""
import re
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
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


def square(x0, y0, size=10.0, z=0.0):
    return Part.Face(Part.makePolygon([V(x0, y0, z), V(x0 + size, y0, z), V(x0 + size, y0 + size, z),
                                       V(x0, y0 + size, z), V(x0, y0, z)]))


def cubic_patch(p00, p10, p01, p11, n=4):
    def at(a, b):
        return p00 * ((1 - a) * (1 - b)) + p10 * (a * (1 - b)) + p01 * ((1 - a) * b) + p11 * (a * b)
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots([[at(i / (n - 1), j / (n - 1)) for j in range(n)] for i in range(n)],
                               [4] + [1] * (n - 4) + [4], [4] + [1] * (n - 4) + [4],
                               [k / (n - 3) for k in range(n - 2)], [k / (n - 3) for k in range(n - 2)],
                               False, False, 3, 3)
    return s.toShape()


def sewn(faces):
    shape = Part.Compound(faces)
    shape.sewShape(1e-6)
    return shape.Shells[0]


def seams(shape):
    return sum(1 for e in shape.Edges if len(shape.ancestorsOfType(e, Part.Face)) >= 2)


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow() if mdi is not None else None
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return gv.viewport() if gv is not None else None


def to_qt(view, vp, world):
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()), round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def click(vp, pos):
    for kind, button, buttons in ((QtCore.QEvent.MouseMove, QtCore.Qt.NoButton, QtCore.Qt.NoButton),
                                  (QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
                                  (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.LeftButton, QtCore.Qt.NoButton)):
        ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)), button, buttons,
                               QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(vp, ev)
        QtTest.QTest.qWait(40)


def tree_texts(tree):
    out = []

    def walk(item):
        out.append(' '.join(item.text(c) for c in range(item.columnCount())))
        for k in range(item.childCount()):
            walk(item.child(k))
    for k in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(k))
    return out


def run():
    doc = App.newDocument('SurfaceE5Gui')
    window = Gui.getMainWindow()
    settle()

    surf = Part.BSplineSurface()
    surf.buildFromPolesMultsKnots([[V(4 * i, 4 * j, ((i * j) % 3) * 0.7) for j in range(5)] for i in range(5)],
                                  [5, 5], [5, 5], [0.0, 1.0], [0.0, 1.0], False, False, 4, 4)
    feature(doc, 'Patch', surf.toShape())
    feature(doc, 'OpenPair', Part.Compound([square(100, 0), square(110.05, 0)]))
    feature(doc, 'Strip', sewn([cubic_patch(V(0, 100, 0), V(50, 100, 0), V(0, 140, 0), V(50, 140, 0)),
                                cubic_patch(V(50, 100, 0), V(100, 100, 0), V(50, 140, 0), V(100, 140, 0))]))
    wall = Part.Face(Part.makePolygon([V(220, 0, 0), V(220, 20, 0), V(220, 20, 20), V(220, 0, 20), V(220, 0, 0)]))
    feature(doc, 'Bend', sewn([square(200, 0, 20), wall]))
    outline = Part.makePolygon([V(0, 200, 0), V(30, 200, 0), V(30, 210, 0), V(10, 210, 0), V(10, 230, 0),
                                V(0, 230, 0), V(0, 200, 0)])
    plate = Part.Face(outline).cut(Part.makeCylinder(2, 10, V(5, 205, -5))).Faces[0]
    feature(doc, 'LPlate', plate)
    feature(doc, 'Boss', Part.makeBox(10, 10, 10, V(300, 0, 0)).fuse(
        Part.makeCylinder(3, 10, V(305, 5, 10))).removeSplitter())
    doc.recompute()
    from Gui.history_observer import install
    install().reconcile(doc, 'E5 fixtures')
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
        settle(300)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def widget(dock, name):
        return dock._foamcad_fields[name][0]

    def put(dock, name, new):
        w = widget(dock, name)
        if hasattr(w, '_foamcad_combo'):  # BUG-3039: a direction is a composite field (axis combo + Flip) now
            w._foamcad_combo.setCurrentText(str(new) if str(new)[:1] in '+-' else '+' + str(new))
        elif hasattr(w, 'setCurrentText') and not hasattr(w, 'setValue'):
            w.setCurrentText(str(new))
        elif hasattr(w, 'setChecked') and isinstance(new, bool):
            w.setChecked(new)
        elif hasattr(w, 'setValue'):
            w.setValue(new)
        else:
            w.setText(str(new))
        settle(150)

    def done(dock, label):
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock._foamcad_apply_button.click()
        settle(800)
        wait_idle()
        settle(100)
        new = [o.Name for o in doc.Objects if o.Name not in names]
        try:
            still = dock.isVisible()
            status = dock._foamcad_status.text() if still else ''
        except RuntimeError:
            still, status = False, ''
        if still and hasattr(dock, '_foamcad_close'):  # BUG-3039 / D9 C14: the tool may stay armed after Done
            dock._foamcad_close()
            settle(100)
        check(len(new) == 1 and doc.UndoCount == undo + 1,
              '%s: Done commits one undo step (new %s, undo %d -> %d)%s'
              % (label, new, undo, doc.UndoCount, (' [status: %s]' % status) if status else ''))
        return doc.getObject(new[0]) if len(new) == 1 else None

    try:
        # -- BUG-1060: Curve on Surface pick session (real clicks on the viewport)
        others = [o for o in doc.Objects if o.Name != 'Patch' and o.ViewObject is not None]
        for o in others:
            o.ViewObject.Visibility = False
        Gui.activeDocument().activeView().viewTop()
        settle(200)
        Gui.SendMsgToActiveView('ViewFit')
        settle(300)
        view = Gui.ActiveDocument.ActiveView
        face = doc.getObject('Patch').Shape.Faces[0]
        u0, u1, v0, v1 = face.ParameterRange
        targets = [(0.2, 0.25), (0.5, 0.7), (0.8, 0.35)]
        world = [face.Surface.value(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) for a, b in targets]
        dock = open_tool('FoamCAD_CurveOnSurface', [('Patch', 'Face1')])
        check(dock is not None, 'Curve on Surface: the panel opens with the face picked')
        if dock is not None:
            check(getattr(dock, '_foamcad_surface_click', None) is not None,
                  'Curve on Surface: a pick session is armed on the face')
            vp = viewport()
            check(vp is not None, 'Curve on Surface: the 3D view viewport is found')
            sel_before = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
            for k, w in enumerate(world):
                if vp is not None:
                    click(vp, to_qt(view, vp, (w.x, w.y, w.z)))
                    settle(200)
            text = widget(dock, 'uv').text()
            rows = [r for r in text.split(';') if r.strip()]
            got = [tuple(float(c) for c in r.split(',')) for r in rows]
            near = len(got) == 3 and all(abs(g[0] - t[0]) < 0.03 and abs(g[1] - t[1]) < 0.03
                                         for g, t in zip(got, targets))
            check(near, 'Curve on Surface: three clicks on the face filled the UV list in order (%r, aimed %r)'
                  % (text, targets))
            sel_after = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
            check(sel_after == sel_before, 'Curve on Surface: the clicks were consumed, the selection is unchanged '
                  '(%s, before %s)' % (sel_after, sel_before))
            status = dock._foamcad_status.text() if hasattr(dock, '_foamcad_status') else ''
            check('rror' not in status, 'Curve on Surface: the live preview accepts the clicked points (%r)' % status)
            obj = done(dock, 'Curve on Surface (clicked)')
            if obj is not None:
                edge = obj.Shape.Edges[0] if obj.Shape.Edges else None
                dist = max(edge.distToShape(Part.Vertex(w))[0] for w in world) if edge else 1e9
                check(dist < 0.5, 'Curve on Surface: the curve passes through the clicked points (worst %.3g mm)' % dist)
                on_face = max(face.distToShape(Part.Vertex(p))[0] for p in edge.discretize(20)) if edge else 1e9
                check(on_face < 1e-3, 'Curve on Surface: the curve lies on the face (%.2g mm)' % on_face)
        for o in others:
            o.ViewObject.Visibility = True
        Gui.SendMsgToActiveView('ViewFit')
        settle(200)

        # -- BUG-1063: Edge Tolerances shows measured gaps and the open seam
        dock = open_tool('FoamCAD_SurfaceTolerance', [('OpenPair',)])
        check(dock is not None, 'Edge Tolerances: the panel opens')
        if dock is not None:
            undo = doc.UndoCount
            dock._foamcad_apply_button.click()
            settle(600)
            inspect = window.findChild(QtWidgets.QDockWidget, 'FoamCADInspect')
            texts = tree_texts(inspect._foamcad_tree) if inspect is not None else []
            blob = '\n'.join(texts)
            check('max_gap_mm' in blob and 'open_gaps' in blob,
                  'Edge Tolerances: Inspect lists the measured gaps and open seams')
            nums = [(t, [float(w) for w in re.findall(r'\d+\.\d+(?:e-?\d+)?', t)]) for t in texts if 'gap_mm' in t]
            seam = [t for t, vals in nums if any(abs(v - 0.05) < 1e-6 for v in vals)]
            check(bool(seam), 'Edge Tolerances: the 0.05 mm open seam is shown (%s)' % (seam[:2] or [t for t, _v in nums][:4]))
            check(doc.UndoCount == undo, 'Edge Tolerances: read only, no undo step')
            try:
                if dock.isVisible():
                    dock._foamcad_close()
            except RuntimeError:
                pass
            settle(200)

        # -- BUG-944: Bend two joined faces from the panel -> one sewn shell
        dock = open_tool('FoamCAD_SurfaceDeform', [('Strip', 'Face1'), ('Strip', 'Face2')])
        check(dock is not None, 'Deform: the panel opens on two joined faces')
        if dock is not None:
            put(dock, 'mode', 'Bend')
            put(dock, 'angle', 90.0)
            put(dock, 'length', 100.0)
            put(dock, 'axis', 'Y')
            put(dock, 'direction', 'X')
            obj = done(dock, 'Deform (bend)')
            if obj is not None:
                shape = obj.Shape
                check(shape.ShapeType == 'Shell' and seams(shape) == 1 and shape.isValid(),
                      'Deform: the bent faces are one sewn shell (%s, %d seam)' % (shape.ShapeType, seams(shape)))

        # -- BUG-933: per-face offsets join
        bend = doc.getObject('Bend').Shape
        names = {round(f.CenterOfMass.x, 3): 'Face%d' % k for k, f in enumerate(bend.Faces, 1)}
        dock = open_tool('FoamCAD_SurfaceOffset', [('Bend', names[210.0]), ('Bend', names[220.0])])
        check(dock is not None, 'Offset: the panel opens on an L-bend')
        if dock is not None:
            put(dock, 'distance', 2.0)
            put(dock, 'face_distances', 'Bend.%s=4' % names[220.0])
            obj = done(dock, 'Offset (per face 2 / 4 mm)')
            if obj is not None:
                check(len(obj.Shape.Shells) == 1 and obj.Shape.isValid() and obj.Method == 'per_face_joined',
                      'Offset: the per-face skin is one joined shell (%d shells, method %s)'
                      % (len(obj.Shape.Shells), obj.Method))

        # -- BUG-931: whole-boundary extend of a trimmed plate
        dock = open_tool('FoamCAD_SurfaceExtend', [('LPlate', 'Face1')])
        check(dock is not None, 'Extend: the panel opens on the L plate')
        if dock is not None:
            put(dock, 'length', 2.0)
            put(dock, 'whole_boundary', True)
            obj = done(dock, 'Extend (whole boundary, trimmed)')
            if obj is not None:
                shape = obj.Shape
                check(shape.isValid() and len(shape.Faces) == 1 and len(shape.Faces[0].Wires) == 2
                      and shape.Area > plate.Area + 2 * 120,
                      'Extend: the L plate grew across every edge and kept its hole (area %.4g from %.4g)'
                      % (shape.Area, plate.Area))

        # -- BUG-942: per-axis scale keeps planes
        dock = open_tool('FoamCAD_SurfaceTransform', [('Boss',)])
        check(dock is not None, 'Transform: the panel opens')
        if dock is not None:
            put(dock, 'mode', 'Scale')
            put(dock, 'scale_x', 2.0)
            put(dock, 'scale_y', 1.0)
            put(dock, 'scale_z', 1.5)
            obj = done(dock, 'Transform (scale 2, 1, 1.5)')
            if obj is not None:
                kinds = [f.Surface.__class__.__name__ for f in obj.Shape.Faces]
                check(kinds.count('Plane') == 7 and obj.Shape.isValid(),
                      'Transform: the per-axis scale kept the planar faces planes (%s)' % kinds)
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
