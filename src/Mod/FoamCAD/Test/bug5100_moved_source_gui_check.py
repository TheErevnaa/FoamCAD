# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5100 live Qt: a shell made by the boolean tree follows Move of the body under it, a Placement typed in the
property editor, and Undo and Redo of both; a file saved with the inner wall left behind says so when it is opened.
BUG-5108: it follows, too, when a body is dropped on that body in the tree and when Edit Feature exchanges one.

Run: python Distribution/gui_evidence.py --script Test/bug5100_moved_source_gui_check.py
"""
from job_wait import _pump_until, resolve, wait_idle  # noqa: E402
import _qt_live  # noqa: E402
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

from foamcad.cad import closed_shell, features, material_names
from foamcad.cad.handlers import GeometryError
from foamcad.facade import Actor, Command, Quantity, Source
from Gui import ribbon
from Gui.commands import invoke, session

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(seconds):
    _pump_until(lambda: False, seconds)
    wait_idle(120.0)


def mm(value):
    return Quantity(float(value), 'mm')


def run(command_id, **params):
    result = resolve(invoke(command_id, **params))
    settle(0.5)
    check(result is not None and result.succeeded, '%s: %s' % (command_id, getattr(result, 'message', None)))


def make():
    """A fused bar, opened at the top and shelled in this process with the whole-body methods made to fail."""
    made = App.newDocument('Moved5100')
    App.setActiveDocument(made.Name)
    run('CAD.PRIMITIVE.CREATE', kind='box', name='A', length=mm(10), width=mm(20), height=mm(20))
    run('CAD.PRIMITIVE.CREATE', kind='box', name='B', length=mm(21), width=mm(20), height=mm(20),
        position=(mm(9), mm(0), mm(0)))
    run('CAD.BOOLEAN.FUSE', base='A', tools=['B'], name='Bar')
    top = next(i for i, f in enumerate(made.Bar.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.999)
    recompute, attempt = features._recompute, closed_shell._attempt

    def no_thickness(ctx, obj, *args, **kwargs):
        if obj.TypeId == 'Part::Thickness':
            raise GeometryError('made to fail')
        return recompute(ctx, obj, *args, **kwargs)
    with mock.patch.object(features, '_recompute', no_thickness), \
            mock.patch.object(closed_shell, '_attempt', lambda obj, again: 'made to fail' if (
                obj.TypeId == 'Part::Offset' and obj.Source.Name == 'Bar') else attempt(obj, again)):
        facade = session(made)
        result = facade.execute(Command(
            command_id='CAD.SHELL', actor=Actor.USER, source=Source.GUI, expected_revision=facade.head,
            idempotency_key='bug5100', params=dict(base='Bar', faces=[top], thickness=mm(2), name='Shell')))
    settle(0.5)
    check(result.succeeded and made.getObject('Shell_Opening') is not None, 'the shell is made by the boolean tree')
    return made


def shell(at, label):
    """The shell is the one first made, `at` mm along x from where that was, and nothing waits for a rebuild."""
    shape = doc.Shell.Shape
    stale = [o.Name for o in doc.Objects if 'Touched' in o.State or 'Invalid' in o.State]
    check(shape.isValid() and abs(shape.Volume - volume) < 1e-6 and abs(shape.BoundBox.XMin - at) < 1e-9 and not stale,
          '%s: shell %.3f mm3 (%.3f as made), from x = %.3f (%g), stale %r'
          % (label, shape.Volume, volume, shape.BoundBox.XMin, at, stale))


def type_x(value):
    """Select the bar, open Placement > Position > x in the property editor, type `value` and press Return."""
    window = Gui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADProperties')
    if dock is None or not dock.isVisible():
        ribbon._run('ui:properties')
        settle(1.0)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Bar')
    settle(1.5)
    editor = next(w for w in window.findChildren(QtWidgets.QTreeView)
                  if w.objectName() == 'propertyEditorData')
    tabs = editor.parent()
    while not isinstance(tabs, QtWidgets.QTabWidget):
        tabs = tabs.parent()
    tabs.setCurrentWidget(editor)
    model = _qt_live.view_model(editor)

    def rows(parent, name):
        for r in range(model.rowCount(parent)):
            index = model.index(r, 0, parent)
            if model.data(index, QtCore.Qt.DisplayRole) == name:
                yield index
            yield from rows(index, name)
    cell = QtCore.QModelIndex()
    for name in ('Placement', 'Position', 'x'):
        cell = next(rows(cell, name))
        editor.expand(cell)
    cell = cell.siblingAtColumn(1)
    editor.setCurrentIndex(cell)
    editor.activated.emit(cell)
    settle(0.3)
    widget = editor.indexWidget(cell)
    spin = widget if hasattr(widget, 'selectAll') else widget.findChild(QtWidgets.QAbstractSpinBox)
    spin.setFocus()
    spin.selectAll()
    QtTest.QTest.keyClicks(spin, '%g mm' % value)
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
    settle(1.5)


doc = make()
volume = doc.Shell.Shape.Volume
run('DIRECT.MOVE.BODY', base='Bar', position=[mm(5), mm(0), mm(0)])
shell(5, 'Move by 5 mm')
Gui.runCommand('Std_Undo', 0)
settle(1.0)
shell(0, 'Undo')
Gui.runCommand('Std_Redo', 0)
settle(1.0)
shell(5, 'Redo')

type_x(12)
shell(12, 'Placement in the property editor')
Gui.runCommand('Std_Undo', 0)
settle(1.0)
shell(5, 'Undo')

# ---- Saved as 1.1.6 left it, and opened.
observer = type(App._foamcad_merge_observer).slotChangedObject
with mock.patch.dict(observer.__globals__, _BOOLEANS=frozenset()):
    doc.Bar.Placement = App.Placement()
    doc.recompute()
settle(0.5)
wrong = doc.Shell.Shape.Volume
folder = tempfile.mkdtemp(prefix='foamcad-bug5100-')
saved = str(Path(folder) / 'shell.FCStd')
doc.saveAs(saved)
App.closeDocument(doc.Name)
settle(1.0)
told, report = [], material_names.REPORTER[0]
material_names.REPORTER[0] = lambda summary, text: (told.append(summary), report(summary, text))
doc = App.openDocument(saved)
App.setActiveDocument(doc.Name)
settle(3.0)
check(abs(wrong - volume) > 1 and len(told) == 1 and 'inner wall of Shell did not follow' in told[0],
      'the wrong shell (%.3f mm3) is named when the file is opened: %r' % (wrong, told))
run('DOC.RECOMPUTE')
shell(0, 'Recompute')
doc.save()
App.closeDocument(doc.Name)
settle(1.0)
told.clear()
doc = App.openDocument(saved)
settle(3.0)
check(not told, 'saved right, nothing is said: %r' % told)
shell(0, 'opened again')

# ---- BUG-5108: the operands of the body are changed.
run('CAD.PRIMITIVE.CREATE', kind='box', name='C', length=mm(10), width=mm(20), height=mm(20),
    position=(mm(25), mm(0), mm(0)))
helpers = len(doc.Objects)
doc.openTransaction('Drop')
doc.Bar.ViewObject.dropObject(doc.C)
doc.recompute()
doc.commitTransaction()
settle(1.0)
# 2 mm walls under the open top; between A and B, which overlap by less than two walls, one stays: pockets of 6 + 17 mm
walls = {30: 30 * 20 * 20 - (6 + 17) * 16 * 18, 35: 35 * 20 * 20 - (6 + 22) * 16 * 18}
check(len(doc.Bar.Shapes) == 3 and len(doc.Objects) == helpers + 1, 'C dropped on the bar: %d operands' % len(doc.Bar.Shapes))
volume = walls[35]
shell(0, 'C dropped on the bar')
check(not any(o.ViewObject.Visibility for o in doc.Objects if '_Offset' in o.Name or '_Inner' in o.Name),
      'only the shell is shown')
Gui.runCommand('Std_Undo', 0)
settle(1.0)
volume = walls[30]
shell(0, 'Undo')
Gui.runCommand('Std_Redo', 0)
settle(1.0)
volume = walls[35]
shell(0, 'Redo')
run('CAD.PRIMITIVE.CREATE', kind='box', name='D', length=mm(5), width=mm(20), height=mm(20),
    position=(mm(25), mm(0), mm(0)))
run('CAD.FEATURE.EDIT', object='Bar', reattach_property='Shapes', reattach_to='D', reattach_replace='C')
volume = walls[30]
shell(0, 'Edit Feature: D in the place of C')
Gui.runCommand('Std_Undo', 0)
settle(1.0)
volume = walls[35]
shell(0, 'Undo')
check(not told, 'none of it is reported as a fault: %r' % told)
material_names.REPORTER[0] = report
App.closeDocument(doc.Name)
shutil.rmtree(folder, ignore_errors=True)
print('BUG-5100 MOVED SOURCE GUI: %d failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
