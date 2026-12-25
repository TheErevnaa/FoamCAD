# SPDX-License-Identifier: LGPL-2.1-or-later
"""C2 / DR-7 live Qt: the BIM ribbon tab, the IFC Export panel's new controls, IFC Import, Auto-Classify.

Drives the real tab and the real option panels on real boxes: the stock Arch/BIM buttons are registered
and enabled, the export panel carries project/site/building/CRS/site offset/storey elevations and writes
them, Esc writes nothing, Enter is one undo step, the exported file is imported into a second document
and re-exported with the same ids, and Auto-Classify classifies a selection.

Run with FOAMCAD_DISABLE_RECOVERY_PROMPT=1 (BUG-158).
"""
from job_wait import resolve  # noqa: E402
import os
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from Gui import bim_adapter, commands_bim, options_host, ribbon_spec

failed = []
work = Path(tempfile.mkdtemp(prefix='c2bim_'))


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=250):
    QtTest.QTest.qWait(ms)


def new_doc(name):
    doc = App.newDocument(name)
    Gui.activeDocument().activeView().viewAxonometric()
    return doc


def box(doc, name, x, y, z, at=(0, 0, 0)):
    obj = doc.addObject('Part::Box', name)
    obj.Length, obj.Width, obj.Height = x, y, z
    obj.Placement.Base = App.Vector(*at)
    doc.recompute()
    return obj


def field(dock, name):
    return dock._foamcad_fields[name][0]


def undo_count(doc):
    return len(doc.UndoNames) if hasattr(doc, 'UndoNames') else doc.UndoCount


def press(widget, key):
    widget.setFocus()
    QtTest.QTest.keyClick(widget, key)
    settle(250)


def dock_open():
    dock = options_host._find()
    return dock is not None and shiboken6.isValid(dock) and dock.isVisible()


def close_dock():
    dock = options_host._find()
    if dock is not None and shiboken6.isValid(dock) and dock.isVisible():
        dock.close()
    settle(100)


def drawn(doc):
    return sorted(o.Name for o in doc.Objects if o.TypeId == 'Part::Feature')


# ------------------------------------------------------------------ the tab
window = Gui.getMainWindow()
try:
    Gui.activateWorkbench('FoamCADModel')
except Exception as exc:  # noqa: BLE001
    print('[INFO] activateWorkbench: %s' % exc, flush=True)
tabs = None
for _ in range(60):
    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    if tabs is not None and tabs.count():
        break
    settle(500)
labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs is not None else []
check('BIM' in labels, 'the ribbon has a BIM tab (%s)' % ', '.join(labels))
doc = new_doc('C2Bim')
tabs.setCurrentIndex(labels.index('BIM'))
settle(1500)
check(bim_adapter.missing_commands() == [],
      'opening the BIM tab registers every stock command on it (missing: %s)' % bim_adapter.missing_commands())
stock = bim_adapter.tab_commands()
# BUG-3039: most BIM buttons are FoamCAD_Bim* facade commands now; the stock ones left are Axis, Axis System and the
# like (6 when this was written)
check(len(stock) >= 6, '%d stock Arch/BIM commands sit on the tab' % len(stock))
disabled = []
for name in stock:
    btn = window.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + name)
    act = window.findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + name)
    target = btn if btn is not None else act
    if target is None or not target.isEnabled():
        disabled.append(name)
check(not disabled, 'every stock BIM button exists and is enabled (not: %s)' % disabled)
ours = []
for name in ('FoamCAD_ImportIfc', 'FoamCAD_PublishIfc', 'FoamCAD_IfcClassify'):
    btn = window.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + name)
    if btn is None or not btn.isEnabled():
        ours.append(name)
check(not ours, 'the three FoamCAD IFC buttons are enabled (not: %s)' % ours)

# ------------------------------------------------------------------ Auto-Classify
wall = box(doc, 'Wall1', 4000, 200, 2700)
slab = box(doc, 'Slab', 12000, 6000, 300, (0, 0, -300))
col = box(doc, 'Column', 300, 300, 2700, (5000, 0, 0))
part = box(doc, 'Thing', 1000, 1000, 1000, (8000, 0, 0))
slab.Label, col.Label, wall.Label = 'Floor slab', 'Pillar', 'Part 1'
doc.recompute()
Gui.Selection.clearSelection()
for obj in (wall, slab, col, part):
    Gui.Selection.addSelection(doc.Name, obj.Name)
Gui.runCommand('FoamCAD_IfcClassify')
settle(300)
dock = options_host._find()
check(dock is not None and {'selected_only', 'overwrite'} <= set(dock._foamcad_fields),
      'Auto-Classify opens with Selected-only and Replace-existing')
check(field(dock, 'selected_only').isChecked(), 'Auto-Classify defaults to the selection when there is one')
before = undo_count(doc)
press(field(dock, 'selected_only'), QtCore.Qt.Key_Escape)
check(not dock_open() and not hasattr(wall, 'IfcClass') and undo_count(doc) == before,
      'Auto-Classify: Esc closes and stores nothing')
Gui.runCommand('FoamCAD_IfcClassify')
settle(300)
dock = options_host._find()
result = resolve(dock._foamcad_apply())
settle(300)
check(result is not None and result.succeeded, 'Auto-Classify: Enter applies (%s)' % getattr(result, 'message', ''))
got = {o.Name: getattr(o, 'IfcClass', '') for o in (wall, slab, col, part)}
check(got == {'Wall1': 'IfcWall', 'Slab': 'IfcSlab', 'Column': 'IfcColumn', 'Thing': ''}
      or (got['Wall1'], got['Slab'], got['Column']) == ('IfcWall', 'IfcSlab', 'IfcColumn'),
      'Auto-Classify stored wall/slab/column from proportions and labels (%s)' % got)
