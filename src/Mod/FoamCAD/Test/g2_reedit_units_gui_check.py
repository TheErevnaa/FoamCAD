# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2437 live check: a length / angle typed in another unit keeps its magnitude through the GUI.

Run with ``Distribution/gui_evidence.py --script Test/g2_reedit_units_gui_check.py --timeout 300``.

1. Re-edit form of a recorded Hole (``feature_edit.open_recorded_edit``): Depth typed as 0.5 cm, Done; the new
   result removes the same volume as a twin hole made with depth 5 mm (the old reader saved 0.5 mm).
2. Draft Analysis: Minimum draft typed as 0.05 rad reaches the payload as 2.8648 deg (the old reader sent 0.05 deg).
"""
import math

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def set_field(dock, name, value, unit=None):
    widget, units = dock._foamcad_fields[name]
    if units is not None and unit is not None:
        index = units.findData(unit)
        units.setCurrentIndex(index if index >= 0 else units.findText(unit))
        settle(20)
    widget.setValue(value)
    settle(20)


def wait(until, seconds=20.0):
    for _ in range(int(seconds / 0.05)):
        settle(50)
        if until():
            return True
    return False


def run():
    from foamcad.facade import Quantity
    from Gui import feature_edit
    from Gui.commands import invoke
    window = Gui.getMainWindow()
    doc = App.newDocument('G2ReEdit')
    for name, x in (('Block', 0), ('Twin', 100)):
        box = doc.addObject('Part::Box', name)
        box.Length, box.Width, box.Height = 60, 40, 20
        box.Placement.Base = V(x, 0, 0)
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'BUG-2437 fixtures')
    settle(200)

    def top(name):
        faces = doc.getObject(name).Shape.Faces
        return 'Face%d' % (max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.z) + 1)

    results = {}

    def hole(base, depth, key):
        before = {o.Name for o in doc.Objects}
        x = doc.getObject(base).Placement.Base.x
        invoke('CAD.HOLE', base=base, face=top(base), diameter=Quantity(6.0, 'mm'),
               position=(Quantity(x + 30, 'mm'), Quantity(20.0, 'mm'), Quantity(20.0, 'mm')),
               depth=Quantity(depth, 'mm'), name=key, body=False,  # BUG-3023: the Part hole the re-edit form edits
               then=lambda r: results.__setitem__(key, r))
        wait(lambda: key in results)
        made = [o for o in doc.Objects if o.Name not in before and o.TypeId != 'Part::Box'
                and getattr(o, 'Shape', None) is not None and o.Shape.Solids]
        return made

    try:
        doc.clearUndos()
        made = hole('Block', 10.0, 'Hole')
        result = next((o for o in made if not o.Name.startswith('HoleTool')), None)
        check(result is not None and feature_edit.opens_on_double_click(result),
              'a recorded Hole on Block opens a re-edit form (%s)' % (result.Name if result else None))
        twin = next((o for o in hole('Twin', 5.0, 'TwinHole') if not o.Name.startswith('HoleTool')), None)
        want = doc.Twin.Shape.Volume - twin.Shape.Volume if twin is not None else None
        if result is not None:
            names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
            # The re-edit deletes the old result and runs the Hole again under the same label, so the new
            # result may take the freed name back: it counts as new too (the old object is gone).
            names.discard(result.Name)
            dock = feature_edit.open_feature_edit(result)
            settle(300)
            dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
            if check(dock is not None and dock.isVisible() and 'depth' in dock._foamcad_fields,
                     'the re-edit form shows a Depth field'):
                set_field(dock, 'depth', 0.5, 'cm')
                dock._foamcad_apply_button.click()
                wait(lambda: doc.UndoCount > undo and any(o.Name not in names for o in doc.Objects))
                settle(300)
                new = [o for o in doc.Objects if o.Name not in names and not o.Name.startswith('HoleTool')
                       and getattr(o, 'Shape', None) is not None and o.Shape.Solids]
                got = doc.Block.Shape.Volume - new[0].Shape.Volume if len(new) == 1 else None
                print('[INFO] after the re-edit: new objects %r; all solids %r' % (
                    [(o.Name, o.TypeId, round(o.Shape.Volume, 3)) for o in new],
                    [(o.Name, o.TypeId, getattr(o.ViewObject, 'Visibility', None), round(o.Shape.Volume, 3))
                     for o in doc.Objects if getattr(o, 'Shape', None) is not None and o.Shape.Solids]), flush=True)
                check(got is not None and want is not None and abs(got - want) < 1e-6 * want
                      and doc.UndoCount == undo + 1,
                      'BUG-2437 re-edit Depth 0.5 cm removes what a 5 mm hole removes (%s vs %s mm3, undo +%d)'
                      % (got, want, doc.UndoCount - undo))
                try:
                    if dock.isVisible():
                        dock._foamcad_close()
                except RuntimeError:
                    pass
                settle(200)

        # Draft Analysis: Minimum draft in rad
        from Gui.commands_datum_analysis import DraftAnalysis
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'Twin', top('Twin'))
        settle()
        Gui.runCommand('FoamCAD_DraftAnalysis', 0)
        settle(300)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        if check(dock is not None and dock.isVisible() and 'min_draft' in dock._foamcad_fields,
                 'Draft Analysis opens with a Minimum draft field'):
            set_field(dock, 'min_draft', 0.05, 'rad')
            payload = DraftAnalysis().payload([('Twin', top('Twin'), None)], dock._foamcad_values())
            got = float(payload['min_draft'])
            check(abs(got - math.degrees(0.05)) < 1e-9,
                  'BUG-2437 Draft Analysis: Minimum draft 0.05 rad reaches the payload as %.6f deg (want %.6f)'
                  % (got, math.degrees(0.05)))
            try:
                dock._foamcad_close()
            except RuntimeError:
                pass
    finally:
        settle(200)
        App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, 'check raised %s' % exc)
print('G2 RE-EDIT UNITS GUI: %s' % ('FAIL (%d)' % len(failed) if failed else 'PASS'), flush=True)
