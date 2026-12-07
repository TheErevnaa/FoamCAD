# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-61 live Qt: variable-radius Fillet from the ribbon command.

Selects the vertical edge of a box on the Z axis, opens Fillet, switches the
Radius choice to Variable (Start/End/Stations appear, Radius hides), previews
(nothing commits), cancels with Esc (nothing changes), then commits a bulge
with Done as one undo step and measures the radius along the edge. Constant
mode still rounds at one radius.

The radius is measured as in test_fillet_stations_native: a blend of radius r
on a box corner cuts the corner back by r*(sqrt(2)-1) along the diagonal.

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1 (BUG-158).
"""
from job_wait import preview_result, resolve, wait_idle  # noqa: E402
import math
import os
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from Gui import options_host

H = 60.0
out = Path(os.environ.get('FOAMCAD_FILLET_VARIABLE_OUT', os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-fillet_variable_gui_check"))).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def setup(name):
    doc = App.newDocument(name)
    box = doc.addObject('Part::Box', 'Block')
    box.Length, box.Width, box.Height = 40, 40, H
    doc.recompute()
    index = next(i for i, e in enumerate(box.Shape.Edges, 1)
                 if e.BoundBox.XMax < 1e-9 and e.BoundBox.YMax < 1e-9)
    edge = box.Shape.Edges[index - 1]
    upward = edge.valueAt(edge.FirstParameter).z < 1e-9
    Gui.activeDocument().activeView().viewAxonometric()
    Gui.activeDocument().activeView().fitAll()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name, 'Edge%d' % index)
    return doc, box, upward


def radius(shape, z):
    lo, hi = 0.0, 20.0
    for _ in range(40):
        mid = (lo + hi) / 2
        d = mid / math.sqrt(2)
        if shape.isInside(App.Vector(d, d, z), 1e-7, True):
            hi = mid
        else:
            lo = mid
    return hi / (math.sqrt(2) - 1)


def snap(name):
    Gui.activeDocument().activeView().fitAll()
    path = out / (name + '.png')
    Gui.activeDocument().activeView().saveImage(str(path), 1200, 800, 'Current')
    # The render is checked, not only saved: a body with no view provider
    # leaves an empty background.
    image = QtGui.QImage(str(path))
    colours = {image.pixel(x, y) for x in range(0, image.width(), 20) for y in range(0, image.height(), 20)}
    check(len(colours) > 4, name + ': the view shows the body')


def visible(dock, name):
    # Length fields sit in a row container; show_field hides the row.
    return dock._foamcad_fields[name][0].isVisibleTo(dock.widget())


def results(doc):
    return [o for o in doc.Objects if o.Name != 'Block']


def open_fillet():
    Gui.runCommand('FoamCAD_Fillet')
    QtTest.QTest.qWait(250)
    return options_host._find()


# ---- Variable: the panel switches, preview, Esc, then Done.
doc, box, upward = setup('FilletVariable')
base = box.Shape.Volume
dock = open_fillet()
check(dock is not None, 'Variable: Fillet opens its options on an edge')
check(set(dock._foamcad_fields) >= {'radius_mode', 'radius', 'radius_start', 'radius_end', 'stations'},
      'Variable: Radius mode, Radius, Start, End and Stations are in the panel')
check(visible(dock, 'radius') and not any(visible(dock, n) for n in ('radius_start', 'radius_end', 'stations')),
      'Variable: Constant is the default and shows one Radius')
stations_table = dock.findChild(QtWidgets.QTableWidget, 'FoamCADFilletStations')
check(stations_table is not None and not stations_table.isVisibleTo(dock.widget()),
      'Variable: the Stations table is hidden in Constant')
dock._foamcad_fields['radius_mode'][0].setCurrentText('Variable')
QtTest.QTest.qWait(100)
check(not visible(dock, 'radius') and all(visible(dock, n) for n in ('radius_start', 'radius_end'))
      and stations_table.isVisibleTo(dock.widget()) and not visible(dock, 'stations'),
      'Variable: choosing Variable shows Start, End and the Stations table (B2: the text box is now hidden) and hides Radius')
handle = getattr(dock, '_foamcad_handle', None)
check(handle is not None and handle.chooser.currentData() == 'radius_start',
      'Variable: the in-canvas handle drags Start radius, not the hidden Radius')
dock._foamcad_fields['radius_mode'][0].setCurrentText('Constant')
QtTest.QTest.qWait(100)
check(handle is not None and handle.chooser.currentData() == 'radius',
      'Variable: back to Constant, the handle drags Radius again')
dock._foamcad_fields['radius_mode'][0].setCurrentText('Variable')
QtTest.QTest.qWait(100)
dock._foamcad_fields['radius_start'][0].setValue(3.0)
dock._foamcad_fields['radius_end'][0].setValue(3.0)
dock._foamcad_fields['stations'][0].setText('0.25:8')
result = preview_result(dock)  # BUG-3037: the preview is scheduled; its outcome arrives later
check(result is not None and str(result.status.value) == 'PLANNED', 'Variable: preview succeeds')
check(not results(doc) and abs(box.Shape.Volume - base) < 1e-9, 'Variable: preview commits nothing')
QtTest.QTest.qWait(300)
snap('variable-preview')
focus = QtWidgets.QApplication.focusWidget()
QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock, QtCore.Qt.Key_Escape)
QtTest.QTest.qWait(300)
if shiboken6.isValid(dock) and dock.isVisible():
    # The first Esc in a field reverts a pending edit; the next closes the tool.
    focus = QtWidgets.QApplication.focusWidget()
    QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock, QtCore.Qt.Key_Escape)
    QtTest.QTest.qWait(300)
check(not shiboken6.isValid(dock) or not dock.isVisible(), 'Variable: Esc closes the tool')
check(not results(doc), 'Variable: Esc leaves the model unchanged')

Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, 'Block', 'Edge%d' % next(
    i for i, e in enumerate(box.Shape.Edges, 1) if e.BoundBox.XMax < 1e-9 and e.BoundBox.YMax < 1e-9))
dock = open_fillet()
dock._foamcad_fields['radius_mode'][0].setCurrentText('Variable')
dock._foamcad_fields['radius_start'][0].setValue(3.0)
dock._foamcad_fields['radius_end'][0].setValue(3.0)
dock._foamcad_fields['stations'][0].setText('0.25:8')
undo_before = len(doc.UndoNames)
result = resolve(dock._foamcad_apply())
QtTest.QTest.qWait(200)
made = doc.getObject(result.created[-1].identifier) if result and result.created else None
check(result is not None and result.succeeded, 'Variable: Done commits')
check(made is not None and made.TypeId == 'Part::FeaturePython' and list(made.StationAt) == [0.0, 0.25, 1.0],
      'Variable: the fillet keeps its stations as editable properties')
if made is not None:
    z = lambda at: at * H if upward else (1 - at) * H  # noqa: E731
    near, peak, late = (radius(made.Shape, z(at)) for at in (0.02, 0.25, 0.75))
    print('measured radius near start %.3f, at station %.3f, late %.3f' % (near, peak, late), flush=True)
    check(made.Shape.isValid() and len(made.Shape.Solids) == 1, 'Variable: one valid solid')
    check(abs(peak - 8.0) < 0.3, 'Variable: the radius at the station is 8 mm')
    check(near < 4.0 and late < peak - 2.0, 'Variable: the radius falls back towards the 3 mm ends')
check(len(doc.UndoNames) == undo_before + 1, 'Variable: one undo step')
snap('variable-committed')
doc.undo()
doc.recompute()
check(not [o for o in results(doc) if o.ViewObject.Visibility] and abs(box.Shape.Volume - base) < 1e-9,
      'Variable: one undo restores the block')
App.closeDocument(doc.Name)

# ---- A malformed station is reported in the panel, not committed.
doc, box, upward = setup('FilletBadStation')
dock = open_fillet()
dock._foamcad_fields['radius_mode'][0].setCurrentText('Variable')
dock._foamcad_fields['stations'][0].setText('0.25-8')
dock._foamcad_apply()
wait_idle()
QtTest.QTest.qWait(200)
status = dock._foamcad_status.text() if shiboken6.isValid(dock) else ''
print('status after malformed station: %r' % status, flush=True)
check('at:radius' in status, 'Bad station: the panel says how to write a station')
check(not results(doc), 'Bad station: nothing is committed')
if shiboken6.isValid(dock):
    dock.close()
App.closeDocument(doc.Name)

# ---- Constant still rounds at one radius.
doc, box, upward = setup('FilletConstant')
dock = open_fillet()
dock._foamcad_fields['radius'][0].setValue(5.0)
result = resolve(dock._foamcad_apply())
QtTest.QTest.qWait(200)
made = doc.getObject(result.created[-1].identifier) if result and result.created else None
check(result is not None and result.succeeded, 'Constant: Done commits')
if made is not None:
    radii = [radius(made.Shape, at * H) for at in (0.1, 0.5, 0.9)]
    print('constant radii %s' % ['%.3f' % r for r in radii], flush=True)
    check(all(abs(r - 5.0) < 0.2 for r in radii), 'Constant: one 5 mm radius along the edge')
App.closeDocument(doc.Name)

print('FILLET VARIABLE GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
