# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-43: Sketch at Station in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/sketch_station_gui_check.py``.

Expected planes are written out, not read back from the kernel:

1. The Sketch tab's New Sketch menu offers Sketch at Station; the panel shows
   the station axis (X, Y, Z, then the document's datum lines) and the offset.
2. Preview puts a view clip plane at X = 25, then slides it to X = 30 when the
   offset changes; Cancel removes it and leaves the document and undo stack
   unchanged.
3. With a box edge selected the edge leads the choices; Done at 15 mm makes a
   sketch whose plane is the previewed clip plane (15 mm from the edge's start
   along it, attached NormalToEdge), opens it for drawing, removes the clip
   plane and adds one undo step.
4. A datum line station at 10 mm: origin + 10 along the line.
5. Esc in the offset field cancels: no clip plane, no sketch.
"""
import math

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from Gui import sketch_station
from job_wait import _pump_until, preview_result, wait_idle  # noqa: E402

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def near(a, b, tol=1e-7):
    return (a - b).Length <= tol


def frame(placement):
    return placement.Base, placement.Rotation.multVec(V(0, 0, 1))


def settle():
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    wait_idle()  # BUG-3039: previews and commits are scheduled; wait until their jobs have finished


def leave_edit(doc, name):
    """Leave the draw session; an empty new sketch is then discarded (draw_session, by design)."""
    if Gui.ActiveDocument.getInEdit() is not None:
        Gui.ActiveDocument.resetEdit()
    for _ in range(40):
        QtTest.QTest.qWait(50)
        if doc.getObject(name) is None:
            return True
    return False


def run():
    doc = App.newDocument('SketchStationGui')
    window = Gui.getMainWindow()
    view = Gui.ActiveDocument.ActiveView
    box = doc.addObject('Part::Box', 'Box')
    box.Length, box.Width, box.Height = 40, 20, 10
    line = doc.addObject('Part::DatumLine', 'Axis1')
    direction = V(1, 1, 0).normalize()
    line.Placement = App.Placement(V(5, 6, 7), App.Rotation(V(0, 0, 1), direction))
    doc.recompute()
    settle()
    has_clip = getattr(view, 'hasClippingPlane', None)

    def clip_on():
        return has_clip() if has_clip is not None else sketch_station.active(doc.Name) is not None

    entry = window.findChild(QtGui.QAction, 'FoamCADRibbonMenu_FoamCAD_SketchAtStation')
    check(entry is not None, 'New Sketch menu offers Sketch at Station')

    def open_panel():
        Gui.runCommand('FoamCAD_SketchAtStation')
        settle()
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def set_values(dock, axis, offset):
        combo, _ = dock._foamcad_fields['axis']
        combo.setCurrentText(axis)
        spin, units = dock._foamcad_fields['offset']
        units.setCurrentText('mm')
        spin.setValue(offset)
        preview_result(dock)
        settle()

    def sketches():
        return [o.Name for o in doc.Objects if o.TypeId == 'Sketcher::SketchObject']

    # 1-2. Panel, live preview, Cancel.
    Gui.Selection.clearSelection()
    undo = doc.UndoCount
    dock = open_panel()
    fields = getattr(dock, '_foamcad_fields', {}) if dock is not None else {}
    check(set(fields) == {'axis', 'offset'}, 'panel offers the station axis and offset (%s)' % sorted(fields))
    if fields:
        combo = fields['axis'][0]
        items = [combo.itemText(i) for i in range(combo.count())]
        check(items == ['X', 'Y', 'Z', 'Axis1'], 'axis choices X, Y, Z, then datum lines (%s)' % items)
        set_values(dock, 'X', 25.0)
        clip = sketch_station.active(doc.Name)
        check(clip is not None and near(clip.Base, V(25, 0, 0)) and near(frame(clip)[1], V(1, 0, 0))
              and clip_on(), 'preview: clip plane at X = 25, normal +X (%s)' % (clip,))
        set_values(dock, 'X', 30.0)
        clip = sketch_station.active(doc.Name)
        check(clip is not None and near(clip.Base, V(30, 0, 0)), 'preview slides to X = 30 (%s)' % (clip,))
        dock._foamcad_close()
        settle()
        check(sketch_station.active(doc.Name) is None and not clip_on(), 'Cancel removes the clip plane')
        check(sketches() == [] and doc.UndoCount == undo, 'Cancel leaves no sketch and no undo step')

    # 3. Edge station, Done.
    index = next(i for i, e in enumerate(box.Shape.Edges, 1)
                 if {tuple(v.Point) for v in e.Vertexes} == {(0.0, 0.0, 0.0), (40.0, 0.0, 0.0)})
    edge = box.Shape.Edges[index - 1]
    start, along = edge.valueAt(edge.FirstParameter), edge.tangentAt(edge.FirstParameter)
    Gui.Selection.addSelection(doc.Name, 'Box', 'Edge%d' % index)
    dock = open_panel()
    if dock is not None:
        combo = dock._foamcad_fields['axis'][0]
        check(combo.itemText(0) == 'Box.Edge%d' % index and combo.currentText() == combo.itemText(0),
              'a selected straight edge leads and is the default (%s)' % combo.itemText(0))
        set_values(dock, 'Box.Edge%d' % index, 15.0)
        clip = sketch_station.active(doc.Name)
        expected = start + along * 15
        check(clip is not None and near(clip.Base, expected) and near(frame(clip)[1], along),
              'preview: clip 15 mm from the edge start %s along %s (%s)' % (start, along, clip))
        dock._foamcad_apply_button.click()
        settle()
        made = sketches()
        sketch = doc.getObject(made[-1]) if made else None
        if sketch is not None:
            base, normal = frame(sketch.getGlobalPlacement())
            check(near(base, expected) and near(normal, along) and clip is not None
                  and near(base, clip.Base) and near(normal, frame(clip)[1]),
                  'Done: the sketch plane is the previewed plane (%s %s)' % (base, normal))
            check(sketch.MapMode == 'NormalToEdge' and sketch.AttachmentSupport[0][0] is box,
                  'the edge station is attached NormalToEdge to the box (%s)' % sketch.MapMode)
            # BUG-3039: the sketch opens for drawing when the scheduled commit has been applied (a later turn)
            _pump_until(lambda: Gui.ActiveDocument.getInEdit() is not None, 10.0)
            in_edit = Gui.ActiveDocument.getInEdit()
            check(in_edit is not None and in_edit.Object is sketch, 'Done opens the sketch for drawing (%s)'
                  % (in_edit.Object.Name if in_edit is not None else None))
        else:
            check(False, 'Done made a sketch')
        check(sketch_station.active(doc.Name) is None and not clip_on(), 'Done removes the clip plane')
        check(doc.UndoCount == undo + 1, 'Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))
        check(sketch is not None and leave_edit(doc, sketch.Name),
              'leaving the drawing with nothing drawn discards the empty sketch')

    # 4. Datum line station.
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Axis1')
    dock = open_panel()
    if dock is not None:
        check(dock._foamcad_fields['axis'][0].currentText() == 'Axis1', 'a selected datum line leads')
        set_values(dock, 'Axis1', 10.0)
        expected = V(5, 6, 7) + direction * 10
        clip = sketch_station.active(doc.Name)
        check(clip is not None and near(clip.Base, expected) and near(frame(clip)[1], direction),
              'preview: clip at the line origin + 10 along it (%s)' % (clip,))
        before = set(sketches())
        dock._foamcad_apply_button.click()
        settle()
        new = [doc.getObject(n) for n in sketches() if n not in before]
        ok = bool(new) and near(frame(new[0].getGlobalPlacement())[0], expected) \
            and near(frame(new[0].getGlobalPlacement())[1], direction)
        check(ok, 'Done: datum line sketch at the previewed plane')
        if new:
            leave_edit(doc, new[0].Name)

    # 5. Esc.
    Gui.Selection.clearSelection()
    before = set(sketches())
    dock = open_panel()
    if dock is not None:
        set_values(dock, 'Y', 5.0)
        clip = sketch_station.active(doc.Name)
        check(clip is not None and math.isclose(clip.Base.y, 5.0),
              'preview at Y = 5 (%s; status %r; in edit %s; sketches %s)'
              % (clip, dock._foamcad_status.text(), Gui.ActiveDocument.getInEdit(), sketches()))
        spin = dock._foamcad_fields['offset'][0]
        spin.setFocus()
        settle()
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
        settle()
        open_dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        check(open_dock is None or not open_dock.isVisible(), 'Esc closes the panel')
        check(sketch_station.active(doc.Name) is None and not clip_on() and set(sketches()) == before,
              'Esc removes the clip plane and makes no sketch (%s, clip %s, %s -> %s)'
              % (sketch_station.active(doc.Name), clip_on(), sorted(before), sketches()))
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    failed.append('raised %r' % exc)
    raise
finally:
    print('SKETCH STATION GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('sketch station GUI check failed: %s' % failed)