check(undo_count(doc) == before + 1, 'Auto-Classify is one undo step (%d -> %d)' % (before, undo_count(doc)))
close_dock()

# ------------------------------------------------------------------ IFC Export panel
Gui.Selection.clearSelection()
target = work / 'c2.ifc'
Gui.runCommand('FoamCAD_PublishIfc')
settle(300)
dock = options_host._find()
wanted = {'project_name', 'site_name', 'building_name', 'crs_name', 'custom_site_offset', 'site_offset_x',
          'site_offset_y', 'site_offset_z'}
check(dock is not None and wanted <= set(dock._foamcad_fields)
      and window.findChild(QtWidgets.QTableWidget, 'FoamCADIfcStoreyElevations') is not None,
      'IFC Export panel carries project/site/building/CRS/site offset and a storey elevation table (A5-37)')
suggest = window.findChild(QtWidgets.QPushButton, 'FoamCADIfcSuggest')
check(suggest is not None, 'IFC Export panel has the Suggest classes button')
state = dock._foamcad_ifc_state
state.path.setText(str(target))
before = undo_count(doc)
press(state.path, QtCore.Qt.Key_Escape)
check(not dock_open() and not target.exists() and undo_count(doc) == before, 'IFC Export: Esc writes nothing')

Gui.runCommand('FoamCAD_PublishIfc')
settle(300)
dock = options_host._find()
state = dock._foamcad_ifc_state
state.path.setText(str(target))
field(dock, 'project_name').setText('Hall')
field(dock, 'site_name').setText('Plot 4')
field(dock, 'building_name').setText('Block A')
blank = next(r for r in range(state.elevations.rowCount()) if not state.elevations.item(r, 0).text())
state.elevations.item(blank, 0).setText('Ground')
state.elevations.item(blank, 1).setText('0')
field(dock, 'custom_site_offset').setChecked(True)
field(dock, 'site_offset_x').setValue(1000.0)
result = resolve(dock._foamcad_apply())
settle(500)
check(result is not None and result.succeeded and target.exists(),
      'IFC Export: Enter writes the file (%s)' % getattr(result, 'message', ''))
check(undo_count(doc) == before + 1 or undo_count(doc) == before,
      'IFC Export: at most one undo step (%d -> %d)' % (before, undo_count(doc)))
close_dock()
for report in window.findChildren(QtWidgets.QDockWidget, 'FoamCADIfcReport'):
    report.close()

try:
    import ifcopenshell
    assert target.exists(), 'no file to read back'
    f = ifcopenshell.open(str(target))
    names = (f.by_type('IfcProject')[0].Name, f.by_type('IfcSite')[0].Name, f.by_type('IfcBuilding')[0].Name)
    check(names == ('Hall', 'Plot 4', 'Block A'), 'the file carries the panel names (%s)' % (names,))
    ids = {w.Name: w.GlobalId for w in f.by_type('IfcElement')}
    check(len(ids) >= 3, 'the file holds %d elements' % len(ids))
except (ImportError, AssertionError) as exc:
    ids = {}
    check(False, 'read-back of the exported file: %s' % exc)

# ------------------------------------------------------------------ IFC Import panel
imp = new_doc('C2Import')
for _turn in range(20):  # a new document gets its scene (one undo step of its own) a moment later: before the count
    if imp.getObject('FoamCADScene') is not None:
        break
    settle(250)
Gui.Selection.clearSelection()
before = undo_count(imp)
dock = commands_bim.show_import_panel(str(target))
settle(300)
check(dock is not None and 'group_by_storey' in dock._foamcad_fields, 'IFC Import opens with Group by storey')
press(dock._foamcad_ifc_import_state.path, QtCore.Qt.Key_Escape)
check(not dock_open() and drawn(imp) == [] and undo_count(imp) == before, 'IFC Import: Esc imports nothing')
dock = commands_bim.show_import_panel(str(target))
settle(300)
result = resolve(dock._foamcad_apply())
settle(500)
check(result is not None and result.succeeded, 'IFC Import: Enter imports (%s)' % getattr(result, 'message', ''))
check(undo_count(imp) == before + 1, 'IFC Import is one undo step (%d -> %d)' % (before, undo_count(imp)))
solids = [o for o in imp.Objects if o.TypeId == 'Part::Feature']
check(len(solids) == len(ids) and all(o.Shape.Volume > 0 for o in solids),
      'every imported element is a solid (%d of %d)' % (len(solids), len(ids)))
check(sorted(o.IfcGlobalId for o in solids) == sorted(ids.values()), 'imported ids equal the exported ids')
close_dock()

# a bad file is refused, never a half import
bad = work / 'bad.ifc'
bad.write_text('not an ifc')
dock = commands_bim.show_import_panel(str(bad))
settle(300)
result = resolve(dock._foamcad_apply())
settle(300)
check(result is not None and not result.succeeded and len(solids) == len([o for o in imp.Objects
      if o.TypeId == 'Part::Feature']), 'IFC Import refuses a file that is not IFC and adds nothing')
close_dock()

# PLAN-024 W3-H (BUG-2873): the file is the panel's own path field (A5-36's one file dialog is its Browse)
dock = commands_bim.show_import_panel()
settle(300)
check(dock is not None and 'path' in dock._foamcad_fields and 'group_by_storey' in dock._foamcad_fields,
      'IFC Import shows the file and Group by storey as fields')
close_dock()

for d in (imp, doc):
    App.closeDocument(d.Name)
print('c2_bim_gui_check: %d failed' % len(failed), flush=True)
