# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-45: Surface-tab option completeness and magnitude handles in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/surface_options_gui_check.py``.

On a throwaway document (two flat patches, two line segments, a box) the
check opens Surface-tab panels from the ribbon on real selections and checks:

- Blend Curve and Blend Surface give their tensions, and Loft its start
  weight once Start has a condition, an in-canvas handle; a
  drag of one handle length changes the tension by 0.5, the chooser switches
  to the other tension, and Done commits one undo step;
- Offset, Thicken and Extend drag their distance; no tolerance ever gets a
  handle;
- Fill shows its 2D tolerance, Continuity its G2 and search thresholds, and
  Curve Analysis its join thresholds, and each Done still works.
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


def edge_index(obj, key):
    edges = obj.Shape.Edges
    best = max(range(len(edges)), key=lambda i: key(edges[i].CenterOfMass))
    return 'Edge%d' % (best + 1)


def run():
    doc = App.newDocument('SurfaceOptionsGui')
    window = Gui.getMainWindow()
    settle()
    feature(doc, 'Box', Part.makeBox(10, 10, 10))
    p1 = feature(doc, 'P1', Part.makePlane(10, 10, V(0, 0, 0)))
    p2 = feature(doc, 'P2', Part.makePlane(10, 10, V(20, 0, 5)))
    feature(doc, 'L1', Part.makePolygon([V(0, 30, 0), V(10, 30, 0)]))
    feature(doc, 'L2', Part.makePolygon([V(20, 35, 0), V(30, 35, 0)]))
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'Surface options fixtures')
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
        # Loft and Sweep live on the Design tab, the rest on Surface: look the control up on every tab
        holders = [page] + [tabs.widget(i) for i in range(tabs.count()) if tabs.widget(i) is not page]
        for holder in holders:
            button = holder.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
            if button is not None:
                return button.click
            action = holder.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
            if action is not None:
                return action.trigger
        return None

    def open_tool(command, picks):
        Gui.Selection.clearSelection()
        for name, sub in picks:
            Gui.Selection.addSelection(doc.Name, name, sub)
        settle()
        control(command)()
        settle(150)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None

    def handle_names(dock):
        handle = getattr(dock, '_foamcad_handle', None)
        if handle is None or not hasattr(handle, 'chooser'):
            return []
        chooser = handle.chooser  # a hidden field's item stays, disabled
        return [chooser.itemData(i) for i in range(chooser.count()) if chooser.model().item(i).isEnabled()]

    def drag(dock, name):
        """One handle length along the handle; returns (before, after) of the field."""
        handle = dock._foamcad_handle
        index = handle.chooser.findData(name)
        if handle.chooser.currentIndex() != index:
            handle.chooser.setCurrentIndex(index)
            settle(150)
            handle = dock._foamcad_handle
        widget = dock._foamcad_fields[name][0]
        before = widget.value()
        handle.on_start(handle.dragger)
        handle.dragger.translation = (1.0, 0.0, 0.0)
        handle.on_motion(handle.dragger)
        handle.on_finish(handle.dragger)
        settle(200)
        return before, dock._foamcad_fields[name][0].value()

    def done(dock, label, read_only=False):
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        dock._foamcad_apply_button.click()
        settle(300)
        wait_idle()  # BUG-3037: the commit runs in a worker
        settle(100)
        new = [o.Name for o in doc.Objects if o.Name not in names]
        try:
            still = dock.isVisible()
        except RuntimeError:
            still = False
        # BUG-3039 / D9 C14: after a Done commit the tool may stay open and armed for the next pick
        if read_only:
            check(not new and doc.UndoCount == undo,
                  '%s: Done reports without changing the model (new %s, undo %d -> %d)'
                  % (label, new, undo, doc.UndoCount))
        else:
            check(new and doc.UndoCount == undo + 1,
                  '%s: Done commits one undo step (new %s, undo %d -> %d)' % (label, new, undo, doc.UndoCount))
        if still and hasattr(dock, '_foamcad_close'):
            dock._foamcad_close()
            settle(100)
        return new

    def no_tolerance_handle(dock, label):
        names = handle_names(dock)
        check(not any('tolerance' in n for n in names), '%s: no tolerance has a handle (%s)' % (label, names))

    try:
        # -- tensions ----------------------------------------------------
        for label, command, picks, first, second in (
                ('Blend Curve', 'FoamCAD_CurveBlend', [('L1', 'Edge1'), ('L2', 'Edge1')],
                 'start_tension', 'end_tension'),
                ('Blend Surface', 'FoamCAD_SurfaceBlend',
                 [('P1', edge_index(p1, lambda c: c.x)), ('P2', edge_index(p2, lambda c: -c.x))],
                 'first_tension', 'second_tension')):
            doc.clearUndos()
            dock = open_tool(command, picks)
            check(dock is not None, '%s: the panel opens' % label)
            if dock is None:
                continue
            names = handle_names(dock)
            check(first in names and second in names, '%s: both tensions have a handle (%s)' % (label, names))
            no_tolerance_handle(dock, label)
            if first in names and second in names:
                a0, a1 = drag(dock, first)
                check(abs((a1 - a0) - 0.5) < 0.02,
                      '%s: one handle length raises %s by 0.5 (%.4g -> %.4g)' % (label, first, a0, a1))
                b0, b1 = drag(dock, second)
                check(abs((b1 - b0) - 0.5) < 0.02 and abs(dock._foamcad_fields[first][0].value() - a1) < 1e-9,
                      '%s: the chooser switches to %s, which drags alone (%.4g -> %.4g)' % (label, second, b0, b1))
                pill = getattr(dock._foamcad_handle, 'pill', None)
                units = getattr(pill, 'units_label', None)
                check(units is None or units.text() == '',
                      '%s: the tension pill shows no mm unit (%r)' % (label, units.text() if units else None))
            done(dock, label)

        # Loft weights: a handle once their end has a condition; the
        # polylines have no plane for Normal, so the panel is closed, not run.
        dock = open_tool('FoamCAD_Loft', [('L1', ''), ('L2', '')])
        check(dock is not None, 'Loft: the panel opens')
        if dock is not None:
            hidden = 'start_weight' not in handle_names(dock)
            dock._foamcad_fields['start'][0].setCurrentText('Normal')
            settle(200)
            names = handle_names(dock)
            check(hidden and 'start_weight' in names and 'end_weight' not in names,
                  'Loft: Start weight gets a handle only once Start has a condition (%s)' % names)
            if 'start_weight' in names:
                w0, w1 = drag(dock, 'start_weight')
                check(abs((w1 - w0) - 0.5) < 0.02, 'Loft: one handle length raises Start weight by 0.5 (%.4g -> %.4g)'
                      % (w0, w1))
            before = {o.Name for o in doc.Objects}
            dock._foamcad_close()
            settle(150)
            check({o.Name for o in doc.Objects} == before, 'Loft: closing the panel adds nothing')

        # -- distances ---------------------------------------------------
        for label, command, picks, name in (
                ('Offset', 'FoamCAD_SurfaceOffset', [('P1', 'Face1')], 'distance'),
                ('Thicken', 'FoamCAD_SurfaceThicken', [('P2', 'Face1')], 'offset1'),
                ('Extend', 'FoamCAD_SurfaceExtend', [('P2', edge_index(p2, lambda c: c.y))], 'length')):
            doc.clearUndos()
            dock = open_tool(command, picks)
            check(dock is not None, '%s: the panel opens' % label)
            if dock is None:
                continue
            names = handle_names(dock)
            check(name in names, '%s: %s has a handle (%s)' % (label, name, names))
            no_tolerance_handle(dock, label)
            if name in names:
                before, after = drag(dock, name)
                check(after > before + 1e-6, '%s: dragging the handle grows %s (%.4g -> %.4g)'
                      % (label, name, before, after))
            done(dock, label)

        # -- thresholds that were MCP-only -------------------------------
        for label, command, picks, fields, read_only in (
                ('Fill', 'FoamCAD_SurfaceFill', [('P1', '')], ('tolerance_2d', 'tolerance_3d'), False),
                ('Continuity', 'FoamCAD_SurfaceContinuity', [('Box', 'Edge1')],
                 ('g2_absolute_per_mm', 'g2_relative', 'search_tolerance', 'refine_levels'), True),
                ('Curve Analysis', 'FoamCAD_CurveAnalysis', [('L1', '')],
                 ('tolerance', 'angle_tolerance', 'curvature_tolerance'), True)):
            doc.clearUndos()
            dock = open_tool(command, picks)
            check(dock is not None, '%s: the panel opens' % label)
            if dock is None:
                continue
            have = dock._foamcad_fields
            check(set(fields) <= set(have), '%s: panel offers %s' % (label, sorted(fields)))
            no_tolerance_handle(dock, label)
            done(dock, label, read_only)
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        settle()

    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
