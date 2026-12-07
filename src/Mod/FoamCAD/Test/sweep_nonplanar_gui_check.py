# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-62 live Qt: Sweep Pull on a curved face, from the ribbon command.

Picks the cylindrical face of a 40-degree sector and a path, opens the Sweep
Pull options, previews (nothing commits), cancels with Esc (nothing changes),
then Adds and Cuts with Done, each one undo step.

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1: the startup recovery dialog opens a
few seconds after launch when old checkpoints exist and takes the keyboard.
"""
from job_wait import preview_result, resolve  # noqa: E402
import os
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
import shiboken6
from PySide6 import QtCore, QtTest, QtWidgets

from Gui import options_host

V = App.Vector
import tempfile  # BUG-2179: snapshots go to a temp dir, never the repo root
out = Path(os.environ.get('FOAMCAD_SWEEP_NONPLANAR_OUT', tempfile.gettempdir())).resolve()
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def setup(name, inward):
    doc = App.newDocument(name)
    sector = doc.addObject('Part::Feature', 'Sector')
    sector.Shape = Part.makeCylinder(20, 10, V(0, 0, 0), V(0, 1, 0), 40)
    index = next(i for i, f in enumerate(sector.Shape.Faces, 1) if f.Surface.TypeId == 'Part::GeomCylinder')
    face = sector.Shape.Faces[index - 1]
    c = face.CenterOfMass
    n = face.normalAt(*face.Surface.parameter(c))
    side = n.cross(V(0, 1, 0)).normalize()
    path = doc.addObject('Part::Feature', 'Path')
    if inward:
        path.Shape = Part.Wire([Part.LineSegment(c, c - n * 4).toShape()])
    else:
        end = c + n * 30
        path.Shape = Part.Wire([Part.LineSegment(c, end).toShape(),
                                Part.Arc(end, end + n * 8 + side * 3, end + n * 12 + side * 12).toShape()])
    doc.recompute()
    Gui.activeDocument().activeView().viewAxonometric()
    Gui.activeDocument().activeView().fitAll()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, sector.Name, 'Face%d' % index)
    Gui.Selection.addSelection(doc.Name, path.Name)
    return doc, sector, face, c, n


def snap(name):
    # A widget grab of the GL viewport is garbage; render the view itself.
    Gui.activeDocument().activeView().fitAll()
    Gui.activeDocument().activeView().saveImage(str(out / (name + '.png')), 1200, 800, 'Current')


def results(doc):
    return [o for o in doc.Objects if o.Name not in ('Sector', 'Path')]


# ---- Add along a bent path: preview, Esc, then Done.
doc, sector, face, c, n = setup('SweepCurvedAdd', False)
base = sector.Shape.Volume
Gui.runCommand('FoamCAD_DirectPullSweep')
QtTest.QTest.qWait(250)
dock = options_host._find()
check(dock is not None, 'Add: Sweep Pull opens its options on a curved face')
check(set(dock._foamcad_fields) >= {'frenet', 'operation'}, 'Add: Frenet and Add/Cut are in the panel')
focus = QtWidgets.QApplication.focusWidget()
check(focus is not None and dock.isAncestorOf(focus), 'Add: the options hold the keyboard when the tool opens')
result = preview_result(dock)
check(result is not None and str(result.status.value) == 'PLANNED', 'Add: preview of the curved face succeeds')
check(not results(doc) and abs(sector.Shape.Volume - base) < 1e-9, 'Add: preview commits nothing')
QtTest.QTest.qWait(400)
snap('add-preview')
focus = QtWidgets.QApplication.focusWidget()
QtTest.QTest.keyClick(focus if focus is not None and dock.isAncestorOf(focus) else dock, QtCore.Qt.Key_Escape)
QtTest.QTest.qWait(500)
check(not shiboken6.isValid(dock) or not dock.isVisible(), 'Add: Esc closes the tool')
check(not results(doc), 'Add: Esc leaves the model unchanged')

Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, 'Sector', 'Face%d' % next(
    i for i, f in enumerate(sector.Shape.Faces, 1) if f.Surface.TypeId == 'Part::GeomCylinder'))
Gui.Selection.addSelection(doc.Name, 'Path')
Gui.runCommand('FoamCAD_DirectPullSweep')
QtTest.QTest.qWait(250)
dock = options_host._find()
undo_before = len(doc.UndoNames)
result = resolve(dock._foamcad_apply())
QtTest.QTest.qWait(200)
made = doc.getObject(result.created[-1].identifier) if result and result.created else None
check(result is not None and result.succeeded, 'Add: Done commits')
check(made is not None and made.Shape.isValid() and len(made.Shape.Solids) == 1, 'Add: one valid solid')
check(made is not None and made.Shape.isInside(c + n * 15, 1e-6, True), 'Add: the swept material runs along the path')
check(made is not None and made.Shape.Volume > base + 0.5 * face.extrude(n * 30).Volume,
      'Add: the body grew by the sweep')
check(len(doc.UndoNames) == undo_before + 1, 'Add: one undo step')
snap('add-committed')
doc.undo()
doc.recompute()
check(not [o for o in results(doc) if o.ViewObject.Visibility] and abs(sector.Shape.Volume - base) < 1e-9,
      'Add: one undo restores the sector')
App.closeDocument(doc.Name)

# ---- Cut into the body along a short inward path.
doc, sector, face, c, n = setup('SweepCurvedCut', True)
base = sector.Shape.Volume
Gui.runCommand('FoamCAD_DirectPullSweep')
QtTest.QTest.qWait(250)
dock = options_host._find()
dock._foamcad_fields['operation'][0].setCurrentText('Cut')
result = resolve(dock._foamcad_apply())
QtTest.QTest.qWait(200)
made = doc.getObject(result.created[-1].identifier) if result and result.created else None
removed = sector.Shape.common(face.extrude(n * -4)).Volume
check(result is not None and result.succeeded, 'Cut: Done commits')
check(made is not None and abs(made.Shape.Volume - (base - removed)) < 1e-5 * base,
      'Cut: removes exactly the material the face sweeps through')
snap('cut-committed')
App.closeDocument(doc.Name)

print('SWEEP NONPLANAR GUI: %s failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
