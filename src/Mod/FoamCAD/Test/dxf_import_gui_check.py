# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1 / Q01: Import DXF in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/dxf_import_gui_check.py``.

Expected numbers come from the corpus (Test/dxf_corpus.py) by hand: ``plate_hole`` is a 100 x 60 mm plate with
a 10 mm radius hole, so one closed region of area 6000 - pi * 100 and, extruded 10 mm, a volume of
(6000 - pi * 100) * 10 mm3.

1. Both ribbon entries (File > Import menu of STEP, Sketch > New Sketch menu) exist.
2. The panel opens on a file and previews "1 closed region, 0 open chains (1 hole)" without touching the
   document; the layer list and region list are filled.
3. Extrude closed regions + Done: a sketch, a region object and an extrusion of the closed-form volume are
   made in ONE undo step; undo through the facade removes all of them.
4. Esc closes the panel and changes nothing.
5. A unitless file with units "auto" says so in the panel and Done changes nothing; choosing inches imports.
"""
import math
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle():
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()


def wait_until(ready, ms=30000):
    """PLAN-021 2D.2: Done and undo run in a scheduler worker; wait for the result instead of one event pass."""
    for _ in range(ms // 100):
        if ready():
            return True
        QtTest.QTest.qWait(100)
    return ready()


def close(a, b, rel=1e-5):
    return abs(a - b) <= max(1e-6, rel * abs(b))


def run():
    for candidate in (Path(__file__).resolve().parent if '__file__' in globals() else None,
                      Path(App.getHomePath()) / 'Mod' / 'FoamCAD' / 'Test'):
        if candidate is not None and (candidate / 'dxf_corpus.py').exists():
            sys.path.insert(0, str(candidate))
            break
    import dxf_corpus as C
    from Gui import commands, dxf_import_dialog

    files = C.write_all(Path(tempfile.mkdtemp(prefix='foamcad_dxf_gui_')))
    doc = App.newDocument('DxfGui')
    window = Gui.getMainWindow()
    settle()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def widget(dock, name):
        return dock._foamcad_fields[name][0]

    def label(name):
        return window.findChild(QtWidgets.QLabel, name)

    # 1. Ribbon entries.
    actions = [a for a in window.findChildren(QtGui.QAction) if a.objectName().endswith('FoamCAD_ImportDxf')]
    check(len(actions) >= 1, 'Import DXF... is in the ribbon menus (%d entries: %s)'
          % (len(actions), [a.objectName() for a in actions]))
    check(Gui.listCommands().count('FoamCAD_ImportDxf') == 1, 'FoamCAD_ImportDxf is a registered command')

    # 2. Panel and live summary.
    undo = doc.UndoCount
    objects = len(doc.Objects)
    dock = dxf_import_dialog.open_dialog(files['plate_hole'])
    settle()
    dock = dock or option_dock()
    check(dock is not None, 'the Import DXF panel opens on the file')
    if dock is None:
        return
    summary = label('FoamCADDxfSummary')
    check(summary is not None and summary.text() == '1 closed region, 0 open chains (1 hole)',
          'summary reads "1 closed region, 0 open chains (1 hole)" (%r)' % (summary.text() if summary else None))
    layers = window.findChild(QtWidgets.QListWidget, 'FoamCADDxfLayers')
    regions = window.findChild(QtWidgets.QListWidget, 'FoamCADDxfRegions')
    check(layers is not None and layers.count() >= 1 and regions is not None and regions.count() == 1,
          'layer list and region list are filled (%s layers, %s regions)'
          % (layers.count() if layers else None, regions.count() if regions else None))
    check(len(doc.Objects) == objects and doc.UndoCount == undo, 'previewing touches neither objects nor undo')
    check({'plane', 'units', 'extrude', 'distance', 'operation', 'direction', 'symmetric', 'tolerance', 'scale',
           'anchor', 'open_chains'} <= set(dock._foamcad_fields),
          'options: plane, units, extrude, distance, add/cut, direction, both sides, tolerance, scale, anchor, '
          'open chains (%s)' % sorted(dock._foamcad_fields))

    # 3. Extrude + Done: one undo step, closed-form volume. OD-1 (owner 2026-12-19, replaces D9 C14's ticked default):
    # one start is one use, so Keep tool open is ticked by hand first.
    keep = next((box for box in dock.findChildren(QtWidgets.QCheckBox) if box.text() == 'Keep tool open'), None)
    check(keep is not None and not keep.isChecked(), 'Keep tool open is unticked when the tool opens (OD-1)')
    if keep is not None:
        keep.click()
    widget(dock, 'extrude').setChecked(True)
    spin = widget(dock, 'distance')
    units = dock._foamcad_fields['distance'][1]
    if units is not None and hasattr(units, 'setCurrentText'):
        units.setCurrentText('mm')
    spin.setValue(10.0)
    settle()
    dock._foamcad_apply_button.click()
    wait_until(lambda: any(o.TypeId == 'Part::Extrusion' for o in doc.Objects) and doc.UndoCount == undo + 1)
    settle()
    extrusion = next((o for o in doc.Objects if o.TypeId == 'Part::Extrusion'), None)
    sketch = next((o for o in doc.Objects if o.TypeId == 'Sketcher::SketchObject'), None)
    expected = (6000 - math.pi * 100) * 10
    check(sketch is not None and extrusion is not None, 'Done made a sketch and an extrusion (%s)'
          % [o.Name for o in doc.Objects])
    check(extrusion is not None and close(extrusion.Shape.Volume, expected),
          'extruded volume = (6000 - pi*100) * 10 = %.3f (%s)' % (
              expected, extrusion.Shape.Volume if extrusion else None))
    check(doc.UndoCount == undo + 1, 'Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))
    def panel_state():
        found = option_dock()
        if found is None or not found.isVisible():
            return None
        return (found.windowTitle(), getattr(found, '_foamcad_tool_id', None),
                [w.text() for w in found.findChildren(QtWidgets.QLabel) if w.objectName() == 'FoamCADOptionsStatus'])

    def busy():
        state = panel_state()
        return state is not None and any('background' in text for text in state[2])

    # BUG-3213: with "Keep tool open" (ticked above) the panel stays open once the commit's done callback ran (a later
    # event-loop turn than the undo step, 2D.2) and no longer says it is working
    check(wait_until(lambda: not busy(), 5000) and panel_state() is not None,
          'Done with Keep tool open: the panel stays open and is no longer working in the background (%s)'
          % (panel_state(),))
    keep = next((box for box in dock.findChildren(QtWidgets.QCheckBox) if box.text() == 'Keep tool open'), None)
    check(keep is not None and keep.isChecked(), 'the reopened panel keeps Keep tool open ticked')
    if keep is not None and panel_state() is not None:
        keep.setChecked(False)
        settle()
        dock._foamcad_apply_button.click()
        # BUG-4197: nothing was edited since the last import, so Done closes the tool instead of importing it again
        closed = wait_until(lambda: panel_state() is None, 30000)
        QtTest.QTest.qWait(2000)  # an import that ran after all would have landed by now
        check(closed and doc.UndoCount == undo + 1,
              'Done with Keep tool open unticked and nothing edited: the panel closes, no second import (%s, undo %d)'
              % (panel_state(), doc.UndoCount))
    while doc.UndoCount > undo:
        results = []
        commands.invoke('DOC.HISTORY.UNDO', then=results.append)
        if not wait_until(lambda: bool(results)) or not results[0].succeeded:
            break
    check(len(doc.Objects) == objects and doc.UndoCount == undo,
          'undo removes everything the import made (%d objects, was %d)' % (len(doc.Objects), objects))

    # 4. Esc.
    undo = doc.UndoCount
    dock = dxf_import_dialog.open_dialog(files['plate_hole'])
    settle()
    dock = dock or option_dock()
    spin = widget(dock, 'distance')
    spin.setFocus()
    settle()
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
    settle()
    check(option_dock() is None or not option_dock().isVisible(), 'Esc closes the panel')
    check(len(doc.Objects) == objects and doc.UndoCount == undo, 'Esc leaves the document and undo stack unchanged')

    # 5. Unitless file.
    dock = dxf_import_dialog.open_dialog(files['unitless'])
    settle()
    dock = dock or option_dock()
    summary = label('FoamCADDxfSummary')
    text = summary.text() if summary else ''
    check('unit' in text.lower(), 'unitless file: the panel asks for a unit (%r)' % text[:120])
    dock._foamcad_apply_button.click()
    QtTest.QTest.qWait(2000)  # a worker that wrongly imported would have landed by now
    settle()
    check(len(doc.Objects) == objects, 'unitless file with units auto: Done imports nothing')
    combo = widget(dock, 'units') if option_dock() is not None else None
    if combo is not None:
        combo.setCurrentText('in')
        dock._foamcad_preview()
        settle()
        summary = label('FoamCADDxfSummary')
        check(summary is not None and 'closed region' in summary.text(),
              'choosing inches previews the regions (%r)' % (summary.text() if summary else None))
        dock._foamcad_apply_button.click()
        wait_until(lambda: any(o.TypeId == 'Sketcher::SketchObject' for o in doc.Objects))
        check(any(o.TypeId == 'Sketcher::SketchObject' for o in doc.Objects), 'inches: Done imports the sketch')
    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append('raised %r' % exc)
finally:
    print('DXF IMPORT GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('dxf import GUI check failed: %s' % failed)
